"""WCAG >=4.5:1 contrast engine, 2D decorative-zone avoidance, 4:3<->16:9 scaling, 300-DPI crop, and frozen SHA-256."""

import sys

sys.dont_write_bytecode = True

import contextlib
import hashlib
import math
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None

try:
    import pptx  # type: ignore
except ImportError:
    pptx = None

_PCT_RUN_RE = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
LOCKED_PREFIXES = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")


def decode_pct_path(raw: str) -> str:
    """Pure-regex bytes.fromhex percent decoder for OOXML relationship paths."""
    return _PCT_RUN_RE.sub(lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", errors="replace"), raw)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _srgb_linear(ch: int) -> float:
    c = ch / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def wcag_luminance(rgb: Tuple[int, int, int]) -> float:
    return 0.2126 * _srgb_linear(rgb[0]) + 0.7152 * _srgb_linear(rgb[1]) + 0.0722 * _srgb_linear(rgb[2])


def wcag_contrast_ratio(rgb1: Tuple[int, int, int], rgb2: Tuple[int, int, int]) -> float:
    l1, l2 = wcag_luminance(rgb1), wcag_luminance(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 3)


def choose_wcag_ink(bg_rgb: Tuple[int, int, int], min_ratio: float = 4.5) -> Tuple[Tuple[int, int, int], float]:
    """Select high-contrast foreground ink guaranteeing WCAG >= 4.5:1 on any light/dark card or transparent cell."""
    dark_ink = (15, 23, 42)     # #0F172A
    light_ink = (248, 250, 252)  # #F8FAFC
    c_dark = wcag_contrast_ratio(dark_ink, bg_rgb)
    c_light = wcag_contrast_ratio(light_ink, bg_rgb)
    if c_dark >= c_light:
        return (dark_ink if c_dark >= min_ratio else (0, 0, 0)), max(c_dark, wcag_contrast_ratio((0, 0, 0), bg_rgb))
    return (light_ink if c_light >= min_ratio else (255, 255, 255)), max(c_light, wcag_contrast_ratio((255, 255, 255), bg_rgb))


def hex_to_rgb(hex_s: str) -> Tuple[int, int, int]:
    h = hex_s.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)) if len(h) == 6 else (255, 255, 255)


def rects_intersect(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> bool:
    """Check 2D intersection of (x, y, w, h) rectangles."""
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    return not (ax0 + aw <= bx0 or bx0 + bw <= ax0 or ay0 + ah <= by0 or by0 + bh <= ay0)


def avoid_decorative_zones_2d(
    box: Tuple[float, float, float, float],
    deco_zones: Sequence[Tuple[float, float, float, float]],
    canvas_w: float,
    canvas_h: float,
    margin: float = 0.12,
) -> Tuple[Tuple[float, float, float, float], bool]:
    """Non-intrusive 2D avoidance: ONLY nudge objects that actually intersect a decorative zone."""
    x, y, w, h = box
    moved = False
    for dz in deco_zones:
        if not rects_intersect((x, y, w, h), dz):
            continue
        dx, dy, dw, dh = dz
        # Choose minimal-displacement shift (down/up/left/right) keeping box inside canvas
        candidates = []
        # Push below header/top corner
        if dy + dh + margin + h <= canvas_h - 0.1:
            candidates.append((abs((dy + dh + margin) - y), (x, dy + dh + margin, w, h)))
        # Push above footer/bottom corner
        if dy - margin - h >= 0.1:
            candidates.append((abs((dy - margin - h) - y), (x, dy - margin - h, w, h)))
        # Push right of left corner
        if dx + dw + margin + w <= canvas_w - 0.1:
            candidates.append((abs((dx + dw + margin) - x), (dx + dw + margin, y, w, h)))
        # Push left of right corner
        if dx - margin - w >= 0.1:
            candidates.append((abs((dx - margin - w) - x), (dx - margin - w, y, w, h)))
        if candidates:
            candidates.sort(key=lambda t: t[0])
            x, y, w, h = candidates[0][1]
            moved = True
    return (round(x, 4), round(y, 4), round(w, 4), round(h, 4)), moved


def scale_box_4_3_to_16_9(
    box: Tuple[float, float, float, float],
    src_w: float,
    src_h: float,
    dst_w: float,
    dst_h: float,
    preserve_aspect: bool = False,
) -> Tuple[float, float, float, float]:
    """Proportional 4:3 <-> 16:9 coordinate scaling (preserving picture/chart aspect ratio when requested)."""
    sx = dst_w / max(src_w, 1e-6)
    sy = dst_h / max(src_h, 1e-6)
    x, y, w, h = box
    if preserve_aspect:
        uni = min(sx, sy)
        nw, nh = w * uni, h * uni
        nx = x * sx + (w * sx - nw) * 0.5
        ny = y * sy + (h * sy - nh) * 0.5
        return (round(nx, 4), round(ny, 4), round(nw, 4), round(nh, 4))
    return (round(x * sx, 4), round(y * sy, 4), round(w * sx, 4), round(h * sy, 4))


def fit_image_within_box_strict_ar(
    img_w: int,
    img_h: int,
    max_w_in: float,
    max_h_in: float,
) -> Tuple[float, float, float]:
    """Fit image into (max_w_in, max_h_in) with exact aspect ratio (distortion <= 2%)."""
    ar = img_w / max(img_h, 1)
    if max_w_in / max(max_h_in, 1e-6) > ar:
        h = max_h_in
        w = h * ar
    else:
        w = max_w_in
        h = w / max(ar, 1e-6)
    err = abs((w / max(h, 1e-6)) - ar) / max(ar, 1e-6)
    return round(w, 4), round(h, 4), round(err, 6)


def probe_image_light_background(img_path: Path) -> Tuple[int, int, bool]:
    """Return (width_px, height_px, has_light_background) to decide white tray on dark templates."""
    if Image is not None and img_path.is_file():
        with Image.open(img_path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            corners = [rgb.getpixel((0, 0)), rgb.getpixel((w - 1, 0)), rgb.getpixel((0, h - 1)), rgb.getpixel((w - 1, h - 1))]
            avg_lum = sum(wcag_luminance(c) for c in corners) / 4.0
            return w, h, avg_lum >= 0.72
    return 800, 500, True


def crop_paper_figure_300dpi(pdf_path: Path, page_num: int, bbox_frac: Sequence[float], out_png: Path, dpi: int = 300) -> Dict[str, Any]:
    """Crop real figure from PDF at 300 DPI."""
    if pymupdf is None or not pdf_path.is_file():
        return {"cropped": False, "reason": "pymupdf_or_pdf_unavailable"}
    doc = pymupdf.open(str(pdf_path))
    try:
        pg = doc[max(0, min(doc.page_count - 1, page_num - 1))]
        pw, ph = float(pg.rect.width), float(pg.rect.height)
        x0, y0, x1, y1 = [float(v) for v in bbox_frac]
        clip = pymupdf.Rect(x0 * pw, y0 * ph, x1 * pw, y1 * ph)
        pix = pg.get_pixmap(dpi=dpi, clip=clip)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(out_png))
        return {"cropped": True, "file": str(out_png), "dpi": dpi, "pixel_size": [pix.width, pix.height]}
    finally:
        doc.close()


def snapshot_frozen_parts(pptx_path: Path) -> Tuple[Dict[str, str], Dict[str, bytes], List[str]]:
    hashes: Dict[str, str] = {}
    raw: Dict[str, bytes] = {}
    tmpl_af: List[str] = []
    with zipfile.ZipFile(pptx_path, "r") as zf:
        for nm in sorted(zf.namelist()):
            norm = decode_pct_path(nm)
            if any(norm.startswith(p) for p in LOCKED_PREFIXES) and (norm.endswith(".xml") or norm.endswith(".rels")):
                blob = zf.read(nm)
                hashes[nm] = sha256_bytes(blob)
                raw[nm] = blob
                if b"normAutofit" in blob or b"spAutoFit" in blob:
                    tmpl_af.append(nm)
    return hashes, raw, tmpl_af


def snapshot_media_and_chart_blobs(pptx_path: Path) -> Dict[str, str]:
    """Capture SHA-256 of embedded media and chart/workbook binaries for Mode A preserve verification."""
    out: Dict[str, str] = {}
    with zipfile.ZipFile(pptx_path, "r") as zf:
        for nm in sorted(zf.namelist()):
            if nm.startswith(("ppt/media/", "ppt/embeddings/")):
                out[nm] = sha256_bytes(zf.read(nm))
    return out


def restore_frozen_parts(pptx_path: Path, raw_map: Dict[str, bytes]) -> None:
    if not raw_map:
        return
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pptx", dir=str(pptx_path.parent)) as tmp:
        tmp_p = Path(tmp.name)
    try:
        with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_p, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for it in zin.infolist():
                zout.writestr(it, raw_map[it.filename] if it.filename in raw_map else zin.read(it.filename))
        tmp_p.replace(pptx_path)
    finally:
        if tmp_p.exists():
            tmp_p.unlink()


def convert_potx_copy(src: Path, dst: Path) -> Path:
    if src.suffix.lower() != ".potx":
        shutil.copy2(src, dst)
        return dst
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            d = zin.read(it.filename)
            if it.filename == "[Content_Types].xml":
                d = d.replace(
                    b"application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
                    b"application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
                )
            zout.writestr(it, d)
    return dst


def profile_target_template(template_path: Path) -> Dict[str, Any]:
    """Extract target template dimensions, bg RGB, dark/light polarity, decorative zones, and frozen SHA-256."""
    hashes, _, tmpl_af = snapshot_frozen_parts(template_path)
    bg_rgb = (255, 255, 255)
    with zipfile.ZipFile(template_path, "r") as zf:
        for nm in zf.namelist():
            if nm.startswith("ppt/slideMasters/") and nm.endswith(".xml"):
                txt = zf.read(nm).decode("utf-8", errors="replace")
                m = re.search(r"<p:bg>.*?<a:srgbClr\s+val=\"([0-9A-Fa-f]{6})\"", txt, re.DOTALL)
                if m:
                    bg_rgb = hex_to_rgb(m.group(1))
                    break
    dark_bg = wcag_luminance(bg_rgb) < 0.35
    w_in, h_in = 13.333, 7.5
    deco_zones: List[Tuple[float, float, float, float]] = []
    if pptx is not None:
        with tempfile.TemporaryDirectory() as td:
            p = convert_potx_copy(template_path, Path(td) / "t.pptx")
            prs = pptx.Presentation(str(p))
            w_in = round(prs.slide_width / 914400.0, 3)
            h_in = round(prs.slide_height / 914400.0, 3)
            for sh in prs.slide_masters[0].shapes:
                if not sh.is_placeholder:
                    deco_zones.append(
                        (
                            round(sh.left / 914400.0, 3),
                            round(sh.top / 914400.0, 3),
                            round(sh.width / 914400.0, 3),
                            round(sh.height / 914400.0, 3),
                        )
                    )
    return {
        "template_path": str(template_path),
        "width_in": w_in,
        "height_in": h_in,
        "bg_rgb": list(bg_rgb),
        "dark_background": dark_bg,
        "decorative_zones": [list(z) for z in deco_zones],
        "frozen_hashes": hashes,
        "template_autofits": tmpl_af,
    }

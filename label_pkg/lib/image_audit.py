"""64x64 audit, 2px clip check, diff heatmap, 2x2 tiles, 3x BEFORE|AFTER|DIFF strips, 0-1000 grid, crop+composite, SVG edit."""

import sys

sys.dont_write_bytecode = True

import math
import re
import struct
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter  # type: ignore
except ImportError:
    Image = None
    ImageChops = None
    ImageDraw = None
    ImageFilter = None

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}\b")

SCENARIO_AUDIT_THRESHOLDS: Dict[str, Tuple[float, float]] = {
    "translate_terms": (0.78, 0.85),
    "zh": (0.78, 0.85),
    "bilingual": (0.78, 0.85),
    "multiline_erase": (0.84, 0.90),
    "typo_fix": (0.88, 0.92),
    "symbol_fidelity": (0.88, 0.92),
}


def infer_audit_scenario(
    plan: Optional[Dict[str, Any]] = None,
    edits: Optional[Sequence[Dict[str, Any]]] = None,
    explicit_scenario: Optional[str] = None,
) -> str:
    """Resolve scenario key for adaptive structural thresholds."""
    if explicit_scenario:
        key = str(explicit_scenario).strip().lower()
        if key in SCENARIO_AUDIT_THRESHOLDS:
            return key
    if isinstance(plan, dict):
        tlang = str(plan.get("target_language", "")).strip().lower()
        scenarios = [str(s).strip().lower() for s in (plan.get("scenarios_covered") or [])]
        if "translate_terms" in scenarios or tlang in ("zh", "bilingual"):
            return "translate_terms"
        if "multiline_erase" in scenarios:
            return "multiline_erase"
        if "symbol_fidelity" in scenarios:
            return "symbol_fidelity"
        if "typo_fix" in scenarios:
            return "typo_fix"
    if edits:
        esc = [str(e.get("scenario", "")).strip().lower() for e in edits if isinstance(e, dict)]
        if "translate_terms" in esc:
            return "translate_terms"
        if "multiline_erase" in esc:
            return "multiline_erase"
        if "symbol_fidelity" in esc:
            return "symbol_fidelity"
    return "typo_fix"


def _lowpass_smooth_rgb(img_obj: Any) -> Any:
    """Apply gentle Gaussian(1.0) or 3x3 mean low-pass filter before 64x64 grid comparison."""
    if Image is not None and ImageFilter is not None and isinstance(img_obj, Image.Image):
        return img_obj.filter(ImageFilter.GaussianBlur(radius=1.0))
    w, h, px = img_obj["width"], img_obj["height"], img_obj["pixels"]
    if w < 3 or h < 3:
        return img_obj
    out: List[Tuple[int, int, int]] = []
    for y in range(h):
        y0, y1 = max(0, y - 1), min(h - 1, y + 1)
        for x in range(w):
            x0, x1 = max(0, x - 1), min(w - 1, x + 1)
            sr = sg = sb = cnt = 0
            for yy in range(y0, y1 + 1):
                off = yy * w
                for xx in range(x0, x1 + 1):
                    r, g, b = px[off + xx]
                    sr += r
                    sg += g
                    sb += b
                    cnt += 1
            out.append((sr // cnt, sg // cnt, sb // cnt))
    return {"width": w, "height": h, "pixels": out}


def _compute_changed_ratio(oimg: Any, cimg: Any, diff_threshold: int = 25) -> float:
    """Compute fraction of pixels whose max RGB channel difference exceeds diff_threshold."""
    if Image is not None and ImageChops is not None and isinstance(oimg, Image.Image) and isinstance(cimg, Image.Image):
        diff = ImageChops.difference(oimg, cimg)
        r, g, b = diff.split()
        max_ch = ImageChops.lighter(ImageChops.lighter(r, g), b)
        hist = max_ch.histogram()
        total = max(oimg.width * oimg.height, 1)
        return sum(hist[diff_threshold + 1 :]) / total
    opx = _extract_rgb_pixels(oimg)
    cpx = _extract_rgb_pixels(cimg)
    total = max(len(opx), 1)
    changed = sum(
        1
        for o, c in zip(opx, cpx)
        if max(abs(o[0] - c[0]), abs(o[1] - c[1]), abs(o[2] - c[2])) > diff_threshold
    )
    return changed / total


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)


def _read_png_stdlib(path: Path) -> Tuple[int, int, str, List[Tuple[int, int, int]]]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Unsupported non-PNG image without Pillow: {path}")
    pos = 8
    width = height = bit_depth = color_type = 0
    plte: List[Tuple[int, int, int]] = []
    trns = b""
    idat: List[bytes] = []
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or interlace != 0:
                raise ValueError("Stdlib PNG reader supports 8-bit non-interlaced PNG only")
        elif ctype == b"PLTE":
            plte = [(chunk[i], chunk[i + 1], chunk[i + 2]) for i in range(0, len(chunk), 3)]
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    mode = {0: "L", 2: "RGB", 3: "P", 4: "LA", 6: "RGBA"}[color_type]
    raw = zlib.decompress(b"".join(idat))
    stride = width * bpp
    recon = bytearray(height * stride)
    si = 0
    for y in range(height):
        ft = raw[si]
        si += 1
        rs = y * stride
        for x in range(stride):
            v = raw[si]
            si += 1
            a = recon[rs + x - bpp] if x >= bpp else 0
            b = recon[rs - stride + x] if y > 0 else 0
            c = recon[rs - stride + x - bpp] if (y > 0 and x >= bpp) else 0
            r = v if ft == 0 else ((v + a) & 255 if ft == 1 else ((v + b) & 255 if ft == 2 else ((v + ((a + b) >> 1)) & 255 if ft == 3 else (v + _paeth(a, b, c)) & 255)))
            recon[rs + x] = r
    pixels: List[Tuple[int, int, int]] = []
    for y in range(height):
        row = recon[y * stride : (y + 1) * stride]
        for x in range(width):
            if color_type == 2:
                pixels.append((row[x * 3], row[x * 3 + 1], row[x * 3 + 2]))
            elif color_type == 6:
                r, g, b, a = row[x * 4 : x * 4 + 4]
                pixels.append(((r * a + 255 * (255 - a)) // 255, (g * a + 255 * (255 - a)) // 255, (b * a + 255 * (255 - a)) // 255))
            elif color_type == 0:
                v = row[x]
                pixels.append((v, v, v))
            elif color_type == 4:
                v, a = row[x * 2], row[x * 2 + 1]
                comp = (v * a + 255 * (255 - a)) // 255
                pixels.append((comp, comp, comp))
            elif color_type == 3:
                idx = row[x]
                r, g, b = plte[idx] if idx < len(plte) else (255, 255, 255)
                a = trns[idx] if idx < len(trns) else 255
                pixels.append(((r * a + 255 * (255 - a)) // 255, (g * a + 255 * (255 - a)) // 255, (b * a + 255 * (255 - a)) // 255))
    return width, height, mode, pixels


def _write_png_stdlib(path: Path, width: int, height: int, pixels: List[Tuple[int, int, int]]) -> None:
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        off = y * width
        for x in range(width):
            raw.extend(pixels[off + x])
    def ch(ct: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + ct + payload + struct.pack(">I", zlib.crc32(ct + payload) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", ihdr) + ch(b"IDAT", zlib.compress(bytes(raw), 6)) + ch(b"IEND", b""))


def load_rgb_image(path: Path) -> Tuple[int, int, str, Any]:
    if Image is not None:
        with Image.open(path) as img:
            orig_mode = img.mode
            if orig_mode in ("RGBA", "LA") or (orig_mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                rgb = Image.alpha_composite(bg, rgba).convert("RGB")
            else:
                rgb = img.convert("RGB")
            rgb.load()
            return rgb.width, rgb.height, orig_mode, rgb
    w, h, mode, px = _read_png_stdlib(path)
    return w, h, mode, {"width": w, "height": h, "pixels": px}


def _resize_bilinear_stdlib(img_d: Dict[str, Any], nw: int, nh: int) -> Dict[str, Any]:
    sw, sh, spx = img_d["width"], img_d["height"], img_d["pixels"]
    out: List[Tuple[int, int, int]] = []
    for y in range(nh):
        fy = (y + 0.5) * sh / nh - 0.5
        y0 = max(0, min(sh - 1, int(math.floor(fy))))
        y1 = min(sh - 1, y0 + 1)
        wy = max(0.0, min(1.0, fy - y0))
        for x in range(nw):
            fx = (x + 0.5) * sw / nw - 0.5
            x0 = max(0, min(sw - 1, int(math.floor(fx))))
            x1 = min(sw - 1, x0 + 1)
            wx = max(0.0, min(1.0, fx - x0))
            p00, p10, p01, p11 = spx[y0 * sw + x0], spx[y0 * sw + x1], spx[y1 * sw + x0], spx[y1 * sw + x1]
            out.append(tuple(int(round((p00[c] * (1 - wx) + p10[c] * wx) * (1 - wy) + (p01[c] * (1 - wx) + p11[c] * wx) * wy)) for c in range(3)))  # type: ignore
    return {"width": nw, "height": nh, "pixels": out}


def resize_rgb_bilinear(img_obj: Any, nw: int, nh: int) -> Any:
    if Image is not None and isinstance(img_obj, Image.Image):
        return img_obj.resize((nw, nh), getattr(Image, "Resampling", Image).BILINEAR)
    return _resize_bilinear_stdlib(img_obj, nw, nh)


def _extract_rgb_pixels(img_obj: Any) -> List[Tuple[int, int, int]]:
    if Image is not None and isinstance(img_obj, Image.Image):
        return list(img_obj.get_flattened_data()) if hasattr(img_obj, "get_flattened_data") else list(img_obj.getdata())
    return list(img_obj["pixels"])


def _quantize_palette(img_obj: Any, top_k: int = 6) -> List[str]:
    counts: Dict[Tuple[int, int, int], int] = {}
    for r, g, b in _extract_rgb_pixels(resize_rgb_bilinear(img_obj, 48, 48)):
        q = ((r // 16) * 16, (g // 16) * 16, (b // 16) * 16)
        counts[q] = counts.get(q, 0) + 1
    return [f"#{r:02X}{g:02X}{b:02X}" for (r, g, b), _ in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:top_k]]


def _parse_svg_dim(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", raw)
    return float(m.group(1)) if m else None


def probe_image_or_svg(path: Path) -> Dict[str, Any]:
    warnings: List[str] = []
    if path.suffix.lower() == ".svg":
        text = path.read_text(encoding="utf-8", errors="replace")
        root = ET.fromstring(text)
        w, h = _parse_svg_dim(root.get("width")), _parse_svg_dim(root.get("height"))
        vb = root.get("viewBox")
        if (w is None or h is None) and vb:
            parts = [float(p) for p in re.split(r"[\s,]+", vb.strip()) if p]
            if len(parts) == 4:
                w, h = w or parts[2], h or parts[3]
        wi, hi = int(round(w or 800)), int(round(h or 600))
        colors = sorted(set(c.upper() for c in HEX_COLOR_RE.findall(text)))[:8]
        t_cnt = sum(1 for el in root.iter() if el.tag.endswith("}text") or el.tag == "text")
        return {"kind": "svg", "width": wi, "height": hi, "aspect_ratio": round(wi / max(hi, 1), 4), "mode": "SVG", "palette": colors, "svg_text_count": t_cnt, "warnings": warnings}
    w, h, mode, img_obj = load_rgb_image(path)
    if Image is None:
        warnings.append("pillow_unavailable_using_stdlib_png_fallback")
    return {"kind": "raster", "width": w, "height": h, "aspect_ratio": round(w / max(h, 1), 4), "mode": mode, "palette": _quantize_palette(img_obj), "svg_text_count": 0, "warnings": warnings}


def resolve_bbox_px(bbox: Optional[Sequence[float]], unit: str, width: int, height: int) -> Optional[Tuple[int, int, int, int]]:
    """Support px, norm [0..1], and grid_1000 [0..1000] coordinates."""
    if not bbox or len(bbox) != 4:
        return None
    x0, y0, x1, y1 = [float(v) for v in bbox]
    u = unit.lower()
    if u == "grid_1000" or u == "1000":
        x0, x1 = x0 / 1000.0 * width, x1 / 1000.0 * width
        y0, y1 = y0 / 1000.0 * height, y1 / 1000.0 * height
    elif u == "norm" or (max(x0, y0, x1, y1) <= 1.0 and min(x0, y0, x1, y1) >= 0.0):
        x0, x1 = x0 * width, x1 * width
        y0, y1 = y0 * height, y1 * height
    ix0, ix1 = max(0, min(width, int(math.floor(min(x0, x1))))), max(0, min(width, int(math.ceil(max(x0, x1)))))
    iy0, iy1 = max(0, min(height, int(math.floor(min(y0, y1))))), max(0, min(height, int(math.ceil(max(y0, y1)))))
    return (ix0, iy0, ix1, iy1) if (ix1 > ix0 and iy1 > iy0) else None


def render_coordinate_grid_0_1000(image_path: Path, out_png: Path, step: int = 100) -> Dict[str, Any]:
    """Overlay a 0-1000 normalized coordinate grid onto the original figure for visual bbox picking."""
    w, h, _, img_obj = load_rgb_image(image_path)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if Image is not None and ImageDraw is not None and isinstance(img_obj, Image.Image):
        canvas = img_obj.copy()
        draw = ImageDraw.Draw(canvas)
        for v in range(step, 1000, step):
            x = int(round(v / 1000.0 * w))
            y = int(round(v / 1000.0 * h))
            draw.line([(x, 0), (x, h)], fill=(210, 45, 45), width=1)
            draw.line([(0, y), (w, y)], fill=(210, 45, 45), width=1)
            draw.text((x + 2, 2), str(v), fill=(180, 20, 20))
            draw.text((2, y + 2), str(v), fill=(180, 20, 20))
        canvas.save(out_png, format="PNG")
    else:
        px = list(img_obj["pixels"])
        for v in range(step, 1000, step):
            gx = min(w - 1, int(round(v / 1000.0 * w)))
            gy = min(h - 1, int(round(v / 1000.0 * h)))
            for yy in range(h):
                px[yy * w + gx] = (210, 45, 45)
            for xx in range(w):
                px[gy * w + xx] = (210, 45, 45)
        _write_png_stdlib(out_png, w, h, px)
    return {"grid_path": str(out_png), "width": w, "height": h, "scale": "0-1000", "step": step}


def export_highres_local_crop(
    image_path: Path,
    bbox: Sequence[float],
    bbox_unit: str,
    out_png: Path,
    pad_px: int = 24,
) -> Dict[str, Any]:
    """Export padded local high-resolution crop for targeted native editing (1-5 regions or wide formulas)."""
    w, h, _, img_obj = load_rgb_image(image_path)
    box = resolve_bbox_px(bbox, bbox_unit, w, h)
    if box is None:
        raise ValueError(f"invalid_crop_bbox:{bbox}")
    x0 = max(0, box[0] - pad_px)
    y0 = max(0, box[1] - pad_px)
    x1 = min(w, box[2] + pad_px)
    y1 = min(h, box[3] + pad_px)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if Image is not None and isinstance(img_obj, Image.Image):
        img_obj.crop((x0, y0, x1, y1)).save(out_png, format="PNG")
    else:
        cw = x1 - x0
        sub = [img_obj["pixels"][yy * w + xx] for yy in range(y0, y1) for xx in range(x0, x1)]
        _write_png_stdlib(out_png, cw, y1 - y0, sub)
    return {"crop_path": str(out_png), "crop_box_px": [x0, y0, x1, y1], "orig_size": [w, h], "pad_px": pad_px}


def composite_feathered_crop(
    base_image_path: Path,
    edited_crop_path: Path,
    crop_box_px: Sequence[int],
    out_png: Path,
    feather_px: int = 8,
) -> Dict[str, Any]:
    """Feather-blend an edited local crop back onto the base image without disturbing untouched regions."""
    bw, bh, _, base_img = load_rgb_image(base_image_path)
    _, _, _, crop_img = load_rgb_image(edited_crop_path)
    x0, y0, x1, y1 = [int(v) for v in crop_box_px]
    tw, th = max(1, x1 - x0), max(1, y1 - y0)
    crop_resized = resize_rgb_bilinear(crop_img, tw, th)
    fpx = max(1, min(feather_px, tw // 4, th // 4))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    if Image is not None and isinstance(base_img, Image.Image) and isinstance(crop_resized, Image.Image):
        canvas = base_img.copy()
        mask = Image.new("L", (tw, th), 255)
        mpx = mask.load()
        for yy in range(th):
            wy = min(1.0, (yy + 1) / fpx, (th - yy) / fpx)
            for xx in range(tw):
                wx = min(1.0, (xx + 1) / fpx, (tw - xx) / fpx)
                mpx[xx, yy] = int(round(255.0 * min(wx, wy)))
        canvas.paste(crop_resized, (x0, y0), mask)
        canvas.save(out_png, format="PNG")
    else:
        bpx = list(base_img["pixels"])
        cpx = crop_resized["pixels"]
        for yy in range(th):
            wy = min(1.0, (yy + 1) / fpx, (th - yy) / fpx)
            for xx in range(tw):
                wx = min(1.0, (xx + 1) / fpx, (tw - xx) / fpx)
                a = min(wx, wy)
                bi = (y0 + yy) * bw + (x0 + xx)
                ci = yy * tw + xx
                bpx[bi] = tuple(int(round(cpx[ci][k] * a + bpx[bi][k] * (1 - a))) for k in range(3))  # type: ignore
        _write_png_stdlib(out_png, bw, bh, bpx)
    return {"composited_path": str(out_png), "crop_box_px": [x0, y0, x1, y1], "feather_px": fpx}


def _pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    if n < 2:
        return 1.0
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    dx, dy = math.sqrt(sum((a - mx) ** 2 for a in xs)), math.sqrt(sum((b - my) ** 2 for b in ys))
    if dx < 1e-9 and dy < 1e-9:
        return 1.0
    return 0.0 if (dx < 1e-9 or dy < 1e-9) else (num / (dx * dy))


def _cosine_sim(xs: Sequence[float], ys: Sequence[float]) -> float:
    num = sum(a * b for a, b in zip(xs, ys))
    nx, ny = math.sqrt(sum(a * a for a in xs)), math.sqrt(sum(b * b for b in ys))
    if nx < 1e-9 and ny < 1e-9:
        return 1.0
    return 0.0 if (nx < 1e-9 or ny < 1e-9) else (num / (nx * ny))


def check_2px_border_clipping(img_obj: Any, border_px: int = 2, bg_tol: int = 18) -> Dict[str, Any]:
    """Detect clipped ink pixels on the outermost 2px frame border."""
    if Image is not None and isinstance(img_obj, Image.Image):
        w, h = img_obj.size
        px = img_obj.load()
        bg = px[0, 0]
        ink = 0
        for x in range(w):
            for y in list(range(min(border_px, h))) + list(range(max(0, h - border_px), h)):
                r, g, b = px[x, y]
                if max(abs(r - bg[0]), abs(g - bg[1]), abs(b - bg[2])) > bg_tol:
                    ink += 1
        for y in range(border_px, max(border_px, h - border_px)):
            for x in list(range(min(border_px, w))) + list(range(max(0, w - border_px), w)):
                r, g, b = px[x, y]
                if max(abs(r - bg[0]), abs(g - bg[1]), abs(b - bg[2])) > bg_tol:
                    ink += 1
        return {"passed": ink == 0, "border_px": border_px, "ink_border_pixels": ink}
    w, h, px = img_obj["width"], img_obj["height"], img_obj["pixels"]
    bg = px[0]
    ink = 0
    for y in range(h):
        for x in range(w):
            if y < border_px or y >= h - border_px or x < border_px or x >= w - border_px:
                r, g, b = px[y * w + x]
                if max(abs(r - bg[0]), abs(g - bg[1]), abs(b - bg[2])) > bg_tol:
                    ink += 1
    return {"passed": ink == 0, "border_px": border_px, "ink_border_pixels": ink}


def _export_diff_heatmap_and_2x2_tiles(orig_img: Any, cand_img: Any, work_dir: Path) -> Tuple[str, List[str]]:
    """Export diff_heatmap.png and 2x2 quadrant inspection tiles into work_dir."""
    hm_path = work_dir / "diff_heatmap.png"
    tiles_dir = work_dir / "tiles_2x2"
    tiles_dir.mkdir(parents=True, exist_ok=True)
    tile_paths: List[str] = []

    if Image is not None and isinstance(orig_img, Image.Image) and isinstance(cand_img, Image.Image):
        w, h = orig_img.size
        opx, cpx = _extract_rgb_pixels(orig_img), _extract_rgb_pixels(cand_img)
        hm_px = []
        for o, c in zip(opx, cpx):
            d = min(255, int(round((abs(o[0] - c[0]) + abs(o[1] - c[1]) + abs(o[2] - c[2])) * 1.5)))
            hm_px.append((min(255, d), max(0, 40 - d // 6), max(0, 120 - d // 2)))
        hm_img = Image.new("RGB", (w, h))
        hm_img.putdata(hm_px)
        hm_img.save(hm_path, format="PNG")
        mx, my = w // 2, h // 2
        quads = [("top_left", (0, 0, mx, my)), ("top_right", (mx, 0, w, my)), ("bot_left", (0, my, mx, h)), ("bot_right", (mx, my, w, h))]
        for qname, qbox in quads:
            tp = tiles_dir / f"tile_{qname}.png"
            cand_img.crop(qbox).save(tp, format="PNG")
            tile_paths.append(str(tp))
    else:
        w, h = orig_img["width"], orig_img["height"]
        hm_px = []
        for o, c in zip(orig_img["pixels"], cand_img["pixels"]):
            d = min(255, int(round((abs(o[0] - c[0]) + abs(o[1] - c[1]) + abs(o[2] - c[2])) * 1.5)))
            hm_px.append((d, max(0, 40 - d // 6), max(0, 120 - d // 2)))
        _write_png_stdlib(hm_path, w, h, hm_px)
        tile_paths.append(str(hm_path))
    return str(hm_path), tile_paths


def generate_3x_before_after_diff_strip(
    orig_img: Any,
    cand_img: Any,
    bbox_px: Tuple[int, int, int, int],
    out_path: Path,
    pad_px: int = 12,
    zoom: int = 3,
) -> Dict[str, Any]:
    """Export 3x BEFORE | AFTER | DIFF triple comparison strip for independent reading."""
    if Image is not None and isinstance(orig_img, Image.Image) and isinstance(cand_img, Image.Image):
        w, h = orig_img.size
        x0, y0 = max(0, bbox_px[0] - pad_px), max(0, bbox_px[1] - pad_px)
        x1, y1 = min(w, bbox_px[2] + pad_px), min(h, bbox_px[3] + pad_px)
        ca, cb = orig_img.crop((x0, y0, x1, y1)), cand_img.crop((x0, y0, x1, y1))
        diff_px = [(min(255, abs(a[0] - b[0]) * 3), min(255, abs(a[1] - b[1]) * 3), min(255, abs(a[2] - b[2]) * 3)) for a, b in zip(_extract_rgb_pixels(ca), _extract_rgb_pixels(cb))]
        cd = Image.new("RGB", ca.size)
        cd.putdata(diff_px)
        rs = getattr(Image, "Resampling", Image).BICUBIC
        zw, zh = max(1, (x1 - x0) * zoom), max(1, (y1 - y0) * zoom)
        za, zb, zd = ca.resize((zw, zh), rs), cb.resize((zw, zh), rs), cd.resize((zw, zh), rs)
        sep = 6
        canvas = Image.new("RGB", (zw * 3 + sep * 2, zh), (210, 215, 222))
        canvas.paste(za, (0, 0))
        canvas.paste(zb, (zw + sep, 0))
        canvas.paste(zd, (zw * 2 + sep * 2, 0))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path, format="PNG")
        return {"crop_path": str(out_path), "layout": "3x_BEFORE_AFTER_DIFF", "crop_size": [zw * 3 + sep * 2, zh], "zoom": zoom}

    w, h = orig_img["width"], orig_img["height"]
    x0, y0 = max(0, bbox_px[0] - pad_px), max(0, bbox_px[1] - pad_px)
    x1, y1 = min(w, bbox_px[2] + pad_px), min(h, bbox_px[3] + pad_px)
    cw, ch = max(1, x1 - x0), max(1, y1 - y0)
    def _sub(d: Dict[str, Any]) -> Dict[str, Any]:
        return {"width": cw, "height": ch, "pixels": [d["pixels"][yy * w + xx] for yy in range(y0, y1) for xx in range(x0, x1)]}
    sa, sb = _sub(orig_img), _sub(cand_img)
    sd = {"width": cw, "height": ch, "pixels": [(min(255, abs(a[0] - b[0]) * 3), min(255, abs(a[1] - b[1]) * 3), min(255, abs(a[2] - b[2]) * 3)) for a, b in zip(sa["pixels"], sb["pixels"])]}
    zw, zh = cw * zoom, ch * zoom
    za, zb, zd = _resize_bilinear_stdlib(sa, zw, zh), _resize_bilinear_stdlib(sb, zw, zh), _resize_bilinear_stdlib(sd, zw, zh)
    sep = 6
    combined: List[Tuple[int, int, int]] = []
    for yy in range(zh):
        combined.extend(za["pixels"][yy * zw : (yy + 1) * zw])
        combined.extend([(210, 215, 222)] * sep)
        combined.extend(zb["pixels"][yy * zw : (yy + 1) * zw])
        combined.extend([(210, 215, 222)] * sep)
        combined.extend(zd["pixels"][yy * zw : (yy + 1) * zw])
    _write_png_stdlib(out_path, zw * 3 + sep * 2, zh, combined)
    return {"crop_path": str(out_path), "layout": "3x_BEFORE_AFTER_DIFF", "crop_size": [zw * 3 + sep * 2, zh], "zoom": zoom}


def _build_grid_mask(width: int, height: int, edits: Sequence[Dict[str, Any]], pad_px: int = 20, grid_size: int = 64) -> List[bool]:
    padded_boxes: List[Tuple[float, float, float, float]] = []
    for e in edits:
        if e.get("action") == "keep":
            continue
        box = resolve_bbox_px(e.get("bbox"), str(e.get("bbox_unit", "px")), width, height)
        if box is None:
            continue
        x0, y0, x1, y1 = box
        padded_boxes.append((max(0, x0 - pad_px) / max(width, 1), max(0, y0 - pad_px) / max(height, 1), min(width, x1 + pad_px) / max(width, 1), min(height, y1 + pad_px) / max(height, 1)))
    keep_mask: List[bool] = []
    for gy in range(grid_size):
        cy = (gy + 0.5) / grid_size
        for gx in range(grid_size):
            cx = (gx + 0.5) / grid_size
            keep_mask.append(not any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in padded_boxes))
    return keep_mask


def audit_raster_candidate(
    original_path: Path,
    candidate_path: Path,
    edits: Sequence[Dict[str, Any]],
    crops_dir: Path,
    grid_corr_min: Optional[float] = None,
    color_cos_min: Optional[float] = None,
    pad_px: int = 20,
    max_ar_drift: float = 0.05,
    scenario: Optional[str] = None,
) -> Dict[str, Any]:
    """Side-effect-free scenario-adaptive 64x64 audit + Gaussian low-pass + changed_ratio + 2px clip + heatmap/2x2/3x strips."""
    warnings: List[str] = []
    hard_errors: List[str] = []
    eff_scenario = infer_audit_scenario(edits=edits, explicit_scenario=scenario)
    def_corr, def_cos = SCENARIO_AUDIT_THRESHOLDS.get(eff_scenario, (0.88, 0.92))
    eff_grid_corr_min = def_corr if grid_corr_min is None else float(grid_corr_min)
    eff_color_cos_min = def_cos if color_cos_min is None else float(color_cos_min)

    try:
        ow, oh, omode, oimg = load_rgb_image(original_path)
    except Exception as exc:
        return {"passed": False, "scenario": eff_scenario, "hard_errors": [f"unreadable_original:{exc}"], "warnings": warnings}
    try:
        cw, ch, cmode, cimg = load_rgb_image(candidate_path)
    except Exception as exc:
        return {"passed": False, "scenario": eff_scenario, "hard_errors": [f"unreadable_candidate:{exc}"], "warnings": warnings}

    oar, car = ow / max(oh, 1), cw / max(ch, 1)
    ar_drift = abs(car - oar) / max(oar, 1e-9)
    resized = False
    if (cw, ch) != (ow, oh):
        if ar_drift <= max_ar_drift:
            cimg = resize_rgb_bilinear(cimg, ow, oh)
            resized = True
            warnings.append(f"dimension_drift_within_5pct:orig={ow}x{oh},cand={cw}x{ch},ar_drift={ar_drift:.4f}")
        else:
            hard_errors.append(f"aspect_ratio_exceeded:orig={ow}x{oh},cand={cw}x{ch},ar_drift={ar_drift:.4f}")
            return {
                "passed": False,
                "scenario": eff_scenario,
                "original_size": [ow, oh],
                "candidate_size": [cw, ch],
                "aspect_ratio_drift": round(ar_drift, 5),
                "grid_corr": 0.0,
                "grid_corr_threshold": eff_grid_corr_min,
                "color_cos": 0.0,
                "color_cos_threshold": eff_color_cos_min,
                "changed_ratio": 1.0,
                "catastrophic_redraw": True,
                "crops": [],
                "hard_errors": hard_errors,
                "warnings": warnings,
            }

    changed_ratio = _compute_changed_ratio(oimg, cimg, diff_threshold=25)

    grid_n = 64
    oimg_smooth = _lowpass_smooth_rgb(oimg)
    cimg_smooth = _lowpass_smooth_rgb(cimg)
    ogrid = _extract_rgb_pixels(resize_rgb_bilinear(oimg_smooth, grid_n, grid_n))
    cgrid = _extract_rgb_pixels(resize_rgb_bilinear(cimg_smooth, grid_n, grid_n))
    keep_mask = _build_grid_mask(ow, oh, edits, pad_px=pad_px, grid_size=grid_n)
    if sum(1 for k in keep_mask if k) < 16:
        keep_mask = [True] * (grid_n * grid_n)
        warnings.append("edit_boxes_cover_most_of_canvas_using_full_grid")

    ogray, cgray = [], []
    orgb_all, crgb_all = [], []
    orgb_fg, crgb_fg = [], []
    for keep, op, cp in zip(keep_mask, ogrid, cgrid):
        if not keep:
            continue
        ogray.append(0.299 * op[0] + 0.587 * op[1] + 0.114 * op[2])
        cgray.append(0.299 * cp[0] + 0.587 * cp[1] + 0.114 * cp[2])
        orgb_all.extend((float(op[0]), float(op[1]), float(op[2])))
        crgb_all.extend((float(cp[0]), float(cp[1]), float(cp[2])))
        if min(op[0], op[1], op[2]) < 240 or min(cp[0], cp[1], cp[2]) < 240:
            orgb_fg.extend((float(op[0]), float(op[1]), float(op[2])))
            crgb_fg.extend((float(cp[0]), float(cp[1]), float(cp[2])))

    grid_corr = _pearson_corr(ogray, cgray)
    color_cos = _cosine_sim(orgb_fg, crgb_fg) if orgb_fg else _cosine_sim(orgb_all, crgb_all)

    catastrophic_redraw = grid_corr < 0.65
    if catastrophic_redraw or (grid_corr < eff_grid_corr_min and changed_ratio > 0.08):
        hard_errors.append(
            f"structural_drift_grid_corr:{grid_corr:.4f}<{eff_grid_corr_min:.2f},changed_ratio={changed_ratio:.4f}"
        )
    elif grid_corr < eff_grid_corr_min:
        warnings.append(
            f"mild_structural_drift_within_changed_ratio:{grid_corr:.4f}<{eff_grid_corr_min:.2f},changed_ratio={changed_ratio:.4f}"
        )

    if color_cos < eff_color_cos_min:
        hard_errors.append(f"color_shift_color_cos:{color_cos:.4f}<{eff_color_cos_min:.2f}")

    # 2px border clipping self-check (soft warning unless severe)
    border_clip = check_2px_border_clipping(cimg, border_px=2)
    orig_clip = check_2px_border_clipping(oimg, border_px=2)
    if not border_clip["passed"] and orig_clip["passed"]:
        warnings.append(f"border_2px_clipping_introduced:pixels={border_clip['ink_border_pixels']}")

    # Export diff heatmap + 2x2 tiles into crops_dir.parent (work_dir)
    hm_path, tile_paths = _export_diff_heatmap_and_2x2_tiles(oimg, cimg, crops_dir.parent)

    crops: List[Dict[str, Any]] = []
    for e in edits:
        box = resolve_bbox_px(e.get("bbox"), str(e.get("bbox_unit", "px")), ow, oh)
        if box is None:
            continue
        eid = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(e.get("id", "edit")))
        ci = generate_3x_before_after_diff_strip(oimg, cimg, box, crops_dir / f"{eid}_3x.png", pad_px=12, zoom=3)
        ci["id"] = e.get("id")
        ci["bbox_px"] = list(box)
        crops.append(ci)

    return {
        "passed": len(hard_errors) == 0,
        "scenario": eff_scenario,
        "original_size": [ow, oh],
        "candidate_size": [cw, ch],
        "original_mode": omode,
        "candidate_mode": cmode,
        "aspect_ratio_drift": round(ar_drift, 5),
        "resized_for_compare": resized,
        "grid_size": grid_n,
        "edit_bbox_pad_px": pad_px,
        "grid_corr": round(grid_corr, 5),
        "grid_corr_threshold": eff_grid_corr_min,
        "color_cos": round(color_cos, 5),
        "color_cos_threshold": eff_color_cos_min,
        "changed_ratio": round(changed_ratio, 5),
        "catastrophic_redraw": catastrophic_redraw,
        "border_clipping": border_clip,
        "diff_heatmap": hm_path,
        "tiles_2x2": tile_paths,
        "crops": crops,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


def _elem_full_text(elem: ET.Element) -> str:
    return "".join(elem.itertext())


def apply_svg_text_edits(original_svg: Path, output_svg: Path, edits: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    tree = ET.parse(original_svg)
    root = tree.getroot()
    parent_map = {child: parent for parent in root.iter() for child in parent}
    text_elems = [el for el in root.iter() if el.tag.endswith("}text") or el.tag == "text"]
    observations, warnings, hard_errors = [], [], []
    for edit in edits:
        eid, action = str(edit["id"]), str(edit["action"])
        src, tgt = str(edit.get("source_text", "")), str(edit.get("target_text", ""))
        lines = edit.get("lines") or ([tgt] if tgt else [])
        matched = next((el for el in text_elems if (el in parent_map or el is root) and (" ".join(_elem_full_text(el).split()) == " ".join(src.split()) or (src and src in _elem_full_text(el)))), None)
        if matched is None:
            hard_errors.append(f"svg_text_not_found:{eid}:{src}")
            observations.append({"id": eid, "observed_text": "", "erased": False, "source": "svg_dom"})
            continue
        if action == "erase":
            parent = parent_map.get(matched)
            if parent is not None:
                parent.remove(matched)
                text_elems.remove(matched)
            observations.append({"id": eid, "observed_text": "", "erased": True, "source": "svg_dom"})
        elif action == "keep":
            observations.append({"id": eid, "observed_text": _elem_full_text(matched).strip(), "erased": False, "source": "svg_dom"})
        else:
            x_attr = matched.get("x", "0")
            matched.text = None
            for child in list(matched):
                matched.remove(child)
            if len(lines) <= 1:
                matched.text = tgt
            else:
                tp = f"{{{SVG_NS}}}" if matched.tag.startswith("{") else ""
                for i, ln in enumerate(lines):
                    ts = ET.SubElement(matched, f"{tp}tspan")
                    ts.set("x", x_attr)
                    ts.set("dy", "0" if i == 0 else "1.2em")
                    ts.text = ln
            observations.append({"id": eid, "observed_text": "\n".join(lines) if len(lines) > 1 else (matched.text or ""), "erased": False, "source": "svg_dom"})
    output_svg.parent.mkdir(parents=True, exist_ok=True)
    tree.write(output_svg, encoding="utf-8", xml_declaration=True)
    return {"passed": len(hard_errors) == 0, "output_svg": str(output_svg), "observations": observations, "hard_errors": hard_errors, "warnings": warnings}

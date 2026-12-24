"""Paper PDF/text ingestion, exact slide-count/duration resolution, 240-DPI column crop, and template profiling."""

import sys

sys.dont_write_bytecode = True

import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

try:
    import pptx  # type: ignore
except ImportError:
    pptx = None

_PCT_RUN_RE = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
FIG_CAP_RE = re.compile(r"(?:Fig(?:ure)?\.?\s*(\d+[a-zA-Z]?)|图\s*(\d+))[:.\s]+(.+)", re.IGNORECASE)
TBL_CAP_RE = re.compile(r"(?:Table\s*(\d+)|表\s*(\d+))[:.\s]+(.+)", re.IGNORECASE)
LOCKED_PREFIXES = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")


def decode_pct_path(raw: str) -> str:
    """Decode percent-encoded OOXML relationship paths via pure-regex bytes.fromhex."""
    return _PCT_RUN_RE.sub(lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", errors="replace"), raw)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_slide_count_and_duration(case_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Read exact integer slide count & duration across case top-level, output_contract, and constraints."""
    case = case_data or {}
    scopes = [
        ("top_level", case),
        ("output_contract", case.get("output_contract") if isinstance(case.get("output_contract"), dict) else {}),
        ("constraints", case.get("constraints") if isinstance(case.get("constraints"), dict) else {}),
    ]
    count_keys = ("slide_count", "page_count", "num_slides", "exact_slides", "max_slides")
    slide_count: Optional[int] = None
    count_source: Optional[str] = None
    for sname, sc in scopes:
        for k in count_keys:
            val = sc.get(k)
            if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                slide_count = val
                count_source = f"{sname}.{k}"
                break
        if slide_count is not None:
            break

    duration_sec: Optional[int] = None
    dur_source: Optional[str] = None
    for sname, sc in scopes:
        for k in ("duration_seconds", "seconds"):
            val = sc.get(k)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                duration_sec = int(round(val))
                dur_source = f"{sname}.{k}"
                break
        if duration_sec is None:
            val_m = sc.get("duration_minutes") or sc.get("minutes")
            if isinstance(val_m, (int, float)) and not isinstance(val_m, bool) and val_m > 0:
                duration_sec = int(round(val_m * 60))
                dur_source = f"{sname}.duration_minutes"
        if duration_sec is not None:
            break

    return {
        "slide_count": slide_count,
        "slide_count_source": count_source,
        "duration_seconds": duration_sec,
        "duration_source": dur_source,
    }


def snapshot_frozen_template_parts(pptx_path: Path) -> Tuple[Dict[str, str], Dict[str, bytes], List[str]]:
    """Capture byte-level SHA-256 and raw bytes of all slideMasters/slideLayouts/theme .xml and .rels."""
    hashes: Dict[str, str] = {}
    raw_parts: Dict[str, bytes] = {}
    template_autofits: List[str] = []
    with zipfile.ZipFile(pptx_path, "r") as zf:
        for name in sorted(zf.namelist()):
            norm = decode_pct_path(name)
            if any(norm.startswith(pref) for pref in LOCKED_PREFIXES) and (norm.endswith(".xml") or norm.endswith(".rels")):
                blob = zf.read(name)
                hashes[name] = sha256_bytes(blob)
                raw_parts[name] = blob
                if b"normAutofit" in blob or b"spAutoFit" in blob:
                    template_autofits.append(name)
    return hashes, raw_parts, template_autofits


def restore_frozen_template_parts(pptx_path: Path, raw_parts: Dict[str, bytes]) -> None:
    """Restore exact untouched frozen master/layout/theme bytes in saved PPTX ZIP so SHA-256 stays 100% identical."""
    if not raw_parts:
        return
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pptx", dir=str(pptx_path.parent)) as tmp:
        tmp_path = Path(tmp.name)
    try:
        with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename in raw_parts:
                    zout.writestr(item, raw_parts[item.filename])
                else:
                    zout.writestr(item, zin.read(item.filename))
        tmp_path.replace(pptx_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def convert_potx_to_pptx_copy(src: Path, dst: Path) -> Path:
    """Convert .potx template content type to standard .pptx copy cleanly in temp/work dir."""
    if src.suffix.lower() != ".potx":
        shutil.copy2(src, dst)
        return dst
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = data.replace(
                    b"application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
                    b"application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
                )
            zout.writestr(item, data)
    return dst


def ingest_paper_source(source_path: Path) -> Dict[str, Any]:
    """Index physical pages, figure/table captions, and source SHA-256; degrade honestly on encrypted/scanned PDF."""
    if not source_path.is_file():
        return {"status": "partial", "error": f"missing_source:{source_path}"}
    digest = sha256_file(source_path)
    ext = source_path.suffix.lower()
    pages: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    warnings: List[str] = []

    if ext == ".pdf":
        if pymupdf is None:
            return {"status": "partial", "error": "pymupdf_unavailable_for_pdf_ingest", "source_sha256": digest}
        doc = pymupdf.open(str(source_path))
        try:
            if doc.is_encrypted:
                return {"status": "partial", "error": "pdf_encrypted_unreadable", "source_sha256": digest, "warnings": ["pdf_encrypted"]}
            non_empty_pages = 0
            for idx in range(doc.page_count):
                page = doc[idx]
                txt = page.get_text("text") or ""
                if txt.strip():
                    non_empty_pages += 1
                pno = idx + 1
                pages.append({"page": pno, "rotation": int(page.rotation), "width": round(float(page.rect.width), 2), "height": round(float(page.rect.height), 2), "text": txt})
                for line in txt.splitlines():
                    mf = FIG_CAP_RE.search(line.strip())
                    if mf:
                        fid = mf.group(1) or mf.group(2)
                        figures.append({"page": pno, "figure_id": f"Fig.{fid}", "caption": line.strip()})
                    mt = TBL_CAP_RE.search(line.strip())
                    if mt:
                        tid = mt.group(1) or mt.group(2)
                        tables.append({"page": pno, "table_id": f"Table {tid}", "caption": line.strip()})
            if non_empty_pages == 0:
                return {
                    "status": "partial",
                    "error": "pdf_no_text_layer_scanned",
                    "source": str(source_path),
                    "source_sha256": digest,
                    "page_count": doc.page_count,
                    "warnings": ["scanned_pdf_without_text_layer"],
                }
        finally:
            doc.close()
    else:
        raw_txt = source_path.read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r"\n\s*---\s*PAGE\s*\d+\s*---\s*\n|\f", raw_txt)
        for idx, ch in enumerate(chunks, start=1):
            pages.append({"page": idx, "rotation": 0, "width": 612.0, "height": 792.0, "text": ch})
            for line in ch.splitlines():
                mf = FIG_CAP_RE.search(line.strip())
                if mf:
                    figures.append({"page": idx, "figure_id": f"Fig.{mf.group(1) or mf.group(2)}", "caption": line.strip()})
                mt = TBL_CAP_RE.search(line.strip())
                if mt:
                    tables.append({"page": idx, "table_id": f"Table {mt.group(1) or mt.group(2)}", "caption": line.strip()})

    return {
        "status": "completed",
        "source": str(source_path),
        "source_name": source_path.name,
        "source_sha256": digest,
        "page_count": len(pages),
        "pages": pages,
        "figures": figures,
        "tables": tables,
        "warnings": warnings,
    }


def crop_pdf_figure_same_column_240dpi(
    pdf_path: Path,
    page_num: int,
    caption_query: str,
    out_png: Path,
    dpi: int = 240,
) -> Dict[str, Any]:
    """Crop figure region above/adjacent to caption within the same column on possibly rotated PDF pages at 240 DPI."""
    if pymupdf is None or not pdf_path.is_file():
        return {"cropped": False, "reason": "pymupdf_or_pdf_unavailable"}
    doc = pymupdf.open(str(pdf_path))
    try:
        if page_num < 1 or page_num > doc.page_count:
            return {"cropped": False, "reason": "page_out_of_range"}
        page = doc[page_num - 1]
        pw, ph = float(page.rect.width), float(page.rect.height)
        hits = page.search_for(caption_query) if caption_query else []
        if hits:
            cap_rect = hits[0]
            # Same-column detection: check if caption lies cleanly in left half or right half
            mid_x = pw * 0.5
            if cap_rect.x1 <= mid_x + 18:
                col_x0, col_x1 = max(12.0, cap_rect.x0 - 12.0), min(mid_x - 4.0, pw - 12.0)
            elif cap_rect.x0 >= mid_x - 18:
                col_x0, col_x1 = max(mid_x + 4.0, 12.0), min(pw - 12.0, cap_rect.x1 + 12.0)
            else:
                col_x0, col_x1 = 18.0, pw - 18.0
            clip_y1 = max(36.0, float(cap_rect.y0) - 4.0)
            clip_y0 = max(18.0, clip_y1 - ph * 0.42)
            clip = pymupdf.Rect(col_x0, clip_y0, max(col_x0 + 40.0, col_x1), max(clip_y0 + 40.0, clip_y1))
        else:
            clip = pymupdf.Rect(pw * 0.08, ph * 0.12, pw * 0.92, ph * 0.58)
        pix = page.get_pixmap(dpi=dpi, clip=clip)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(out_png))
        return {
            "cropped": True,
            "file": str(out_png),
            "dpi": dpi,
            "page": page_num,
            "rotation": int(page.rotation),
            "pixel_size": [pix.width, pix.height],
        }
    finally:
        doc.close()


def _hex_luminance(hex_s: str) -> float:
    h = hex_s.lstrip("#")
    if len(h) != 6:
        return 1.0
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def check_font_fc_match(font_names: Sequence[str]) -> Dict[str, Any]:
    """Check font availability via fc-match if available on host; degrade cleanly otherwise."""
    fc = shutil.which("fc-match")
    if not fc:
        return {"fc_match_available": False, "checked": {}, "missing": []}
    checked: Dict[str, str] = {}
    missing: List[str] = []
    for fn in font_names:
        proc = subprocess.run([fc, fn], capture_output=True, text=True, check=False)
        out = proc.stdout.strip()
        checked[fn] = out
        if proc.returncode != 0 or not out:
            missing.append(fn)
    return {"fc_match_available": True, "checked": checked, "missing": missing}


def profile_template_or_starting_deck(template_path: Optional[Path], starting_deck: Optional[Path]) -> Dict[str, Any]:
    """Profile .pptx/.potx template for dark background, decorative protected zones, frozen SHA-256, and fonts."""
    warnings: List[str] = []
    target = starting_deck or template_path
    if target is None or not target.is_file():
        return {
            "status": "completed",
            "mode": "blank_default",
            "slide_width_in": 13.333,
            "slide_height_in": 7.5,
            "dark_background": False,
            "frozen_hashes": {},
            "template_autofits": [],
            "decorative_zones": [],
            "font_check": check_font_fc_match(["Arial", "Noto Sans CJK SC"]),
            "warnings": warnings,
        }

    hashes, _, tmpl_autofits = snapshot_frozen_template_parts(target)
    if tmpl_autofits:
        warnings.append(f"template_frozen_autofit_preserved:{len(tmpl_autofits)}")

    dark_bg = False
    decorative_zones: List[Dict[str, float]] = []
    slide_w_in, slide_h_in = 13.333, 7.5
    existing_slides = 0
    fonts_seen: List[str] = []

    with zipfile.ZipFile(target, "r") as zf:
        for nm in zf.namelist():
            if nm.startswith("ppt/slideMasters/") and nm.endswith(".xml"):
                xml_txt = zf.read(nm).decode("utf-8", errors="replace")
                m_bg = re.search(r"<p:bg>.*?<a:srgbClr\s+val=\"([0-9A-Fa-f]{6})\"", xml_txt, re.DOTALL)
                if m_bg and _hex_luminance(m_bg.group(1)) < 0.35:
                    dark_bg = True
                for m_f in re.findall(r'typeface="([^"]+)"', xml_txt):
                    if m_f and not m_f.startswith("+") and m_f not in fonts_seen:
                        fonts_seen.append(m_f)

    if pptx is not None:
        with tempfile.TemporaryDirectory() as td:
            load_p = convert_potx_to_pptx_copy(target, Path(td) / "work.pptx")
            prs = pptx.Presentation(str(load_p))
            slide_w_in = round(prs.slide_width / 914400.0, 3)
            slide_h_in = round(prs.slide_height / 914400.0, 3)
            existing_slides = len(prs.slides)
            # Detect corner/header/footer decorative shapes on first slideMaster
            for shp in prs.slide_masters[0].shapes:
                if not shp.is_placeholder:
                    decorative_zones.append(
                        {
                            "x_in": round(shp.left / 914400.0, 3),
                            "y_in": round(shp.top / 914400.0, 3),
                            "w_in": round(shp.width / 914400.0, 3),
                            "h_in": round(shp.height / 914400.0, 3),
                        }
                    )

    return {
        "status": "completed",
        "mode": "starting_deck_adapt" if starting_deck else "template_build",
        "source_path": str(target),
        "slide_width_in": slide_w_in,
        "slide_height_in": slide_h_in,
        "existing_slides": existing_slides,
        "dark_background": dark_bg,
        "frozen_hashes": hashes,
        "template_autofits": tmpl_autofits,
        "decorative_zones": decorative_zones,
        "font_check": check_font_fc_match(fonts_seen[:6] or ["Arial", "Noto Sans CJK SC"]),
        "warnings": warnings,
    }

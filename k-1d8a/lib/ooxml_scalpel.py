"""OOXML scalpel: pure-regex %XX decode, frozen SHA-256 locks, cross-run edit preserving rPr/hlink/<a:ea>, skip <a:fld>."""

import sys

sys.dont_write_bytecode = True

import hashlib
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    import pptx  # type: ignore
    from pptx.enum.text import MSO_AUTO_SIZE  # type: ignore
    from pptx.oxml.ns import qn  # type: ignore
    from pptx.oxml.xmlchemy import OxmlElement  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore
except ImportError:
    pptx = None

_PCT_RUN_RE = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
NUM_TOKEN_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|V|K|°C|℃|mA/cm²|mA/cm2|mW/cm²|nm|μm|h)?\b")
LOCKED_PREFIXES = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")


def decode_pct_path(raw: str) -> str:
    """Decode percent-encoded OOXML relationship paths via pure-regex bytes.fromhex."""
    return _PCT_RUN_RE.sub(lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", errors="replace"), raw)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot_pptx_parts(pptx_path: Path) -> Dict[str, Any]:
    """Snapshot frozen master/layout/theme bytes+hashes and per-slide raw XML bytes+hashes."""
    frozen_hashes: Dict[str, str] = {}
    frozen_raw: Dict[str, bytes] = {}
    slide_hashes: Dict[str, str] = {}
    slide_raw: Dict[str, bytes] = {}
    template_autofits: List[str] = []

    with zipfile.ZipFile(pptx_path, "r") as zf:
        for nm in sorted(zf.namelist()):
            norm = decode_pct_path(nm)
            if any(norm.startswith(p) for p in LOCKED_PREFIXES) and (norm.endswith(".xml") or norm.endswith(".rels")):
                blob = zf.read(nm)
                frozen_hashes[nm] = sha256_bytes(blob)
                frozen_raw[nm] = blob
                if b"normAutofit" in blob or b"spAutoFit" in blob:
                    template_autofits.append(nm)
            elif norm.startswith("ppt/slides/slide") and norm.endswith(".xml"):
                blob = zf.read(nm)
                slide_hashes[nm] = sha256_bytes(blob)
                slide_raw[nm] = blob
    return {
        "frozen_hashes": frozen_hashes,
        "frozen_raw": frozen_raw,
        "slide_hashes": slide_hashes,
        "slide_raw": slide_raw,
        "template_autofits": template_autofits,
    }


def restore_zip_entries(pptx_path: Path, exact_raw_map: Dict[str, bytes]) -> None:
    """Restore exact raw bytes of untouched frozen/slide parts inside saved PPTX ZIP."""
    if not exact_raw_map:
        return
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pptx", dir=str(pptx_path.parent)) as tmp:
        tmp_p = Path(tmp.name)
    try:
        with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_p, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename in exact_raw_map:
                    zout.writestr(item, exact_raw_map[item.filename])
                else:
                    zout.writestr(item, zin.read(item.filename))
        tmp_p.replace(pptx_path)
    finally:
        if tmp_p.exists():
            tmp_p.unlink()


def enforce_no_autofit(text_frame: Any) -> None:
    text_frame.auto_size = MSO_AUTO_SIZE.NONE
    bodyPr = text_frame._txBody.bodyPr
    for tag in (qn("a:normAutofit"), qn("a:spAutoFit")):
        for el in list(bodyPr.findall(tag)):
            bodyPr.remove(el)
    if bodyPr.find(qn("a:noAutofit")) is None:
        bodyPr.append(OxmlElement("a:noAutofit"))


def ensure_ea_font(run_el: Any, text: str, ea_font: str = "Noto Sans CJK SC", latin_font: Optional[str] = None) -> None:
    """Attach <a:ea typeface='...'/> on <a:rPr> when text has CJK characters (preserving bold/color/hyperlink)."""
    rPr = run_el.find(qn("a:rPr"))
    if rPr is None:
        rPr = OxmlElement("a:rPr")
        run_el.insert(0, rPr)
    if latin_font and rPr.find(qn("a:latin")) is None:
        lat = OxmlElement("a:latin")
        lat.set("typeface", latin_font)
        rPr.append(lat)
    if CJK_RE.search(text):
        for old in list(rPr.findall(qn("a:ea"))):
            rPr.remove(old)
        ea = OxmlElement("a:ea")
        ea.set("typeface", ea_font)
        rPr.append(ea)


def paragraph_replace_cross_run(
    para: Any,
    old_text: Optional[str],
    new_text: str,
    ea_font: str = "Noto Sans CJK SC",
) -> bool:
    """Cross-run in-place text edit preserving <a:rPr> (bold/color/hyperlink) and strictly skipping <a:fld>."""
    p_el = para._p
    # Collect ONLY <a:r> runs (strictly skip <a:fld> dynamic slide-number fields!)
    r_elems = [child for child in p_el if child.tag == qn("a:r")]
    if not r_elems:
        # Paragraph has no <a:r>; skip if it only contains <a:fld>
        if any(child.tag == qn("a:fld") for child in p_el):
            return False
        if not old_text:
            r = para.add_run()
            r.text = new_text
            ensure_ea_font(r._r, new_text, ea_font=ea_font)
            return True
        return False

    t_elems = []
    segs: List[str] = []
    for r_el in r_elems:
        t_el = r_el.find(qn("a:t"))
        if t_el is None:
            t_el = OxmlElement("a:t")
            r_el.append(t_el)
        t_elems.append(t_el)
        segs.append(t_el.text or "")

    full = "".join(segs)
    # Optional `old`: when omitted or empty, replace/expand entire paragraph while keeping first run's rPr!
    if not old_text:
        if full == new_text:
            return False
        t_elems[0].text = new_text
        ensure_ea_font(r_elems[0], new_text, ea_font=ea_font)
        for extra_t in t_elems[1:]:
            extra_t.text = ""
        return True

    idx = full.find(old_text)
    if idx < 0:
        return False

    ms, me = idx, idx + len(old_text)
    pos = 0
    first_hit = True
    for r_el, t_el, seg in zip(r_elems, t_elems, segs):
        ss, se = pos, pos + len(seg)
        pos = se
        if se <= ms or ss >= me:
            continue
        ls, le = max(0, ms - ss), min(len(seg), me - ss)
        if first_hit:
            updated = seg[:ls] + new_text + seg[le:]
            t_el.text = updated
            ensure_ea_font(r_el, updated, ea_font=ea_font)
            first_hit = False
        else:
            t_el.text = seg[:ls] + seg[le:]
    return True


def extract_deck_structure(pptx_path: Path) -> Dict[str, Any]:
    """Inspect and extract full slide texts, tables, charts, pictures, and numeric tokens."""
    if pptx is None:
        raise RuntimeError("python_pptx_unavailable")
    prs = pptx.Presentation(str(pptx_path))
    snap = snapshot_pptx_parts(pptx_path)
    slides_out: List[Dict[str, Any]] = []

    for s_idx, slide in enumerate(prs.slides, start=1):
        texts: List[str] = []
        tables_info: List[Dict[str, Any]] = []
        charts_info: List[Dict[str, Any]] = []
        pics_info: List[Dict[str, Any]] = []
        has_fld = False

        for shp_i, shp in enumerate(slide.shapes):
            if any(el.tag.endswith("}fld") for el in shp._element.iter()):
                has_fld = True
            if shp.has_text_frame:
                t = shp.text_frame.text.strip()
                if t:
                    texts.append(t)
            if shp.has_table:
                tbl = shp.table
                grid = [[tbl.cell(r, c).text.strip() for c in range(len(tbl.columns))] for r in range(len(tbl.rows))]
                tables_info.append({"shape_index": shp_i, "rows": len(tbl.rows), "cols": len(tbl.columns), "cells": grid})
            if shp.has_chart:
                ch = shp.chart
                ser_names = [s.name for s in ch.series] if ch.plots else []
                charts_info.append({"shape_index": shp_i, "series": ser_names})
            if shp.shape_type == 13:  # PICTURE
                pics_info.append(
                    {
                        "shape_index": shp_i,
                        "name": shp.name,
                        "crop_left": round(float(getattr(shp, "crop_left", 0.0) or 0.0), 4),
                        "crop_top": round(float(getattr(shp, "crop_top", 0.0) or 0.0), 4),
                    }
                )

        notes_txt = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes_txt = slide.notes_slide.notes_text_frame.text.strip()

        combined = "\n".join(texts)
        nums = sorted(set(m.strip() for m in NUM_TOKEN_RE.findall(combined) if m.strip()))
        slides_out.append(
            {
                "slide": s_idx,
                "xml_part": f"ppt/slides/slide{s_idx}.xml",
                "xml_sha256": snap["slide_hashes"].get(f"ppt/slides/slide{s_idx}.xml"),
                "has_dynamic_fld": has_fld,
                "texts": texts,
                "tables": tables_info,
                "charts": charts_info,
                "pictures": pics_info,
                "notes": notes_txt,
                "numeric_tokens": nums,
            }
        )

    return {
        "source": str(pptx_path),
        "slide_count": len(prs.slides),
        "slide_width_in": round(prs.slide_width / 914400.0, 3),
        "slide_height_in": round(prs.slide_height / 914400.0, 3),
        "frozen_hashes": snap["frozen_hashes"],
        "template_autofits": snap["template_autofits"],
        "slides": slides_out,
    }

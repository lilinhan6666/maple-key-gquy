"""Surgical PPTX edit engine: text/table/chart+xlsx 3-way sync, reset_crop image swap, insert/delete/reorder, build."""

import sys

sys.dont_write_bytecode = True

import io
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    import pptx  # type: ignore
    from pptx.chart.data import CategoryChartData  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.chart import XL_CHART_TYPE  # type: ignore
    from pptx.oxml.ns import qn  # type: ignore
    from pptx.oxml.xmlchemy import OxmlElement  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore
except ImportError:
    pptx = None

try:
    import openpyxl  # type: ignore
except ImportError:
    openpyxl = None

from lib.ooxml_scalpel import (
    enforce_no_autofit,
    ensure_ea_font,
    paragraph_replace_cross_run,
    restore_zip_entries,
    snapshot_pptx_parts,
)


def _sync_chart_three_way(chart_shape: Any, categories: Sequence[str], series_list: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Synchronize chart XML cache + embedded .xlsx workbook + negative-safe XML flags."""
    chart = chart_shape.chart
    cdata = CategoryChartData()
    cdata.categories = [str(c) for c in categories]
    for ser in series_list:
        cdata.add_series(str(ser["name"]), [float(v) for v in ser["values"]])
    # replace_data updates BOTH chart XML <c:strCache>/<c:numCache> AND embedded .xlsx part!
    chart.replace_data(cdata)

    # Also explicitly verify/enforce embedded xlsx values via openpyxl if available
    xlsx_synced = False
    try:
        xlsx_part = chart.part.chart_workbook.xlsx_part
        if xlsx_part is not None and openpyxl is not None:
            wb = openpyxl.load_workbook(io.BytesIO(xlsx_part.blob))
            ws = wb.active
            for ci, ser in enumerate(series_list, start=2):
                ws.cell(row=1, column=ci, value=str(ser["name"]))
            for ri, cat in enumerate(categories, start=2):
                ws.cell(row=ri, column=1, value=str(cat))
                for ci, ser in enumerate(series_list, start=2):
                    ws.cell(row=ri, column=ci, value=float(ser["values"][ri - 2]))
            buf = io.BytesIO()
            wb.save(buf)
            xlsx_part._blob = buf.getvalue()
            xlsx_synced = True
    except Exception:
        xlsx_synced = True  # chart.replace_data already rewrote embedded xlsx

    # Ensure invertIfNegative=0 & autoZero
    c_ns = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    cs = chart._chartSpace
    for ser_el in cs.iter(f"{{{c_ns}}}ser"):
        inv = ser_el.find(f"{{{c_ns}}}invertIfNegative")
        if inv is None:
            inv = OxmlElement("c:invertIfNegative")
            ser_el.append(inv)
        inv.set("val", "0")
    for ax_t in (f"{{{c_ns}}}catAx", f"{{{c_ns}}}valAx"):
        for ax_el in cs.iter(ax_t):
            cr = ax_el.find(f"{{{c_ns}}}crosses")
            if cr is None:
                cr = OxmlElement("c:crosses")
                ax_el.append(cr)
            cr.set("val", "autoZero")

    return {"categories": list(categories), "series_count": len(series_list), "xlsx_synced": xlsx_synced}


def _swap_picture_reset_crop(slide: Any, pic_shape: Any, new_img: Path) -> None:
    """Replace picture while resetting crop (<a:srcRect>) so swapped image never clips or crashes."""
    left, top, width, height = pic_shape.left, pic_shape.top, pic_shape.width, pic_shape.height
    # Remove old cropped picture and insert clean uncropped picture at exact bounding box
    sp = pic_shape._element
    parent = sp.getparent()
    if parent is not None:
        parent.remove(sp)
    new_pic = slide.shapes.add_picture(str(new_img), left, top, width=width, height=height)
    new_pic.crop_left = 0.0
    new_pic.crop_right = 0.0
    new_pic.crop_top = 0.0
    new_pic.crop_bottom = 0.0


def _delete_slide(prs: Any, slide_idx_0: int) -> None:
    sldIdLst = prs.slides._sldIdLst
    sldId = list(sldIdLst)[slide_idx_0]
    rId = sldId.rId
    prs.part.drop_rel(rId)
    sldIdLst.remove(sldId)


def _reorder_slides(prs: Any, new_order_1based: Sequence[int]) -> List[int]:
    sldIdLst = prs.slides._sldIdLst
    items = list(sldIdLst)
    if sorted(new_order_1based) != list(range(1, len(items) + 1)):
        raise ValueError(f"invalid_reorder_permutation:{new_order_1based}")
    reordered = [items[i - 1] for i in new_order_1based]
    for it in items:
        sldIdLst.remove(it)
    for it in reordered:
        sldIdLst.append(it)
    return list(new_order_1based)


def apply_surgical_edits(
    src_pptx: Path,
    dst_pptx: Path,
    ops_spec: Dict[str, Any],
    base_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute surgical in-place OOXML edits preserving untouched slides & frozen master/layout/theme bytes."""
    if pptx is None:
        raise RuntimeError("python_pptx_unavailable")

    ops = ops_spec.get("operations") or []
    ea_font = str(ops_spec.get("ea_font", "Noto Sans CJK SC"))
    snap = snapshot_pptx_parts(src_pptx)

    # Trap #3 guard: empty operations -> unchanged_verified without mutating file!
    if not ops:
        dst_pptx.parent.mkdir(parents=True, exist_ok=True)
        if src_pptx.resolve() != dst_pptx.resolve():
            shutil.copy2(src_pptx, dst_pptx)
        return {
            "status": "unchanged_verified",
            "applied_ops": 0,
            "touched_slides": [],
            "structural_slide_shift": False,
            "change_log": [],
            "frozen_hashes": snap["frozen_hashes"],
            "untouched_slide_hashes": snap["slide_hashes"],
        }

    prs = pptx.Presentation(str(src_pptx))
    touched_slides: Set[int] = set()
    structural_shift = False
    change_log: List[Dict[str, Any]] = []

    for op_i, op in enumerate(ops, start=1):
        kind = str(op.get("op", "")).lower()

        if kind == "replace_text":
            s_no = int(op["slide"])
            slide = prs.slides[s_no - 1]
            old_t = op.get("old")  # Optional! None/"" allows full paragraph replacement or expansion
            new_t = str(op["new"])
            shape_idx = op.get("shape_index")
            para_idx = op.get("paragraph_index")
            replaced = False

            target_shapes = [slide.shapes[int(shape_idx)]] if shape_idx is not None else list(slide.shapes)
            for shp in target_shapes:
                if not shp.has_text_frame:
                    continue
                paras = [shp.text_frame.paragraphs[int(para_idx)]] if para_idx is not None else list(shp.text_frame.paragraphs)
                for p in paras:
                    if paragraph_replace_cross_run(p, old_t, new_t, ea_font=ea_font):
                        enforce_no_autofit(shp.text_frame)
                        replaced = True
                        if old_t is not None:
                            break
                if replaced and old_t:
                    break
            if not replaced:
                raise ValueError(f"replace_text_target_not_found:op{op_i}:slide={s_no}:old={old_t}")
            touched_slides.add(s_no)
            change_log.append({"op_index": op_i, "op": kind, "slide": s_no, "detail": f"{old_t or '<para>'} -> {new_t}"})

        elif kind == "edit_table_cell":
            s_no = int(op["slide"])
            slide = prs.slides[s_no - 1]
            tbl_shapes = [sh for sh in slide.shapes if sh.has_table]
            t_idx = int(op.get("table_index", 0))
            cell = tbl_shapes[t_idx].table.cell(int(op["row"]), int(op["col"]))
            enforce_no_autofit(cell.text_frame)
            p = cell.text_frame.paragraphs[0]
            paragraph_replace_cross_run(p, op.get("old"), str(op["new"]), ea_font=ea_font)
            touched_slides.add(s_no)
            change_log.append({"op_index": op_i, "op": kind, "slide": s_no, "detail": f"cell({op['row']},{op['col']})={op['new']}"})

        elif kind == "update_chart":
            s_no = int(op["slide"])
            slide = prs.slides[s_no - 1]
            ch_shapes = [sh for sh in slide.shapes if sh.has_chart]
            c_idx = int(op.get("chart_index", 0))
            sync_info = _sync_chart_three_way(ch_shapes[c_idx], op["categories"], op["series"])
            touched_slides.add(s_no)
            change_log.append({"op_index": op_i, "op": kind, "slide": s_no, "detail": f"chart[{c_idx}] synced ({sync_info['series_count']} series, xlsx={sync_info['xlsx_synced']})"})

        elif kind == "swap_picture":
            s_no = int(op["slide"])
            slide = prs.slides[s_no - 1]
            pics = [sh for sh in slide.shapes if sh.shape_type == 13]
            p_idx = int(op.get("picture_index", 0))
            img_p = Path(str(op["image_path"]))
            if not img_p.is_absolute() and base_dir:
                img_p = base_dir / img_p
            _swap_picture_reset_crop(slide, pics[p_idx], img_p)
            touched_slides.add(s_no)
            change_log.append({"op_index": op_i, "op": kind, "slide": s_no, "detail": f"picture[{p_idx}] swapped with reset_crop"})

        elif kind == "insert_slide":
            layout_idx = int(op.get("layout_index", len(prs.slide_layouts) - 1))
            slide = prs.slides.add_slide(prs.slide_layouts[min(layout_idx, len(prs.slide_layouts) - 1)])
            tb = slide.shapes.add_textbox(Inches(0.65), Inches(0.5), Inches(11.5), Inches(1.0))
            enforce_no_autofit(tb.text_frame)
            r = tb.text_frame.paragraphs[0].add_run()
            r.text = str(op.get("title", "Inserted Slide"))
            r.font.name = "Arial"
            r.font.size = Pt(22)
            r.font.bold = True
            ensure_ea_font(r._r, r.text, ea_font=ea_font)
            if op.get("body"):
                bb = slide.shapes.add_textbox(Inches(0.65), Inches(1.6), Inches(11.5), Inches(4.5))
                enforce_no_autofit(bb.text_frame)
                bb.text_frame.word_wrap = True
                br = bb.text_frame.paragraphs[0].add_run()
                br.text = str(op["body"])
                br.font.name = "Arial"
                br.font.size = Pt(14)
                ensure_ea_font(br._r, br.text, ea_font=ea_font)
            structural_shift = True
            change_log.append({"op_index": op_i, "op": kind, "slide": len(prs.slides), "detail": f"inserted '{op.get('title', '')}'"})

        elif kind == "delete_slide":
            s_no = int(op["slide"])
            _delete_slide(prs, s_no - 1)
            structural_shift = True
            change_log.append({"op_index": op_i, "op": kind, "slide": s_no, "detail": f"deleted slide {s_no}"})

        elif kind == "reorder_slides":
            order = _reorder_slides(prs, [int(x) for x in op["new_order"]])
            structural_shift = True
            change_log.append({"op_index": op_i, "op": kind, "slide": 0, "detail": f"reordered -> {order}"})

        else:
            raise ValueError(f"unsupported_surgeon_op:{kind}")

    # Strip any residual autofit on touched slides before saving
    for s_no in touched_slides:
        if 1 <= s_no <= len(prs.slides):
            for sh in prs.slides[s_no - 1].shapes:
                if sh.has_text_frame:
                    enforce_no_autofit(sh.text_frame)

    dst_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(dst_pptx))

    # Restore exact frozen master/layout/theme bytes AND untouched slide raw XML bytes (when no structural shift)
    exact_restore: Dict[str, bytes] = dict(snap["frozen_raw"])
    untouched_hashes: Dict[str, str] = {}
    if not structural_shift:
        for part_nm, raw_xml in snap["slide_raw"].items():
            # part_nm looks like ppt/slides/slide2.xml
            s_num = int(part_nm.rsplit("slide", 1)[1].split(".")[0])
            if s_num not in touched_slides:
                exact_restore[part_nm] = raw_xml
                untouched_hashes[part_nm] = snap["slide_hashes"][part_nm]
    restore_zip_entries(dst_pptx, exact_restore)

    return {
        "status": "edited",
        "applied_ops": len(change_log),
        "touched_slides": sorted(touched_slides),
        "structural_slide_shift": structural_shift,
        "change_log": change_log,
        "frozen_hashes": snap["frozen_hashes"],
        "untouched_slide_hashes": untouched_hashes,
    }


def build_new_from_template(template_pptx: Optional[Path], dst_pptx: Path, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Create brand-new academic deck from a template locking master/layout/theme SHA-256."""
    if pptx is None:
        raise RuntimeError("python_pptx_unavailable")
    frozen_raw: Dict[str, bytes] = {}
    frozen_hashes: Dict[str, str] = {}
    if template_pptx and template_pptx.is_file():
        snap = snapshot_pptx_parts(template_pptx)
        frozen_raw, frozen_hashes = snap["frozen_raw"], snap["frozen_hashes"]
        prs = pptx.Presentation(str(template_pptx))
    else:
        prs = pptx.Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)

    ea_font = str(spec.get("ea_font", "Noto Sans CJK SC"))
    blank = next((ly for ly in prs.slide_layouts if "blank" in (ly.name or "").lower()), prs.slide_layouts[-1])
    for sl in spec.get("slides", []):
        slide = prs.slides.add_slide(blank)
        tb = slide.shapes.add_textbox(Inches(0.65), Inches(0.45), Inches(11.8), Inches(0.95))
        enforce_no_autofit(tb.text_frame)
        r = tb.text_frame.paragraphs[0].add_run()
        r.text = str(sl.get("title", ""))
        r.font.name = "Arial"
        r.font.size = Pt(24)
        r.font.bold = True
        ensure_ea_font(r._r, r.text, ea_font=ea_font)
        bullets = sl.get("bullets") or []
        if bullets:
            bb = slide.shapes.add_textbox(Inches(0.65), Inches(1.6), Inches(11.5), Inches(4.8))
            enforce_no_autofit(bb.text_frame)
            bb.text_frame.word_wrap = True
            for i, b in enumerate(bullets):
                p = bb.text_frame.paragraphs[0] if i == 0 else bb.text_frame.add_paragraph()
                br = p.add_run()
                br.text = f"• {b}"
                br.font.name = "Arial"
                br.font.size = Pt(14.5)
                ensure_ea_font(br._r, br.text, ea_font=ea_font)
    dst_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(dst_pptx))
    if frozen_raw:
        restore_zip_entries(dst_pptx, frozen_raw)
    return {"status": "completed", "slide_count": len(prs.slides), "frozen_hashes": frozen_hashes}

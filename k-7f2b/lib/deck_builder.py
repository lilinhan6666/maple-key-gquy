"""Evidence-verified PPTX builder: AST computed_metrics, native three-line tables, negative-safe bar charts, 4-part notes."""

import sys

sys.dont_write_bytecode = True

import ast
import math
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:
    import pptx  # type: ignore
    from pptx.chart.data import CategoryChartData  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.chart import XL_CHART_TYPE  # type: ignore
    from pptx.enum.shapes import MSO_SHAPE  # type: ignore
    from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN  # type: ignore
    from pptx.oxml.ns import qn  # type: ignore
    from pptx.oxml.xmlchemy import OxmlElement  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore
except ImportError:
    pptx = None

from lib.ingest_and_profile import (
    convert_potx_to_pptx_copy,
    crop_pdf_figure_same_column_240dpi,
    restore_frozen_template_parts,
    snapshot_frozen_template_parts,
)

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
SAFE_FUNCS: Dict[str, Callable[..., float]] = {"abs": abs, "round": round, "min": min, "max": max, "sqrt": math.sqrt, "log10": math.log10}


def _eval_ast_safe(expr: str, env: Dict[str, float]) -> float:
    tree = ast.parse(expr, mode="eval")
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Constant, ast.Call, ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.UAdd, ast.USub)
    for n in ast.walk(tree):
        if not isinstance(n, allowed):
            raise ValueError(f"unsafe_computed_metric_ast:{type(n).__name__}")
        if isinstance(n, ast.Name) and n.id.startswith("__"):
            raise ValueError("unsafe_dunder_in_metric")
        if isinstance(n, ast.Call) and (not isinstance(n.func, ast.Name) or n.func.id not in SAFE_FUNCS):
            raise ValueError("unsafe_func_in_metric")

    def _ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise KeyError(f"missing_metric_input:{node.id}")
            return float(env[node.id])
        if isinstance(node, ast.UnaryOp):
            v = _ev(node.operand)
            return +v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp):
            a, b = _ev(node.left), _ev(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
            if isinstance(node.op, ast.Pow):
                return a ** b
        if isinstance(node, ast.Call):
            return float(SAFE_FUNCS[node.func.id](*[_ev(arg) for arg in node.args]))
        raise ValueError("unsupported_ast")

    return _ev(tree)


def verify_slide_evidence_and_metrics(
    plan: Dict[str, Any],
    ingest_index: Dict[str, Any],
    exact_slide_count: Optional[int],
    case_id: Optional[str],
) -> Dict[str, Any]:
    """Verify exact slide count, verbatim source quotes, AST computed_metrics, schematic/baseline rules, and notes overlap."""
    hard_errors: List[str] = []
    warnings: List[str] = []
    slides = plan.get("slides") or []

    if not slides:
        hard_errors.append("empty_slides_plan")
    if exact_slide_count is not None and len(slides) != exact_slide_count:
        hard_errors.append(f"slide_count_contract_mismatch:plan={len(slides)},required={exact_slide_count}")

    # Cover slide MUST NEVER contain internal case_id
    if slides and case_id:
        cover_blob = " ".join(
            [str(slides[0].get("title", "")), str(slides[0].get("subtitle", ""))]
            + [str(b) for b in (slides[0].get("bullets") or [])]
        )
        if str(case_id) in cover_blob:
            hard_errors.append(f"cover_contains_internal_case_id:{case_id}")

    pages_by_no = {int(p["page"]): " ".join(str(p.get("text", "")).split()) for p in ingest_index.get("pages", [])}
    full_source_text = " ".join(pages_by_no.values())

    computed_verified: List[Dict[str, Any]] = []
    notes_duplication_scores: List[Dict[str, Any]] = []

    for idx, sl in enumerate(slides, start=1):
        # 1. Verify verbatim evidence quotes (mandatory for non-cover slides when provided/measured)
        ev_list = sl.get("evidence") or []
        for ev in ev_list:
            quote = " ".join(str(ev.get("quote", "")).split())
            pno = int(ev.get("page", 1))
            if quote:
                page_txt = pages_by_no.get(pno, full_source_text)
                if quote not in page_txt and quote not in full_source_text:
                    hard_errors.append(f"ungrounded_evidence_quote:slide{idx}:p{pno}:{quote[:40]}")
            kind = str(ev.get("kind", "measured")).lower()
            if kind == "schematic" and "[Schematic]" not in str(sl.get("title", "")) and "[Schematic]" not in " ".join(str(b) for b in (sl.get("bullets") or [])):
                warnings.append(f"schematic_label_recommended:slide{idx}")
            if kind == "prior_baseline" and not ev.get("attribution") and not ev.get("source"):
                hard_errors.append(f"missing_prior_baseline_attribution:slide{idx}")

        # 2. AST-verify computed_metrics
        for cm in sl.get("computed_metrics") or []:
            formula = str(cm.get("formula", ""))
            declared = float(cm["value"])
            inputs = {str(k): float(v) for k, v in (cm.get("inputs") or {}).items()}
            tol = float(cm.get("tol", 1e-2))
            try:
                calc = _eval_ast_safe(formula, inputs)
                ok = abs(calc - declared) <= tol
                computed_verified.append({"slide": idx, "name": cm.get("name", formula), "declared": declared, "computed": round(calc, 6), "passed": ok})
                if not ok:
                    hard_errors.append(f"computed_metric_mismatch:slide{idx}:{cm.get('name')}:declared={declared},calc={calc:.4f}")
            except Exception as exc:
                hard_errors.append(f"computed_metric_eval_error:slide{idx}:{exc}")

        # 3. Measure body vs 4-part speaker notes duplication (soft warning if notes parrot body)
        body_text = " ".join([str(sl.get("title", ""))] + [str(b) for b in (sl.get("bullets") or [])])
        notes_obj = sl.get("speaker_notes") or {}
        if isinstance(notes_obj, dict):
            notes_text = " ".join(str(notes_obj.get(k, "")) for k in ("opening", "interpretation", "caveat_transition", "qa_prep"))
        else:
            notes_text = str(notes_obj)
        b_toks = set(re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", body_text.lower()))
        n_toks = set(re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", notes_text.lower()))
        overlap = (len(b_toks & n_toks) / max(len(b_toks), 1)) if (b_toks and n_toks) else 0.0
        notes_duplication_scores.append({"slide": idx, "body_notes_overlap": round(overlap, 3)})
        if overlap > 0.85 and len(b_toks) >= 8:
            warnings.append(f"notes_body_high_duplication:slide{idx}:overlap={overlap:.2f}")

    return {
        "passed": len(hard_errors) == 0,
        "computed_metrics": computed_verified,
        "notes_duplication": notes_duplication_scores,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


def _set_run_font_dual(run: Any, text: str, size_pt: float, color_rgb: Tuple[int, int, int], bold: bool = False, latin_font: str = "Arial", ea_font: str = "Noto Sans CJK SC") -> None:
    run.text = text
    run.font.name = latin_font
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*color_rgb)
    # Explicitly attach <a:ea typeface="..."/> whenever East Asian characters appear (or CJK font configured)
    if CJK_RE.search(text) or ea_font:
        rPr = run._r.get_or_add_rPr()
        for existing in list(rPr.findall(qn("a:ea"))):
            rPr.remove(existing)
        ea = OxmlElement("a:ea")
        ea.set("typeface", ea_font)
        rPr.append(ea)


def _enforce_no_autofit(text_frame: Any) -> None:
    """Strictly forbid <a:normAutofit> and <a:spAutoFit>, setting explicit <a:noAutofit/>."""
    text_frame.auto_size = MSO_AUTO_SIZE.NONE
    bodyPr = text_frame._txBody.bodyPr
    for tag in (qn("a:normAutofit"), qn("a:spAutoFit")):
        for el in list(bodyPr.findall(tag)):
            bodyPr.remove(el)
    if bodyPr.find(qn("a:noAutofit")) is None:
        bodyPr.append(OxmlElement("a:noAutofit"))


def _clean_unused_empty_placeholders(slide: Any) -> int:
    """Remove unused empty placeholders while strictly preserving dynamic <a:fld> slide-number placeholders."""
    removed = 0
    for shp in list(slide.shapes):
        if not shp.is_placeholder:
            continue
        xml_el = shp._element
        has_fld = any(el.tag.endswith("}fld") for el in xml_el.iter())
        if has_fld:
            continue
        txt = shp.text_frame.text.strip() if shp.has_text_frame else ""
        if not txt and not shp.has_table and not shp.has_chart:
            sp_parent = xml_el.getparent()
            if sp_parent is not None:
                sp_parent.remove(xml_el)
                removed += 1
    return removed


def _set_cell_border_xml(cell: Any, side: str, width_pt: float, hex_color: str, visible: bool) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tag = qn(f"a:ln{side}")
    for old in list(tcPr.findall(tag)):
        tcPr.remove(old)
    ln = OxmlElement(f"a:ln{side}")
    if not visible:
        ln.append(OxmlElement("a:noFill"))
    else:
        ln.set("w", str(int(width_pt * 12700)))
        sf = OxmlElement("a:solidFill")
        clr = OxmlElement("a:srgbClr")
        clr.set("val", hex_color.lstrip("#").upper())
        sf.append(clr)
        ln.append(sf)
    tcPr.append(ln)


def _add_three_line_table(slide: Any, tbl_spec: Dict[str, Any], left: float, top: float, width: float, height: float, dark_bg: bool) -> None:
    headers = tbl_spec.get("headers") or []
    rows = tbl_spec.get("rows") or []
    nrows, ncols = len(rows) + 1, max(len(headers), 1)
    tbl_shape = slide.shapes.add_table(nrows, ncols, Inches(left), Inches(top), Inches(width), Inches(height))
    table = tbl_shape.table
    ink = (241, 245, 249) if dark_bg else (20, 30, 45)
    rule_hex = "E2E8F0" if dark_bg else "1B4F72"

    for c_i, htxt in enumerate(headers):
        cell = table.cell(0, c_i)
        cell.fill.background()
        _enforce_no_autofit(cell.text_frame)
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        _set_run_font_dual(p.add_run(), str(htxt), 11.5, ink, bold=True)
        _set_cell_border_xml(cell, "T", 1.5, rule_hex, True)
        _set_cell_border_xml(cell, "B", 1.0, rule_hex, True)
        _set_cell_border_xml(cell, "L", 0, rule_hex, False)
        _set_cell_border_xml(cell, "R", 0, rule_hex, False)

    for r_i, rdata in enumerate(rows, start=1):
        is_last = r_i == len(rows)
        for c_i in range(ncols):
            val = str(rdata[c_i]) if c_i < len(rdata) else ""
            cell = table.cell(r_i, c_i)
            cell.fill.background()
            _enforce_no_autofit(cell.text_frame)
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER if c_i > 0 else PP_ALIGN.LEFT
            _set_run_font_dual(p.add_run(), val, 10.5, ink, bold=False)
            _set_cell_border_xml(cell, "T", 0, rule_hex, False)
            _set_cell_border_xml(cell, "B", 1.5 if is_last else 0, rule_hex, is_last)
            _set_cell_border_xml(cell, "L", 0, rule_hex, False)
            _set_cell_border_xml(cell, "R", 0, rule_hex, False)


def _add_negative_safe_bar_chart(slide: Any, chart_spec: Dict[str, Any], left: float, top: float, width: float, height: float) -> None:
    """Native clustered bar chart with explicit invertIfNegative=0 and autoZero axis crossing."""
    cdata = CategoryChartData()
    cdata.categories = [str(c) for c in chart_spec.get("categories", [])]
    for ser in chart_spec.get("series", []):
        cdata.add_series(str(ser["name"]), [float(v) for v in ser["values"]])
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(left), Inches(top), Inches(width), Inches(height), cdata
    ).chart
    chart.has_legend = len(chart_spec.get("series", [])) > 1
    # Inject <c:invertIfNegative val="0"/> on every series & <c:crosses val="autoZero"/> on axes
    plot_xml = chart._chartSpace
    c_ns = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    for ser_el in plot_xml.iter(f"{{{c_ns}}}ser"):
        inv = ser_el.find(f"{{{c_ns}}}invertIfNegative")
        if inv is None:
            inv = OxmlElement("c:invertIfNegative")
            ser_el.append(inv)
        inv.set("val", "0")
    for ax_tag in (f"{{{c_ns}}}catAx", f"{{{c_ns}}}valAx"):
        for ax_el in plot_xml.iter(ax_tag):
            cr = ax_el.find(f"{{{c_ns}}}crosses")
            if cr is None:
                cr = OxmlElement("c:crosses")
                ax_el.append(cr)
            cr.set("val", "autoZero")


def format_four_part_notes(notes_obj: Any) -> str:
    if isinstance(notes_obj, str):
        return notes_obj.strip()
    if not isinstance(notes_obj, dict):
        return ""
    parts = []
    labels = [
        ("opening", "[Opening / 开场]"),
        ("interpretation", "[Interpretation / 数据解读]"),
        ("caveat_transition", "[Caveat & Transition / 限定与过渡]"),
        ("qa_prep", "[Q&A Prep / 预备问答]"),
    ]
    for k, lbl in labels:
        v = str(notes_obj.get(k, "")).strip()
        if v:
            parts.append(f"{lbl} {v}")
    return "\n".join(parts)


def build_paper_deck_pptx(
    plan: Dict[str, Any],
    profile: Dict[str, Any],
    output_pptx: Path,
    work_dir: Path,
    paper_pdf: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build native OOXML academic deck with frozen master/layout/theme SHA-256 preservation."""
    if pptx is None:
        return {"status": "partial", "hard_errors": ["python_pptx_unavailable"], "warnings": []}

    template_src = Path(profile["source_path"]) if profile.get("source_path") else None
    frozen_raw: Dict[str, bytes] = {}
    if template_src and template_src.is_file():
        _, frozen_raw, _ = snapshot_frozen_template_parts(template_src)
        with tempfile.TemporaryDirectory() as td:
            work_tmpl = convert_potx_to_pptx_copy(template_src, Path(td) / "base.pptx")
            prs = pptx.Presentation(str(work_tmpl))
    else:
        prs = pptx.Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)

    dark_bg = bool(profile.get("dark_background", False))
    ink = (241, 245, 249) if dark_bg else (22, 33, 52)
    accent = (86, 180, 233) if dark_bg else (27, 79, 114)
    card_bg = (30, 41, 59) if dark_bg else (244, 248, 252)

    is_starting_adapt = profile.get("mode") == "starting_deck_adapt"
    slides_spec = plan.get("slides") or []
    slide_changes: List[Dict[str, Any]] = []
    notes_md_lines = [f"# 演讲者讲稿 ({plan.get('title', 'Paper Deck')})", ""]

    # Choose blank-like layout (fallback to last layout)
    blank_layout = prs.slide_layouts[-1]
    for ly in prs.slide_layouts:
        if "blank" in (ly.name or "").lower():
            blank_layout = ly
            break

    for idx, sl_spec in enumerate(slides_spec, start=1):
        if is_starting_adapt and idx <= len(prs.slides):
            slide = prs.slides[idx - 1]
            action_taken = "adapted_existing_slide"
        else:
            slide = prs.slides.add_slide(blank_layout)
            action_taken = "created_from_template"

        removed_ph = _clean_unused_empty_placeholders(slide)
        kind = str(sl_spec.get("kind", "content")).lower()

        # Title box
        t_box = slide.shapes.add_textbox(Inches(0.65), Inches(0.42 if kind != "cover" else 2.0), Inches(12.0), Inches(1.1))
        _enforce_no_autofit(t_box.text_frame)
        t_box.text_frame.word_wrap = True
        p0 = t_box.text_frame.paragraphs[0]
        _set_run_font_dual(p0.add_run(), str(sl_spec.get("title", f"Slide {idx}")), 32 if kind == "cover" else 22, accent if kind != "cover" else ink, bold=True)

        if kind == "cover":
            if sl_spec.get("subtitle"):
                s_box = slide.shapes.add_textbox(Inches(0.65), Inches(3.25), Inches(11.6), Inches(0.9))
                _enforce_no_autofit(s_box.text_frame)
                s_box.text_frame.word_wrap = True
                _set_run_font_dual(s_box.text_frame.paragraphs[0].add_run(), str(sl_spec["subtitle"]), 16, ink)
            if sl_spec.get("authors"):
                a_box = slide.shapes.add_textbox(Inches(0.65), Inches(4.4), Inches(11.6), Inches(0.7))
                _enforce_no_autofit(a_box.text_frame)
                _set_run_font_dual(a_box.text_frame.paragraphs[0].add_run(), str(sl_spec["authors"]), 13, accent)
        else:
            has_right_visual = bool(sl_spec.get("table") or sl_spec.get("chart") or sl_spec.get("pdf_figure_crop") or sl_spec.get("kpi_cards"))
            body_w = 5.65 if has_right_visual else 11.8
            bullets = sl_spec.get("bullets") or []
            if bullets:
                b_box = slide.shapes.add_textbox(Inches(0.65), Inches(1.55), Inches(body_w), Inches(4.75))
                _enforce_no_autofit(b_box.text_frame)
                b_box.text_frame.word_wrap = True
                for bi, btxt in enumerate(bullets):
                    bp = b_box.text_frame.paragraphs[0] if bi == 0 else b_box.text_frame.add_paragraph()
                    bp.space_after = Pt(10)
                    _set_run_font_dual(bp.add_run(), f"• {btxt}", 14.5, ink)

            # Visuals on right zone
            if sl_spec.get("kpi_cards"):
                cards = sl_spec["kpi_cards"]
                cw = 5.6 / max(len(cards), 1) - 0.15
                for ci, card in enumerate(cards):
                    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(6.6 + ci * (cw + 0.15)), Inches(1.65), Inches(cw), Inches(1.75))
                    shp.fill.solid()
                    shp.fill.fore_color.rgb = RGBColor(*card_bg)
                    shp.line.color.rgb = RGBColor(*accent)
                    _enforce_no_autofit(shp.text_frame)
                    shp.text_frame.word_wrap = True
                    p_v = shp.text_frame.paragraphs[0]
                    p_v.alignment = PP_ALIGN.CENTER
                    _set_run_font_dual(p_v.add_run(), str(card["value"]), 22, accent, bold=True)
                    p_l = shp.text_frame.add_paragraph()
                    p_l.alignment = PP_ALIGN.CENTER
                    _set_run_font_dual(p_l.add_run(), str(card["label"]), 11.5, ink)

            if sl_spec.get("table"):
                _add_three_line_table(slide, sl_spec["table"], 6.55, 1.65, 6.1, 3.8, dark_bg)
            elif sl_spec.get("chart"):
                _add_negative_safe_bar_chart(slide, sl_spec["chart"], 6.55, 1.65, 6.1, 4.3)
            elif sl_spec.get("pdf_figure_crop") and paper_pdf and paper_pdf.is_file():
                crop_cfg = sl_spec["pdf_figure_crop"]
                crop_png = work_dir / "crops" / f"slide_{idx:02d}_fig.png"
                cr = crop_pdf_figure_same_column_240dpi(
                    paper_pdf, int(crop_cfg.get("page", 1)), str(crop_cfg.get("caption_query", "")), crop_png, dpi=240
                )
                if cr.get("cropped"):
                    slide.shapes.add_picture(str(crop_png), Inches(6.6), Inches(1.65), width=Inches(5.9))

            # Evidence footer citation strip
            ev_list = sl_spec.get("evidence") or []
            if ev_list:
                cite = "; ".join(f"{e.get('source', 'paper')} p.{e.get('page', '?')} ({e.get('locator', 'text')})" for e in ev_list[:2])
                f_box = slide.shapes.add_textbox(Inches(0.65), Inches(6.72), Inches(12.0), Inches(0.45))
                _enforce_no_autofit(f_box.text_frame)
                _set_run_font_dual(f_box.text_frame.paragraphs[0].add_run(), f"Source: {cite}", 9.5, accent)

        # Synchronize 4-part speaker notes into <p:notesSlide> AND speaker_notes.md
        notes_text = format_four_part_notes(sl_spec.get("speaker_notes"))
        if notes_text:
            nslide = slide.notes_slide
            ntf = nslide.notes_text_frame
            ntf.clear()
            _enforce_no_autofit(ntf)
            _set_run_font_dual(ntf.paragraphs[0].add_run(), notes_text, 11, (20, 20, 20))
        notes_md_lines.extend([f"## Slide {idx}: {sl_spec.get('title', '')}", "", notes_text or "_(No speaker notes)_", ""])
        slide_changes.append({"slide": idx, "action": action_taken, "removed_empty_placeholders": removed_ph, "title": sl_spec.get("title", "")})

    output_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_pptx))
    if frozen_raw:
        restore_frozen_template_parts(output_pptx, frozen_raw)

    return {
        "status": "completed",
        "pptx_path": str(output_pptx),
        "slide_count": len(prs.slides),
        "slide_changes": slide_changes,
        "speaker_notes_md": "\n".join(notes_md_lines),
        "frozen_parts_locked": len(frozen_raw),
    }

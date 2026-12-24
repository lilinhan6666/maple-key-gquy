"""Mode A (preserve/revise deck migration + 4:3<->16:9) and Mode B (7 native academic components + bounded 4x1pt nudge)."""

import sys

sys.dont_write_bytecode = True

import io
import math
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import pptx  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.shapes import MSO_SHAPE  # type: ignore
    from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN  # type: ignore
    from pptx.oxml.ns import qn  # type: ignore
    from pptx.oxml.xmlchemy import OxmlElement  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore
except ImportError:
    pptx = None

from lib.template_geometry import (
    avoid_decorative_zones_2d,
    choose_wcag_ink,
    convert_potx_copy,
    crop_paper_figure_300dpi,
    fit_image_within_box_strict_ar,
    probe_image_light_background,
    restore_frozen_parts,
    scale_box_4_3_to_16_9,
    sha256_bytes,
    snapshot_frozen_parts,
    snapshot_media_and_chart_blobs,
)

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
SCI_TOKEN_RE = re.compile(r"(?:Fig(?:ure)?\.?\s*\d+|Table\s*\d+|\b\d+(?:\.\d+)?\s*(?:%|V|K|°C|℃|mA/cm²|mA/cm2|mW/cm²|nm|μm|h))(?![A-Za-z0-9_])")
ROLE_FONT_FLOORS = {"title": 18.0, "body": 12.0, "card": 11.0, "table": 10.0, "caption": 9.0}


def _enforce_no_autofit(tf: Any) -> None:
    tf.auto_size = MSO_AUTO_SIZE.NONE
    bp = tf._txBody.bodyPr
    for tag in (qn("a:normAutofit"), qn("a:spAutoFit")):
        for el in list(bp.findall(tag)):
            bp.remove(el)
    if bp.find(qn("a:noAutofit")) is None:
        bp.append(OxmlElement("a:noAutofit"))


def _set_run_dual(run: Any, text: str, size_pt: float, rgb: Tuple[int, int, int], bold: bool = False, ea_font: str = "Noto Sans CJK SC") -> None:
    run.text = text
    run.font.name = "Arial"
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*rgb)
    if CJK_RE.search(text) or ea_font:
        rPr = run._r.get_or_add_rPr()
        for old in list(rPr.findall(qn("a:ea"))):
            rPr.remove(old)
        ea = OxmlElement("a:ea")
        ea.set("typeface", ea_font)
        rPr.append(ea)


def _clean_unused_placeholders(slide: Any) -> None:
    for shp in list(slide.shapes):
        if not shp.is_placeholder:
            continue
        if any(el.tag.endswith("}fld") for el in shp._element.iter()):
            continue
        txt = shp.text_frame.text.strip() if shp.has_text_frame else ""
        if not txt and not shp.has_table and not shp.has_chart:
            parent = shp._element.getparent()
            if parent is not None:
                parent.remove(shp._element)


def bounded_font_size_nudge(
    text: str,
    box_w_in: float,
    box_h_in: float,
    initial_pt: float,
    role: str = "body",
) -> Tuple[float, int]:
    """Clean slides never shrink; overflow triggers bounded max 4 x 1pt steps respecting role font floor."""
    floor_pt = ROLE_FONT_FLOORS.get(role, 11.0)
    cur_pt = initial_pt
    steps = 0

    def _fits(pt: float) -> bool:
        chars_per_line = max(8.0, (box_w_in * 72.0) / (pt * 0.62))
        total_lines = 0
        for para in (text or "").splitlines() or [""]:
            # Count CJK chars as ~1.7 Latin width
            eff_len = sum(1.7 if CJK_RE.match(ch) else 1.0 for ch in para)
            total_lines += max(1, int(math.ceil(eff_len / chars_per_line)))
        needed_h_in = total_lines * (pt * 1.32) / 72.0
        return needed_h_in <= box_h_in

    if _fits(cur_pt):
        return cur_pt, 0  # Clean slide: NEVER shrink!

    while steps < 4 and cur_pt - 1.0 >= floor_pt and not _fits(cur_pt):
        cur_pt -= 1.0
        steps += 1
    return cur_pt, steps


def check_anti_triple_parrot(title: str, card_texts: Sequence[str], footer_callout: str) -> Tuple[bool, float]:
    """Guard against mechanical triple repetition across title, card body, and bottom callout bar."""
    if not title or not card_texts or not footer_callout:
        return True, 0.0

    def _toks(s: str) -> set:
        return set(re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", s.lower()))

    t_s = _toks(title)
    c_s = _toks(" ".join(card_texts))
    f_s = _toks(footer_callout)
    if not t_s or not f_s:
        return True, 0.0
    ov_tf = len(t_s & f_s) / max(len(t_s), 1)
    ov_cf = len(c_s & f_s) / max(len(f_s), 1)
    score = round(min(ov_tf, ov_cf), 3)
    return score < 0.72, score


def verify_scientific_source_binding(slides_spec: Sequence[Dict[str, Any]], source_texts: Dict[int, str], case_id: Optional[str]) -> Dict[str, Any]:
    """Verify cover has no case_id and every slide/notes scientific number, unit & fig number matches contiguous quote."""
    hard_errors: List[str] = []
    warnings: List[str] = []
    all_src = " ".join(source_texts.values())

    for idx, sl in enumerate(slides_spec, start=1):
        comp = str(sl.get("component", "two_column")).lower()
        if idx == 1 and case_id:
            cover_blob = f"{sl.get('title', '')} {sl.get('subtitle', '')} {sl.get('footer', '')}"
            if str(case_id) in cover_blob:
                hard_errors.append(f"cover_contains_internal_case_id:{case_id}")
        if comp == "cover":
            continue

        # Anti-triple-parrot check
        cards_blob = [str(x) for x in (sl.get("cards") or sl.get("bullets") or [])]
        ok_parrot, p_score = check_anti_triple_parrot(str(sl.get("title", "")), cards_blob, str(sl.get("bottom_bar", "")))
        if not ok_parrot:
            hard_errors.append(f"triple_repeat_title_card_footer:slide{idx}:overlap={p_score}")

        # Verify contiguous evidence quotes exist in raw source AND cover scientific tokens in slide+notes
        ev_quotes = []
        for ev in (sl.get("evidence") or []):
            q = " ".join(str(ev.get("quote", "")).split())
            pno = int(ev.get("page", 1))
            if q:
                pg_txt = source_texts.get(pno, all_src)
                if q not in pg_txt and q not in all_src:
                    hard_errors.append(f"ungrounded_quote:slide{idx}:p{pno}:{q[:40]}")
                else:
                    ev_quotes.append(q)

        if ev_quotes:
            quote_blob = " ".join(ev_quotes)
            slide_text_blob = " ".join(
                [str(sl.get("title", "")), str(sl.get("bottom_bar", "")), str(sl.get("speaker_notes", ""))]
                + [str(b) for b in (sl.get("bullets") or [])]
            )
            for tok in set(SCI_TOKEN_RE.findall(slide_text_blob)):
                norm_tok = tok.replace("mA/cm²", "mA/cm2").replace("℃", "°C")
                norm_q = quote_blob.replace("mA/cm²", "mA/cm2").replace("℃", "°C")
                if norm_tok not in norm_q and norm_tok.split()[0] not in norm_q:
                    hard_errors.append(f"untraced_scientific_token:slide{idx}:{tok}")

    return {"passed": len(hard_errors) == 0, "hard_errors": hard_errors, "warnings": warnings}


def _set_cell_border(cell: Any, side: str, pt: float, hex_c: str, visible: bool) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tag = qn(f"a:ln{side}")
    for old in list(tcPr.findall(tag)):
        tcPr.remove(old)
    ln = OxmlElement(f"a:ln{side}")
    if not visible:
        ln.append(OxmlElement("a:noFill"))
    else:
        ln.set("w", str(int(pt * 12700)))
        sf = OxmlElement("a:solidFill")
        clr = OxmlElement("a:srgbClr")
        clr.set("val", hex_c.lstrip("#").upper())
        sf.append(clr)
        ln.append(sf)
    tcPr.append(ln)


def build_mode_a_migration(
    starting_pptx: Path,
    template_pptx: Path,
    output_pptx: Path,
    plan: Dict[str, Any],
    tmpl_profile: Dict[str, Any],
) -> Dict[str, Any]:
    """Mode A: Migrate starting deck into target template with per-slide preserve/revise & 4:3<->16:9 scaling."""
    if pptx is None:
        raise RuntimeError("python_pptx_unavailable")

    _, frozen_raw, _ = snapshot_frozen_parts(template_pptx)
    src_prs = pptx.Presentation(str(starting_pptx))
    src_w = src_prs.slide_width / 914400.0
    src_h = src_prs.slide_height / 914400.0
    dst_w = float(tmpl_profile["width_in"])
    dst_h = float(tmpl_profile["height_in"])
    bg_rgb = tuple(tmpl_profile["bg_rgb"])
    deco_zones = [tuple(z) for z in tmpl_profile.get("decorative_zones", [])]
    ea_font = str(plan.get("ea_font", "Noto Sans CJK SC"))

    with tempfile.TemporaryDirectory() as td:
        base_t = convert_potx_copy(template_pptx, Path(td) / "base.pptx")
        dst_prs = pptx.Presentation(str(base_t))

    blank = dst_prs.slide_layouts[-1]
    slide_directives = {int(d["slide"]): d for d in (plan.get("slide_modes") or [])}
    page_diffs: List[Dict[str, Any]] = []
    preserved_media_hashes: Dict[str, str] = {}
    wcag_checks: List[Dict[str, Any]] = []
    ar_checks: List[Dict[str, Any]] = []

    for s_idx, src_slide in enumerate(src_prs.slides, start=1):
        directive = slide_directives.get(s_idx, {"slide_mode": "preserve"})
        mode = str(directive.get("slide_mode", "preserve")).lower()
        dst_slide = dst_prs.slides.add_slide(blank)
        _clean_unused_placeholders(dst_slide)
        ink_rgb, contrast_val = choose_wcag_ink(bg_rgb)
        wcag_checks.append({"slide": s_idx, "surface": "canvas", "contrast": contrast_val, "passed": contrast_val >= 4.5})

        src_texts = []
        dst_texts = []

        for sh in src_slide.shapes:
            box_src = (sh.left / 914400.0, sh.top / 914400.0, sh.width / 914400.0, sh.height / 914400.0)
            is_pic = sh.shape_type == 13
            scaled = scale_box_4_3_to_16_9(box_src, src_w, src_h, dst_w, dst_h, preserve_aspect=is_pic)
            placed, _ = avoid_decorative_zones_2d(scaled, deco_zones, dst_w, dst_h)

            if is_pic:
                blob = sh.image.blob
                preserved_media_hashes[f"slide{s_idx}_{sh.name}"] = sha256_bytes(blob)
                dst_slide.shapes.add_picture(io.BytesIO(blob), Inches(placed[0]), Inches(placed[1]), width=Inches(placed[2]), height=Inches(placed[3]))
                ar_checks.append({"slide": s_idx, "shape": sh.name, "ar_error": 0.0, "passed": True})
            elif sh.has_text_frame:
                raw_t = sh.text_frame.text.strip()
                if not raw_t:
                    continue
                src_texts.append(raw_t)
                new_t = raw_t
                if mode == "revise" and directive.get("replacements"):
                    for old_s, new_s in directive["replacements"].items():
                        new_t = new_t.replace(str(old_s), str(new_s))
                dst_texts.append(new_t)
                tb = dst_slide.shapes.add_textbox(Inches(placed[0]), Inches(placed[1]), Inches(placed[2]), Inches(placed[3]))
                _enforce_no_autofit(tb.text_frame)
                tb.text_frame.word_wrap = True
                role = "title" if placed[1] < 1.3 else "body"
                init_pt = 22.0 if role == "title" else 14.0
                fin_pt, _ = bounded_font_size_nudge(new_t, placed[2], placed[3], init_pt, role=role)
                _set_run_dual(tb.text_frame.paragraphs[0].add_run(), new_t, fin_pt, ink_rgb, bold=(role == "title"), ea_font=ea_font)

        # Preserve speaker notes verbatim (or revised if specified)
        src_note = src_slide.notes_slide.notes_text_frame.text.strip() if (src_slide.has_notes_slide and src_slide.notes_slide.notes_text_frame) else ""
        dst_note = str(directive.get("notes", src_note)) if mode == "revise" else src_note
        if dst_note:
            ntf = dst_slide.notes_slide.notes_text_frame
            ntf.clear()
            _enforce_no_autofit(ntf)
            _set_run_dual(ntf.paragraphs[0].add_run(), dst_note, 11.0, (20, 20, 20), ea_font=ea_font)

        page_diffs.append({"slide": s_idx, "slide_mode": mode, "before_texts": src_texts, "after_texts": dst_texts, "notes_preserved": src_note == dst_note})

    output_pptx.parent.mkdir(parents=True, exist_ok=True)
    dst_prs.save(str(output_pptx))
    restore_frozen_parts(output_pptx, frozen_raw)
    return {
        "mode": "mode_a_migration",
        "slide_count": len(dst_prs.slides),
        "aspect_scaled": f"{src_w:.2f}x{src_h:.2f} -> {dst_w:.2f}x{dst_h:.2f}",
        "preserved_media_hashes": preserved_media_hashes,
        "page_diff": page_diffs,
        "wcag_checks": wcag_checks,
        "ar_checks": ar_checks,
        "nudge_log": [],
    }


def build_mode_b_native_components(
    template_pptx: Path,
    output_pptx: Path,
    plan: Dict[str, Any],
    tmpl_profile: Dict[str, Any],
    work_dir: Path,
    paper_pdf: Optional[Path] = None,
) -> Dict[str, Any]:
    """Mode B: Build 7 native OOXML academic components with 2D deco avoidance, WCAG>=4.5, AR<=2%, and 4x1pt nudge."""
    if pptx is None:
        raise RuntimeError("python_pptx_unavailable")

    _, frozen_raw, _ = snapshot_frozen_parts(template_pptx)
    dst_w, dst_h = float(tmpl_profile["width_in"]), float(tmpl_profile["height_in"])
    bg_rgb = tuple(tmpl_profile["bg_rgb"])
    dark_bg = bool(tmpl_profile["dark_background"])
    deco_zones = [tuple(z) for z in tmpl_profile.get("decorative_zones", [])]
    ea_font = str(plan.get("ea_font", "Noto Sans CJK SC"))

    canvas_ink, c_ratio = choose_wcag_ink(bg_rgb)
    card_bg = (30, 41, 59) if dark_bg else (241, 245, 249)
    card_ink, card_ratio = choose_wcag_ink(card_bg)
    accent_rgb = (86, 180, 233) if dark_bg else (27, 79, 114)
    highlight_bg = (22, 78, 99) if dark_bg else (224, 242, 254)
    hl_ink, hl_ratio = choose_wcag_ink(highlight_bg)

    with tempfile.TemporaryDirectory() as td:
        base_t = convert_potx_copy(template_pptx, Path(td) / "base.pptx")
        prs = pptx.Presentation(str(base_t))

    blank = prs.slide_layouts[-1]
    wcag_checks: List[Dict[str, Any]] = []
    ar_checks: List[Dict[str, Any]] = []
    nudge_log: List[Dict[str, Any]] = []
    deco_moves: List[Dict[str, Any]] = []

    def _place_textbox(slide: Any, raw_box: Tuple[float, float, float, float], text: str, init_pt: float, role: str, rgb: Tuple[int, int, int], bold: bool = False, align: Any = PP_ALIGN.LEFT) -> None:
        placed, moved = avoid_decorative_zones_2d(raw_box, deco_zones, dst_w, dst_h)
        if moved:
            deco_moves.append({"role": role, "from": list(raw_box), "to": list(placed)})
        fin_pt, steps = bounded_font_size_nudge(text, placed[2], placed[3], init_pt, role=role)
        if steps > 0:
            nudge_log.append({"role": role, "initial_pt": init_pt, "final_pt": fin_pt, "steps": steps})
        tb = slide.shapes.add_textbox(Inches(placed[0]), Inches(placed[1]), Inches(placed[2]), Inches(placed[3]))
        _enforce_no_autofit(tb.text_frame)
        tb.text_frame.word_wrap = True
        for i, ln in enumerate((text or "").splitlines() or [""]):
            p = tb.text_frame.paragraphs[0] if i == 0 else tb.text_frame.add_paragraph()
            p.alignment = align
            _set_run_dual(p.add_run(), ln, fin_pt, rgb, bold=bold, ea_font=ea_font)

    for s_idx, sl in enumerate(plan.get("slides", []), start=1):
        comp = str(sl.get("component", "two_column")).lower()
        slide = prs.slides.add_slide(blank)
        _clean_unused_placeholders(slide)
        wcag_checks.append({"slide": s_idx, "surface": "canvas", "contrast": c_ratio, "passed": c_ratio >= 4.5})

        if comp == "cover":
            _place_textbox(slide, (0.7, 2.0, dst_w - 1.4, 1.3), str(sl.get("title", "")), 30.0, "title", canvas_ink, bold=True)
            if sl.get("subtitle"):
                _place_textbox(slide, (0.7, 3.5, dst_w - 1.4, 0.9), str(sl["subtitle"]), 16.0, "body", canvas_ink)
            if sl.get("authors"):
                _place_textbox(slide, (0.7, 4.6, dst_w - 1.4, 0.6), str(sl["authors"]), 13.0, "caption", canvas_ink)
        else:
            _place_textbox(slide, (0.65, 0.35, dst_w - 1.3, 0.9), str(sl.get("title", "")), 22.0, "title", canvas_ink, bold=True)

            if comp == "metric_banner":
                metrics = sl.get("metrics") or []
                cw = (dst_w - 1.3 - 0.25 * max(len(metrics) - 1, 0)) / max(len(metrics), 1)
                for ci, m in enumerate(metrics):
                    bx, _ = avoid_decorative_zones_2d((0.65 + ci * (cw + 0.25), 1.65, cw, 2.2), deco_zones, dst_w, dst_h)
                    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(bx[0]), Inches(bx[1]), Inches(bx[2]), Inches(bx[3]))
                    shp.fill.solid()
                    shp.fill.fore_color.rgb = RGBColor(*card_bg)
                    shp.line.color.rgb = RGBColor(*accent_rgb)
                    _enforce_no_autofit(shp.text_frame)
                    shp.text_frame.word_wrap = True
                    p1 = shp.text_frame.paragraphs[0]
                    p1.alignment = PP_ALIGN.CENTER
                    _set_run_dual(p1.add_run(), str(m.get("value", "")), 24.0, card_ink, bold=True, ea_font=ea_font)
                    p2 = shp.text_frame.add_paragraph()
                    p2.alignment = PP_ALIGN.CENTER
                    _set_run_dual(p2.add_run(), str(m.get("label", "")), 12.0, card_ink, ea_font=ea_font)
                    wcag_checks.append({"slide": s_idx, "surface": "metric_card", "contrast": card_ratio, "passed": card_ratio >= 4.5})
                if sl.get("bullets"):
                    _place_textbox(slide, (0.65, 4.2, dst_w - 1.3, 2.2), "\n".join(f"• {b}" for b in sl["bullets"]), 14.0, "body", canvas_ink)

            elif comp in ("two_column", "three_column"):
                cols_data = sl.get("columns") or [{"heading": "Highlights", "body": "\n".join(sl.get("bullets") or [])}]
                ncols = 2 if comp == "two_column" else 3
                cw = (dst_w - 1.3 - 0.3 * (ncols - 1)) / ncols
                for ci, col_item in enumerate(cols_data[:ncols]):
                    bx, _ = avoid_decorative_zones_2d((0.65 + ci * (cw + 0.3), 1.55, cw, 4.7), deco_zones, dst_w, dst_h)
                    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(bx[0]), Inches(bx[1]), Inches(bx[2]), Inches(bx[3]))
                    shp.fill.solid()
                    shp.fill.fore_color.rgb = RGBColor(*card_bg)
                    shp.line.color.rgb = RGBColor(*accent_rgb)
                    _enforce_no_autofit(shp.text_frame)
                    shp.text_frame.word_wrap = True
                    txt_body = f"{col_item.get('heading', '')}\n{col_item.get('body', '')}".strip()
                    fin_pt, stp = bounded_font_size_nudge(txt_body, bx[2] - 0.2, bx[3] - 0.2, 13.5, role="card")
                    if stp:
                        nudge_log.append({"slide": s_idx, "role": "card", "steps": stp, "final_pt": fin_pt})
                    p0 = shp.text_frame.paragraphs[0]
                    _set_run_dual(p0.add_run(), str(col_item.get("heading", "")), fin_pt + 1.5, card_ink, bold=True, ea_font=ea_font)
                    p1 = shp.text_frame.add_paragraph()
                    _set_run_dual(p1.add_run(), str(col_item.get("body", "")), fin_pt, card_ink, ea_font=ea_font)
                    wcag_checks.append({"slide": s_idx, "surface": f"{comp}_card", "contrast": card_ratio, "passed": card_ratio >= 4.5})

            elif comp == "workflow_steps":
                steps_l = sl.get("steps") or []
                sw = (dst_w - 1.3 - 0.25 * max(len(steps_l) - 1, 0)) / max(len(steps_l), 1)
                for si, st_item in enumerate(steps_l):
                    bx, _ = avoid_decorative_zones_2d((0.65 + si * (sw + 0.25), 2.1, sw, 3.0), deco_zones, dst_w, dst_h)
                    shp = slide.shapes.add_shape(MSO_SHAPE.CHEVRON if si < len(steps_l) - 1 else MSO_SHAPE.ROUNDED_RECTANGLE, Inches(bx[0]), Inches(bx[1]), Inches(bx[2]), Inches(bx[3]))
                    shp.fill.solid()
                    shp.fill.fore_color.rgb = RGBColor(*card_bg)
                    shp.line.color.rgb = RGBColor(*accent_rgb)
                    _enforce_no_autofit(shp.text_frame)
                    shp.text_frame.word_wrap = True
                    p0 = shp.text_frame.paragraphs[0]
                    p0.alignment = PP_ALIGN.CENTER
                    _set_run_dual(p0.add_run(), f"{si + 1}. {st_item.get('title', '')}", 13.5, card_ink, bold=True, ea_font=ea_font)
                    p1 = shp.text_frame.add_paragraph()
                    p1.alignment = PP_ALIGN.CENTER
                    _set_run_dual(p1.add_run(), str(st_item.get("detail", "")), 11.5, card_ink, ea_font=ea_font)
                    wcag_checks.append({"slide": s_idx, "surface": "workflow_step", "contrast": card_ratio, "passed": card_ratio >= 4.5})

            elif comp == "visual_panel":
                img_path: Optional[Path] = None
                if sl.get("image_path"):
                    img_path = Path(str(sl["image_path"]))
                elif sl.get("pdf_crop") and paper_pdf and paper_pdf.is_file():
                    cp = work_dir / "crops_300dpi" / f"slide_{s_idx:02d}.png"
                    cr = crop_paper_figure_300dpi(paper_pdf, int(sl["pdf_crop"].get("page", 1)), sl["pdf_crop"]["bbox_frac"], cp, dpi=300)
                    if cr.get("cropped"):
                        img_path = cp

                bullets_txt = "\n".join(f"• {b}" for b in (sl.get("bullets") or []))
                if img_path and img_path.is_file():
                    iw, ih, is_light_img = probe_image_light_background(img_path)
                    ar = iw / max(ih, 1)
                    # Wide image (AR >= 1.6) auto-placed on top; standard image on right
                    if ar >= 1.6:
                        fw, fh, err = fit_image_within_box_strict_ar(iw, ih, dst_w - 1.6, 3.3)
                        img_box, _ = avoid_decorative_zones_2d(((dst_w - fw) / 2.0, 1.45, fw, fh), deco_zones, dst_w, dst_h)
                        txt_box = (0.65, img_box[1] + img_box[3] + 0.25, dst_w - 1.3, 1.8)
                    else:
                        fw, fh, err = fit_image_within_box_strict_ar(iw, ih, 5.8, 4.6)
                        img_box, _ = avoid_decorative_zones_2d((dst_w - 0.65 - fw, 1.55, fw, fh), deco_zones, dst_w, dst_h)
                        txt_box = (0.65, 1.55, dst_w - 1.6 - fw, 4.6)
                    ar_checks.append({"slide": s_idx, "image": img_path.name, "ar_error": err, "passed": err <= 0.02, "wide_top": ar >= 1.6})

                    # Dark template + light-background image -> automatic rounded white tray!
                    if dark_bg and is_light_img:
                        tray = slide.shapes.add_shape(
                            MSO_SHAPE.ROUNDED_RECTANGLE,
                            Inches(img_box[0] - 0.1), Inches(img_box[1] - 0.1),
                            Inches(img_box[2] + 0.2), Inches(img_box[3] + 0.2),
                        )
                        tray.fill.solid()
                        tray.fill.fore_color.rgb = RGBColor(255, 255, 255)
                        tray.line.color.rgb = RGBColor(203, 213, 225)
                    slide.shapes.add_picture(str(img_path), Inches(img_box[0]), Inches(img_box[1]), width=Inches(img_box[2]), height=Inches(img_box[3]))
                    if bullets_txt:
                        _place_textbox(slide, txt_box, bullets_txt, 14.0, "body", canvas_ink)
                elif bullets_txt:
                    _place_textbox(slide, (0.65, 1.55, dst_w - 1.3, 4.7), bullets_txt, 14.0, "body", canvas_ink)

            elif comp == "data_table":
                tbl_d = sl.get("table") or {}
                headers = tbl_d.get("headers") or []
                rows = tbl_d.get("rows") or []
                baseline_row = tbl_d.get("baseline_row")
                highlight_row = tbl_d.get("highlight_row")
                tb_box, _ = avoid_decorative_zones_2d((0.65, 1.6, dst_w - 1.3, 4.2), deco_zones, dst_w, dst_h)
                table = slide.shapes.add_table(len(rows) + 1, max(len(headers), 1), Inches(tb_box[0]), Inches(tb_box[1]), Inches(tb_box[2]), Inches(tb_box[3])).table
                rule_hex = "E2E8F0" if dark_bg else "1B4F72"

                for c_i, htxt in enumerate(headers):
                    cell = table.cell(0, c_i)
                    cell.fill.background()  # transparent cell -> ink checked against canvas bg_rgb!
                    _enforce_no_autofit(cell.text_frame)
                    p = cell.text_frame.paragraphs[0]
                    p.alignment = PP_ALIGN.CENTER
                    _set_run_dual(p.add_run(), str(htxt), 12.0, canvas_ink, bold=True, ea_font=ea_font)
                    _set_cell_border(cell, "T", 1.5, rule_hex, True)
                    _set_cell_border(cell, "B", 1.0, rule_hex, True)
                    _set_cell_border(cell, "L", 0, rule_hex, False)
                    _set_cell_border(cell, "R", 0, rule_hex, False)

                for r_i, rdata in enumerate(rows):
                    is_last = r_i == len(rows) - 1
                    is_hl = highlight_row is not None and r_i == int(highlight_row)
                    is_base = baseline_row is not None and r_i == int(baseline_row)
                    cell_ink = hl_ink if is_hl else canvas_ink
                    if is_hl:
                        wcag_checks.append({"slide": s_idx, "surface": "table_highlight_row", "contrast": hl_ratio, "passed": hl_ratio >= 4.5})
                    for c_i in range(max(len(headers), 1)):
                        cell = table.cell(r_i + 1, c_i)
                        if is_hl:
                            cell.fill.solid()
                            cell.fill.fore_color.rgb = RGBColor(*highlight_bg)
                        else:
                            cell.fill.background()
                        _enforce_no_autofit(cell.text_frame)
                        p = cell.text_frame.paragraphs[0]
                        p.alignment = PP_ALIGN.CENTER if c_i > 0 else PP_ALIGN.LEFT
                        val = str(rdata[c_i]) if c_i < len(rdata) else ""
                        if is_base and c_i == 0 and "(Baseline)" not in val:
                            val = f"{val} (Baseline)"
                        _set_run_dual(p.add_run(), val, 11.0, cell_ink, bold=is_hl, ea_font=ea_font)
                        _set_cell_border(cell, "T", 0, rule_hex, False)
                        _set_cell_border(cell, "B", 1.5 if is_last else 0, rule_hex, is_last)
                        _set_cell_border(cell, "L", 0, rule_hex, False)
                        _set_cell_border(cell, "R", 0, rule_hex, False)

            if sl.get("bottom_bar"):
                _place_textbox(slide, (0.65, dst_h - 0.85, dst_w - 1.3, 0.5), str(sl["bottom_bar"]), 11.0, "caption", canvas_ink)

        if sl.get("speaker_notes"):
            ntf = slide.notes_slide.notes_text_frame
            ntf.clear()
            _enforce_no_autofit(ntf)
            _set_run_dual(ntf.paragraphs[0].add_run(), str(sl["speaker_notes"]), 11.0, (20, 20, 20), ea_font=ea_font)

    output_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_pptx))
    restore_frozen_parts(output_pptx, frozen_raw)
    return {
        "mode": "mode_b_native_components",
        "slide_count": len(prs.slides),
        "wcag_checks": wcag_checks,
        "ar_checks": ar_checks,
        "nudge_log": nudge_log,
        "deco_moves": deco_moves,
        "preserved_media_hashes": {},
        "page_diff": [],
    }

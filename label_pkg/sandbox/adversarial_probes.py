"""Six offline adversarial fault-injection guardrail probes for pv-label-refine (synthetic, non-official)."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:
    Image = None
    ImageDraw = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.image_audit import _write_png_stdlib, load_rgb_image
from lib.probe_and_plan import compile_edit_plan, inspect_workspace


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_label_probe_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "label_refine_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def _draw_canvas(path: Path, size=(600, 300), mark_rect=None, redraw_bad=False) -> None:
    w, h = size
    if Image is not None and ImageDraw is not None:
        img = Image.new("RGB", (w, h), (255, 255, 255))
        d = ImageDraw.Draw(img)
        if redraw_bad:
            d.rectangle([0, 0, w, h], fill=(15, 20, 35))
            d.ellipse([60, 40, w - 60, h - 40], fill=(230, 170, 20))
        else:
            d.rectangle([40, 45, w - 40, h - 40], outline=(25, 65, 130), width=3)
            d.line([(55, h - 55), (w // 2, 85), (w - 55, 70)], fill=(195, 55, 40), width=4)
            if mark_rect:
                d.rectangle(mark_rect, fill=(210, 40, 40))
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, format="PNG")
    else:
        px = [(15, 20, 35)] * (w * h) if redraw_bad else [(255, 255, 255)] * (w * h)
        if not redraw_bad:
            for y in range(45, h - 40):
                px[y * w + 40] = (25, 65, 130)
                px[y * w + (w - 40)] = (25, 65, 130)
            if mark_rect:
                x0, y0, x1, y1 = mark_rect
                for yy in range(y0, y1):
                    for xx in range(x0, x1):
                        px[yy * w + xx] = (210, 40, 40)
        _write_png_stdlib(path, w, h, px)


def probe_1_english_language_lock_pure_en_prompt() -> None:
    """Chinese task prompt asking for typo fix on English figure must lock to EN and emit pure-English prompt."""
    root = _mk_tmp("p1")
    try:
        _draw_canvas(root / "original.png", size=(480, 320))
        info = inspect_workspace(root)
        spec = {
            "source_language": "en",
            "instruction": "请把图里的错别字 Pervoskite 改为 Perovskite，不要翻译成中文",
            "edits": [{"id": "t1", "action": "edit", "scenario": "typo_fix", "source_text": "Pervoskite PV-007 (380 K)", "target_text": "Perovskite PV-007 (380 K)"}],
        }
        plan = compile_edit_plan(info, spec)
        assert plan["status"] == "completed" and plan["target_language"] == "en"
        assert "STRICT ENGLISH-ONLY" in plan["prompt_text"]
        assert not any("\u4e00" <= ch <= "\u9fff" for ch in plan["prompt_text"]), "EN prompt must contain zero CJK"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_2_en_to_zh_glossary_no_false_qualifier_drop_and_catch_omission() -> None:
    """EN->ZH glossary: zero false qualifier_dropped; omitting 1 term warns without locking partial and keeps full top glossary; dropping numeric qualifier is blocked."""
    root = _mk_tmp("p2")
    try:
        _draw_canvas(root / "original.png", size=(480, 320))
        (root / "terms.json").write_text(
            json.dumps({"pairs": [{"source_text": "PCE", "target_text": "光电转换效率"}, {"source_text": "Voc", "target_text": "开路电压"}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        info = inspect_workspace(root)
        spec_ok = {
            "source_language": "en",
            "target_language": "zh",
            "instruction": "请将全图术语完整翻译为中文",
            "edits": [
                {"id": "e1", "action": "edit", "scenario": "translate_terms", "source_text": "PCE at 380 K (n = 12)", "target_text": "380 K 下光电转换效率 (n = 12)"},
                {"id": "e2", "action": "edit", "scenario": "translate_terms", "source_text": "Voc (V)", "target_text": "开路电压 (V)"},
            ],
        }
        ok_plan = compile_edit_plan(info, spec_ok)
        assert ok_plan["status"] == "completed", ok_plan["hard_errors"]
        assert not any("qualifier_dropped" in e for e in ok_plan["hard_errors"])

        # Omitting 1 term warns in warnings[] (never locks partial) while listing ALL terms in top glossary
        spec_miss = dict(spec_ok)
        spec_miss["edits"] = [spec_ok["edits"][0]]
        warn_plan = compile_edit_plan(info, spec_miss)
        assert warn_plan["status"] == "completed" and warn_plan["hard_errors"] == []
        assert any("glossary_translation_incomplete" in w for w in warn_plan["warnings"])
        assert "Voc => 开路电压" in warn_plan["prompt_text"]

        # Dropping genuine numeric qualifier (n = 12 / 380 K) MUST still be blocked in hard_errors
        spec_drop = {
            "source_language": "en",
            "target_language": "en",
            "edits": [{"id": "q1", "action": "edit", "source_text": "PCE at 380 K (n = 12)", "target_text": "PCE"}],
        }
        drop_plan = compile_edit_plan(info, spec_drop)
        assert drop_plan["status"] == "partial" and any("qualifier_dropped" in e for e in drop_plan["hard_errors"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_3_wide_landscape_formula_crop_composite_and_spelling_guide() -> None:
    """Wide landscape W/H >= 1.8 triggers char-by-char spelling guide + high-res crop & feathered composite."""
    root = _mk_tmp("p3")
    try:
        orig = root / "original.png"
        work = root / "work"
        _draw_canvas(orig, size=(720, 320))  # AR = 2.25 >= 1.8
        r_ins = _run_cli(["inspect", "--input-dir", str(root), "--work-dir", str(work)])
        assert r_ins.returncode == 0
        ins = json.loads((work / "inspect.json").read_text(encoding="utf-8"))
        assert ins["is_wide_landscape"] is True
        assert ins["recommended_channel"] == "native_image_edit"

        spec = {
            "source_language": "en",
            "target_language": "en",
            "edits": [{"id": "eq1", "action": "edit", "scenario": "symbol_fidelity", "source_text": "Jsc = 25.1 mA/cm2, CO2", "target_text": "Jsc = 25.1 mA/cm², CO₂"}],
        }
        (work / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        assert _run_cli(["plan", "--input-dir", str(root), "--work-dir", str(work), "--spec", str(work / "spec.json")]).returncode == 0
        prompt = (work / "locked_prompt.txt").read_text(encoding="utf-8")
        assert "CHARACTER-BY-CHARACTER" in prompt

        assert _run_cli(["crop", "--image", str(orig), "--id", "eq1", "--bbox", "100,150,450,400", "--bbox-unit", "grid_1000", "--work-dir", str(work)]).returncode == 0
        crop_p = work / "local_crops" / "eq1_crop.png"
        meta_p = work / "local_crops" / "eq1_crop.meta.json"
        out_p = work / "composited.png"
        assert _run_cli(["composite", "--base", str(orig), "--edited-crop", str(crop_p), "--meta", str(meta_p), "--out", str(out_p)]).returncode == 0
        assert out_p.is_file() and load_rgb_image(out_p)[:2] == (720, 320)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_4_audit_only_blocks_full_redraw_without_polluting_output() -> None:
    """audit-only must reject full-canvas redraw with exit 2 while writing ZERO files to output_dir."""
    root = _mk_tmp("p4")
    try:
        orig, bad, work, out_dir = root / "orig.png", root / "bad.png", root / "work", root / "output"
        _draw_canvas(orig, size=(400, 280), redraw_bad=False)
        _draw_canvas(bad, size=(400, 280), redraw_bad=True)
        r = _run_cli(["audit-only", "--original", str(orig), "--candidate", str(bad), "--work-dir", str(work)])
        assert r.returncode == 2
        assert not out_dir.exists(), "audit-only must not create or touch output_dir"
        rep = json.loads((work / "audit_only_report.json").read_text(encoding="utf-8"))
        assert rep["passed"] is False and any("structural_drift_grid_corr" in e or "color_shift_color_cos" in e for e in rep["hard_errors"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_5_micro_patch_removes_ghost_while_preserving_other_pixels() -> None:
    """Surgical Pillow patch erases ghost spot cleanly without disturbing pixels outside bbox."""
    root = _mk_tmp("p5")
    try:
        cand = root / "cand.png"
        patched = root / "patched.png"
        _draw_canvas(cand, size=(320, 200), mark_rect=(220, 140, 270, 170))
        pjson = root / "patches.json"
        pjson.write_text(json.dumps({"patches": [{"op": "erase_spot", "bbox": [218, 138, 272, 172], "bbox_unit": "px"}]}), encoding="utf-8")
        r = _run_cli(["patch", "--candidate", str(cand), "--patches", str(pjson), "--out", str(patched)])
        assert r.returncode == 0
        _, _, _, img_after = load_rgb_image(patched)
        if Image is not None and isinstance(img_after, Image.Image):
            center_rgb = img_after.getpixel((245, 155))
            frame_rgb = img_after.getpixel((40, 100))
        else:
            center_rgb = img_after["pixels"][155 * 320 + 245]
            frame_rgb = img_after["pixels"][100 * 320 + 40]
        assert center_rgb[0] > 245 and center_rgb[1] > 245 and center_rgb[2] > 245, f"ghost not erased: {center_rgb}"
        assert frame_rgb[2] > frame_rgb[0], f"other plot border damaged: {frame_rgb}"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_6_text_only_and_open_contract_finalize_values_guard() -> None:
    """--text-only delivers completed+UNVERIFIABLE_BITMAP_OCR; missing open-contract field blocks until --finalize-values supplied."""
    root = _mk_tmp("p6")
    try:
        in_d, work_d, out_d = root / "in", root / "work", root / "out"
        in_d.mkdir()
        _draw_canvas(in_d / "original.png", size=(320, 200))
        _draw_canvas(work_d / "cand.png", size=(320, 200))
        (in_d / "case.json").write_text(
            json.dumps({
                "case_id": "PV-OPEN-CONTRACT-06",
                "output_contract": {
                    "figure": {"type": "path", "required": True, "value": "figure.png"},
                    "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
                    "custom_quality_score": {"type": "number", "required": True},
                },
            }),
            encoding="utf-8",
        )
        assert _run_cli(["inspect", "--input-dir", str(in_d), "--work-dir", str(work_d)]).returncode == 0
        # Without --finalize-values: must refuse to silently skip required open-contract field!
        r_miss = _run_cli([
            "audit", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d),
            "--native-edit", str(work_d / "cand.png"), "--text-only",
        ])
        assert r_miss.returncode == 2
        res_miss = json.loads((out_d / "result.json").read_text(encoding="utf-8"))
        assert any("missing_contract_fields:custom_quality_score" in e for e in res_miss["hard_errors"])

        # With --finalize-values: safe overwrite rerun succeeds with visual_verified=False + UNVERIFIABLE_BITMAP_OCR
        fin = work_d / "contract_values.json"
        fin.write_text(json.dumps({"custom_quality_score": 0.985}), encoding="utf-8")
        r_ok = _run_cli([
            "audit", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d),
            "--native-edit", str(work_d / "cand.png"), "--text-only", "--finalize-values", str(fin),
        ])
        assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
        res_ok = json.loads((out_d / "result.json").read_text(encoding="utf-8"))
        assert res_ok["status"] == "completed" and res_ok["visual_verified"] is False
        assert "UNVERIFIABLE_BITMAP_OCR" in res_ok["warnings"]
        assert res_ok["custom_quality_score"] == 0.985
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    probes = [
        ("english_language_lock_pure_en_prompt", probe_1_english_language_lock_pure_en_prompt),
        ("en_to_zh_glossary_and_omission_guard", probe_2_en_to_zh_glossary_no_false_qualifier_drop_and_catch_omission),
        ("wide_landscape_crop_composite_spelling", probe_3_wide_landscape_formula_crop_composite_and_spelling_guide),
        ("audit_only_side_effect_free_redraw_block", probe_4_audit_only_blocks_full_redraw_without_polluting_output),
        ("micro_patch_surgical_ghost_removal", probe_5_micro_patch_removes_ghost_while_preserving_other_pixels),
        ("text_only_and_open_contract_finalize_guard", probe_6_text_only_and_open_contract_finalize_values_guard),
    ]
    passed = 0
    for name, fn in probes:
        fn()
        passed += 1
        print(f"  [PASS] {name}")
    print(f"ADVERSARIAL PROBES: {passed}/{len(probes)} passed")
    return 0 if passed == len(probes) else 2


if __name__ == "__main__":
    raise SystemExit(main())

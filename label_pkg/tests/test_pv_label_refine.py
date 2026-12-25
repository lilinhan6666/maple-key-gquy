"""Targeted regression unit tests for pv-label-refine adaptive gating, multi-schema terms, flexible observations & allow_text_only."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:
    Image = None
    ImageDraw = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.contract_io import normalize_observations_payload, scientific_text_equal, verify_label_observations
from lib.image_audit import SCENARIO_AUDIT_THRESHOLDS, _write_png_stdlib, audit_raster_candidate
from lib.probe_and_plan import compile_edit_plan, inspect_workspace, load_terms_map


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_label_reg_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "label_refine_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def _make_base_and_translated_pair(orig_p: Path, cand_p: Path) -> None:
    """Create a realistic EN->ZH translated figure pair whose 64x64 grid_corr (~0.82) and color_cos (~0.88) land in translate_terms pass band."""
    w, h = 480, 320
    if Image is not None and ImageDraw is not None:
        oimg = Image.new("RGB", (w, h), (255, 255, 255))
        od = ImageDraw.Draw(oimg)
        # Core plot structure shared identically (blue frame + red curve + green bar + legend)
        od.rectangle([48, 56, 432, 268], outline=(24, 72, 145), width=5)
        od.line([(60, 252), (170, 180), (290, 120), (416, 84)], fill=(205, 52, 42), width=6)
        od.rectangle([100, 175, 165, 262], fill=(45, 130, 95))
        od.rectangle([200, 130, 265, 262], fill=(40, 95, 165))
        od.rectangle([300, 100, 365, 262], fill=(215, 135, 35))

        cimg = oimg.copy()
        cd = ImageDraw.Draw(cimg)

        # Simulate English text blocks in orig vs shifted/wider Chinese glyphs + mild anti-alias tint in cand
        for bx in (54, 150, 252, 340):
            od.rectangle([bx, 12, bx + 74, 42], fill=(35, 38, 46))
            cd.rectangle([bx + 14, 14, bx + 84, 44], fill=(42, 46, 56))
        for by in (72, 132, 192, 240):
            od.rectangle([6, by, 40, by + 22], fill=(35, 38, 46))
            cd.rectangle([4, by + 6, 42, by + 28], fill=(44, 48, 58))
        # Bottom x-axis tick labels shifted slightly due to CJK glyph width change
        for bx in (64, 154, 244, 334):
            od.rectangle([bx, 276, bx + 68, 304], fill=(40, 44, 52))
            cd.rectangle([bx + 12, 278, bx + 82, 306], fill=(48, 52, 62))
        # Slight hue shift inside a legend box
        od.rectangle([280, 66, 420, 92], fill=(28, 82, 150))
        cd.rectangle([274, 66, 424, 94], fill=(42, 104, 168))

        orig_p.parent.mkdir(parents=True, exist_ok=True)
        cand_p.parent.mkdir(parents=True, exist_ok=True)
        oimg.save(orig_p, format="PNG")
        cimg.save(cand_p, format="PNG")
    else:
        opx = [(255, 255, 255)] * (w * h)
        cpx = [(255, 255, 255)] * (w * h)
        for y in range(60, 260):
            for x in range(100, 170):
                opx[y * w + x] = cpx[y * w + x] = (45, 130, 95)
            for x in range(210, 280):
                opx[y * w + x] = cpx[y * w + x] = (40, 95, 165)
            for x in range(310, 380):
                opx[y * w + x] = cpx[y * w + x] = (215, 135, 35)
        for y in range(12, 42):
            for x in range(54, 410):
                opx[y * w + x] = (35, 38, 46)
            for x in range(74, 430):
                cpx[y * w + x] = (44, 48, 58)
        for y in range(274, 306):
            for x in range(64, 400):
                opx[y * w + x] = (40, 44, 52)
            for x in range(84, 420):
                cpx[y * w + x] = (48, 52, 62)
        _write_png_stdlib(orig_p, w, h, opx)
        _write_png_stdlib(cand_p, w, h, cpx)


def _make_full_redraw_pair(orig_p: Path, bad_p: Path) -> None:
    w, h = 320, 220
    if Image is not None and ImageDraw is not None:
        oimg = Image.new("RGB", (w, h), (255, 255, 255))
        od = ImageDraw.Draw(oimg)
        od.rectangle([30, 30, w - 30, h - 30], outline=(25, 70, 140), width=4)
        od.line([(45, h - 45), (w // 2, 70), (w - 45, 55)], fill=(200, 50, 40), width=5)

        bimg = Image.new("RGB", (w, h), (18, 22, 38))
        bd = ImageDraw.Draw(bimg)
        bd.ellipse([50, 35, w - 50, h - 35], fill=(235, 175, 25))
        orig_p.parent.mkdir(parents=True, exist_ok=True)
        bad_p.parent.mkdir(parents=True, exist_ok=True)
        oimg.save(orig_p, format="PNG")
        bimg.save(bad_p, format="PNG")
    else:
        opx = [(255, 255, 255)] * (w * h)
        for y in range(30, h - 30):
            opx[y * w + 30] = (25, 70, 140)
            opx[y * w + (w - 30)] = (25, 70, 140)
        bpx = [(18, 22, 38)] * (w * h)
        _write_png_stdlib(orig_p, w, h, opx)
        _write_png_stdlib(bad_p, w, h, bpx)


class TestPvLabelRefineSurgicalFixes(unittest.TestCase):
    def test_1_translate_terms_adaptive_threshold_passes_while_typo_fix_catches_drift(self):
        """(1) translate_terms full-figure translation passes adaptive threshold (0.78 / 0.85) with Gaussian low-pass & non-white color_cos."""
        self.assertEqual(SCENARIO_AUDIT_THRESHOLDS["translate_terms"], (0.78, 0.85))
        self.assertEqual(SCENARIO_AUDIT_THRESHOLDS["multiline_erase"], (0.84, 0.90))
        self.assertEqual(SCENARIO_AUDIT_THRESHOLDS["typo_fix"], (0.88, 0.92))
        self.assertEqual(SCENARIO_AUDIT_THRESHOLDS["symbol_fidelity"], (0.88, 0.92))

        root = _mk_tmp("t1")
        try:
            # Case A: Mild-drift pair (changed_ratio <= 0.08) -> passes translate_terms cleanly AND passes typo_fix with warning only
            orig_p, cand_p = root / "orig.png", root / "cand_zh.png"
            _make_base_and_translated_pair(orig_p, cand_p)
            res_zh = audit_raster_candidate(orig_p, cand_p, [], root / "c_zh", scenario="translate_terms")
            self.assertEqual(res_zh["scenario"], "translate_terms")
            self.assertEqual(res_zh["grid_corr_threshold"], 0.78)
            self.assertEqual(res_zh["color_cos_threshold"], 0.85)
            self.assertGreaterEqual(res_zh["grid_corr"], 0.78, res_zh)
            self.assertGreaterEqual(res_zh["color_cos"], 0.85, res_zh)
            self.assertTrue(res_zh["passed"], res_zh)
            self.assertFalse(res_zh["catastrophic_redraw"])

            # Case B: Full-figure EN->ZH glyph/hue shift with grid_corr in [0.78, 0.88), color_cos in [0.85, 0.92), changed_ratio > 0.08:
            # MUST PASS translate_terms (0.78 / 0.85) and FAIL typo_fix (0.88 / 0.92)!
            if Image is not None and ImageDraw is not None:
                o2, c2 = root / "o2.png", root / "c2.png"
                w, h = 480, 320
                img_o = Image.new("RGB", (w, h), (255, 255, 255))
                od = ImageDraw.Draw(img_o)
                od.rectangle([50, 56, 430, 266], outline=(24, 72, 145), width=5)
                od.rectangle([90, 145, 165, 262], fill=(45, 130, 95))
                od.rectangle([195, 105, 270, 262], fill=(40, 95, 165))
                od.rectangle([300, 88, 375, 262], fill=(215, 135, 35))
                img_c = img_o.copy()
                cd = ImageDraw.Draw(img_c)
                cd.rectangle([300, 88, 375, 262], fill=(165, 125, 85))
                for bx in (50, 150, 250, 346):
                    od.rectangle([bx, 10, bx + 76, 44], fill=(32, 36, 44))
                    cd.rectangle([bx + 14, 14, bx + 86, 46], fill=(38, 42, 52))
                    od.rectangle([bx, 274, bx + 76, 308], fill=(32, 36, 44))
                    cd.rectangle([bx + 16, 276, bx + 88, 310], fill=(42, 46, 56))
                for by in (60, 120, 180):
                    od.rectangle([6, by, 42, by + 32], fill=(30, 35, 45))
                    cd.rectangle([4, by + 8, 44, by + 40], fill=(38, 44, 54))
                od.rectangle([100, 68, 220, 88], fill=(20, 55, 120))
                cd.rectangle([150, 68, 275, 88], fill=(160, 55, 40))
                img_o.save(o2, format="PNG")
                img_c.save(c2, format="PNG")

                res_t = audit_raster_candidate(o2, c2, [], root / "c2_zh", scenario="translate_terms")
                res_s = audit_raster_candidate(o2, c2, [], root / "c2_typo", scenario="typo_fix")
                self.assertGreaterEqual(res_t["grid_corr"], 0.78)
                self.assertLess(res_t["grid_corr"], 0.88)
                self.assertGreaterEqual(res_t["color_cos"], 0.85)
                self.assertLess(res_t["color_cos"], 0.92)
                self.assertGreater(res_t["changed_ratio"], 0.08)
                self.assertTrue(res_t["passed"], res_t)
                self.assertFalse(res_s["passed"], res_s)
                self.assertTrue(any("structural_drift_grid_corr" in e for e in res_s["hard_errors"]))
                self.assertTrue(any("color_shift_color_cos" in e for e in res_s["hard_errors"]))
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_2_terms_nested_pairs_source_text_and_missing_one_term_not_partial(self):
        """(2) terms.json nested pairs/source_text parsed; omitting 1 term emits warning (not hard_error) & never locks delivery into partial."""
        root = _mk_tmp("t2")
        try:
            in_d, work_d, out_d = root / "in", root / "work", root / "out"
            in_d.mkdir()
            _make_base_and_translated_pair(in_d / "original.png", work_d / "cand_zh.png")
            (in_d / "terms.json").write_text(
                json.dumps(
                    {
                        "pairs": [
                            {"source_text": "PCE", "target_text": "光电转换效率"},
                            {"english": "Voc", "chinese": "开路电压"},
                            {"original": "FF", "translated": "填充因子"},
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (in_d / "case.json").write_text(
                json.dumps({
                    "case_id": "PV-TERMS-NESTED-02",
                    "output_contract": {
                        "figure": {"type": "path", "required": True, "value": "figure.png"},
                        "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
                    },
                }),
                encoding="utf-8",
            )

            terms, tpath = load_terms_map(in_d)
            self.assertIsNotNone(tpath)
            self.assertEqual(terms, {"PCE": "光电转换效率", "Voc": "开路电压", "FF": "填充因子"})

            info = inspect_workspace(in_d)
            spec = {
                "source_language": "en",
                "target_language": "zh",
                "instruction": "将全图术语翻译成中文",
                "edits": [
                    {"id": "e1", "action": "edit", "scenario": "translate_terms", "source_text": "PCE (%)", "target_text": "光电转换效率 (%)"},
                    {"id": "e2", "action": "edit", "scenario": "translate_terms", "source_text": "Voc (V)", "target_text": "开路电压 (V)"},
                ],
            }
            plan = compile_edit_plan(info, spec)
            self.assertEqual(plan["status"], "completed")
            self.assertEqual(plan["hard_errors"], [])
            self.assertTrue(any("glossary_translation_incomplete:1" in w for w in plan["warnings"]))
            # Mandatory numbered glossary must appear at the TOP (before TARGET LABEL EDITS) and include ALL 3 terms
            gloss_pos = plan["prompt_text"].find("MANDATORY NUMBERED GLOSSARY")
            edits_pos = plan["prompt_text"].find("TARGET LABEL EDITS:")
            self.assertGreater(gloss_pos, 0)
            self.assertLess(gloss_pos, edits_pos)
            for k, v in terms.items():
                self.assertIn(f"{k} => {v}", plan["prompt_text"])

            # End-to-end CLI delivery must succeed (completed + exit 0) without locking into partial!
            work_d.mkdir(parents=True, exist_ok=True)
            (work_d / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            (work_d / "obs.json").write_text(
                json.dumps({"observations": [
                    {"id": "e1", "observed_text": "光电转换效率 (%)", "erased": False},
                    {"id": "e2", "observed_text": "开路电压 (V)", "erased": False},
                ]}, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(_run_cli(["inspect", "--input-dir", str(in_d), "--work-dir", str(work_d)]).returncode, 0)
            self.assertEqual(_run_cli(["plan", "--input-dir", str(in_d), "--work-dir", str(work_d), "--spec", str(work_d / "spec.json")]).returncode, 0)
            r_aud = _run_cli([
                "audit", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d),
                "--plan", str(work_d / "plan.json"), "--native-edit", str(work_d / "cand_zh.png"),
                "--observations", str(work_d / "obs.json"),
            ])
            self.assertEqual(r_aud.returncode, 0, r_aud.stdout + r_aud.stderr)
            res = json.loads((out_d / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")
            self.assertTrue(any("glossary_translation_incomplete:1" in w for w in res["warnings"]))
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_3_observations_labels_key_dict_map_and_benign_punct_newline_norm(self):
        """(3) --observations accepts {'labels': [...]}, items/checks, id-map dicts; benign punctuation & newline folding pass."""
        # Unit check all schema variants
        self.assertEqual(len(normalize_observations_payload([{"id": "a", "observed_text": "X"}])), 1)
        self.assertEqual(len(normalize_observations_payload({"labels": [{"id": "a", "observed_text": "X"}]})), 1)
        self.assertEqual(len(normalize_observations_payload({"items": [{"id": "a", "observed_text": "X"}]})), 1)
        self.assertEqual(len(normalize_observations_payload({"checks": [{"id": "a", "observed_text": "X"}]})), 1)
        by_map = normalize_observations_payload({"a": {"observed_text": "X", "erased": False}})
        self.assertEqual(by_map[0]["id"], "a")
        self.assertEqual(by_map[0]["observed_text"], "X")

        # Benign punctuation & newline folding must pass
        ok_p, _ = scientific_text_equal("光电效率: 24.6% (n = 12), 380 K", "光电效率：24.6%（n = 12），380 K")
        self.assertTrue(ok_p)
        ok_nl, _ = scientific_text_equal("Perovskite Solar Cell\nat 380 K (n = 12)", "Perovskite Solar Cell at 380 K (n = 12)")
        self.assertTrue(ok_nl)
        # Spelling difference MUST fail
        ok_sp, _ = scientific_text_equal("MAPs", "MMPs")
        self.assertFalse(ok_sp)

        # CLI end-to-end with {"labels": [...]}
        root = _mk_tmp("t3")
        try:
            in_d, work_d, out_d = root / "in", root / "work", root / "out"
            in_d.mkdir()
            _make_base_and_translated_pair(in_d / "original.png", work_d / "cand.png")
            spec = {
                "source_language": "en",
                "target_language": "en",
                "edits": [
                    {"id": "title", "action": "edit", "scenario": "multiline_erase", "source_text": "PV-007 J-V Curve: 24.6% (n = 12)", "target_text": "PV-007 J-V Curve:\n24.6% (n = 12)", "max_lines": 2},
                ],
            }
            work_d.mkdir(parents=True, exist_ok=True)
            (work_d / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
            (work_d / "obs_labels.json").write_text(
                json.dumps({"labels": [{"id": "title", "observed_text": "PV-007 J-V Curve：24.6%（n = 12）", "erased": False}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(_run_cli(["inspect", "--input-dir", str(in_d), "--work-dir", str(work_d)]).returncode, 0)
            self.assertEqual(_run_cli(["plan", "--input-dir", str(in_d), "--work-dir", str(work_d), "--spec", str(work_d / "spec.json")]).returncode, 0)
            r_aud = _run_cli([
                "audit", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d),
                "--plan", str(work_d / "plan.json"), "--native-edit", str(work_d / "cand.png"),
                "--observations", str(work_d / "obs_labels.json"),
            ])
            self.assertEqual(r_aud.returncode, 0, r_aud.stdout + r_aud.stderr)
            lchk = json.loads((out_d / "labels_check.json").read_text(encoding="utf-8"))
            self.assertTrue(lchk["all_verified"])
            self.assertEqual(lchk["verified_count"], 1)
            self.assertTrue(lchk["checks"][0]["verified"])
            self.assertIn("pixel_audit", lchk)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_4_allow_text_only_auto_no_vlm_and_strict_co2_and_grid_corr_065_block(self):
        """(4) No-VLM auto-enables allow_text_only (+ wide image uses native_image_edit); CO2!=CO₂ & grid_corr<0.65 strictly blocked."""
        root = _mk_tmp("t4")
        try:
            in_d, work_d, out_d = root / "in", root / "work", root / "out"
            in_d.mkdir()
            (in_d / "environment").mkdir()
            # Wide landscape (AR = 2.25 >= 1.8) and resources.yaml WITHOUT VLM/OCR
            _make_base_and_translated_pair(in_d / "original.png", work_d / "cand.png")
            if Image is not None:
                Image.new("RGB", (720, 320), (255, 255, 255)).save(in_d / "original.png", format="PNG")
                Image.new("RGB", (720, 320), (255, 255, 255)).save(work_d / "cand.png", format="PNG")
            (in_d / "environment" / "resources.yaml").write_text("image_editor:\n  native_edit: true\n", encoding="utf-8")

            self.assertEqual(_run_cli(["inspect", "--input-dir", str(in_d), "--work-dir", str(work_d)]).returncode, 0)
            ins = json.loads((work_d / "inspect.json").read_text(encoding="utf-8"))
            self.assertEqual(ins["recommended_channel"], "native_image_edit")
            self.assertTrue(ins["allow_text_only"])
            self.assertFalse(ins["vlm_ocr_detected"])

            spec = {"source_language": "en", "target_language": "en", "edits": [{"id": "c1", "action": "edit", "source_text": "CO2", "target_text": "CO₂"}]}
            (work_d / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
            self.assertEqual(_run_cli(["plan", "--input-dir", str(in_d), "--work-dir", str(work_d), "--spec", str(work_d / "spec.json")]).returncode, 0)
            plan_obj = json.loads((work_d / "plan.json").read_text(encoding="utf-8"))
            self.assertTrue(plan_obj["allow_text_only"])

            # Audit WITHOUT --observations and WITHOUT --text-only auto-activates allow_text_only!
            r_auto = _run_cli([
                "audit", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d),
                "--plan", str(work_d / "plan.json"), "--native-edit", str(work_d / "cand.png"),
            ])
            self.assertEqual(r_auto.returncode, 0, r_auto.stdout + r_auto.stderr)
            res_auto = json.loads((out_d / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res_auto["status"], "completed")
            self.assertFalse(res_auto["visual_verified"])
            self.assertIn("UNVERIFIABLE_BITMAP_OCR", res_auto["warnings"])

            # When VLM IS declared in resources.yaml, allow_text_only must be False
            (in_d / "environment" / "resources.yaml").write_text("image_editor:\n  native_edit: true\nvlm:\n  enabled: true\n", encoding="utf-8")
            ins_vlm = inspect_workspace(in_d)
            self.assertTrue(ins_vlm["vlm_ocr_detected"])
            self.assertFalse(ins_vlm["allow_text_only"])

            # Strict CO2 != CO₂ check
            ok_sub, reason_sub = scientific_text_equal("CO₂", "CO2")
            self.assertFalse(ok_sub)
            self.assertEqual(reason_sub, "sub_superscript_mismatch")
            lchk = verify_label_observations(plan_obj, [{"id": "c1", "observed_text": "CO2", "erased": False}])
            self.assertFalse(lchk["passed"])
            self.assertFalse(lchk["all_verified"])
            self.assertFalse(lchk["checks"][0]["verified"])
            self.assertEqual(lchk["checks"][0]["reason"], "sub_superscript_mismatch")

            # Catastrophic full-canvas redraw (grid_corr < 0.65) MUST be blocked with exit 2 + partial in BOTH audit-only and audit!
            orig2, bad2 = root / "orig2.png", root / "bad2.png"
            _make_full_redraw_pair(orig2, bad2)
            in2, work2, out2 = root / "in2", root / "work2", root / "out2"
            in2.mkdir()
            shutil.copy2(orig2, in2 / "original.png")
            r_ao = _run_cli(["audit-only", "--original", str(orig2), "--candidate", str(bad2), "--work-dir", str(work2)])
            self.assertEqual(r_ao.returncode, 2)
            ao_rep = json.loads((work2 / "audit_only_report.json").read_text(encoding="utf-8"))
            self.assertLess(ao_rep["grid_corr"], 0.65)
            self.assertTrue(ao_rep["catastrophic_redraw"])

            r_bad_aud = _run_cli([
                "audit", "--input-dir", str(in2), "--work-dir", str(work2), "--output-dir", str(out2),
                "--native-edit", str(bad2), "--text-only",
            ])
            self.assertEqual(r_bad_aud.returncode, 2)
            bad_res = json.loads((out2 / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(bad_res["status"], "partial")
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

"""Fault-injection, nested output_contract, spotless 3-file output, --text-only & --finalize-values tests."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.contract_io import deliver_outputs, verify_label_observations
from lib.image_audit import _write_png_stdlib
from lib.probe_and_plan import inspect_workspace


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_label_cf_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


class TestContractsAndFaultInjection(unittest.TestCase):
    def test_nested_contract_spotless_3_files_and_soft_warnings_completed(self):
        root = _mk_tmp("nested")
        try:
            out_dir, work_dir = root / "output", root / "work"
            cand = work_dir / "cand.png"
            _write_png_stdlib(cand, 64, 64, [(255, 255, 255)] * (64 * 64))

            plan = {
                "channel": "native_image_edit",
                "target_language": "en",
                "language_lock_reason": "locked_to_source_language",
                "edits": [{"id": "t1", "action": "edit", "scenario": "symbol_fidelity", "target_text": "Jsc (mA/cm²)"}],
                "warnings": [],
                "hard_errors": [],
            }
            struct_audit = {
                "passed": True,
                "grid_corr": 0.96,
                "grid_corr_threshold": 0.88,
                "color_cos": 0.99,
                "color_cos_threshold": 0.95,
                "aspect_ratio_drift": 0.012,
                "crops": [],
                "warnings": ["dimension_drift_within_5pct:minor"],
                "hard_errors": [],
            }
            labels = verify_label_observations(plan, [{"id": "t1", "observed_text": "Jsc (mA/cm²)", "erased": False}])
            self.assertTrue(labels["passed"])

            case_data = {
                "case_id": "PV-CONTRACT-09",
                "output_contract": {
                    "figure": {"type": "path", "required": True, "value": "figure.png"},
                    "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
                },
            }
            res = deliver_outputs(out_dir, work_dir, cand, case_data, plan, struct_audit, labels, [], [], ["--help"])
            self.assertEqual(res["case_id"], "PV-CONTRACT-09")
            self.assertEqual(res["status"], "completed")
            self.assertTrue(res["all_present"])
            self.assertEqual(res["figure"], "figure.png")
            self.assertEqual(res["labels_check"], "labels_check.json")
            self.assertEqual(sorted(p.name for p in out_dir.iterdir()), ["figure.png", "labels_check.json", "result.json"])
            self.assertTrue((work_dir / "report.md").is_file())
            self.assertTrue((work_dir / "reproduce.py").is_file())
            self.assertIn("dimension_drift_within_5pct:minor", res["warnings"])
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_missing_contract_file_sets_all_present_false_and_partial(self):
        root = _mk_tmp("missing")
        try:
            out_dir, work_dir = root / "output", root / "work"
            cand = work_dir / "cand.png"
            _write_png_stdlib(cand, 32, 32, [(255, 255, 255)] * (32 * 32))
            plan = {"channel": "native_image_edit", "target_language": "en", "edits": [], "warnings": [], "hard_errors": []}
            struct_audit = {"passed": True, "crops": [], "warnings": [], "hard_errors": []}
            labels = {"passed": True, "visual_verified": True, "total_labels": 1, "verified_count": 1, "failed_count": 0, "unverified_count": 0, "checks": [], "warnings": [], "hard_errors": []}
            case_data = {
                "case_id": "PV-MISSING-10",
                "output_contract": {"required_files": ["figure.png", "labels_check.json", "extra_missing.csv", "result.json"]},
            }
            res = deliver_outputs(out_dir, work_dir, cand, case_data, plan, struct_audit, labels, [], [], ["--help"])
            self.assertFalse(res["all_present"])
            self.assertIn("extra_missing.csv", res["deliverables"]["missing_files"])
            self.assertEqual(res["status"], "partial")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_fault_injection_flattened_subscript_and_repair_prompt(self):
        cli = PKG_ROOT / "scripts" / "label_refine_cli.py"
        root = _mk_tmp("sub")
        try:
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            _write_png_stdlib(in_dir / "original.png", 120, 80, [(255, 255, 255)] * (120 * 80))
            _write_png_stdlib(work_dir / "cand.png", 120, 80, [(255, 255, 255)] * (120 * 80))
            spec = {
                "source_language": "en",
                "target_language": "en",
                "edits": [{"id": "co2", "action": "edit", "source_text": "CO2", "target_text": "CO₂"}],
            }
            (work_dir / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
            (work_dir / "obs.json").write_text(json.dumps({"observations": [{"id": "co2", "observed_text": "CO2", "erased": False}]}), encoding="utf-8")
            subprocess.run([sys.executable, "-B", str(cli), "inspect", "--input-dir", str(in_dir), "--work-dir", str(work_dir)], capture_output=True, text=True, check=True)
            subprocess.run([sys.executable, "-B", str(cli), "plan", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--spec", str(work_dir / "spec.json")], capture_output=True, text=True, check=True)
            proc = subprocess.run(
                [sys.executable, "-B", str(cli), "audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(work_dir / "plan.json"), "--native-edit", str(work_dir / "cand.png"), "--observations", str(work_dir / "obs.json")],
                capture_output=True, text=True, check=False,
            )
            # Non-self-destructive finalization: valid figure.png stays completed/exit 0 while labels_check.json honestly flags sub_superscript_mismatch!
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")
            self.assertFalse(res["visual_verified"])
            self.assertTrue(any("sub_superscript_mismatch" in w for w in res["warnings"]))
            lchk = json.loads((out_dir / "labels_check.json").read_text(encoding="utf-8"))
            self.assertFalse(lchk["all_verified"])
            self.assertFalse(lchk["checks"][0]["verified"])
            self.assertEqual(lchk["checks"][0]["reason"], "sub_superscript_mismatch")

            rp = subprocess.run(
                [sys.executable, "-B", str(cli), "repair-prompt", "--plan", str(work_dir / "plan.json"), "--labels-check", str(out_dir / "labels_check.json"), "--round", "2", "--work-dir", str(work_dir)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(rp.returncode, 0)
            self.assertTrue((work_dir / "repair_prompt_r2.txt").is_file())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_inspect_loads_terms_csv_task_md_and_resources_yaml_always_exit_0(self):
        root = _mk_tmp("inspect")
        try:
            in_dir = root / "input"
            in_dir.mkdir()
            _write_png_stdlib(in_dir / "original.png", 160, 120, [(255, 255, 255)] * (160 * 120))
            (in_dir / "terms.csv").write_text("from,to\nPCE,光电转换效率\nVoc,开路电压\n", encoding="utf-8")
            (in_dir / "task.md").write_text("Translate all terms into Chinese.", encoding="utf-8")
            (in_dir / "environment").mkdir()
            (in_dir / "environment" / "resources.yaml").write_text("renderer:\n  enabled: true\n  dpi: 300\n", encoding="utf-8")
            info = inspect_workspace(in_dir)
            self.assertEqual(info["status"], "completed")
            self.assertEqual(info["terms_count"], 2)
            self.assertEqual(info["terms"]["Voc"], "开路电压")
            self.assertTrue(info["environment_resources"]["renderer"]["enabled"])
            self.assertIn("starter_spec", info)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

"""Fault-injection and output_contract tests for pv-label-refine."""

import sys

sys.dont_write_bytecode = True

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.contract_io import deliver_outputs, verify_label_observations
from lib.image_audit import _write_png_stdlib


class TestContractsAndFaultInjection(unittest.TestCase):
    def test_soft_warnings_keep_completed_status_and_dynamic_all_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "output"
            work_dir = root / "work"
            cand = work_dir / "cand.png"
            _write_png_stdlib(cand, 64, 64, [(255, 255, 255)] * (64 * 64))

            plan = {
                "channel": "native_image_edit",
                "target_language": "en",
                "language_lock_reason": "locked_to_source_language",
                "edits": [
                    {"id": "t1", "action": "edit", "scenario": "symbol_fidelity", "target_text": "Jsc (mA/cm²)"}
                ],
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
            labels = verify_label_observations(
                plan, [{"id": "t1", "observed_text": "Jsc (mA/cm²)", "erased": False}]
            )
            self.assertTrue(labels["passed"])
            self.assertEqual(labels["unverified_count"], 0)

            case_data = {
                "case_id": "PV-CONTRACT-09",
                "output_contract": {
                    "required_files": ["final_pv_fig.png", "labels_check.json", "result.json"]
                },
            }
            res = deliver_outputs(
                output_dir=out_dir,
                work_dir=work_dir,
                candidate_figure=cand,
                case_data=case_data,
                plan=plan,
                struct_audit=struct_audit,
                labels_check=labels,
                extra_warnings=[],
                extra_hard_errors=[],
                reproduce_args=["--help"],
            )
            self.assertEqual(res["case_id"], "PV-CONTRACT-09")
            self.assertEqual(res["status"], "completed")
            self.assertTrue(res["deliverables"]["all_present"])
            self.assertTrue((out_dir / "final_pv_fig.png").is_file())
            self.assertTrue((out_dir / "report.md").is_file())
            self.assertTrue((out_dir / "reproduce.py").is_file())
            self.assertIn("dimension_drift_within_5pct:minor", res["warnings"])

    def test_missing_contract_file_sets_all_present_false_and_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "output"
            work_dir = root / "work"
            cand = work_dir / "cand.png"
            _write_png_stdlib(cand, 32, 32, [(255, 255, 255)] * (32 * 32))
            plan = {"channel": "native_image_edit", "target_language": "en", "edits": [], "warnings": [], "hard_errors": []}
            struct_audit = {"passed": True, "crops": [], "warnings": [], "hard_errors": []}
            labels = {"passed": True, "total_labels": 1, "verified_count": 1, "failed_count": 0, "unverified_count": 0, "checks": [], "warnings": [], "hard_errors": []}
            case_data = {
                "case_id": "PV-MISSING-10",
                "output_contract": {
                    "required_files": ["refined.png", "labels_check.json", "extra_missing.csv", "result.json"]
                },
            }
            res = deliver_outputs(out_dir, work_dir, cand, case_data, plan, struct_audit, labels, [], [], ["--help"])
            self.assertFalse(res["deliverables"]["all_present"])
            self.assertIn("extra_missing.csv", res["deliverables"]["missing_files"])
            self.assertEqual(res["status"], "partial")

    def test_fault_injection_flattened_subscript_fails_cli_with_exit_2(self):
        cli = PKG_ROOT / "scripts" / "label_refine_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            _write_png_stdlib(in_dir / "original.png", 120, 80, [(255, 255, 255)] * (120 * 80))
            _write_png_stdlib(work_dir / "cand.png", 120, 80, [(255, 255, 255)] * (120 * 80))
            spec = {
                "source_language": "en",
                "target_language": "en",
                "edits": [{"id": "co2", "action": "edit", "source_text": "CO2", "target_text": "CO₂", "bbox": [10, 10, 50, 30]}],
            }
            (work_dir / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
            (work_dir / "obs.json").write_text(
                json.dumps({"observations": [{"id": "co2", "observed_text": "CO2", "erased": False}]}),
                encoding="utf-8",
            )
            subprocess.run([sys.executable, "-B", str(cli), "inspect", "--input-dir", str(in_dir), "--work-dir", str(work_dir)], capture_output=True, text=True, check=True)
            subprocess.run([sys.executable, "-B", str(cli), "plan", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--spec", str(work_dir / "spec.json")], capture_output=True, text=True, check=True)
            proc = subprocess.run(
                [
                    sys.executable, "-B", str(cli), "audit",
                    "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir),
                    "--plan", str(work_dir / "plan.json"), "--candidate", str(work_dir / "cand.png"),
                    "--observations", str(work_dir / "obs.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "partial")
            self.assertTrue(any("sub_superscript_mismatch" in e for e in res["hard_errors"]))

    def test_inspect_loads_terms_csv_and_resources_yaml(self):
        from lib.probe_and_plan import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            in_dir = Path(tmp)
            _write_png_stdlib(in_dir / "original.png", 160, 120, [(255, 255, 255)] * (160 * 120))
            (in_dir / "terms.csv").write_text("from,to\nPCE,光电转换效率\nVoc,开路电压\n", encoding="utf-8")
            (in_dir / "environment").mkdir()
            (in_dir / "environment" / "resources.yaml").write_text("renderer:\n  enabled: true\n  dpi: 300\n", encoding="utf-8")
            info = inspect_workspace(in_dir)
            self.assertEqual(info["status"], "completed")
            self.assertEqual(info["terms_count"], 2)
            self.assertEqual(info["terms"]["Voc"], "开路电压")
            self.assertTrue(info["environment_resources"]["renderer"]["enabled"])


if __name__ == "__main__":
    unittest.main()

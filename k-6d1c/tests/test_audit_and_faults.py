"""Fault-injection tests for tamper-resistant --no-hash-check audit, plot-test member sync, and allowed_files."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))


class TestAuditAndFaultInjection(unittest.TestCase):
    def _setup_case(self, root: Path, allowed_files=None):
        in_dir, work_dir, out_dir = root / "input", root / "work", root / "output"
        in_dir.mkdir()
        rows = [
            ["PV-001", "A", "20.0", "24.0", "1.18"],
            ["PV-002", "A", "20.2", "24.4", "1.19"],
            ["PV-003", "A", "19.9", "24.1", "1.17"],
            ["PV-004", "A", "20.1", "24.3", "1.18"],
            ["PV-005", "B", "19.5", "19.8", "1.09"],
            ["PV-006", "B", "19.3", "19.6", "1.08"],
            ["PV-007", "B", "19.6", "19.9", "1.10"],
            ["PV-008", "B", "19.4", "", "1.09"],  # missing pce_post (unpaired)
        ]
        with (in_dir / "data.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["device_id", "group", "pce_pre", "pce_post", "voc"])
            w.writerows(rows)

        cfg = {
            "title": "PV Audit Test",
            "id_col": "device_id",
            "numeric_cols": ["pce_pre", "pce_post", "voc"],
            "required_cols": ["group", "voc"],
            "primary_source": {"kind": "csv", "path": "data.csv"},
            "analyses": [
                {"id": "cmp1", "preset": "group_compare", "method": "welch_t", "value_col": "pce_post", "group_col": "group"},
                {"id": "pair1", "preset": "paired_compare", "method": "paired_t", "id_col": "device_id", "pre_col": "pce_pre", "post_col": "pce_post"},
            ],
            "plots": [
                {"id": "p_pair", "kind": "paired_slope", "analysis_id": "pair1", "pre_col": "pce_pre", "post_col": "pce_post", "filename": "pair.png"},
            ],
        }
        cfg_path = root / "study.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        contract = {"required_files": ["metrics.json", "report.md", "result.json"]}
        if allowed_files is not None:
            contract["allowed_files"] = allowed_files
        (in_dir / "case.json").write_text(json.dumps({"case_id": "PV-AUD-01", "output_contract": contract}), encoding="utf-8")
        return in_dir, work_dir, out_dir, cfg_path

    def test_no_hash_audit_catches_tampered_pvalue_ci_halfwidth_denominator_and_plot_members(self):
        cli = PKG_ROOT / "scripts" / "study_flow_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir, cfg_path = self._setup_case(root)

            r_run = subprocess.run(
                [sys.executable, "-B", str(cli), "run", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--config", str(cfg_path)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_run.returncode, 0, r_run.stdout + r_run.stderr)

            # Baseline audit with --no-hash-check passes
            r_ok = subprocess.run(
                [sys.executable, "-B", str(cli), "audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--config", str(cfg_path), "--no-hash-check"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)

            # Inject 4 distinct tampering faults simultaneously:
            # (1) tampered p_value, (2) wrong CI half-width, (3) denominator analytic_n mismatch, (4) plot includes unpaired PV-008
            m_path = out_dir / "metrics.json"
            metrics = json.loads(m_path.read_text(encoding="utf-8"))
            metrics["cohort_flow"]["analytic_n"] = 99
            metrics["analyses"]["primary"][0]["p_value"] = 0.42
            metrics["analyses"]["primary"][0]["ci_95"][1] += 2.5
            m_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

            pm_path = out_dir / "plots_manifest.json"
            pm = json.loads(pm_path.read_text(encoding="utf-8"))
            pm[0]["plotted_keys"].append("PV-008")
            pm[0]["plotted_n"] += 1
            pm_path.write_text(json.dumps(pm, indent=2), encoding="utf-8")

            r_bad = subprocess.run(
                [sys.executable, "-B", str(cli), "audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--config", str(cfg_path), "--no-hash-check"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_bad.returncode, 2)
            aud = json.loads((work_dir / "audit_report.json").read_text(encoding="utf-8"))
            errs = "\n".join(aud["hard_errors"])
            self.assertIn("cohort_denominator_mismatch", errs)
            self.assertIn("metric_tamper_or_drift", errs)
            self.assertIn("ci_halfwidth_mismatch", errs)
            self.assertIn("plot_test_member_mismatch", errs)

    def test_allowed_files_keeps_non_whitelisted_artifacts_in_work_dir(self):
        cli = PKG_ROOT / "scripts" / "study_flow_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir, cfg_path = self._setup_case(
                root, allowed_files=["metrics.json", "report.md", "result.json"]
            )
            r_run = subprocess.run(
                [sys.executable, "-B", str(cli), "run", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--config", str(cfg_path)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_run.returncode, 0, r_run.stdout + r_run.stderr)
            self.assertTrue((out_dir / "metrics.json").is_file())
            self.assertTrue((out_dir / "report.md").is_file())
            self.assertFalse((out_dir / "reproduce.py").exists())
            self.assertTrue((work_dir / "reproduce.py").is_file())
            self.assertFalse((out_dir / "plots").exists())
            self.assertTrue((work_dir / "plots" / "pair.png").is_file())


if __name__ == "__main__":
    unittest.main()

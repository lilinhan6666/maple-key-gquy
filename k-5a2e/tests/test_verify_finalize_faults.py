"""Fault-injection tests for pv-stat-audit verify (metric drift + SVG fingerprint tamper) and finalize atomic overlay."""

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


class TestVerifyAndFinalizeFaults(unittest.TestCase):
    def test_verify_catches_metric_drift_and_svg_fingerprint_tamper_and_finalize_overlay(self):
        cli = PKG_ROOT / "scripts" / "stat_audit_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            (in_dir / "data.csv").write_text(
                "device_id,grp,pce\n"
                "PV-01,A,24.2\nPV-02,A,24.5\nPV-03,A,24.8\nPV-04,A,24.4\n"
                "PV-05,B,19.4\nPV-06,B,19.7\nPV-07,B,19.9\nPV-08,B,19.6\n",
                encoding="utf-8",
            )
            plan = {
                "sources": {"d": {"path": "data.csv"}},
                "tests": [{"id": "t1", "table": "d", "method": "welch_t", "value_col": "pce", "group_col": "grp"}],
            }
            plan_p = root / "plan.json"
            plan_p.write_text(json.dumps(plan), encoding="utf-8")
            (in_dir / "case.json").write_text(
                json.dumps(
                    {
                        "case_id": "PV-FIN-01",
                        "output_contract": {
                            "required_files": ["metrics.json", "report.md", "result.json"],
                            "required_fields": ["case_id", "status", "custom_verdict"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            p_run = subprocess.run(
                [sys.executable, "-B", str(cli), "analyze", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(plan_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_run.returncode, 0, p_run.stdout + p_run.stderr)

            # Finalize missing required top-level field must fail with exit 2
            p_fin_bad = subprocess.run(
                [sys.executable, "-B", str(cli), "finalize", "--input-dir", str(in_dir), "--output-dir", str(out_dir)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_fin_bad.returncode, 2)

            # Finalize with custom_verdict overlaid passes cleanly
            custom_p = work_dir / "custom.json"
            custom_p.write_text(json.dumps({"custom_verdict": "statistically_higher_380K"}), encoding="utf-8")
            # Re-run analyze to reset hard_errors then finalize
            subprocess.run([sys.executable, "-B", str(cli), "analyze", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(plan_p)], capture_output=True, check=True)
            p_fin_ok = subprocess.run(
                [sys.executable, "-B", str(cli), "finalize", "--input-dir", str(in_dir), "--output-dir", str(out_dir), "--custom-fields", str(custom_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_fin_ok.returncode, 0, p_fin_ok.stdout + p_fin_ok.stderr)
            final_obj = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(final_obj["custom_verdict"], "statistically_higher_380K")

            # Tamper metrics.json AND diagnostics/t1.svg data-fingerprint -> verify catches both!
            m_p = out_dir / "metrics.json"
            m_obj = json.loads(m_p.read_text(encoding="utf-8"))
            m_obj["results"][0]["p_value"] = 0.88
            m_p.write_text(json.dumps(m_obj), encoding="utf-8")

            svg_p = out_dir / "diagnostics" / "t1.svg"
            svg_p.write_text(svg_p.read_text(encoding="utf-8").replace('data-fingerprint="', 'data-fingerprint="DEAD'), encoding="utf-8")

            p_ver = subprocess.run(
                [sys.executable, "-B", str(cli), "verify", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(plan_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_ver.returncode, 2)
            vobj = json.loads((work_dir / "verify_report.json").read_text(encoding="utf-8"))
            errs = "\n".join(vobj["hard_errors"])
            self.assertIn("metric_drift", errs)
            self.assertIn("svg_fingerprint_mismatch", errs)


if __name__ == "__main__":
    unittest.main()

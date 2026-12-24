"""Fault-injection tests for independent reopen auditor (tampered N/mean, border clip, SVG text, forced partial)."""

import sys

sys.dont_write_bytecode = True

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))


class TestReopenAuditAndFaults(unittest.TestCase):
    def test_reopen_audit_catches_tampered_mean_border_clip_and_forces_partial(self):
        cli = PKG_ROOT / "scripts" / "pub_figure_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            (in_dir / "pv.csv").write_text(
                "device_id,grp,pce\n"
                "PV-1,380K,24.4\nPV-2,380K,24.6\nPV-3,380K,24.8\nPV-4,380K,24.5\n"
                "PV-5,300K,19.4\nPV-6,300K,19.6\nPV-7,300K,19.8\nPV-8,300K,19.5\n",
                encoding="utf-8",
            )
            spec = {
                "source": {"path": "pv.csv"},
                "filename_stem": "fig_audit",
                "journal_column": "single",
                "dpi": 300,
                "panels": [
                    {"id": "p_bar", "kind": "bar", "group_col": "grp", "value_col": "pce", "significance": True, "title": "PCE"}
                ],
            }
            spec_p = root / "spec.json"
            spec_p.write_text(json.dumps(spec), encoding="utf-8")

            r_ren = subprocess.run(
                [sys.executable, "-B", str(cli), "render", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_ren.returncode, 0, r_ren.stdout + r_ren.stderr)

            # Baseline reopen audit passes
            r_ok = subprocess.run(
                [sys.executable, "-B", str(cli), "audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)

            # Fault injection: tamper figure_manifest mean AND draw ink on top-edge 2px border of PNG
            man_p = out_dir / "figure_manifest.json"
            man = json.loads(man_p.read_text(encoding="utf-8"))
            man["panels"][0]["group_stats"]["380K"]["mean"] = 12.345
            man_p.write_text(json.dumps(man, indent=2), encoding="utf-8")

            if Image is not None:
                png_p = out_dir / "fig_audit.png"
                with Image.open(png_p) as im:
                    rgb = im.convert("RGB")
                    rgb.putpixel((50, 0), (0, 0, 0))
                    rgb.save(png_p, format="PNG")

            r_bad = subprocess.run(
                [sys.executable, "-B", str(cli), "audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_bad.returncode, 2)
            aud = json.loads((work_dir / "audit_report.json").read_text(encoding="utf-8"))
            errs = "\n".join(aud["hard_errors"])
            self.assertIn("panel_group_mean_mismatch", errs)
            if Image is not None:
                self.assertIn("reopen_png_border_clipping", errs)

            # Confirm result.json was forcibly updated to status="partial"
            res_after = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res_after["status"], "partial")

    def test_gt8_categories_rotation_and_allowed_files_isolation(self):
        cli = PKG_ROOT / "scripts" / "pub_figure_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            lines = ["device_id,batch,pce"]
            for b in range(1, 11):
                for r in range(3):
                    lines.append(f"PV-{b:02d}{r},Batch_{b:02d},{20.0 + b * 0.3 + r * 0.1:.2f}")
            (in_dir / "many.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            (in_dir / "case.json").write_text(
                json.dumps(
                    {
                        "case_id": "PV-GT8",
                        "output_contract": {
                            "required_files": ["fig_gt8.svg", "fig_gt8.pdf", "fig_gt8.png", "result.json"],
                            "allowed_files": ["fig_gt8.svg", "fig_gt8.pdf", "fig_gt8.png", "result.json"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            spec = {
                "source": {"path": "many.csv"},
                "filename_stem": "fig_gt8",
                "journal_column": "double",
                "dpi": 300,
                "panels": [{"id": "p_many", "kind": "bar", "group_col": "batch", "value_col": "pce", "title": "10 Batches PCE"}],
            }
            spec_p = root / "spec.json"
            spec_p.write_text(json.dumps(spec), encoding="utf-8")
            r = subprocess.run(
                [sys.executable, "-B", str(cli), "render", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse((out_dir / "reproduce.py").exists())
            self.assertTrue((work_dir / "reproduce.py").is_file())
            r_aud = subprocess.run(
                [sys.executable, "-B", str(cli), "audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_aud.returncode, 0, r_aud.stdout + r_aud.stderr)


if __name__ == "__main__":
    unittest.main()

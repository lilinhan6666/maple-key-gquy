"""Fault-injection and contract tests for pv-series-unify (broken <use>, off-palette, counts, labels, nested paths)."""

import sys

sys.dont_write_bytecode = True

import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.svg_engine import normalize_assets_map, normalize_style_config
from lib.verify_and_report import audit_single_svg, verify_and_deliver_series


class TestVerifyAndFaults(unittest.TestCase):
    def setUp(self):
        self.style = normalize_style_config({"palette": ["#1B4F72", "#2E86AB", "#E07A5F", "#FFFFFF", "#1E293B"]})

    def test_broken_use_and_off_palette_and_lost_label_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_svg = Path(tmp) / "bad.svg"
            bad_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200">'
                '<rect x="0" y="0" width="300" height="200" fill="#FF00FF"/>'
                '<use href="#missing_symbol_id" x="10" y="10"/>'
                '<text x="20" y="40" fill="#1E293B">Some Other Text</text>'
                "</svg>",
                encoding="utf-8",
            )
            audit = audit_single_svg(bad_svg, self.style, ["PCE (%)"], {}, {})
            self.assertFalse(audit["passed"])
            self.assertTrue(any("broken_use_ref" in e for e in audit["hard_errors"]))
            self.assertTrue(any("off_palette_color" in e for e in audit["hard_errors"]))
            self.assertTrue(any("lost_scientific_labels" in e for e in audit["hard_errors"]))

    def test_required_counts_mismatch_and_unfilled_figure_trigger_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir, work_dir = root / "output", root / "work"
            out_dir.mkdir()
            fig = out_dir / "fig1.svg"
            fig.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="120">'
                '<defs><symbol id="sym_heater" viewBox="0 0 10 10"><rect width="10" height="10" fill="#1B4F72"/></symbol></defs>'
                '<rect width="200" height="120" fill="#FFFFFF"/>'
                '<use href="#sym_heater" x="10" y="10"/>'
                '<text x="30" y="60" fill="#1E293B">PV-007</text></svg>',
                encoding="utf-8",
            )
            assets = normalize_assets_map({"assets": {"heater": {"keywords": ["Annealing"]}}, "required_counts": {"heater": 3}}, root)
            res = verify_and_deliver_series(
                output_dir=out_dir,
                work_dir=work_dir,
                case_data={"case_id": "PV-S-FAULT", "output_contract": {"required_files": ["fig1.svg", "fig2.svg", "result.json"]}},
                style=self.style,
                assets_registry=assets,
                applied_records=[{"target_rel": "fig1.svg", "channel": "path_a_unify"}],
                missing_unfilled=["fig2.svg"],
                required_labels_by_fig={"fig1.svg": ["PV-007"]},
                extra_warnings=[],
                reproduce_args=["--help"],
            )
            self.assertEqual(res["status"], "partial")
            self.assertFalse(res["deliverables"]["all_present"])
            self.assertTrue(any("unfilled_required_figure" in e for e in res["hard_errors"]))
            self.assertTrue(any("asset_required_count_mismatch" in e for e in res["hard_errors"]))

    def test_soft_warnings_do_not_downgrade_nested_figures_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir, work_dir = root / "output", root / "work"
            (out_dir / "figures").mkdir(parents=True)
            fig = out_dir / "figures" / "fig1.svg"
            fig.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="120">'
                '<rect width="200" height="120" fill="#FFFFFF"/>'
                '<text x="20" y="40" fill="#1E293B">PCE = 24.6%</text>'
                '<text x="22" y="42" fill="#1E293B">PV-007</text></svg>',
                encoding="utf-8",
            )
            assets = normalize_assets_map({}, root)
            res = verify_and_deliver_series(
                output_dir=out_dir,
                work_dir=work_dir,
                case_data={
                    "case_id": "PV-NESTED-OK",
                    "output_contract": {
                        "required_files": ["figures/fig1.svg", "result.json"],
                        "allowed_files": ["figures/fig1.svg", "result.json"],
                    },
                },
                style=self.style,
                assets_registry=assets,
                applied_records=[{"target_rel": "figures/fig1.svg", "channel": "path_a_unify"}],
                missing_unfilled=[],
                required_labels_by_fig={"figures/fig1.svg": ["PCE = 24.6%"]},
                extra_warnings=["optional_png_renderer_unavailable"],
                reproduce_args=["--help"],
            )
            self.assertEqual(res["status"], "completed")
            self.assertTrue(res["deliverables"]["all_present"])
            self.assertIn("optional_png_renderer_unavailable", res["warnings"])
            self.assertTrue(any("soft_tight_text_spacing" in w for w in res["warnings"]))
            # allowed_files kept report.md & locked_style.json inside work_dir
            self.assertFalse((out_dir / "report.md").exists())
            self.assertTrue((work_dir / "report.md").is_file())

    def test_cli_exits_2_on_unfilled_path_c_and_tampered_inherit(self):
        import json
        import subprocess

        cli = PKG_ROOT / "scripts" / "series_unify_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            (in_dir / "fig1.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><text x="10" y="30">PV-007</text></svg>', encoding="utf-8")
            (in_dir / "case.json").write_text(
                json.dumps({"case_id": "CLI-MISS", "output_contract": {"required_files": ["fig1.svg", "fig_missing.svg", "result.json"]}}),
                encoding="utf-8",
            )
            subprocess.run([sys.executable, "-B", str(cli), "inspect", "--input-dir", str(in_dir), "--work-dir", str(work_dir)], capture_output=True, check=True)
            subprocess.run([sys.executable, "-B", str(cli), "draft", "--input-dir", str(in_dir), "--work-dir", str(work_dir)], capture_output=True, check=True)
            p_apply = subprocess.run(
                [sys.executable, "-B", str(cli), "apply", "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(work_dir / "plan.json")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_apply.returncode, 2)

            # Tamper locked style and test --inherit-from exits 2
            bad_lock_dir = root / "bad_lock"
            bad_lock_dir.mkdir()
            bad_style = dict(self.style)
            bad_style["stroke_width"] = 99.0
            (bad_lock_dir / "locked_style.json").write_text(json.dumps(bad_style), encoding="utf-8")
            p_inh = subprocess.run(
                [sys.executable, "-B", str(cli), "draft", "--input-dir", str(in_dir), "--work-dir", str(root / "w2"), "--inherit-from", str(bad_lock_dir)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_inh.returncode, 2)


if __name__ == "__main__":
    unittest.main()

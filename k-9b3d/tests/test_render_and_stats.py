"""Unit tests for all 9 chart types, assumption-based significance vs n<3 not-run, and layout.json override."""

import sys

sys.dont_write_bytecode = True

import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.pub_renderer import render_publication_figure, run_assumption_driven_significance


class TestRenderAndSignificance(unittest.TestCase):
    def _sample_rows(self):
        rows = []
        for i, (g, base, enc, dt) in enumerate(
            [
                ("300K", 19.3, "no", "2026-03-01"),
                ("300K", 19.5, "no", "2026-03-02"),
                ("300K", 19.7, "no", "2026-03-03"),
                ("300K", 19.4, "no", "2026-03-04"),
                ("350K", 21.8, "yes", "2026-03-01"),
                ("350K", 22.1, "yes", "2026-03-02"),
                ("350K", 22.3, "yes", "2026-03-03"),
                ("350K", 21.9, "yes", "2026-03-04"),
                ("380K", 24.4, "yes", "2026-03-01"),
                ("380K", 24.6, "yes", "2026-03-02"),
                ("380K", 24.9, "yes", "2026-03-03"),
                ("380K", 24.5, "yes", "2026-03-04"),
            ],
            start=1,
        ):
            rows.append(
                {
                    "device_id": f"PV-{i:03d}",
                    "grp": g,
                    "enc": enc,
                    "dt": dt,
                    "pre": str(round(base - 2.0, 2)),
                    "post": str(base),
                    "voc": str(round(1.0 + 0.015 * i, 3)),
                    "pce": str(base),
                }
            )
        return rows

    def test_significance_n_lt_3_and_zero_variance_return_not_run(self):
        small = run_assumption_driven_significance({"A": [24.1, 24.2], "B": [19.1, 19.2, 19.3]}, ["A", "B"])
        self.assertEqual(small["test"], "not run")
        self.assertEqual(small["reason"], "min_group_n_lt_3")

        zv = run_assumption_driven_significance({"A": [20.0, 20.0, 20.0], "B": [20.0, 20.0, 20.0]}, ["A", "B"])
        self.assertEqual(zv["test"], "not run")
        self.assertEqual(zv["reason"], "zero_variance")

        ok = run_assumption_driven_significance(
            {"A": [24.1, 24.4, 24.6, 24.5], "B": [21.8, 22.0, 22.2, 22.1], "C": [19.2, 19.5, 19.7, 19.4]},
            ["A", "B", "C"],
        )
        self.assertIn("ANOVA", ok["test"])
        self.assertEqual(len(ok["pairs"]), 3)

    def test_all_9_chart_types_and_layout_override_zero_warnings(self):
        rows = self._sample_rows()
        all_9_panels = [
            {"id": "p1", "kind": "bar", "group_col": "grp", "value_col": "pce", "significance": True, "title": "Bar"},
            {"id": "p2", "kind": "box", "group_col": "grp", "value_col": "pce", "significance": True, "title": "Box"},
            {"id": "p3", "kind": "violin", "group_col": "grp", "value_col": "pce", "title": "Violin"},
            {"id": "p4", "kind": "histogram", "value_col": "pce", "title": "Hist"},
            {"id": "p5", "kind": "scatter", "x": "voc", "y": "pce", "title": "Scatter"},
            {"id": "p6", "kind": "line", "x": "dt", "y": "pce", "series_col": "enc", "title": "Line"},
            {"id": "p7", "kind": "paired", "pre_col": "pre", "post_col": "post", "title": "Paired"},
            {"id": "p8", "kind": "stacked_bar", "group_col": "grp", "stack_col": "enc", "value_col": "pce", "title": "Stacked"},
            {"id": "p9", "kind": "heatmap", "row_col": "grp", "col_col": "enc", "value_col": "pce", "title": "Heatmap"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Render in two multi-panel batches to verify all 9 chart types cleanly with zero warnings & zero border clipping
            for b_idx, batch in enumerate((all_9_panels[:4], all_9_panels[4:8], all_9_panels[8:])):
                out_d = root / f"out_{b_idx}"
                spec = {"filename_stem": f"fig_{b_idx}", "journal_column": "double" if len(batch) > 1 else "single", "dpi": 300, "panels": batch}
                info = render_publication_figure(rows, spec, out_d, root / "work")
                self.assertEqual(info["matplotlib_warnings"], [], info["matplotlib_warnings"])
                self.assertTrue(info["border_clipping"]["passed"], info["border_clipping"])
                self.assertTrue((out_d / f"fig_{b_idx}.svg").is_file())
                self.assertTrue((out_d / f"fig_{b_idx}.pdf").is_file())
                self.assertTrue((out_d / f"fig_{b_idx}.png").is_file())

            # Test special root-coordinate layout.json branch
            out_lay = root / "out_layout"
            layout_cfg = {"panels": [{"rect": [0.12, 0.16, 0.36, 0.72]}, {"rect": [0.58, 0.16, 0.36, 0.72]}]}
            info_l = render_publication_figure(
                rows,
                {"filename_stem": "fig_layout", "width_in": 7.0, "height_in": 3.4, "dpi": 300, "panels": all_9_panels[:2]},
                out_lay,
                root / "work",
                layout_override=layout_cfg,
            )
            self.assertTrue(info_l["used_layout_override"])
            self.assertEqual(info_l["panels"][0]["layout_rect"], [0.12, 0.16, 0.36, 0.72])
            self.assertEqual(info_l["matplotlib_warnings"], [])


if __name__ == "__main__":
    unittest.main()

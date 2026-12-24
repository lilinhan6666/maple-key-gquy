"""Unit tests for WCAG >=4.5:1 contrast, 2D non-intrusive deco avoidance, 4:3<->16:9 scaling, AR<=2%, and 4x1pt nudge."""

import sys

sys.dont_write_bytecode = True

import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.dual_mode_builder import bounded_font_size_nudge, check_anti_triple_parrot
from lib.template_geometry import (
    avoid_decorative_zones_2d,
    choose_wcag_ink,
    decode_pct_path,
    fit_image_within_box_strict_ar,
    scale_box_4_3_to_16_9,
)


class TestGeometryWcagAndNudge(unittest.TestCase):
    def test_pct_decode_wcag_contrast_and_ar_tolerance(self):
        self.assertEqual(decode_pct_path("ppt/media/%E5%85%89%E4%BC%8F%20chart.png"), "ppt/media/光伏 chart.png")

        for bg in ((255, 255, 255), (15, 23, 42), (241, 245, 249), (30, 41, 59), (22, 78, 99)):
            _, ratio = choose_wcag_ink(bg)
            self.assertGreaterEqual(ratio, 4.5, f"Failed WCAG for bg={bg}")

        w, h, err = fit_image_within_box_strict_ar(1200, 500, 10.0, 3.0)
        self.assertLessEqual(err, 0.02)
        self.assertLessEqual(w, 10.001)
        self.assertLessEqual(h, 3.001)

    def test_2d_non_intrusive_deco_avoidance_and_4_3_scaling(self):
        deco = [(12.0, 0.1, 1.2, 0.5)]  # Top-right logo badge
        # Untouched body box does NOT intersect corner badge -> must stay 100% unchanged!
        clean_box = (0.65, 1.5, 11.5, 4.8)
        b_out, moved_clean = avoid_decorative_zones_2d(clean_box, deco, 13.333, 7.5)
        self.assertFalse(moved_clean)
        self.assertEqual(b_out, clean_box)

        # Intersecting title box -> minimally nudged without flattening body!
        hit_box = (0.65, 0.2, 12.0, 0.6)
        b_nudged, moved_hit = avoid_decorative_zones_2d(hit_box, deco, 13.333, 7.5)
        self.assertTrue(moved_hit)
        self.assertGreaterEqual(b_nudged[1], 0.7)

        # 4:3 -> 16:9 preserve_aspect keeps exact image aspect ratio
        scaled = scale_box_4_3_to_16_9((1.0, 2.0, 4.0, 3.0), 10.0, 7.5, 13.333, 7.5, preserve_aspect=True)
        self.assertAlmostEqual(scaled[2] / scaled[3], 4.0 / 3.0, places=4)

    def test_clean_slide_never_shrinks_and_bounded_4x1pt_nudge_respects_floor(self):
        # Short clean text -> 0 nudge steps!
        pt_ok, steps_ok = bounded_font_size_nudge("PV-007 PCE = 24.6%", 10.0, 1.0, 16.0, role="body")
        self.assertEqual((pt_ok, steps_ok), (16.0, 0))

        # Overflowing dense text -> bounded at max 4 steps of 1pt, respecting floor 12pt!
        long_txt = "Perovskite thin film characterization results for PV-007. " * 25
        pt_nudge, steps_nudge = bounded_font_size_nudge(long_txt, 4.0, 1.2, 15.0, role="body")
        self.assertLessEqual(steps_nudge, 4)
        self.assertGreaterEqual(pt_nudge, 12.0)

        # Anti-triple-parrot detector catches mechanical repetition
        ok_rep, score = check_anti_triple_parrot(
            "380 K annealing improves PV-007 PCE to 24.6%",
            ["380 K annealing improves PV-007 PCE to 24.6%"],
            "380 K annealing improves PV-007 PCE to 24.6%",
        )
        self.assertFalse(ok_rep)
        self.assertGreaterEqual(score, 0.72)


if __name__ == "__main__":
    unittest.main()

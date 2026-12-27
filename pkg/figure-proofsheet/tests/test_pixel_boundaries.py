"""Pixel thresholds on independently drawn clinical figure fragments."""
import random
import sys
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _pixels import native_review


class PixelBoundaries(unittest.TestCase):
    def setUp(self):
        self.source = Image.new("RGB", (360, 200), "white")
        draw = ImageDraw.Draw(self.source)
        for x in range(18, 320, 40):
            draw.rectangle((x, 134, x+20, 185-x//10), fill="#145e88")
        self.edit = {"key": "dose", "action": "replace", "box": [14, 10, 64, 44]}

    def check_pixels(self, points, strict=False, delta=255, extra=()):
        revision = self.source.copy()
        revision.paste("#903e36", (19, 19, 43, 27))
        for point in points:
            revision.putpixel(point, (255-delta, 255, 255))
        _, stats = native_review(self.source, revision, [self.edit, *extra], strict_exterior=strict)
        self.assertIs(stats["strict_exterior"], strict)
        return {d["code"] for d in stats["blocking_defects"]}, stats

    def test_strict_eight_connected_area_and_channel_threshold(self):
        diagonal = [(105+i, 52+i) for i in range(16)]
        self.assertFalse(self.check_pixels(diagonal, True, 12)[0])
        self.assertFalse(self.check_pixels(diagonal[:-1], True, 13)[0])
        self.assertEqual(self.check_pixels(diagonal, True, 13)[0], {"OUTSIDE_EDIT_DRIFT"})

    def test_dilated_components_count_neither_padding_nor_enclosed_islands(self):
        ring = [(100+x, 52+y) for x in range(0, 19, 3) for y in range(0, 16, 3)
                if x in (0, 18) or y in (0, 15)]
        # Two isolated interior pixels lie inside the perimeter's bounding box.
        inner = [(106, 58), (109, 61)]
        self.assertEqual(len(ring), 22)
        self.assertFalse(self.check_pixels(ring + inner + [(101, 52)])[0])
        complete = ring + [(101, 52), (102, 52)]
        self.assertFalse(self.check_pixels(complete, delta=45)[0])
        codes, report = self.check_pixels(complete, delta=46)
        self.assertEqual(codes, {"OUTSIDE_EDIT_DRIFT"})
        self.assertIn("24 changed pixels", report["blocking_defects"][0]["detail"])

    def test_two_pixel_margin_and_unlocated_edits_only(self):
        for strict in (False, True):
            self.assertFalse(self.check_pixels([(x, 45) for x in range(20, 50)], strict)[0])
            outside = [(x, 46) for x in range(20, 50)]
            absent = {"key": "absent", "action": "keep", "not_in_figure": True, "unlocated": True}
            self.assertIn("OUTSIDE_EDIT_DRIFT", self.check_pixels(outside, strict, extra=[absent])[0])
            free = {"key": "caption", "action": "replace", "unlocated": True}
            codes, stats = self.check_pixels(outside, strict, extra=[free])
            self.assertFalse(codes)
            self.assertTrue(any("OUTSIDE_EDIT_DRIFT" in warning for warning in stats["warnings"]))

    def test_retained_label_floor_and_area_fraction(self):
        for strict, width, height, limit in ((True, 30, 20, 4), (False, 30, 20, 12),
                                              (True, 120, 50, 30), (False, 120, 50, 30)):
            keep = {"key": "assay", "action": "keep", "box": [80, 48, 80+width, 48+height]}
            points = [(85+i%10, 50+5*(i//10)) for i in range(limit)]
            self.assertFalse(self.check_pixels(points[:-1], strict, extra=[keep])[0])
            self.assertEqual(self.check_pixels(points, strict, extra=[keep])[0], {"RETAINED_LABEL_MUTATED"})

    def test_residual_requires_four_pixels_and_eight_percent_on_edited_paper(self):
        erase = {"key": "threshold", "action": "erase", "box": [78, 40, 170, 96]}
        self.source.paste("#185f82", (100, 50, 110, 55))
        for count, delta, expected in ((3, 19, False), (4, 18, False), (4, 19, True)):
            revised = self.source.copy()
            revised.paste((235, 239, 243), (74, 36, 174, 100))
            revised.paste((235-delta, 239, 243), (100, 50, 100+count, 51))
            stats = native_review(self.source, revised, [erase])[1]
            self.assertEqual(any(d["code"] == "RESIDUAL_ERASE_INK" for d in stats["defects"]), expected)
        self.source.putpixel((110, 54), (42, 70, 101))
        self.assertFalse(native_review(self.source, revised, [erase])[1]["defects"])

    def test_diagonal_crossing_is_separated_from_internal_lettering(self):
        erase = {"key": "threshold", "action": "erase", "box": [80, 40, 130, 90]}
        ImageDraw.Draw(self.source).line([(70, 30), (145, 105)], fill="#178553")
        clean = self.source.copy()
        self.source.paste("#185f82", (90, 68, 98, 72))
        self.assertFalse(native_review(self.source, clean, [erase])[1]["defects"])
        clean.paste("white", tuple(erase["box"]))
        defects = native_review(self.source, clean, [erase])[1]["blocking_defects"]
        self.assertEqual([d["code"] for d in defects], ["ERASE_CUT_LINE"])

    def test_portrait_grid_and_exact_banner_boundary(self):
        for size, grid, banner in (((179, 100), [64, 64], False), ((180, 100), [96, 53], True),
                                   ((100, 180), [53, 96], False), ((120, 960), [16, 96], False)):
            panel = Image.new("RGB", size, "white")
            stats = native_review(panel, panel, [])[1]
            self.assertEqual(stats["grid_size"], grid)
            self.assertIs(stats["wide_banner"], banner)

    def test_flat_exterior_requires_bounded_noise_before_tone_correction(self):
        paper = (197, 200, 210)
        source = Image.new("RGB", (400, 180), paper)
        ImageDraw.Draw(source).text((34, 23), "IL-6", fill=(80, 53, 61))
        shifted = Image.new("RGB", source.size, paper)
        ImageDraw.Draw(shifted).text((36, 24), "IL-8", fill=(80, 53, 61))
        rng = random.Random(3889)
        data = bytes(v+(20, 16, 12)[i%3]+rng.randint(-18, 18) for i, v in enumerate(shifted.tobytes()))
        noisy = Image.frombytes("RGB", source.size, data)
        rows = [{"key": "marker", "action": "replace", "box": [20, 15, 156, 65]}]
        stats = native_review(source, noisy, rows)[1]
        self.assertEqual(stats["grid_tone_rgb"], [-20, -16, -12])
        self.assertFalse(stats["defects"])
        self.assertGreaterEqual(stats["grid_corr"], .65)
        noisy.paste((236, 235, 241), (202, 70, 258, 112))
        with self.assertRaisesRegex(ValueError, "correlation below 0.65"):
            native_review(source, noisy, rows)

    def test_sparse_figure_with_noisy_tinted_gray_paper(self):
        paper = (197, 200, 210)
        labels = [{"key": "marker", "action": "replace", "box": [10, 10, 130, 44]},
                  {"key": "reference", "action": "keep", "box": [140, 20, 227, 52]},
                  {"key": "assay", "action": "erase", "box": [24, 54, 86, 80]}]

        def panel(marker, show_assay):
            image = Image.new("RGB", (240, 180), paper)
            draw = ImageDraw.Draw(image)
            draw.text((23, 19), marker, fill=(72, 80, 92))
            draw.text((147, 27), "ELISA", fill=(72, 80, 92))
            if show_assay:
                draw.text((36, 60), "Assay", fill=(72, 80, 92))
            return image

        source = panel("IL-6", True)
        for offset, bias in (((2, 2), (20, 16, 12)), ((-2, 1), (-19, -20, -14)), ((1, -2), (-20, 16, 12))):
            shifted = Image.new("RGB", source.size, paper)
            shifted.paste(panel("IL-8", False), offset)
            rng = random.Random(3889)
            data = bytes(v+bias[i%3]+rng.randint(-18, 18) for i, v in enumerate(shifted.tobytes()))
            noisy = Image.frombytes("RGB", shifted.size, data)
            stats = native_review(source, noisy, labels)[1]
            self.assertEqual(stats["blocking_defects"], [])
            self.assertGreaterEqual(stats["grid_corr"], .65)
            self.assertIn(stats["grid_shift"], [[0, 0], [-offset[0], -offset[1]]])
            self.assertEqual(noisy.tobytes(), data)


if __name__ == "__main__":
    unittest.main()

import sys
sys.dont_write_bytecode = True

import unittest
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    Image = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _pixels import cluster_return, native_review, reviewed_return


def exposed(image, delta):
    return image.point([max(0, min(255, n + offset)) for offset in delta for n in range(256)])


def banner():
    background = (225, 210, 200)
    original = Image.new("RGB", (960, 160), background)
    pen = ImageDraw.Draw(original)
    pen.line([(29, 112), (280, 91), (350, 145), (520, 83), (843, 112)], (80, 118, 115), 2)
    pen.line([(30, 110), (30, 150), (850, 150)], (50, 60, 50), 1)
    pen.ellipse((650, 35, 730, 95), outline=(47, 71, 98), width=2)
    edited = original.copy()
    for x in (53, 345, 786):
        for canvas, symbol in ((original, "CO2"), (edited, "CO₂")):
            ImageDraw.Draw(canvas).text((x, 26), symbol, fill=(70, 70, 60))
        # An asymmetric stroke makes the fixture independent of font coverage.
        edited.paste((53, 77, 77), (x+18, 37, x+22, 40))
    return original, edited


@unittest.skipIf(Image is None, "Pillow is needed for raster comparison")
class RegisterModelReturn(unittest.TestCase):
    def test_zero_box_banner_registration_precedes_structure_and_has_no_seams(self):
        original, edited = banner()
        before = original.tobytes()
        rows = [{"action": "replace", "key": "formula", "unlocated": True, "box": [0, 0, *edited.size]}]
        for dx, dy, bias in [(1, 1, (-6, -3, 4)), (-2, 1, (5, -5, 7)), (3, -3, (-8, 8, 9)),
                             (-4, 4, (-17, -16, 13))]:
            with self.subTest(dx=dx, dy=dy):
                model = Image.new("RGB", edited.size, "black")
                model.paste(exposed(edited, bias), (dx, dy))
                raw = model.tobytes()
                result, info, stats = reviewed_return(original, model, rows, "formula_fix")
                self.assertEqual(info["shift"], [-dx, -dy])
                self.assertEqual((info["padding_px"], info["feather_px"]), (10, 3))
                self.assertTrue(info["applied"])
                self.assertGreater(stats["grid_corr"], .95)
                self.assertIsNone(ImageChops.difference(edited, result).getbbox())
                self.assertEqual((original.tobytes(), model.tobytes()), (before, raw))

    def test_separate_border_rings_match_different_local_exposures(self):
        old = Image.new("RGB", (300, 120), (210, 205, 202))
        edited = old.copy()
        edited.paste((41, 47, 62), (22, 45, 84, 60))
        edited.paste((62, 74, 51), (211, 40, 255, 68))
        candidate = edited.copy()
        for box, bias in [((0, 0, 150, 120), (4, 8, -6)), ((150, 0, 300, 120), (-6, -7, 4))]:
            candidate.paste(exposed(edited.crop(box), bias), box)
        result, info = cluster_return(old, candidate, "targeted_typo")
        self.assertCountEqual(info["tone_offsets_rgb"], [[-4, -8, 6], [6, 7, -4]])
        self.assertEqual(result.tobytes(), edited.tobytes())

    def test_broad_and_translation_returns_keep_all_resized_pixels(self):
        source = Image.new("RGB", (320, 160), "white")
        model = Image.new("RGB", (640, 320), "#f9f7f8")
        for width, scenario, reason in [(30, "glossary_translate", "glossary_translate"),
                                        (380, "targeted_typo", "widespread_changes")]:
            model.paste("navy", (0, 0, width, 320))
            result, info = cluster_return(source, model, scenario)
            self.assertFalse(info["applied"])
            self.assertEqual(info["reason"], reason)
            self.assertEqual(result.size, source.size)
            expected = model.resize(source.size, getattr(Image, "Resampling", Image).BILINEAR)
            self.assertEqual(result.tobytes(), expected.tobytes())

    def test_hard_structure_and_aspect_limits_still_apply(self):
        original, _ = banner()
        redrawn = original.copy()
        redrawn.paste("navy", (50, 77, 850, 119))
        with self.assertRaisesRegex(ValueError, "correlation below 0.65"):
            reviewed_return(original, redrawn, [], "targeted_typo")
        with self.assertRaisesRegex(ValueError, "Aspect ratio"):
            reviewed_return(original, original.resize((800, 160)), [], "formula_fix")

    def test_exact_clean_return_is_never_feathered_and_ink_is_advisory(self):
        original, edited = banner()
        rows = [{"key": "threshold", "action": "erase", "box": [45, 19, 122, 57]}]
        result, info, _ = reviewed_return(original, edited, rows, "long_title_and_delete", exact=True)
        self.assertEqual(info["reason"], "exact_mask")
        self.assertEqual(result.tobytes(), edited.tobytes())
        _, stats = native_review(original, original.copy(), rows, "long_title_and_delete")
        self.assertTrue(any("Residual lettering" in warning for warning in stats["warnings"]))


if __name__ == "__main__":
    unittest.main()

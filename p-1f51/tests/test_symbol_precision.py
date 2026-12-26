import sys; sys.dont_write_bytecode = True

"""Scientific label fidelity and clean-plate collection face selection."""
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image, ImageFont
except ImportError as issue:
    raise RuntimeError("Install Pillow for the lettering checks") from issue


ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    import _lettering as lettering
    import _pixels as pixels
    import audit_labels as audit
    from _bundle import label_report
    from _scratch import Scratch


PAIRS = (("5 µM", "5 μM"), ("−2.5", "-2.5"), ("5′", "5'"), ("2×3", "2x3"))


class ExactSymbols(unittest.TestCase):
    def test_planner_and_auditor_protect_both_directions(self):
        for a, b in PAIRS + (("37 ℃", "37 °C"), ("−Δ", "-Δ")):
            for old, new in ((a, b), (b, a)):
                with self.subTest(source=old, target=new):
                    item = {"action": "replace", "original": "Markr " + old, "replacement": "Marker " + new}
                    with self.assertRaises(ValueError):
                        lettering._approved(item, {}, "en")
                    with self.assertRaises(ValueError):
                        audit.wording(item, {}, "en")
                    item["replacement"] = "Marker " + old
                    self.assertEqual(lettering._approved(item, {}, "en"), item["replacement"])
                    self.assertEqual(audit.wording(item, {}, "en"), item["replacement"])

    def test_only_ordinary_spacing_and_line_reflow_can_match(self):
        for fold in (pixels.fold, audit.fold):
            self.assertEqual(fold("Serum \r\n marker\t 5 µM "), "Serum marker 5 µM")
            self.assertEqual(fold("血清\n浓度"), "血清浓度")
            for a, b in PAIRS + (("37 ℃", "37 °C"), ("CO₂", "CO2"), ("A，B", "A,B"),
                                 ("1 2", "12"), ("é", "e\u0301"), ("1\u200b2", "12")):
                with self.subTest(a=a, b=b, module=fold.__module__):
                    self.assertNotEqual(fold(a), fold(b))

    def test_review_discloses_literal_mismatch_and_preserves_the_reading(self):
        case = {"case_id": "CRP", "language": "en", "scenario": "formula_fix"}
        row = {"key": "marker", "action": "replace", "box": [1, 1, 140, 32]}
        for target, wrong in PAIRS:
            row["lines"] = ["Marker", target]
            for reading, passed in (("Marker " + wrong, False), ("Marker " + target, True)):
                item = {"key": "marker", "strip_sha256": "strip", "observed_text": reading}
                review = {"entries": [item], "image_sha256": "panel", "zoom": 3}
                report = label_report(case, [row], review, "full_frame", [], {}, "panel", {"marker": "strip"})
                self.assertEqual(report["all_verified"], passed)
                self.assertEqual(report["verified_count"], int(passed))
                self.assertEqual(report["labels"][0]["actual_text"], reading)
                self.assertEqual(report["labels"][0]["status"], "passed" if passed else "failed")

    def test_ocr_confusables_cannot_be_accepted_as_missing_readings(self):
        for target, wrong in PAIRS:
            for unlocated in (True, False):
                row = {"key": "dose", "box": [2, 8, 302, 48], "lines": ["Dose " + target],
                       "unlocated": unlocated}
                prefix = "Panel A\n" if unlocated else ""
                with patch("shutil.which", return_value="tesseract"), patch.object(
                        lettering, "_recognize", return_value=(prefix+"Dose "+wrong, 96)):
                    with self.assertRaisesRegex(ValueError, "conflicts"):
                        lettering.screen_readings(Path("."), [row], "en")


class CollectionFaces(unittest.TestCase):
    def setUp(self):
        scratch = Scratch()
        self.addCleanup(scratch.cleanup)
        self.source = Path(scratch.name).resolve()

    def test_default_sc_face_is_stable_across_the_full_collection(self):
        for name, text, index in (("NotoSansCJK-Regular.ttc", "血清", 2),
                                  ("notosanscjk-Bold.TTC", "CRP 浓度", 2),
                                  ("NotoSansCJK-Regular.ttc", "Serum 5 µM", 2),
                                  ("NotoSansCJK-Regular.ttf", "血清", 0),
                                  ("OtherCJK.ttc", "血清", 0)):
            path = self.source/name
            path.touch()
            with self.subTest(name=name, text=text), patch.object(ImageFont, "truetype") as load:
                face = lettering._typeface({"font_file": name}, 16, self.source, None, text)
                self.assertIs(face, load.return_value)
                load.assert_called_once_with(str(path), size=16, index=index)

    def test_clean_plate_passes_label_text_and_honors_explicit_zero(self):
        path = self.source/"NotoSansCJK-Medium.ttc"
        path.touch()
        plate = Image.new("RGB", (240, 60), "white")
        entry = {"key": "serum", "box": [10, 10, 230, 50], "action": "replace",
                 "lines": ["血清浓度"], "size_px": 18}
        for settings, index in (({}, 2), ({"font_index": 0}, 0), ({"font_index": 3}, 3)):
            with self.subTest(settings=settings), patch.object(ImageFont, "truetype", side_effect=OSError) as load:
                with self.assertRaisesRegex(ValueError, "face index"):
                    lettering.typeset_clean(plate, plate, [entry], settings, self.source, [], path)
                load.assert_called_once_with(str(path), size=18, index=index)

    def test_invalid_collection_indices_are_rejected_before_typesetting(self):
        case = {"language": "en", "labels": []}
        for index in (-1, False, "2", 2.5, None):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    lettering.plan(case, {}, {"font_index": index}, {}, 100, 80)
                with self.assertRaises(ValueError):
                    audit.validate_ledger(case, [], {}, {"font_index": index}, {}, (100, 80))


if __name__ == "__main__":
    unittest.main()

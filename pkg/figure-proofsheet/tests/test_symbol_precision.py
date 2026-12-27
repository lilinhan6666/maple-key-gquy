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
    from _figure_config import _normalize_labels
    from _observations import text_review
    from _proof_inputs import instructions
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


class AnchoredLettering(unittest.TestCase):
    def test_marker_override_preserves_dose_units_exponents_and_language(self):
        row = {"key": "analyte", "box": [12, 10, 382, 48], "action": "replace", "override_protected": True,
               "original": "IL-6 10⁻³ μg/mL (n = 8)", "replacement": "IL-8 10⁻³ μg/mL (n = 8)"}
        case = {"language": "en", "protected_terms": ["IL-6"], "labels": [row]}
        plan = lettering.plan(case, {}, {}, {}, 500, 120)
        self.assertTrue(plan[0]["override_protected"])
        self.assertEqual(plan[0]["expected"], row["replacement"])
        for before, after in (("10⁻³", "10⁻²"), ("μg", "µg"), (" (n = 8)", ""), ("IL-8", "IL-8 проба")):
            changed = dict(row, replacement=row["replacement"].replace(before, after))
            with self.subTest(change=(before, after)), self.assertRaises(ValueError):
                lettering.plan(dict(case, labels=[changed]), {}, {}, {}, 500, 120)
        unrelated = dict(row, original="IL-6 and PD-1", replacement="IL-8 and PD-2")
        with self.assertRaisesRegex(ValueError, "qualifier"):
            lettering.plan(dict(case, labels=[unrelated]), {}, {}, {}, 500, 120)
        with self.assertRaisesRegex(ValueError, "protected English"):
            lettering.plan(dict(case, labels=[dict(row, override_protected=False)]), {}, {}, {}, 500, 120)

    def test_override_requires_a_located_replacement_before_planning(self):
        row = {"original": "CRP", "replacement": "hsCRP", "override_protected": True, "box": [4, 6, 120, 40]}
        for invalid in ({"action": "erase"}, {"action": "retain"}, {"action": "wrap"},
                        {"not_in_figure": True}, {"box": None}, {"box": [4, 6, 4, 40]},
                        {"override_protected": "true"}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "override_protected"):
                _normalize_labels([dict(row, **invalid)], ["CRP"])
        with self.assertRaisesRegex(ValueError, "override_protected"):
            _normalize_labels([{k: v for k, v in row.items() if k != "box"}], ["CRP"])

    def test_bilingual_axis_instructions_and_english_only_freeze(self):
        for lang, order in (("zh-en", "Chinese above English"), ("en-zh", "English above Chinese")):
            prompt = instructions(lang, {}, [], canvas=(900, 500))
            for phrase in (order, "one bilingual block", "1–2 pt", "85%", "vertical and rotated axis",
                           "left and right margins", "negative exponents", "subscripts"):
                self.assertIn(phrase, prompt)
        row = {"action": "replace", "key": "left", "box": [2, 2, 150, 32], "original": "血清检测",
               "expected": "Serum assay", "lines": ["Serum assay"], "size_px": 14}
        prompt = instructions("en", {"family": "黑体"},
                              [row, dict(row, key="right", box=[165, 2, 315, 32]),
                               {"original": "CO₂", "not_in_figure": True}],
                              protected_terms=["ELISA", "CO₂", "中文保护项"])
        self.assertNotIn("CO₂", prompt)
        self.assertIsNone(lettering._HAN.search(prompt))
        self.assertIn("ELISA", prompt)
        self.assertEqual(prompt.count("Modify ONLY this anchored box"), 2)


class IndependentOCR(unittest.TestCase):
    def read(self, row, text, language="en", confidence=92):
        blank = {"entries": [{"key": row["key"]}], "zoom": 3, "image_sha256": "current"}
        with patch("shutil.which", return_value="tesseract"), patch.object(
                lettering, "_recognize", return_value=(text, confidence)):
            return text_review(ROOT, [row], language, blank)

    def report(self, row, review, language="en", stats=None):
        case = {"case_id": "plasma", "language": language, "scenario": "targeted_typo"}
        return label_report(case, [row], review, "full_frame", [], stats or {}, "current", {row["key"]: "strip"})

    def test_low_confidence_residue_blocks_a_pixel_clean_deletion(self):
        row = {"key": "cutoff", "box": [8, 4, 158, 50], "action": "erase", "original": "CRP > 5 mg/L", "lines": []}
        stats = {"checked_erasures": ["cutoff"], "blocking_defects": []}
        review = self.read(row, "5 mg", confidence=11)
        self.assertEqual(review["ocr"], {"cutoff": "5 mg"})
        self.assertTrue(any("conflict" in note for note in review["notices"]))
        check = self.report(row, review, stats=stats)["checks"][0]
        self.assertFalse(check["erased"])
        self.assertIsNone(check["actual_text"])
        empty = self.read(row, "", confidence=0)
        self.assertTrue(self.report(row, empty, stats=stats)["checks"][0]["erased"])
        self.assertFalse(self.report(row, empty)["checks"][0]["erased"])

    def test_unlocated_ocr_preserves_the_actual_lines_and_ignores_partial_names(self):
        row = {"key": "label", "action": "replace", "box": [0, 0, 720, 240], "unlocated": True,
               "original": "Serum markr", "lines": ["Serum marker"]}
        observed = "Panel A\nSerum   marker\nELISA"
        review = self.read(row, observed)
        self.assertEqual(review["ocr"]["label"], "Serum   marker")
        self.assertTrue(self.report(row, review)["checks"][0]["verified"])
        review = self.read(row, "Panel A\nSerum markers\nELISA")
        self.assertNotIn("label", review["ocr"])
        self.assertFalse(self.report(row, review)["all_verified"])

    def test_wrap_and_bilingual_ocr_require_the_actual_line_order(self):
        for language, action, lines in (("en", "wrap", ["Plasma level", "after treatment"]),
                                        ("en-zh", "replace", ["Plasma level", "血浆浓度"]),
                                        ("zh-en", "replace", ["血浆浓度", "Plasma level"])):
            row = {"key": "axis", "box": [2, 2, 235, 68], "action": action, "lines": lines}
            for observed, passed in (("\n".join(lines), True), (" ".join(lines), False),
                                     ("\n".join(reversed(lines)), False)):
                with self.subTest(language=language, observed=observed):
                    report = self.report(row, self.read(row, observed, language), language)
                    self.assertEqual(report["all_verified"], passed)
                    self.assertFalse(report["visual_verified"])
                    self.assertEqual(report["checks"][0]["actual_text_source"], "tesseract_3x")
                    self.assertEqual(report["checks"][0]["actual_text"], observed)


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

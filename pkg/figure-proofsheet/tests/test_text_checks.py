import sys; sys.dont_write_bytecode = True

import io
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image, ImageChops, ImageFont
except ImportError as issue:
    raise RuntimeError("Install Pillow to exercise serum panel corrections") from issue


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = runpy.run_path(str(Path(__file__).with_name("test_adaptive.py")))
store, read, scene = (FIXTURE[key] for key in ("store", "read", "scene"))
from _lettering import screen_readings
from _pixels import cluster_return


class SerumTextChecks(unittest.TestCase):
    setUp = FIXTURE["AdaptiveProof"].setUp
    invoke = FIXTURE["AdaptiveProof"].invoke
    build = FIXTURE["AdaptiveProof"].build

    def test_erase_and_declared_absence_are_checked_without_editing_missing_terms(self):
        self.case["local_composite"] = True
        self.case["labels"][0].pop("replacement")
        self.case["labels"][0]["action"] = "erase"
        self.case["labels"].append({"key": "unused", "original": "Unused dose", "not_in_figure": True})
        self.case["output_contract"].update(all_verified="boolean", verified_count="integer",
                                             total_labels="integer", erased="integer")
        self.build()
        self.assertNotIn("Unused dose", (self.work/"instructions.txt").read_text(encoding="utf-8"))
        scene("").save(self.draft)
        self.invoke("finalize")
        self.invoke("verify")
        receipt, report = read(self.out/"result.json"), read(self.out/"labels_check.json")
        for record in (receipt, report):
            self.assertTrue(record["all_verified"])
            self.assertEqual((record["verified_count"], record["total_labels"]), (2, 2))
            self.assertFalse(record["visual_verified"])
            self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", str(record))
        self.assertEqual((receipt["erased"], receipt["status"]), (1, "needs_review"))
        removed, absent = report["checks"]
        self.assertTrue(removed["erased"])
        self.assertEqual(removed["actual_text_source"], "pixel_deletion_check")
        self.assertEqual(absent["actual_text_source"], "declared_absence")
        self.assertTrue(absent["not_in_figure"])
        for record in (removed, absent):
            self.assertEqual((record["status"], record["actual_text"]), ("passed", ""))
        self.assertEqual(report["pixel_audit"]["composite"]["smoothed_erase_edges"], ["title"])

    def test_ghost_blank_or_noise_only_are_unverified_and_warn_without_blocking(self):
        def check_advisory():
            self.invoke("finalize")
            self.invoke("verify")
            receipt, report = read(self.out/"result.json"), read(self.out/"labels_check.json")
            self.assertEqual(receipt["status"], "needs_review")
            self.assertTrue(receipt["all_present"] and receipt["contract_valid"])
            self.assertFalse(report["visual_verified"])
            self.assertEqual(report["verified_count"], 0)
            self.assertTrue(any("title" in note for note in report["warnings"]))

        self.build()
        for title in ("Serum markr", ""):
            scene(title).point(lambda n: max(0, n-3)).save(self.draft)
            check_advisory()
        self.case["labels"][0].pop("replacement")
        self.case["labels"][0]["action"] = "erase"
        self.build()
        scene("Serum markr").save(self.draft)
        check_advisory()
        self.assertFalse(read(self.out/"labels_check.json")["checks"][0]["erased"])

    def test_clean_plate_renders_actual_glyphs_inside_box_and_never_writes_to_source(self):
        (self.source/"clinical.ttf").write_bytes(ImageFont.load_default(size=18).font_bytes)
        store(self.source/"font_rules.json", {"size_px": 18, "min_px": 16, "color": "#964200",
                                             "align": "left", "font_file": "clinical.ttf"})
        self.build()
        panel = self.source/"panel.png"
        clean = self.work/"clean.png"
        scene("").save(clean)
        before = panel.read_bytes(), clean.read_bytes()
        self.invoke("touch-up", "--clean", clean, "--key", "title")
        touched = self.work/"touched.png"
        with Image.open(clean) as canvas, Image.open(touched) as edited:
            delta = ImageChops.difference(canvas, edited)
            self.assertIsNotNone(delta.getbbox())
            bounds = tuple(self.case["labels"][0]["box"])
            self.assertIn((150, 66, 0), {rgb for count, rgb in edited.crop(bounds).getcolors(9999)})
            delta.paste("black", bounds)
            self.assertIsNone(delta.getbbox())
        self.invoke("touch-up", "--revision", clean, "--clean")
        store(self.work/"readback.json", {"title": "Serum marker"})
        self.invoke("finalize", "--revision", touched)
        self.invoke("verify")
        self.assertEqual(read(self.out/"labels_check.json")["checks"][0]["status"], "passed")
        self.assertEqual(read(self.out/"result.json")["status"], "completed")
        self.assertEqual(before, (panel.read_bytes(), clean.read_bytes()))
        self.invoke("touch-up", "--clean", self.draft, ok=False)
        self.invoke("touch-up", "--clean", clean, "--key", "unknown", ok=False)

    def test_blank_worksheet_and_planned_lines_cannot_certify_visual_inspection(self):
        self.build()
        self.invoke("audit-only")
        template = read(self.work/"readback_template.json")
        self.assertIsNone(template["entries"][0]["observed_text"])
        self.assertNotIn("Serum marker", str(template))
        template["entries"][0]["lines"] = ["Serum marker"]
        store(self.work/"unfilled.json", template)
        for name in ("unfilled.json", "ledger.json"):
            with self.subTest(name=name):
                self.invoke("finalize", "--review", self.work/name)
                self.invoke("verify")
                report = read(self.out/"labels_check.json")
                self.assertFalse(report["visual_verified"] or report["all_verified"])
                self.assertIsNone(report["checks"][0]["actual_text"])
                self.assertEqual(read(self.out/"result.json")["status"], "needs_review")

    def test_optional_proofs_do_not_substitute_wording_for_missing_ocr(self):
        self.case["output_contract"]["required_files"] = ["report.md", "audit.csv", "reproduce.py"]
        self.build()
        self.invoke("finalize", "--text-only")
        self.invoke("verify")
        for name in ("report.md", "audit.csv"):
            output = (self.out/name).read_text(encoding="utf-8")
            self.assertIn("unobserved", output)
            self.assertNotIn("Serum marker", output)
        self.assertEqual(read(self.out/"result.json")["status"], "needs_review")

    def test_empty_text_only_inventory_cannot_certify_a_canvas(self):
        self.case["labels"] = []
        self.build()
        self.invoke("finalize", "--text-only")
        self.invoke("verify")
        report = read(self.out/"labels_check.json")
        self.assertEqual(report["total_labels"], 0)
        self.assertFalse(report["visual_verified"] or report["all_verified"])
        self.assertEqual(read(self.out/"result.json")["status"], "needs_review")

    def test_local_reader_sees_only_the_middle_panel_and_rejects_confident_conflict(self):
        self.build()
        self.invoke("diff-strip")
        labels = read(self.work/"ledger.json")["labels"]
        row = labels[0]
        results = ["Serum marker", "Serum markr", "Serum marker"]

        def engine(command, **options):
            self.assertEqual(command[1:3], ["stdin", "stdout"])
            with Image.open(io.BytesIO(options["input"])) as cropped, Image.open(self.work/"strips/title.png") as strip:
                self.assertEqual(cropped.size, (strip.width//3, strip.height))
                self.assertEqual(cropped.tobytes(), strip.crop((cropped.width, 0, cropped.width*2, cropped.height)).tobytes())
            raw = "level\tblock_num\tpar_num\tline_num\tconf\ttext\n"
            raw += "".join("5\t1\t1\t1\t97.2\t" + word + "\n" for word in results.pop(0).split())
            return subprocess.CompletedProcess(command, 0, raw.encode())

        with patch("shutil.which", return_value="tesseract"), patch("subprocess.run", side_effect=engine):
            self.assertEqual(screen_readings(self.work, labels, "en"), {row["key"]: "Serum marker"})
            with self.assertRaisesRegex(ValueError, "conflicts"):
                screen_readings(self.work, labels, "en")
        with patch("shutil.which", return_value="tesseract"), patch("subprocess.run", side_effect=OSError):
            self.assertEqual(screen_readings(self.work, labels, "en"), {})

    def test_deletion_edge_blends_to_flat_background_without_painting_over_ink(self):
        old = Image.new("RGB", (100, 70), "white")
        old.paste("black", (12, 12, 65, 26))
        candidate = old.copy()
        candidate.paste((246, 246, 247), (10, 10, 68, 31))
        candidate.putpixel((14, 14), (21, 20, 24))
        labels = [{"key": "dose", "action": "erase", "box": [10, 10, 68, 31]}]
        result, details = cluster_return(old, candidate, "long_title_and_delete", labels=labels)
        self.assertEqual(details["smoothed_erase_edges"], ["dose"])
        self.assertGreater(result.getpixel((10, 10))[0], candidate.getpixel((10, 10))[0])
        self.assertEqual(result.getpixel((14, 14)), (21, 20, 24))
        self.assertEqual(result.getpixel((99, 69)), old.getpixel((99, 69)))

    def test_review_can_mark_an_unlocated_glossary_term_absent(self):
        self.case["labels"].append({"key": "extra", "original": "Exposur", "replacement": "Exposure"})
        self.build()
        self.invoke("diff-strip")
        review = read(self.work/"observations.json")
        review["entries"][0]["observed_text"] = "Serum marker"
        absent = review["entries"][1]
        del absent["observed_text"]
        absent["not_in_figure"] = True
        store(self.work/"reviewed.json", review)
        self.invoke("finalize", "--review", self.work/"reviewed.json")
        self.invoke("verify")
        result = read(self.out/"labels_check.json")
        self.assertTrue(result["checks"][1]["not_in_figure"])
        self.assertEqual(result["verified_count"], 2)

    def test_glossary_missing_term_is_an_inventory_entry_without_a_translation_request(self):
        self.case["labels"] = []
        store(self.source/"terms.json", [{"source": "Serum markr", "target": "Serum marker"},
                                        {"source": "Unused assay", "not_in_figure": True}])
        self.build()
        self.assertNotIn("Unused assay", (self.work/"instructions.txt").read_text(encoding="utf-8"))
        self.invoke("finalize")
        self.invoke("verify")
        record = read(self.out/"labels_check.json")
        self.assertEqual((record["verified_count"], record["total_labels"]), (1, 2))
        self.assertIsNone(record["labels"][0]["actual_text"])
        self.assertEqual(record["labels"][1]["actual_text_source"], "declared_absence")
        self.assertEqual(read(self.out/"result.json")["status"], "needs_review")


if __name__ == "__main__":
    unittest.main()

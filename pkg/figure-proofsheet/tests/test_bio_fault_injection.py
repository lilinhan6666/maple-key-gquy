"""Synthetic clinical figures passed through the public CLI and the independent disk audit."""
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(BASE))
from _figure_config import _normalize_labels
from _lettering import plan
from _pixels import scores


INK = "#17384e"
TITLE = {"key": "title", "action": "replace", "box": [18, 14, 315, 80],
         "original": "Serum markr", "replacement": "Serum marker"}
ERASE = {"key": "old", "action": "delete", "box": [32, 106, 258, 178], "original": "CRP > 8 mg/L"}
KEEP = {"key": "fixed", "action": "retain", "box": [364, 20, 542, 84], "original": "ELISA"}


def write(path, value):
    path.write_bytes((json.dumps(value, ensure_ascii=False) + "\n").encode())


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def panel(size=(648, 384), paper="white"):
    """Stable dose-response panel with axes, points and a shaded confidence band."""
    image = Image.new("RGB", size, paper)
    pen = ImageDraw.Draw(image)
    w, h = size
    y = h - 143
    pen.line([(38, y), (38, h-27), (w-30, h-27)], fill=INK, width=4)
    points = [(round(w*x), y+dy) for x, dy in ((.10, 9), (.27, 18), (.43, 47), (.6, 85), (.88, 99))]
    pen.polygon([(x, v-9) for x, v in points] + [(x, v+9) for x, v in reversed(points)], fill="#b5dcec")
    pen.line(points, fill="#087aa1", width=5)
    for x, v in points:
        pen.ellipse((x-6, v-6, x+6, v+6), fill=INK)
    return image


def ink(image, x, y, text, px=30, color=INK):
    # Pillow's in-memory font keeps these fixtures independent of installed typefaces.
    ImageDraw.Draw(image).text((x, y), text, font=ImageFont.load_default(size=px), fill=color)


def serum_node(image, x, translated):
    if not translated:
        ink(image, x, 22, "Serum Assay")
        return
    # Draw 血清检测 explicitly. The built-in Latin font has no CJK glyphs.
    strokes = [
        ["7,0 5,3", "2,14 2,3 13,3 13,14", "6,3 6,14", "9,3 9,14", "0,14 15,14"],
        ["1,1 3,3", "0,5 2,7", "0,14 3,9", "5,2 14,2", "6,4 13,4", "4,6 15,6", "10,0 10,6",
         "6,15 6,8 13,8 13,15 11,15", "6,10 13,10", "6,12 13,12"],
        ["0,4 6,4", "3,0 3,15", "3,4 0,11", "3,6 6,9", "5,6 10,0 15,6", "7,6 13,6",
         "6,9 8,12", "9,8 10,11", "14,8 12,14", "5,14 15,14"],
        ["1,1 3,3", "0,5 2,7", "0,14 3,9", "5,11 5,1 10,1 10,11", "8,4 8,10 5,15",
         "8,11 11,14", "12,3 12,11", "15,0 15,15 13,15"],
    ]
    draw = ImageDraw.Draw(image)
    for i, glyph in enumerate(strokes):
        for stroke in glyph:
            coords = [tuple(map(int, point.split(","))) for point in stroke.split()]
            draw.line([(x+i*36+2*a, 26+2*b) for a, b in coords], fill=INK, width=2)


def formula_panel(title, degraded=False):
    image = panel((1200, 320))
    ink(image, 40, 35, title + " 10" + ("-3" if degraded else ""), 32)
    if not degraded:
        ink(image, 165, 26, "-3", 20)
    # Draw the upright unit and its descender, plus the two subscripted labels.
    ImageDraw.Draw(image).line([(210, 50), (210, 73), (210, 60), (214, 65),
                                (221, 65), (224, 61), (224, 50), (224, 65)], fill=INK, width=3)
    ink(image, 228, 35, "g/mL", 32)
    ink(image, 580, 35, "CO", 32)
    ink(image, 628, 57, "2", 18)
    ink(image, 1040, 35, "IC", 32)
    ink(image, 1072, 57, "50", 18)
    return image


class ClinicalFaults(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="clinical_", dir=BASE)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.src, self.work, self.out = (self.root / name for name in ("input", "work", "output"))
        self.src.mkdir()
        self.work.mkdir()
        self.draft = self.work / "candidate.png"

    def cli(self, step, *args):
        head = [BASE / "audit_labels.py"] if step == "verify" else [BASE / "proof.py", step]
        # No opportunistic Tesseract readbacks, even on an OCR-enabled host.
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PATH="", TMPDIR=str(self.root),
                   TMP=str(self.root), TEMP=str(self.root))
        proc = subprocess.run([sys.executable, "-B", *head, *args, "--inbox", self.src,
                               "--stage", self.work, "--publish", self.out],
                              cwd=self.root, env=env, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, (step, proc.stdout, proc.stderr))

    def prepare(self, original, labels, **options):
        case = dict(case_id="Serology-17", artwork="assay.png", language="en", labels=labels,
                    allow_text_only=True, output_contract={"figure": "path", "labels_check": "path"})
        case.update(options)
        write(self.src / "case.json", case)
        original.save(self.src / "assay.png")
        self.cli("prompt")
        return (self.work / "edit_prompt.md").read_text(encoding="utf-8")

    def release(self, image, reading, status, *args):
        if image is not None:
            image.save(self.draft)
        if reading is not None:
            write(self.work / "readback.json", reading)
        self.cli("finalize", *args)
        self.cli("verify")
        receipt = read(self.out / "result.json")
        report = read(self.out / "labels_check.json")
        pixels = read(self.work / "pixel_review.json")
        self.assertEqual(receipt["status"], status, report["warnings"])
        self.assertIs(receipt["contract_valid"], True)
        self.assertIs(receipt["all_present"], True)
        self.assertEqual(report["image_sha256"], sha(self.out / "figure.png"))
        self.assertEqual(report["image_sha256"], pixels["image_sha256"])
        for field in ("defects", "blocking_defects", "strict_exterior", "wide_banner"):
            self.assertEqual(report["pixel_audit"][field], pixels[field])
            self.assertEqual(report[field], pixels[field])
        for defect in report["blocking_defects"]:
            self.assertIn(defect, report["defects"])
            self.assertTrue({"code", "key", "detail"} <= defect.keys())
            self.assertTrue(defect["detail"])
        if status == "completed":
            self.assertIs(report["all_verified"], True)
            self.assertIs(report["visual_verified"], True)
            self.assertEqual(report["blocking_defects"], [])
        else:
            self.assertTrue(receipt["warnings"])
            self.assertTrue(receipt["uncertainty"])
        return report

    def test_anchored_interleukin_override_and_mutated_twin(self):
        def twin(left, right):
            image = panel()
            ink(image, 37, 14, left, 72)
            ink(image, 381, 14, right, 72)
            return image

        labels = [{"key": "test", "action": "replace", "box": [28, 10, 187, 97],
                   "original": "IL-6", "replacement": "IL-8", "override_protected": True},
                  {"key": "control", "action": "retain", "box": [372, 10, 531, 97], "original": "IL-6"}]
        prompt = self.prepare(twin("IL-6", "IL-6"), labels, protected_terms=["IL-6"])
        self.assertNotRegex(prompt, r"[\u3400-\u9fff]")
        self.assertIn("Modify ONLY this anchored box", prompt)
        self.assertIn("every other occurrence of 'IL-6'", prompt)
        anchored, frozen = read(self.work / "ledger.json")["labels"]
        self.assertIs(anchored["override_protected"], True)
        self.assertEqual(frozen["action"], "keep")
        reading = {"test": "IL-8", "control": "IL-6"}
        good = self.release(twin("IL-8", "IL-6"), reading, "completed")
        self.assertIn("IL-6", good["protected_terms"])
        # Even an erroneously affirmative reading must not hide the second edit.
        bad = self.release(twin("IL-8", "IL-8"), reading, "needs_review")
        defects = {d["code"]: d["key"] for d in bad["blocking_defects"]}
        self.assertEqual(defects["RETAINED_LABEL_MUTATED"], "control")
        self.assertIn("OUTSIDE_EDIT_DRIFT", defects)

    def test_override_requires_a_single_located_replacement_and_preserves_dose(self):
        edit = dict(key="test", action="replace", original="IL-6", replacement="IL-8", override_protected=True)
        for changes in ({}, {"box": [1, 1, 100, 40], "unlocated": True},
                        {"box": [1, 1, 100, 40], "action": "delete", "replacement": ""}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                _normalize_labels([dict(edit, **changes)], ["IL-6"])
        for target in ("IL-8 22 mg/L", "IL-8 12 g/L", "IL-8 12 mg/L 血清"):
            row = dict(edit, box=[1, 1, 300, 40], original="IL-6 12 mg/L", replacement=target)
            with self.subTest(target=target), self.assertRaises(ValueError):
                plan(dict(language="en", labels=[row], protected_terms=["IL-6"]), {}, {}, {}, 400, 80)

    def test_duplicate_flow_nodes_and_absent_assay(self):
        def flow(first, second):
            image = panel()
            serum_node(image, 38, first)
            serum_node(image, 380, second)
            ink(image, 42, 119, "ELISA")
            pen = ImageDraw.Draw(image)
            pen.line((251, 46, 340, 46), fill=INK, width=4)
            pen.polygon([(340, 37), (356, 46), (340, 55)], fill=INK)
            return image

        labels = [dict(key=key, box=[x, 15, x+209, 77], action="replace",
                       original="Serum Assay", replacement="血清检测") for key, x in (("start", 26), ("end", 367))]
        labels += [dict(key="assay", box=[28, 104, 202, 172], action="keep", original="ELISA"),
                   dict(key="absent", original="Western Blot", not_in_figure=True)]
        prompt = self.prepare(flow(False, False), labels, language="zh", protected_terms=["ELISA"],
                              scenario="glossary_translate")
        self.assertNotIn("Western Blot", prompt)
        self.assertEqual([json.loads(line)["original"] for line in prompt.splitlines() if line.startswith("{")],
                         ["Serum Assay", "Serum Assay", "ELISA"])
        flow(True, False).save(self.draft)
        self.cli("audit-only")
        template = read(self.work / "readback_template.json")
        self.assertTrue(template["entries"][-1]["not_in_figure"])
        self.assertNotIn("血清检测", str(template))
        failed = self.release(None, {"start": "血清检测", "end": "Serum Assay", "assay": "ELISA"}, "needs_review")
        self.assertEqual([r["key"] for r in failed["checks"] if not r["verified"]], ["end"])
        self.assertIs(failed["visual_verified"], False)
        self.assertEqual(failed["blocking_defects"], [])
        reading = {"start": "血清检测", "end": "血清检测", "assay": "ELISA"}
        painted = flow(True, True)
        ink(painted, 340, 119, "Western Blot")
        report = self.release(painted, reading, "needs_review")
        self.assertIn("OUTSIDE_EDIT_DRIFT", {d["code"] for d in report["blocking_defects"]})

    def test_wide_formula_grid_margins_aspect_and_no_ocr(self):
        labels = [dict(key="dose", action="replace", box=[24, 20, 352, 96],
                       original="Dsoe 10⁻³ μg/mL", replacement="Dose 10⁻³ μg/mL"),
                  dict(key="gas", action="keep", box=[558, 20, 700, 96], original="CO₂"),
                  dict(key="half", action="keep", box=[1010, 20, 1140, 96], original="IC₅₀")]
        original = formula_panel("Dsoe")
        self.prepare(original, labels)
        # Confirm the actual masked resize, including the portrait analogue.
        for size, target in (((1200, 320), (96, 26)), ((320, 1200), (26, 96))):
            capture, resize = [], Image.Image.resize

            def track(image, dims, *args, **kwargs):
                capture.append(tuple(dims))
                return resize(image, dims, *args, **kwargs)

            canvas = original if size == original.size else original.transpose(Image.Transpose.TRANSPOSE)
            with patch.object(Image.Image, "resize", track):
                scores(canvas, canvas, Image.new("L", size, 255))
            self.assertGreaterEqual(capture.count(target), 2)
            self.assertNotIn((64, 64), capture)
        bad = formula_panel("Dose", degraded=True).resize((1236, 320))
        bad.save(self.draft)
        self.cli("diff-strip")
        tiles = read(self.work / "tile_review.json")
        self.assertEqual({s["path"] for s in tiles["margin_strips"]},
                         {"audit_strips/margin-left.png", "audit_strips/margin-right.png"})
        for record in tiles["margin_strips"]:
            path = self.work / record["path"]
            self.assertEqual(sha(path), record["sha256"])
            with Image.open(path) as strip:
                self.assertEqual(strip.size, (150*9, 320*3))
        context = next(item for item in tiles["strips"] if item["key"] == "dose")
        self.assertEqual(context["box"], [12, 8, 364, 108])
        with Image.open(self.work / "strips" / "dose.png") as precise:
            self.assertEqual(precise.size, (328*9, 76*3))
        template = read(self.work / "readback_template.json")
        self.assertEqual(template["zoom"], 3)
        self.assertNotIn("Dose", str(template))
        for row in template["entries"]:
            self.assertIsNone(row["observed_text"])
            self.assertEqual(row["strip_sha256"], sha(self.work / "strips" / (row["key"]+".png")))
        report = self.release(None, None, "needs_review", "--text-only")
        self.assertEqual(template["image_sha256"], report["image_sha256"])
        self.assertIs(report["wide_banner"], True)
        stats = report["pixel_audit"]
        self.assertEqual(stats["grid_size"], [96, 26])
        self.assertAlmostEqual(stats["candidate"]["aspect_drift"], .03)
        self.assertTrue(any("aspect ratio drift" in line.lower() for line in stats["warnings"]))
        self.assertTrue(report["text_only"])
        self.assertFalse(report["visual_verified"] or report["all_verified"])
        for row in report["checks"]:
            self.assertIsNone(row["actual_text"])
            self.assertFalse(row["verified"])
            self.assertEqual(row["actual_text_source"], "unobserved")
        bad_reading = [{"key": "dose", "observed_text": "Dose 10-3 μg/mL"},
                       {"key": "gas", "observed_text": "CO₂"}, {"key": "half", "observed_text": "IC₅₀"}]
        observed = self.release(None, bad_reading, "needs_review")
        self.assertFalse(observed["checks"][0]["verified"])
        self.assertTrue(all(row["verified"] for row in observed["checks"][1:]))

    def test_deletion_residual_and_white_cut_across_dose_curve(self):
        # The colored curve crosses two box edges. It is wider than 4% of the rim.
        clean = panel()
        ImageDraw.Draw(clean).line([(8, 160), (290, 160), (365, 193)], fill="#047da1", width=14)
        original = clean.copy()
        ink(original, 48, 109, "CRP > 8 mg/L", 26)
        self.prepare(original, [ERASE])
        clean.save(self.draft)
        self.cli("audit-only")
        template = read(self.work / "readback_template.json")
        self.assertEqual(template["entries"][0]["action"], "erase")
        self.assertIsNone(template["entries"][0]["erased"])
        self.assertIs(read(self.work / "observations.json")["entries"][0]["erased"], False)
        pending = self.release(None, template, "needs_review")
        self.assertFalse(pending["checks"][0]["verified"])
        self.assertIsNone(pending["checks"][0]["actual_text"])
        residue = clean.copy()
        ink(residue, 48, 109, "CRP", 26)
        whiteout = original.copy()
        whiteout.paste("white", tuple(ERASE["box"]))
        verified = {"old": {"erased": True}}
        for fault, code in ((residue, "RESIDUAL_ERASE_INK"), (whiteout, "ERASE_CUT_LINE")):
            with self.subTest(fault=code):
                report = self.release(fault, verified, "needs_review")
                self.assertIn((code, "old"), {(d["code"], d["key"]) for d in report["blocking_defects"]})
                auto = self.release(fault, None, "needs_review", "--text-only")
                self.assertIsNone(auto["checks"][0]["actual_text"])
                self.assertFalse(auto["checks"][0]["verified"])
        cleared = self.release(clean, None, "needs_review", "--text-only")
        self.assertEqual(cleared["checks"][0]["actual_text_source"], "pixel_deletion_check")
        self.assertEqual(cleared["checks"][0]["actual_text"], "")
        self.assertTrue(cleared["checks"][0]["verified"])
        self.release(clean, verified, "completed")

    def test_seven_pixel_arrow_displacement_in_native_edit(self):
        def pathway(title, y):
            image = panel()
            ink(image, 32, 18, title)
            pen = ImageDraw.Draw(image)
            pen.line((320, y, 488, y), fill=INK, width=4)
            pen.polygon([(486, y-9), (505, y), (486, y+9)], fill=INK)
            return image

        self.prepare(pathway("Serum markr", 154), [TITLE])
        report = self.release(pathway("Serum marker", 161), {"title": "Serum marker"}, "needs_review")
        self.assertFalse(report["strict_exterior"])
        self.assertFalse(report["pixel_audit"]["composite"]["applied"])
        self.assertIn("OUTSIDE_EDIT_DRIFT", {d["code"] for d in report["blocking_defects"]})

    def test_native_jitter_noise_and_tint_cover_every_region(self):
        unedited = panel(paper=(214, 217, 216))
        ink(unedited, 376, 24, "ELISA", 38)
        original = unedited.copy()
        ink(original, 32, 18, "Serum markr")
        ink(original, 48, 109, "CRP > 8 mg/L", 26)
        revised = unedited.copy()
        ink(revised, 32, 18, "Serum marker")
        labels = [TITLE, KEEP, ERASE]
        self.prepare(original, labels, protected_terms=["ELISA"])
        reading = {"title": "Serum marker", "fixed": "ELISA", "old": {"erased": True}}
        for dx, dy in ((1, -2), (-2, 1)):
            with self.subTest(dx=dx, dy=dy):
                shifted = ImageChops.offset(revised, dx, dy)
                # Add independent signed channel noise and the warm cast in one pass.
                # The entire result goes straight to disk, including both non-title boxes.
                rng = random.Random(1974 + dx)
                samples = rng.randbytes(shifted.width * shifted.height * 3)
                jitter = Image.frombytes("RGB", shifted.size, samples).point(
                    [128 + bias + (v % 37) - 18 for bias in (20, 16, 12) for v in range(256)])
                noisy = ImageChops.add(shifted, jitter, offset=-128)
                for label in labels:
                    box = tuple(label["box"])
                    self.assertNotEqual(noisy.crop(box).tobytes(), revised.crop(box).tobytes())
                report = self.release(noisy, reading, "completed")
                self.assertFalse(report["strict_exterior"])
                self.assertEqual(report["defects"], [])
                self.assertEqual(report["pixel_audit"]["composite"]["reason"], "direct_full_canvas")
                self.assertEqual(self.draft.read_bytes(), (self.out / "figure.png").read_bytes())

    def test_clean_plate_uses_source_ink_without_color_rule(self):
        clean = panel()
        original = clean.copy()
        mask = Image.new("1", clean.size)
        face = ImageFont.load_default(size=34)
        ImageDraw.Draw(mask).text((32, 18), "Serum markr", fill=1, font=face)
        original.paste("#b42318", (0, 0, *clean.size), mask)
        (self.src / "clinical.ttf").write_bytes(face.font_bytes)
        write(self.src / "font_rules.json", {"font_file": "clinical.ttf", "size_px": 34, "min_px": 22})
        self.prepare(original, [TITLE])
        clean.save(self.work / "clean.png")
        report = self.release(None, {"title": "Serum marker"}, "completed", "--clean")
        self.assertTrue(report["strict_exterior"])
        self.assertEqual(report["pixel_audit"]["outside_changed_pixels"], 0)
        with Image.open(self.out / "figure.png") as final:
            tile = final.crop(tuple(TITLE["box"]))
            colors = {rgb for count, rgb in tile.getcolors(tile.width * tile.height)}
            self.assertIn((180, 35, 24), colors)
            self.assertNotIn((24, 41, 56), colors)

    def test_composite_requires_the_final_hash_or_no_hash(self):
        original = panel()
        ink(original, 32, 18, "Serum markr")
        returned = panel()
        ink(returned, 32, 18, "Serum marker")
        returned = returned.point(lambda v: max(0, v-4))
        self.prepare(original, [TITLE], local_composite=True)
        returned.save(self.draft)
        raw_hash = sha(self.draft)
        self.cli("audit-only")
        template = read(self.work / "readback_template.json")
        self.assertNotEqual(template["image_sha256"], raw_hash)
        for where in ("image", "entry"):
            with self.subTest(where=where):
                attestation = read(self.work / "readback_template.json")
                attestation["entries"][0]["observed_text"] = "Serum marker"
                target = attestation if where == "image" else attestation["entries"][0]
                target["image_sha256"] = raw_hash
                report = self.release(None, attestation, "needs_review")
                self.assertEqual(report["pixel_audit"]["candidate"]["image_sha256"], raw_hash)
                self.assertEqual(report["image_sha256"], template["image_sha256"])
                self.assertTrue(report["strict_exterior"] and report["pixel_audit"]["composite"]["applied"])
                self.assertTrue(report["stale"] and report["checks"][0]["stale"])
                self.assertFalse(report["visual_verified"] or report["all_verified"])
        with Image.open(self.out / "figure.png") as final:
            self.assertNotEqual(final.tobytes(), returned.tobytes())
        template["entries"][0]["observed_text"] = "Serum marker"
        self.release(None, template, "completed")
        self.release(None, [{"key": "title", "observed": "Serum marker"}], "completed")


if __name__ == "__main__":
    unittest.main()

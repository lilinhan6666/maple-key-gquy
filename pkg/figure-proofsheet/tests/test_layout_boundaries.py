import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import copy
import hashlib
import importlib.util
import json
import runpy
from unittest.mock import patch
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
except ImportError as missing:
    raise RuntimeError("Install Pillow to run the figure tests") from missing


TOOLS = Path(__file__).resolve().parents[1]
local_cli = runpy.run_path(str(Path(__file__).with_name("test_visual_gate.py")))["local_cli"]


def load_script(name):
    module = importlib.util.spec_from_file_location(name, TOOLS / (name + ".py"))
    program = importlib.util.module_from_spec(module)
    with patch.object(sys, "path", [str(TOOLS), *sys.path]):
        module.loader.exec_module(program)
    return program


LAYOUT = load_script("_lettering")
AUDITOR = load_script("audit_labels")


def write_json(path, obj):
    path.write_bytes((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))


def count_native(*args):
    with patch.object(sys, "path", [str(TOOLS), *sys.path]):
        return AUDITOR.count_changes(*args)


class FullFrameLimits(unittest.TestCase):
    def test_uniform_background_tolerates_twelve_steps_and_masks_the_approved_region(self):
        label = {"box": [0, 0, 50, 40], "action": "replace"}
        for level in (0, 100, 255):
            with self.subTest(level=level):
                initial = Image.new("RGB", (200, 100), (level,) * 3)
                shift = 1 if level < 128 else -1
                for magnitude in (12, 13):
                    edited = initial.point(lambda value: value + shift*magnitude)
                    edited.paste((0, 255, 45), tuple(label["box"]))
                    summary = {}
                    if magnitude == 13:
                        count_native(initial, edited, [label], "full_frame", summary)
                        self.assertTrue(any("Mean RGB" in v for v in summary["warnings"]))
                        continue
                    count_native(initial, edited, [label], "full_frame", summary)
                    self.assertEqual(summary["outside_pixels"], 18000)
                    self.assertEqual(summary["changed_outside"], 18000)
                    self.assertEqual(summary["mean_abs_rgb"], 12)
                    self.assertEqual(summary["fraction_over_32"], 0)
                    self.assertEqual(summary["structure"], 1)
                    self.assertEqual(summary["color_cosine"], 1)
                    self.assertTrue(summary["warnings"])

    def test_low_area_displaced_curve_is_flagged_by_the_independent_reader(self):
        source = Image.new("RGB", (600, 320), "white")
        shifted = source.copy()
        for panel, dy in ((source, 0), (shifted, 3)):
            ImageDraw.Draw(panel).line([(120, 90+dy), (240, 130+dy), (440, 240+dy)], fill="#07678d")
        label = {"box": [0, 0, 50, 40], "action": "replace"}
        shifted.paste("navy", tuple(label["box"]))
        with self.assertRaisesRegex(ValueError, "correlation below 0.65"):
            count_native(source, shifted, [label], "full_frame")


class LabelFit(unittest.TestCase):
    def setUp(self):
        self.qualifiers = "IC50 pH 7.4 n = 6 37 °C CO₂"
        self.phrase = "Serum marker " + self.qualifiers
        self.chinese = "血清标志物 " + self.qualifiers
        self.entry = {"key": "marker", "box": [20, 30, 580, 88], "action": "replace",
                      "original": self.phrase}
        self.font = {"family": "Noto Sans", "size_px": 16, "min_px": 12, "line_limit": 2}
        self.terms = {self.phrase: {"zh": self.chinese, "en": self.phrase}}

    def render(self, language, labels=None):
        directive = {"labels": labels or [self.entry], "language": language}
        entries = LAYOUT.plan(directive, {}, self.font, self.terms, 800, 400)
        AUDITOR.validate_ledger(directive, entries, {}, self.font, self.terms, (800, 400))
        return entries

    def test_approved_chinese_and_ordered_bilingual_lines(self):
        for mode, expected in [("en-zh", [self.phrase, self.chinese]),
                               ("zh-en", [self.chinese, self.phrase]), ("zh", [self.chinese])]:
            with self.subTest(language=mode):
                planned, = self.render(mode)
                self.assertEqual(planned["lines"], expected)
                self.assertEqual(planned["expected"], "\n".join(expected))

    def test_wrong_order_and_missing_glossary_do_not_translate(self):
        self.entry["replacement"] = self.phrase + "\n" + self.chinese
        with self.assertRaises(ValueError):
            self.render("zh-en")
        del self.entry["replacement"]
        del self.terms[self.phrase]["zh"]
        for language in ("zh", "zh-en", "en-zh"):
            with self.subTest(language=language), self.assertRaises(ValueError):
                self.render(language)

    def test_two_line_wrap_preserves_all_scientific_atoms(self):
        self.entry.update(action="wrap", box=[0, 0, 247, 48])
        planned, = self.render("en")
        lines = planned["lines"]
        self.assertEqual(len(lines), 2)
        self.assertEqual(" ".join(lines), self.phrase)
        for atom in ("IC50", "pH 7.4", "n = 6", "37 °C", "CO₂"):
            self.assertTrue(any(atom in line for line in lines), atom)
        self.assertEqual(planned["size_px"], 16)
        self.assertLess(abs(len(lines[0]) - len(lines[1])), 9)
        for box in ([0, 0, 20, 30], [0, 0, 320, 12]):
            self.entry["box"] = box
            with self.assertRaises(ValueError):
                self.render("en")

    def test_line_limit_and_disallowed_filename_keys(self):
        self.font["line_limit"] = 1
        with self.assertRaises(ValueError):
            self.render("zh-en")
        for key in ("../panel", "x/y", "LPT1", "A.B", "title\nother", "aux"):
            self.entry["key"] = key
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.render("en")
        self.entry["key"] = "arm"
        other = dict(self.entry, key="ARM", box=[20, 150, 580, 208])
        with self.assertRaises(ValueError):
            self.render("en", [self.entry, other])

    def test_independent_review_rejects_reflow_across_qualifiers(self):
        self.entry.update(action="wrap", box=[0, 0, 360, 52])
        ledger = self.render("en")
        broken = copy.deepcopy(ledger)
        broken[0]["lines"] = ["Serum marker IC50 pH", "7.4 n = 6 37 °C CO₂"]
        with self.assertRaises(ValueError):
            AUDITOR.validate_ledger({"labels": [self.entry], "language": "en"}, broken,
                                    {}, self.font, self.terms, (800, 400))

    def test_approved_glossary_cannot_override_mandatory_qualifiers(self):
        for phrase in ("IC50", "pH 7.4", "n = 6", "37 °C", "CO₂"):
            self.terms[self.phrase]["zh"] = self.chinese.replace(phrase, "").strip()
            with self.subTest(dropped=phrase), self.assertRaises(ValueError):
                self.render("zh")

    def test_greek_subtype_and_case_sensitive_units_survive_rewording(self):
        for source, requested in [("TNF-\u03b1 response", "TNF-\u03b2 response"),
                                  ("Serum signal 4 mW", "Serum signal 4 W")]:
            self.entry.update(original=source, replacement=requested)
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.render("en")
            with self.assertRaises(ValueError):
                AUDITOR.wording(self.entry, {}, "en")

    def test_reversed_comparisons_invented_visits_and_swapped_doses(self):
        for source, replacement in [("CRP p < 0.05", "CRP p > 0.05"),
                                    ("Day 7", "Day 7 or 14"),
                                    ("A: 1 µM, B: 5 µM", "A: 5 µM, B: 1 µM")]:
            self.entry.update(original=source, replacement=replacement)
            with self.subTest(claim=source), self.assertRaises(ValueError):
                self.render("en")
        self.entry.update(original="Serum marker", replacement="SERUM MARKER\nSerum marker")
        with self.assertRaises(ValueError):
            self.render("zh-en")


class TransparencyProof(unittest.TestCase):
    def setUp(self):
        area = Scratch()
        self.addCleanup(area.cleanup)
        self.base = Path(area.name)
        self.src, self.work, self.out = [self.base / folder for folder in ("source", "cache", "release")]
        self.src.mkdir()
        self.work.mkdir()
        self.dirs = ["--inbox", self.src, "--stage", self.work, "--publish", self.out]
        self.case = {"edit_mode": "local_patch", "case_id": 0, "language": "en", "artwork": "dose.png", "filename": "serum label.png",
                     "labels": [{"key": "dose", "box": [4, 4, 170, 44], "action": "replace",
                                 "original": "Dsoe (nM)", "replacement": "Dose (nM)"}],
                     "output_contract": {"properties": {"review": {"type": "object",
                                          "required": ["n", "pixels", "file"], "additionalProperties": False,
                                          "properties": {"n": {"type": "integer"}, "pixels": {"type": "integer"},
                                                         "file": {"type": "string"}}}, "sha256": {"type": "string"}}}}
        write_json(self.src / "case.json", self.case)
        write_json(self.base / "links.json", {"review": {"n": "reviewed", "pixels": "/changed_pixels",
                                                        "file": "figure"}})
        (self.src / "task.md").write_bytes(b"Language: en\nProofread the serum dose axis.\n")
        self.art = self.src / "dose.png"
        self.revision = self.work / "revised.png"
        self.before = Image.new("RGBA", (350, 150), (15, 25, 35, 0))
        self.after = self.before.copy()
        for img, word in [(self.before, "Dsoe (nM)"), (self.after, "Dose (nM)")]:
            pen = ImageDraw.Draw(img)
            pen.text((12, 12), word, font=ImageFont.load_default(), fill=(10, 21, 37, 240))
            pen.line((20, 115, 300, 90), fill=(12, 52, 93, 160), width=2)
        self.before.save(self.art)
        self.after.save(self.revision)

    def command(self, operation, *extras, ok=True):
        cli = [TOOLS / "audit_labels.py"] if operation == "audit" else [TOOLS / "proof.py", operation]
        args = [*cli, *self.dirs, *extras]
        if "--review" in extras:
            run = subprocess.run([sys.executable, "-B", *args], cwd=self.base, capture_output=True, timeout=35)
        else:
            run = local_cli(self.base, args)
        self.assertEqual(run.returncode == 0, ok, run.stderr)
        self.assertNotIn(b"Traceback", run.stderr)
        return run

    def prepare(self):
        for command in ("inspect", "plan-ledger", "prompt-compile"):
            self.command(command)

    def approve(self):
        self.command("diff-strip")
        file = self.work / "observations.json"
        observed = json.loads(file.read_bytes())
        observed["entries"][0]["observed_text"] = "Dose (nM)"
        write_json(file, observed)
        self.command("diff-strip", "--review", file, "--links", self.base / "links.json")
        self.command("audit")

    def test_transparency_replay_and_nested_bindings(self):
        self.prepare()
        self.approve()
        channels = self.before.tobytes(), self.after.tobytes()
        changed = sum(channels[0][i:i+4] != channels[1][i:i+4] for i in range(0, len(channels[0]), 4))
        result = json.loads((self.out / "result.json").read_bytes())
        self.assertEqual(result["case_id"], 0)
        self.assertEqual(result["review"], {"n": 1, "pixels": changed, "file": "serum label.png"})
        self.assertEqual(result["sha256"], hashlib.sha256(self.revision.read_bytes()).hexdigest())
        self.revision.unlink()
        self.command("audit")

    def test_changes_to_hidden_rgb_and_alpha_outside_box_fail(self):
        self.prepare()
        for pixel in ((255, 255, 255, 0), (15, 25, 35, 1)):
            altered = self.after.copy()
            altered.putpixel((300, 80), pixel)
            altered.save(self.revision)
            with self.subTest(pixel=pixel):
                self.command("diff-strip", ok=False)
        hidden_only = self.before.copy()
        hidden_only.putpixel((6, 6), (255, 255, 255, 0))
        hidden_only.save(self.revision)
        self.command("diff-strip", ok=False)

    def test_regenerated_digest_cannot_conceal_forged_proof_strip(self):
        self.prepare()
        self.approve()
        path = self.work / "strips" / "dose.png"
        with Image.open(path) as source:
            altered = source.copy()
        altered.putpixel((0, 0), (0, 0, 0))
        altered.save(path)
        report = self.work / "review.json"
        proof = json.loads(report.read_bytes())
        proof["entries"][0]["strip_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        write_json(report, proof)
        self.command("audit", ok=False)

    def test_bad_resource_file_never_prints_credentials(self):
        folder = self.src / "environment"
        folder.mkdir()
        fake = hashlib.sha256(b"synthetic pharmacology service").hexdigest()
        (folder / "resources.yaml").write_bytes(("measurement_api_key: [" + fake).encode())
        failure = self.command("inspect", ok=False)
        self.assertNotIn(fake.encode(), failure.stdout + failure.stderr)
        self.assertFalse(self.out.exists())
        self.assertNotIn(fake.encode(), (self.work / "figure_digest.md").read_bytes())

    def test_orientation_text_chunks_and_trailing_payloads_cannot_be_published(self):
        self.prepare()
        binary = self.revision.read_bytes()
        self.revision.write_bytes(binary + b"unreviewed patient panel")
        self.command("diff-strip", ok=False)
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Comment", "Confidential biomarker annotation")
        self.after.save(self.revision, pnginfo=metadata)
        self.command("diff-strip", ok=False)
        metadata = Image.Exif()
        metadata[274] = 6
        self.after.save(self.revision, exif=metadata)
        self.command("diff-strip", ok=False)
        self.revision.write_bytes(binary)
        self.approve()
        published = self.out / self.case["filename"]
        published.write_bytes(binary + b"hidden outside the pixel grid")
        self.command("audit", ok=False)

    def test_wrapped_readback_requires_the_displayed_line_break(self):
        self.case["labels"][0].update(action="wrap", original="Serum marker")
        del self.case["labels"][0]["replacement"]
        write_json(self.src / "case.json", self.case)
        for path, word in [(self.art, "Serum marker"), (self.revision, "Serum\nmarker")]:
            image = Image.new("RGBA", (350, 150), "white")
            ImageDraw.Draw(image).multiline_text((10, 8), word, fill="black", font=ImageFont.load_default())
            image.save(path)
        self.prepare()
        self.command("diff-strip")
        sheet = self.work / "observations.json"
        proof = json.loads(sheet.read_bytes())
        for observed, valid in (("Serum marker", False), ("Serum\nmark-er", False),
                                (" Serum \r\nmarker ", True), ("Serum\nmarker", True)):
            proof["entries"][0]["observed_text"] = observed
            write_json(sheet, proof)
            self.command("diff-strip", "--review", sheet, "--links", self.base / "links.json")
            report = json.loads((self.out/"labels_check.json").read_bytes())
            self.assertEqual(report["visual_verified"], valid)
            self.assertEqual(report["checks"][0]["verified"], valid)
        self.command("audit")

    def test_report_must_honor_filename_and_count_constraints(self):
        self.case["output_contract"] = {"figure": {"type": "string", "const": "different.png"},
                                        "reviewed": {"type": "integer", "minimum": 2}}
        write_json(self.src / "case.json", self.case)
        self.prepare()
        self.command("diff-strip")
        worksheet = self.work / "observations.json"
        proof = json.loads(worksheet.read_bytes())
        proof["entries"][0]["observed_text"] = "Dose (nM)"
        write_json(worksheet, proof)
        self.command("diff-strip", "--review", worksheet, ok=False)
        self.assertEqual(json.loads((self.out / "result.json").read_bytes())["status"], "partial")


if __name__ == "__main__":
    unittest.main()

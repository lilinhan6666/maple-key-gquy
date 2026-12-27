import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image, ImageDraw
except ImportError as issue:
    raise RuntimeError("Install Pillow to test figure proofs") from issue


PACKAGE = Path(__file__).resolve().parents[1]
TOOLS = PACKAGE
LOCAL = runpy.run_path(str(PACKAGE / "tests" / "test_visual_gate.py"))["local_cli"]
DEMO = runpy.run_path(str(PACKAGE / "dryrun" / "run_dryrun.py"))
scene, store = DEMO["scene"], DEMO["store"]
PIXELS = runpy.run_path(str(TOOLS / "_pixels.py"))


def read(path):
    return json.loads(path.read_bytes())


class NativeFigure(unittest.TestCase):
    def setUp(self):
        temp = Scratch(prefix="review EC50 ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.source, self.work, self.out = [self.base / key for key in ("source", "proof", "out")]
        self.source.mkdir()
        self.case = DEMO["example"]()
        self.common = ["--inbox", self.source, "--stage", self.work, "--publish", self.out]
        self.edit = self.work / "revised.png"
        (self.source / "task.md").write_bytes("只改血清指标名称，保持图中英文。\n".encode())
        self.blank = self.work / "observations.json"

    def invoke(self, action, *arguments, status=0):
        head = [TOOLS / "audit_labels.py"] if action == "audit" else [TOOLS / "proof.py", action]
        result = LOCAL(self.base, [*head, *self.common, *arguments])
        self.assertEqual(result.returncode, status, (action, result.stdout, result.stderr))
        return result

    def start(self, original=None, edited=None):
        store(self.source / "case.json", self.case)
        src = original if original is not None else scene("Serum markr")
        src.save(self.source / self.case["artwork"])
        for step in ("inspect", "plan-ledger", "prompt-compile"):
            self.invoke(step)
        if edited is None:
            edited = scene("Serum marker")
        if self.edit.suffix == ".jpg":
            edited.save(self.edit, quality=97, subsampling=0)
        else:
            edited.save(self.edit)

    def finish(self, reading="Serum marker", expected_status="completed"):
        self.invoke("diff-strip", "--revision", self.edit)
        observation = read(self.blank)
        observation["entries"][0]["observed_text"] = reading
        store(self.blank, observation)
        self.invoke("diff-strip", "--revision", self.edit, "--review", self.blank)
        self.invoke("audit")
        meta = read(self.out / "result.json")
        self.assertEqual(meta["status"], expected_status)
        self.assertIs(meta["all_present"], True)
        return meta

    def test_exact_five_percent_resize_advisory_and_paired_strip(self):
        self.case["local_composite"] = True
        native = scene("Serum marker").resize((504, 260))
        self.start(edited=native)
        # The aspect change is allowed, but this resampled axis fails the strict exterior check.
        result = self.finish(expected_status="needs_review")
        report = read(self.out/"labels_check.json")
        self.assertTrue(report["strict_exterior"])
        self.assertIn("OUTSIDE_EDIT_DRIFT", [d["code"] for d in report["blocking_defects"]])
        self.assertTrue(any("Resolution" in msg for msg in result["warnings"]))
        evidence = read(self.work / "pixel_review.json")
        model = self.work/"native_returns"/(evidence["candidate"]["image_sha256"]+".png")
        self.assertEqual(self.edit.read_bytes(), model.read_bytes())
        self.assertTrue(evidence["composite"]["applied"])
        self.assertEqual(evidence["composite"]["candidate_size"], [504, 260])
        with Image.open(self.out/"corrected.png") as final:
            self.assertEqual(final.size, (480, 260))
        self.assertGreaterEqual(evidence["grid_corr"], .88)
        self.assertGreaterEqual(evidence["color_cos"], .95)
        with Image.open(self.work / "strips" / "title.png") as strip:
            self.assertEqual(strip.size, (420*9, 47*3))

    def test_over_five_percent_and_redrawn_plot_stop_publication(self):
        self.start(edited=scene("Serum marker").resize((505, 260)))
        problem = self.invoke("diff-strip", status=2)
        self.assertIn(b"Aspect ratio", problem.stderr)
        image = scene("Serum marker")
        ImageDraw.Draw(image).rectangle((100, 75, 430, 200), fill="#563345")
        image.save(self.edit)
        self.invoke("diff-strip", status=2)
        self.assertEqual(read(self.out / "result.json")["status"], "partial")
        self.assertFalse((self.out / "corrected.png").exists())

    def test_low_contrast_background_block_warns_even_when_global_average_is_small(self):
        source = Image.new("RGB", (400, 300), "white")
        draw = ImageDraw.Draw(source)
        for x in range(30, 360, 35):
            draw.rectangle((x, 70, x + 18, 230), fill="#1c4d83")
        edited = source.copy()
        draw = ImageDraw.Draw(edited)
        draw.rectangle((15, 10, 25, 30), fill="black")
        draw.rectangle((40, 240, 345, 290), fill="#cccccc")
        labels = [{"action": "replace", "box": [10, 5, 30, 40]}]
        _, report = PIXELS["native_review"](source, edited, labels)
        self.assertTrue(any("large background changes" in msg for msg in report["warnings"]))

    def test_wide_grid_preserves_ratio_and_excludes_twenty_pixel_padding(self):
        original = scene("Serum markr")
        revised = scene("Serum marker")
        capture = []
        sizes = []
        actual, resize = PIXELS["scores"], Image.Image.resize

        def spy(a, b, mask):
            capture.append(mask.copy())
            return actual(a, b, mask)

        def track(image, size, *args, **kwargs):
            sizes.append(tuple(size))
            return resize(image, size, *args, **kwargs)

        review = PIXELS["native_review"]
        with patch.dict(review.__globals__, {"scores": spy}), patch.object(Image.Image, "resize", track):
            review(original, revised, self.case["labels"])
        self.assertGreaterEqual(sizes.count((96, 52)), 2)
        mask, = capture
        self.assertEqual(mask.getpixel((451, 74)), 0)
        self.assertEqual(mask.getpixel((452, 75)), 255)

    def test_jpeg_input_and_output_are_reopened_as_png(self):
        self.case["artwork"] = "serum.jpeg"
        self.edit = self.work / "native.jpg"
        self.start()
        self.finish()
        with Image.open(self.out / "corrected.png") as delivered:
            self.assertEqual((delivered.format, delivered.mode), ("PNG", "RGB"))
        self.assertTrue(self.edit.read_bytes().startswith(b"\xff\xd8"))

    def test_indexed_gray_and_white_composited_transparency(self):
        gray = scene("Serum markr").convert("L")
        indexed = scene("Serum marker").convert("L").convert("P")
        self.start(gray, indexed)
        self.finish()
        hidden = Image.new("P", (10, 10), 0)
        hidden.putpalette([240, 10, 12, 140, 20, 25])
        hidden.save(self.base / "indexed.png", transparency=0)
        opened = PIXELS["load_art"](self.base / "indexed.png")
        self.assertEqual(PIXELS["white"](opened).getpixel((5, 5)), (255, 255, 255))
        alpha = Image.new("LA", (8, 8), (0, 128))
        alpha.save(self.base / "gray.png")
        gray_alpha = PIXELS["load_art"](self.base / "gray.png")
        self.assertEqual(PIXELS["white"](gray_alpha).getpixel((3, 2)), (127, 127, 127))

    def test_exact_units_and_chemical_subscripts_survive_disk_audit(self):
        original = "Serum markr CO₂ 2 μm at −3 °C"
        proposed = "Serum marker CO₂ 2 μm at −3 °C"
        self.case["labels"][0].update(original=original, replacement=proposed)
        self.start(scene(original), scene(proposed))
        compiled = (self.work / "instructions.txt").read_text(encoding="utf-8")
        self.assertIn("literal symbol", compiled)
        self.assertNotIn("血清", compiled)
        self.invoke("diff-strip")
        review = read(self.blank)
        review["entries"][0]["observed_text"] = proposed.replace("CO₂", "CO2")
        store(self.blank, review)
        self.invoke("diff-strip", "--review", self.blank)
        caution = read(self.out / "labels_check.json")
        self.assertFalse(caution["all_verified"])
        self.assertEqual(caution["verified_count"], 0)
        self.assertTrue(any("wording differs" in v for v in caution["warnings"]))
        self.finish("Serum marker CO₂ 2 µm at -3 ℃", "needs_review")
        self.assertFalse(read(self.out / "labels_check.json")["all_verified"])
        self.finish(proposed)
        self.assertTrue(read(self.out / "labels_check.json")["all_verified"])
        attestation = read(self.work / "review.json")
        attestation["entries"][0]["observed_text"] = "Serum marker CO₂ 2 µm at −3 °C"
        store(self.work / "review.json", attestation)
        self.invoke("audit", status=2)

    def test_locked_glossary_wrap_and_clean_erasure_prompts(self):
        self.case["labels"] = [
            {"key": "translation", "box": [10, 8, 245, 48], "action": "replace", "original": "血清指标"},
            {"key": "dose", "box": [11, 62, 435, 105], "action": "replace",
             "original": "Markr ≤ 5 ± 1 μm", "replacement": "Marker ≤ 5 ± 1 μm"},
            {"key": "title", "box": [12, 110, 354, 171], "action": "wrap",
             "original": "Serum marker after the first infusion of study drug"},
            {"key": "delete", "box": [12, 180, 166, 220], "action": "erase", "original": "Old label"}]
        store(self.source / "terms.json", {"血清指标": {"en": "Serum marker"}})
        self.start()
        text = (self.work / "instructions.txt").read_text(encoding="utf-8")
        for phrase in ("spelling or glossary", "≤ 5 ± 1 μm", "balanced lines", "without ghost marks"):
            self.assertIn(phrase, text)
        self.assertNotIn("血清指标", text)
        self.assertEqual(len(read(self.work / "ledger.json")["labels"][2]["lines"]), 2)

    def test_restricted_publication_keeps_and_audits_the_private_evidence(self):
        public = ["corrected.png", "result.json"]
        self.case["output_contract"].update(allowed_files=public, required_files=public)
        self.start()
        self.finish()
        self.assertEqual({p.name for p in self.out.iterdir()}, set(public))
        private = self.work / "evidence"
        self.assertEqual({p.name for p in private.iterdir()}, {"labels_check.json"})
        (private / "labels_check.json").write_bytes(b"malformed evidence\n")
        self.invoke("audit", status=2)

    def test_missing_required_public_artifact_is_a_blocker(self):
        self.case["output_contract"].update(allowed_files=["corrected.png", "result.json"],
                                            required_files=["corrected.png", "audit.csv"])
        self.start()
        self.invoke("diff-strip")
        review = read(self.blank)
        review["entries"][0]["observed_text"] = "Serum marker"
        store(self.blank, review)
        self.invoke("diff-strip", "--review", self.blank, status=2)
        self.assertEqual(read(self.out / "result.json")["status"], "partial")

    def test_portable_reproduction_reads_originals_and_attested_png(self):
        self.case["output_contract"]["required_files"] = [
            "corrected.png", "result.json", "labels_check.json", "audit.csv", "report.md", "reproduce.py"
        ]
        self.start(edited=scene("Serum marker").resize((720, 390)))
        self.finish()
        fresh, replay = self.base / "fresh proof", self.base / "replay"
        process = subprocess.run([sys.executable, "-B", self.out / "reproduce.py", "--inbox", self.source,
                                  "--stage", fresh, "--publish", replay], cwd=self.base,
                                 capture_output=True, timeout=60)
        self.assertEqual(process.returncode, 0, process.stderr)
        for name in ("corrected.png", "result.json", "labels_check.json", "audit.csv", "report.md", "reproduce.py"):
            self.assertEqual((self.out / name).read_bytes(), (replay / name).read_bytes(), name)
        self.assertEqual(read(fresh / "review.json"), read(self.work / "review.json"))


if __name__ == "__main__":
    unittest.main()

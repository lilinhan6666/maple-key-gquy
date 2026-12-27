import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import runpy
import secrets
import subprocess
import tempfile
import unittest
from pathlib import Path
from random import Random
from unittest.mock import patch

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFont
except ImportError as problem:
    raise RuntimeError("Pillow is required for the clinical figure fixtures") from problem


TOOLS = Path(__file__).resolve().parents[1]
ID = "Serum-β/0007"
TEXT = {"title": "Serum marker", "fixed": "IC50 at pH 7.4"}
LABELS = [
    {"key": "title", "box": [20, 10, 500, 54], "action": "replace",
     "original": "Serum markr", "replacement": TEXT["title"]},
    {"key": "old", "box": [20, 100, 240, 144], "action": "erase", "original": "Outdated result"},
    {"key": "fixed", "box": [20, 190, 470, 230], "action": "keep", "original": TEXT["fixed"]},
]


def dump(path, value):
    path.write_bytes((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def noisy_rgb(panel):
    """Apply reproducible, independently signed channel offsets across the entire canvas."""
    samples = Random(734).randbytes(panel.width * panel.height * 3)
    noise = Image.frombytes("RGB", panel.size, samples).point(lambda n: 125 + n % 7)
    return ImageChops.add(panel, noise, offset=-128)


def local_cli(directory, args):
    """Exercise the same parser and exit path without a new interpreter for every variant."""
    argv = list(map(str, args))
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.callback(os.chdir, Path.cwd())
        os.chdir(directory)
        stack.enter_context(patch.object(sys, "argv", argv))
        stack.enter_context(patch.object(sys, "path", [str(TOOLS), *sys.path]))
        stack.enter_context(patch.dict(sys.modules))
        for name in ("_lettering", "_proof_inputs", "audit_labels"):
            sys.modules.pop(name, None)
        stack.enter_context(contextlib.redirect_stdout(output))
        stack.enter_context(contextlib.redirect_stderr(errors))
        try:
            runpy.run_path(argv[0], run_name="__main__")
        except SystemExit as stopped:
            status = stopped.code
        else:
            status = 0
    return subprocess.CompletedProcess(argv, status, output.getvalue().encode(), errors.getvalue().encode())


def clinical_panel():
    image = Image.new("RGB", (800, 400), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=16)
    except TypeError:
        font = ImageFont.load_default()
    for label in LABELS:
        x, y = label["box"][:2]
        draw.text((x + 4, y + 6), label["original"], fill="#183446", font=font)
    draw.line([(530, 90), (530, 320), (762, 320)], fill="#213943", width=2)
    curve = [(545, 110), (591, 122), (640, 171), (685, 262), (739, 290)]
    draw.line(curve, fill="#006ca5", width=3)
    for x, y in curve:
        draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill="#19446b")
    draw.text((605, 332), "Dose (nM)", fill="#183446", font=font)
    revised = image.copy()
    pen = ImageDraw.Draw(revised)
    for label in LABELS[:2]:
        x, y, right, bottom = label["box"]
        pen.rectangle((x, y, right - 1, bottom - 1), fill="white")
        if label["action"] == "replace":
            pen.text((x + 4, y + 6), label["replacement"], fill="#183446", font=font)
    return image, revised


class ClinicalProofGate(unittest.TestCase):
    external = False

    def setUp(self):
        scratch = Scratch()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.inbox, self.stage, self.publish = [self.root / d for d in ("source", "work", "delivery")]
        (self.inbox / "environment").mkdir(parents=True)
        self.stage.mkdir()
        self.dirs = ["--inbox", self.inbox, "--stage", self.stage, "--publish", self.publish]
        self.case = {"edit_mode": "local_patch", "case_id": ID, "language": "en", "artwork": "panel.png", "filename": "corrected.png",
                     "labels": copy.deepcopy(LABELS), "output_contract": {"Figure": "string", "Checked": "integer"},
                     "proof_links": {"Figure": "figure", "Checked": "reviewed"}}
        self.write_case()
        self.scope = {"languages": ["en"], "actions": ["replace", "erase", "wrap", "keep"],
                      "max_area_fraction": 0.35}
        self.font = {"family": "Arial", "size_px": 16, "min_px": 12, "line_limit": 2}
        dump(self.inbox / "capability_scope.json", self.scope)
        dump(self.inbox / "font_rules.json", self.font)
        dump(self.inbox / "terms.json", {})
        (self.inbox / "task.md").write_bytes("仅修正血清指标图中的指定文字，成图必须保持英文。\n".encode())
        self.secret = secrets.token_hex(22).encode()
        (self.inbox / "environment" / "resources.yaml").write_bytes(
            b"image_service:\n  api_" + b"key: " + self.secret + b"\n")
        self.source_file, self.candidate = self.inbox / "panel.png", self.stage / "revised.png"
        self.sheet, self.publication = self.stage / "observations.json", self.publish / "corrected.png"
        original, revised = clinical_panel()
        original.save(self.source_file)
        revised.save(self.candidate)

    def write_case(self):
        dump(self.inbox / "case.json", self.case)

    def hashes(self):
        return {p.relative_to(self.inbox): digest(p) for p in self.inbox.rglob("*") if p.is_file()}

    def cli(self, *args, ok=True):
        if self.external or "--help" in args or "repair-fringe" in args or ("--review" in args and ok):
            result = subprocess.run([sys.executable, "-B", *args], cwd=self.root, capture_output=True, timeout=35)
        else:
            result = local_cli(self.root, args)
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        self.assertNotIn(b"Traceback (most recent call last)", result.stderr, result.stderr)
        if ok is not None:
            self.assertEqual(result.returncode == 0, ok, f"{args!r}\n{result.stdout!r}\n{result.stderr!r}")
        return result

    def run_step(self, command, *extras, ok=True):
        return self.cli(TOOLS / "proof.py", command, *self.dirs, *extras, ok=ok)

    def check(self, ok=True):
        return self.cli(TOOLS / "audit_labels.py", *self.dirs, ok=ok)

    def partial(self):
        record = load(self.publish / "result.json")
        self.assertEqual((record["case_id"], record["status"]), (ID, "partial"))

    def prepare(self):
        previous = {f.name: f.read_bytes() for f in self.publish.glob("*") if f.is_file()}
        self.run_step("inspect")
        self.assertEqual(previous, {f.name: f.read_bytes() for f in self.publish.glob("*") if f.is_file()})
        self.run_step("plan-ledger")
        self.run_step("prompt-compile")

    def observed(self):
        self.run_step("diff-strip")
        self.partial()
        readback = load(self.sheet)
        self.assertEqual(readback["zoom"], 3)
        selection = self.candidate
        if load(self.stage/"edit_request.json")["edit_mode"] == "full_frame":
            evidence = load(self.stage/"pixel_review.json")
            if evidence["composite"]["applied"]:
                selection = self.stage/"clustered.png"
            self.assertEqual(evidence["candidate"]["image_sha256"], digest(self.candidate))
        self.assertEqual(readback["image_sha256"], digest(selection))
        self.assertCountEqual([entry["key"] for entry in readback["entries"]], ["title", "old", "fixed"])
        for entry in readback["entries"]:
            self.assertEqual(entry["strip_sha256"], digest(self.stage / "strips" / (entry["key"] + ".png")))
            if entry["key"] == "old":
                self.assertIs(entry["erased"], False)
                entry["erased"] = True
            else:
                self.assertIsNone(entry["observed_text"])
                entry["observed_text"] = TEXT[entry["key"]]
        return readback

    def submit(self, record, ok=True):
        dump(self.sheet, record)
        self.run_step("diff-strip", "--review", self.sheet, ok=ok)

    def finish(self):
        self.prepare()
        self.submit(self.observed())
        self.check()

    def reject_plan(self):
        self.write_case()
        for stage in ("inspect", "plan-ledger", "prompt-compile"):
            if self.run_step(stage, ok=None).returncode:
                return
        self.fail("Invalid clinical label request reached the edit prompt")

    def test_full_frame_rgb_jitter_warns_without_downgrading_the_review(self):
        self.case["edit_mode"] = "full_frame"
        self.case["local_composite"] = True
        self.write_case()
        original, edited = clinical_panel()
        noisy = noisy_rgb(edited)
        anchor = LABELS[2]["box"]
        delta = ImageChops.difference(original.crop(anchor), noisy.crop(anchor))
        self.assertEqual(delta.getextrema(), ((0, 3),) * 3)
        noisy.save(self.candidate)
        self.finish()
        receipt = self.publish / "result.json"
        result = load(receipt)
        self.assertEqual(result["status"], "completed")
        self.assertIs(result["all_present"], True)
        self.assertTrue(result["warnings"])
        self.assertNotEqual(self.candidate.read_bytes(), self.publication.read_bytes())
        self.assertEqual((self.stage/"clustered.png").read_bytes(), self.publication.read_bytes())
        with Image.open(self.publication) as delivered:
            self.assertEqual(delivered.crop(anchor).tobytes(), original.crop(anchor).tobytes())
            self.assertEqual(delivered.crop((521, 80, 775, 344)).tobytes(),
                             original.crop((521, 80, 775, 344)).tobytes())
            self.assertNotEqual(delivered.crop(LABELS[0]["box"]).tobytes(),
                                original.crop(LABELS[0]["box"]).tobytes())
        report = self.stage / "pixel_review.json"
        metrics = load(report)
        self.assertEqual(metrics["image_sha256"], digest(self.publication))
        self.assertEqual(metrics["warnings"], result["warnings"])
        self.assertGreater(metrics["candidate"]["changed_outside"], 100000)
        self.assertLessEqual(metrics["candidate"]["mean_abs_rgb"], 3)
        self.assertLess(metrics["changed_outside"], metrics["candidate"]["changed_outside"])
        self.assertTrue(metrics["composite"]["applied"])
        dump(report, dict(metrics, changed_outside=metrics["changed_outside"] + 1))
        self.check(ok=False)
        dump(report, metrics)
        dump(receipt, dict(result, warnings=[]))
        self.check(ok=False)

    def test_local_patch_is_strict_and_full_frame_can_be_declared_at_compile_time(self):
        before = self.hashes()
        noisy_rgb(clinical_panel()[1]).save(self.candidate)
        self.prepare()
        self.run_step("diff-strip", ok=False)
        self.partial()
        self.assertEqual(self.hashes(), before)
        del self.case["edit_mode"]
        self.write_case()
        before = self.hashes()
        self.prepare()
        self.run_step("prompt-compile", "--edit-mode", "full_frame")
        self.submit(self.observed())
        self.check()
        self.assertEqual(self.hashes(), before)
        self.assertTrue(load(self.publish / "result.json")["warnings"])
        self.run_step("prompt-compile")
        self.check()
        self.assertEqual(load(self.stage / "edit_request.json")["edit_mode"], "full_frame")

    def test_full_frame_rejects_low_correlation_but_flags_curve_damage_and_noise(self):
        self.case["edit_mode"] = "full_frame"
        self.write_case()
        self.prepare()
        original, edited = clinical_panel()
        block, curve = edited.copy(), edited.copy()
        block.paste("#8c1223", (260, 255, 480, 375))
        # Remove a thin section of the dose curve without touching any editable region.
        curve.paste("white", (643, 176, 683, 258))
        changed = ImageChops.difference(edited, curve).convert("L")
        self.assertTrue(0 < sum(changed.histogram()[1:]) < edited.width * edited.height * 0.02)
        for defect, panel in (("paint", block), ("curve", curve), ("noise only", original)):
            with self.subTest(defect=defect):
                noisy_rgb(panel).save(self.candidate)
                self.run_step("diff-strip", ok=defect != "paint")
                if defect != "paint":
                    self.assertTrue(load(self.stage/"pixel_review.json")["warnings"])
                self.partial()
                self.assertFalse(self.publication.exists())

    def test_full_frame_records_alpha_variation_outside_edits(self):
        self.case["edit_mode"] = "full_frame"
        self.write_case()
        original, edited = clinical_panel()
        original.convert("RGBA").save(self.source_file)
        revised = noisy_rgb(edited).convert("RGBA")
        revised.putpixel((640, 171), (*revised.getpixel((640, 171))[:3], 254))
        revised.save(self.candidate)
        self.prepare()
        self.run_step("diff-strip")
        self.assertTrue(any("Alpha" in v for v in load(self.stage/"pixel_review.json")["warnings"]))
        self.partial()

    def test_reviewed_stray_pixel_restoration_is_sparse_and_requires_fresh_strips(self):
        self.prepare()
        self.run_step("diff-strip")
        with Image.open(self.candidate) as panel:
            revision = panel.copy()
        revision.putpixel((776, 371), (31, 77, 98))
        revision.save(self.candidate)
        before = digest(self.candidate)
        coordinates = self.stage/"reviewed.json"
        for pixels in ([[42, 50]], [[776, 371], [776, 371]], [[800, 390]]):
            dump(coordinates, {"image_sha256": before, "pixels": pixels})
            self.run_step("repair-fringe", "--pixels", coordinates, ok=False)
        dump(coordinates, {"image_sha256": before, "pixels": [[776, 371]]})
        self.run_step("repair-fringe", "--pixels", coordinates)
        self.assertEqual(before, digest(self.candidate))
        fixed = self.stage/"repaired.png"
        self.run_step("diff-strip", "--revision", fixed)
        self.assertEqual(load(self.sheet)["image_sha256"], digest(fixed))
        self.assertFalse(load(self.publish/"result.json")["all_present"])

    def test_utf16_and_soft_font_notice_preserve_verified_completion(self):
        self.font.update(min_px=16)
        dump(self.inbox/"font_rules.json", self.font)
        self.case["output_contract"].update(all_present="boolean", provenance="string", uncertainty="string")
        (self.inbox/"case.json").write_bytes(json.dumps(self.case).encode("utf-16"))
        (self.inbox/"task.md").write_bytes("Language: en".encode("utf-16"))
        self.finish()
        self.assertTrue(load(self.stage/"advisories.json")["at_minimum_font"])
        self.assertTrue(load(self.publish/"result.json")["all_present"])
        self.run_step("inspect")
        self.check()
        self.assertEqual(load(self.publish/"result.json")["status"], "completed")
        self.assertNotIn(self.secret, (self.stage/"edit_request.json").read_bytes())
        result = load(self.publish/"result.json")
        dump(self.publish/"result.json", dict(result, all_present=False))
        self.check(ok=False)

    def test_advisory_reruns_preserve_verified_delivery_until_inputs_change(self):
        self.finish()
        published = {p.name: p.read_bytes() for p in self.publish.iterdir()}
        for command in ("inspect", "plan-ledger", "prompt-compile"):
            with self.subTest(command=command):
                self.run_step(command)
                self.assertEqual({p.name: p.read_bytes() for p in self.publish.iterdir()}, published)
                self.check()
        (self.inbox / "task.md").write_bytes(b"Keep all IC50 labels and review the new title.\n")
        self.run_step("inspect")
        self.assertEqual({p.name: p.read_bytes() for p in self.publish.iterdir()}, published)
        self.check(ok=False)
        self.run_step("plan-ledger")
        self.partial()
        self.assertFalse(load(self.publish / "result.json")["all_present"])

    def test_edit_request_must_match_verified_source_instructions_and_editable_boxes(self):
        self.finish()
        request = self.stage / "edit_request.json"
        original = load(request)
        for key, value in (("source", "revised.png"), ("source_sha256", digest(self.candidate)),
                           ("instructions", "other.txt"), ("instructions_sha256", digest(self.source_file)),
                           ("language", "zh"), ("mode", "redraw"), ("return_file", "other.png"),
                           ("regions", [item["box"] for item in LABELS]), ("extra", "unexpected")):
            with self.subTest(field=key):
                dump(request, dict(original, **{key: value}))
                self.check(ok=False)
        request.unlink()
        self.check(ok=False)
        self.run_step("prompt-compile")
        self.assertEqual(load(request), original)
        self.partial()

    def test_full_rgb_replay_strip_geometry_secret_hygiene_and_exact_bindings(self):
        self.external = True
        before = self.hashes()
        self.finish()
        self.assertEqual(self.hashes(), before)
        self.assertEqual({f.name for f in self.publish.iterdir()}, {"result.json", "corrected.png", "labels_check.json"})
        receipt = load(self.publish / "result.json")
        self.assertTrue(receipt["contract_valid"])
        report = load(self.publish/"labels_check.json")
        self.assertTrue(report["strict_exterior"])
        self.assertEqual(report["blocking_defects"], [])
        self.assertTrue(report["visual_verified"] and report["all_verified"])
        self.assertEqual(receipt["output_contract_check"]["needs_agent_mapping"], [])
        self.assertEqual({item["path"] for item in receipt["artifacts"]},
                         {p.name for p in self.publish.iterdir()} - {"result.json"})
        self.assertEqual({item["path"] for item in receipt["sources"]}, {p.as_posix() for p in before})
        self.assertEqual({key: receipt[key] for key in receipt["output_contract_check"]["computed_fields"]},
                         {"case_id": ID, "status": "completed", "all_present": True,
            "provenance": "panel.png",
            "uncertainty": 'Visual readings come from the reviewer. The pixel audit cannot infer the wording.',
            "Figure": "corrected.png", "Checked": 3})
        with Image.open(self.publication) as actual, Image.open(self.candidate) as candidate:
            self.assertEqual(actual.size, (800, 400))
            self.assertEqual(actual.convert("RGBA").tobytes(), candidate.convert("RGBA").tobytes())
        prompt = (self.stage / "instructions.txt").read_text(encoding="utf-8")
        self.assertIsNone(re.search("[\u3400-\u9fff]", prompt))
        self.assertIn(TEXT["title"], prompt)
        self.assertIn(TEXT["fixed"], prompt)
        ledger = load(self.stage / "ledger.json")["labels"]
        self.assertEqual({item["key"]: item["expected"] for item in ledger}, {**TEXT, "old": ""})
        for item in LABELS:
            left, top, right, bottom = item["box"]
            with Image.open(self.stage / "strips" / (item["key"] + ".png")) as proof:
                width, height = 3 * (right - left), 3 * (bottom - top)
                self.assertEqual((proof.mode, proof.size), ("RGB", (width * 3, height)))
                with Image.open(self.source_file) as original, Image.open(self.candidate) as revised:
                    before, after = original.crop(item["box"]), revised.crop(item["box"])
                    changes = ImageChops.difference(before, after)
                    for index, crop in enumerate((before, after, changes)):
                        part = proof.crop((index * width, 0, (index + 1) * width, height))
                        self.assertEqual(part.tobytes(), crop.resize((width, height), resample=0).tobytes())
        for folder in (self.stage, self.publish):
            for artifact in folder.rglob("*"):
                if artifact.is_file():
                    self.assertNotIn(self.secret, artifact.read_bytes(), artifact.name)

    def test_en_lock_rejects_chinese_output_and_unauthorized_glossary_guess(self):
        self.case["labels"][0]["replacement"] = "血清标志物"
        self.reject_plan()
        del self.case["labels"][0]["replacement"]
        self.reject_plan()
        self.case["labels"][0]["replacement"] = "Other marker"
        dump(self.inbox / "terms.json", {"Serum markr": {"en": "Serum marker"}})
        self.reject_plan()

    def test_qualifiers_and_subscripts_survive_a_spelling_correction(self):
        source = "Serum markr IC50 pH 7.4 n = 6 37 °C CO₂"
        desired = source.replace("markr", "marker")
        self.case["labels"][0]["original"] = source
        for term, substitution in [("IC50", ""), ("pH 7.4", "pH 7.1"), ("n = 6", ""),
                                   ("37 °C", "37"), ("CO₂", "CO2")]:
            with self.subTest(qualifier=term):
                self.case["labels"][0]["replacement"] = desired.replace(term, substitution)
                self.reject_plan()

    def test_scope_bounds_keepout_and_geometry_guards(self):
        for box in ([0, 0, 800, 400], [0, 0, 795, 300], [24, 104, 68, 135],
                    [-1, 10, 200, 40], [10, 10, 10, 40], [600, 380, 802, 401]):
            with self.subTest(box=box):
                self.case["labels"][0]["box"] = box
                self.reject_plan()
        self.case["labels"] = copy.deepcopy(LABELS)
        self.scope["actions"] = ["keep", "replace"]
        dump(self.inbox / "capability_scope.json", self.scope)
        self.reject_plan()

    def test_task_resource_and_font_constraints_are_binding(self):
        resource = self.inbox / "environment" / "resources.yaml"
        for rule in ({"languages": ["zh"]}, {"actions": ["keep", "replace"]},
                     {"max_pixels": 319999}, {"fonts": ["Serif"]}, {"max_area_fraction": 0.01}):
            with self.subTest(constraint=rule):
                dump(resource, {"figure_proof": rule, "api_key": self.secret.decode("ascii")})
                self.reject_plan()
        resource.write_bytes(b"{}\n")
        task = self.inbox / "task.md"
        task.write_bytes("目标语言：zh\n".encode())
        self.reject_plan()
        task.write_bytes(b"Language: en\n")
        dump(self.inbox / "font_rules.json", {**self.font, "min_px": 20})
        self.reject_plan()

    def test_unmapped_contract_field_never_upgrades_partial_status(self):
        self.case["output_contract"]["ClinicianSignoff"] = "string"
        self.write_case()
        self.prepare()
        self.submit(self.observed(), ok=False)
        self.partial()
        self.check(ok=False)

    def test_incomplete_stale_and_mismatched_reviews_warn_without_false_signoff(self):
        self.prepare()
        valid = self.observed()
        variants = [{"all_ok": True}, dict(valid, zoom=2), dict(valid, entries=valid["entries"][:-1]),
                    dict(valid, entries=valid["entries"] + valid["entries"][:1]),
                    dict(valid, image_sha256="a" * 64)]
        for name, field, replacement in [("title", "observed_text", "Serum markr"),
                                         ("old", "erased", False), ("old", "erased", 1),
                                         ("fixed", "observed_text", "IC50 at pH 7.5"),
                                         ("title", "strip_sha256", "b" * 64)]:
            record = copy.deepcopy(valid)
            entry = next(e for e in record["entries"] if e["key"] == name)
            entry[field] = replacement
            variants.append(record)
        for index, candidate in enumerate(variants):
            with self.subTest(candidate=index):
                self.submit(candidate)
                self.check()
                report = load(self.publish/"labels_check.json")
                self.assertFalse(report["visual_verified"])
                self.assertTrue(report["warnings"])
                receipt = load(self.publish/"result.json")
                self.assertEqual(receipt["status"], "needs_review")
                self.assertTrue(receipt["contract_valid"] and receipt["all_present"])
        self.submit(valid)
        self.check()

    def test_pixel_conservation_refuses_data_changes_and_unedited_regions(self):
        self.prepare()
        good = self.candidate.read_bytes()
        for defect in ("changed_curve", "changed_anchor", "no_edits", "different_size", "old_not_erased"):
            with self.subTest(defect=defect):
                self.candidate.write_bytes(good)
                with Image.open(self.candidate) as panel:
                    edited = panel.copy()
                if defect == "changed_curve":
                    edited.putpixel((640, 171), (255, 212, 32))
                elif defect == "changed_anchor":
                    edited.putpixel((26, 200), (255, 0, 0))
                elif defect == "no_edits":
                    with Image.open(self.source_file) as source:
                        edited = source.copy()
                elif defect == "different_size":
                    edited = edited.crop((0, 0, 799, 400))
                else:
                    with Image.open(self.source_file) as source:
                        edited.paste(source.crop(LABELS[1]["box"]), LABELS[1]["box"][:2])
                edited.save(self.candidate)
                self.run_step("diff-strip", ok=False)
                self.partial()

    def test_image_revision_invalidates_finished_observations(self):
        self.prepare()
        review = self.observed()
        with Image.open(self.candidate) as panel:
            revised = panel.copy()
        revised.putpixel((22, 12), (1, 2, 3))
        revised.save(self.candidate)
        self.submit(review)
        self.check()
        report = load(self.publish/"labels_check.json")
        self.assertFalse(report["visual_verified"])
        self.assertTrue(any("stale" in w.lower() for w in report["warnings"]))

    def test_standalone_audit_reopens_proofs_outputs_and_case_rules(self):
        self.finish()
        result_path = self.publish / "result.json"
        strip = self.stage / "strips" / "title.png"
        review_path = self.stage / "review.json"
        for path in (review_path, strip, self.publication, result_path, self.stage / "ledger.json",
                     self.inbox / "font_rules.json", self.inbox / "task.md", self.source_file):
            with self.subTest(modified=path.name):
                prior = path.read_bytes()
                try:
                    if path == review_path:
                        dump(path, {"all_ok": True})
                    elif path == result_path:
                        dump(path, {**load(path), "Checked": 2})
                    elif path.suffix == ".png":
                        with Image.open(path) as original:
                            panel = original.convert("RGB")
                        panel.putpixel((0, 0), (129, 64, 20))
                        panel.save(path)
                    elif path == self.stage / "ledger.json":
                        altered = load(path)
                        altered["labels"][0]["expected"] = "Wrong endpoint"
                        dump(path, altered)
                    else:
                        path.write_bytes(prior + b"\n")
                    self.check(ok=False)
                finally:
                    path.write_bytes(prior)
        for extra in ("corrected_zh.png", "draft.jpg", "internal.json"):
            with self.subTest(extra=extra):
                unwanted = self.publish / extra
                unwanted.write_bytes(self.candidate.read_bytes())
                self.check(ok=False)
                unwanted.unlink()
        self.check()

    def test_help_for_toolbox_and_gate(self):
        for name in ("proof.py", "audit_labels.py"):
            self.cli(TOOLS / name, "--help")
        for step in ("inspect", "plan-ledger", "prompt-compile", "diff-strip"):
            self.cli(TOOLS / "proof.py", step, "--help")


if __name__ == "__main__":
    unittest.main()

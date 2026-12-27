import sys; sys.dont_write_bytecode = True

import json
import runpy
import unittest
from unittest.mock import patch
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError as issue:
    raise RuntimeError("Install Pillow to run the clinical proof tests") from issue


BASE = Path(__file__).resolve().parents[1]
NATIVE = runpy.run_path(str(BASE/"tests"/"test_native.py"))
Scratch = NATIVE["Scratch"]
run = NATIVE["LOCAL"]
scene, store, read = (NATIVE[k] for k in ("scene", "store", "read"))


class AdaptiveProof(unittest.TestCase):
    def setUp(self):
        area = Scratch()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.source, self.work, self.out = [self.root/k for k in ("raw", "work", "release")]
        self.source.mkdir()
        self.case = NATIVE["DEMO"]["example"]()
        for key in ("edit_mode", "filename"):
            del self.case[key]
        self.case["output_contract"] = {
            "figure": {"type": "path", "required": True, "value": "figure.png"},
            "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}
        self.paths = ["--inbox", self.source, "--stage", self.work, "--publish", self.out]
        self.draft = self.work/"revised.png"

    def invoke(self, action, *extra, ok=True):
        head = [BASE/"audit_labels.py"] if action == "verify" else [BASE/"proof.py", action]
        with patch("shutil.which", return_value=None):
            result = run(self.root, [*head, *self.paths, *extra])
        self.assertEqual(result.returncode, 0 if ok else 2, (head, result.stdout, result.stderr))

    def build(self):
        store(self.source/"case.json", self.case)
        (self.source/"task.md").write_bytes("仅改图中血清标题".encode())
        scene("Serum markr").save(self.source/"panel.png")
        for step in ("inspect", "plan-ledger", "prompt-compile"):
            self.invoke(step)
        scene("Serum marker").save(self.draft)
        self.assertEqual(read(self.work/"edit_request.json")["edit_mode"], "full_frame")
        self.assertEqual(read(self.work/"route.json")["route"], "full_canvas")

    def test_zero_box_intake_is_read_only_and_discloses_no_secrets(self):
        self.invoke("inspect")
        self.assertFalse(any(self.source.iterdir()))
        self.assertFalse(self.out.exists())
        self.assertTrue((self.work/"figure_digest.md").is_file())
        self.assertEqual(read(self.work/"figure.starter.json")["labels"], [])

    def test_nested_file_contract_and_non_destructive_tiled_review(self):
        self.case["labels"][0]["grid"] = [25, 31, 900, 210]
        del self.case["labels"][0]["box"]
        self.build()
        before = (self.out/"result.json").read_bytes()
        self.invoke("audit-only")
        self.assertEqual(before, (self.out/"result.json").read_bytes())
        self.assertEqual(len(list((self.work/"tiles").glob("*.png"))), 4)
        self.assertTrue((self.work/"diff_heatmap.png").exists())
        review = read(self.work/"observations.json")
        review["entries"][0]["observed_text"] = "Serum marker"
        store(self.work/"readback.json", review)
        self.invoke("finalize", "--review", self.work/"readback.json")
        self.invoke("verify")
        self.assertEqual({f.name for f in self.out.iterdir()}, {"figure.png", "labels_check.json", "result.json"})
        record = read(self.out/"labels_check.json")
        self.assertTrue(record["all_verified"] and record["visual_verified"])
        self.assertEqual(record["blocking_defects"], [])
        self.assertEqual(read(self.out/"result.json")["status"], "completed")
        self.assertEqual(record["labels"], record["checks"])
        self.assertEqual(record["verified_count"], 1)
        self.assertEqual(record["pixel_audit"]["grid_corr_target"], .88)
        self.assertEqual(record["pixel_audit"]["color_cos_target"], .92)
        self.assertIn("changed_ratio", record["pixel_audit"])

    def test_unlocated_recursive_glossary_with_swapped_qualifier_order(self):
        self.case.pop("language")
        self.case["title"] = "按确认词表转中文"
        self.case["labels"] = []
        (self.source/"clinical").mkdir()
        store(self.source/"clinical"/"terms.json", {"serum": {"terms": [
            {"source": "CO₂ dose 3 μm", "target": "剂量 3 μm CO₂"}]}})
        (self.source/"clinical"/"terms.csv").write_bytes("original,zh\nControl,对照\n".encode())
        self.build()
        self.assertEqual(read(self.work/"route.json")["scenario"], "glossary_translate")
        self.assertEqual(len(read(self.work/"ledger.json")["labels"]), 2)
        self.invoke("audit-only")
        review = read(self.work/"observations.json")
        for item, entry in zip(review["entries"], read(self.work/"ledger.json")["labels"]):
            item["observed_text"] = "\n".join(entry["lines"])
        store(self.work/"readback.json", review)
        self.invoke("finalize", "--review", self.work/"readback.json")
        self.invoke("verify")
        report = read(self.out/"labels_check.json")
        self.assertEqual(report["pixel_audit"]["grid_corr_target"], .78)
        self.assertEqual(report["pixel_audit"]["color_cos_target"], .85)
        self.assertEqual(report["total_labels"], 2)

    def test_formula_approval_is_distinct_from_literal_readback(self):
        self.case.update(title="公式校正", language="zh")
        self.case["labels"][0].update(original="CO2", replacement="CO₂")
        self.build()
        self.assertEqual(read(self.work/"route.json")["scenario"], "formula_fix")
        self.invoke("audit-only")
        review = read(self.work/"observations.json")
        for reading, matched in (("CO2", False), ("CO₂", True)):
            review["entries"][0]["observed_text"] = reading
            store(self.work/"readback.json", review)
            self.invoke("finalize", "--review", self.work/"readback.json")
            self.invoke("verify")
            self.assertEqual(read(self.out/"labels_check.json")["all_verified"], matched)
        self.case["labels"][0]["replacement"] = "CO₃"
        store(self.source/"case.json", self.case)
        self.invoke("inspect")
        self.invoke("plan-ledger", ok=False)

    def test_text_only_checks_approved_words_and_pixels_without_visual_attestation(self):
        self.case["allow_text_only"] = False
        self.build()
        self.invoke("finalize", "--text-only")
        self.invoke("verify")
        report = read(self.out/"labels_check.json")
        self.assertFalse(report["visual_verified"])
        self.assertFalse(report["text_only"])
        self.assertFalse(report["all_verified"])
        self.assertTrue(report["warnings"])
        self.assertIsNone(report["checks"][0]["actual_text"])
        self.case["allow_text_only"] = True
        self.build()
        self.invoke("finalize", "--text-only")
        self.invoke("verify")
        result = read(self.out/"result.json")
        self.assertFalse(result["visual_verified"])
        self.assertEqual(result["status"], "needs_review")
        self.assertTrue(result["contract_valid"] and result["all_present"])
        self.assertTrue(result["uncertainty"] and result["warnings"])
        facts = read(self.out/"labels_check.json")
        self.assertFalse(facts["all_verified"] or facts["visual_verified"])
        self.assertEqual(facts["verified_count"], 0)
        self.assertEqual(facts["checks"][0]["status"], "failed")
        self.assertIsNone(facts["checks"][0]["actual_text"])
        self.assertEqual(facts["checks"][0]["actual_text_source"], "unobserved")
        facts["visual_verified"] = True
        store(self.out/"labels_check.json", facts)
        self.invoke("verify", ok=False)

    def test_second_round_crop_composite_and_bounded_clone_repair(self):
        self.build()
        extra = ["--round", "2", "--revision", self.draft]
        self.invoke("crop-context", *extra, ok=False)
        self.invoke("diff-strip")
        self.invoke("crop-context", "--key", "title", *extra)
        folder = self.work/"crops-2"
        info = read(folder/"plan.json")["crops"][0]
        with Image.open(folder/"title.png") as image:
            self.assertEqual(image.width, image.height)
            self.assertGreaterEqual(image.width, 1024)
            rect = info["target_pixels"]
            ImageDraw.Draw(image).rectangle(rect, fill="#002266")
            image.save(folder/info["return_file"])
        self.invoke("compose-crops", *extra)
        with Image.open(self.draft) as original, Image.open(self.work/"composite-2.png") as revised:
            delta = ImageChops.difference(original, revised)
            self.assertIsNotNone(delta.getbbox())
            delta.paste("black", tuple(info["box"]))
            self.assertIsNone(delta.getbbox())
        plan = {"image_sha256": read(self.work/"observations.json")["image_sha256"],
                "repairs": [{"key": "title", "box": [23, 19, 28, 27], "clone_from": [0, 0]}]}
        store(self.work/"repairs.json", plan)
        self.invoke("touch-up", "--repairs", self.work/"repairs.json")
        self.assertTrue((self.work/"touched.png").exists())
        plan["repairs"][0]["box"] = [10, 230, 15, 236]
        store(self.work/"repairs.json", plan)
        self.invoke("touch-up", "--repairs", self.work/"repairs.json", ok=False)

    def test_edge_ink_and_review_hash_differences_are_disclosed(self):
        self.case["title"] = "长标题和阈值删除"
        self.case["labels"][0]["box"][1] = 0
        self.build()
        image = scene("Serum marker")
        image.putpixel((23, 1), (0, 0, 0))
        image.save(self.draft)
        self.invoke("diff-strip")
        sheet = self.work/"observations.json"
        observation = read(sheet)
        observation["entries"][0].update(observed_text="Serum marker", strip_sha256="0"*64)
        store(sheet, observation)
        self.invoke("finalize", "--review", sheet)
        self.invoke("verify")
        report = read(self.out/"labels_check.json")
        self.assertFalse(report["all_verified"])
        self.assertTrue(report["stale"])
        self.assertEqual(read(self.out/"result.json")["status"], "needs_review")
        self.assertEqual(report["pixel_audit"]["edge_clip_2px"], ["title"])
        self.assertEqual(report["pixel_audit"]["grid_corr_target"], .84)
        self.assertEqual(report["pixel_audit"]["color_cos_target"], .90)

    def test_clean_three_file_direct_edit_delivery_without_unconditional_compositing(self):
        self.build()
        # Save a direct full-canvas model-edited candidate with mild global tone shift
        # and verify unconditional 45% compositing stays off by default.
        direct = scene("Serum marker").point(lambda n: max(0, n - 2))
        candidate = self.work/"candidate.png"
        direct.save(candidate)
        raw_bytes = candidate.read_bytes()
        # Use concise flat key->text readback directly (no multi-file hash ceremony required)
        store(self.work/"readback.json", {"title": "Serum marker"})
        self.invoke("finalize", "--revision", candidate)
        self.invoke("verify")
        self.assertEqual({f.name for f in self.out.iterdir()},
                         {"figure.png", "labels_check.json", "result.json"})
        self.assertFalse((self.work/"clustered.png").exists())
        self.assertEqual((self.out/"figure.png").read_bytes(), raw_bytes)
        result = read(self.out/"result.json")
        report = read(self.out/"labels_check.json")
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["contract_valid"] and result["all_present"])
        self.assertTrue(result["visual_verified"])
        self.assertTrue(report["visual_verified"] and report["all_verified"])
        self.assertEqual(report["blocking_defects"], [])
        self.assertEqual((report["verified_count"], report["total_labels"]), (1, 1))
        self.assertFalse(report["pixel_audit"]["composite"]["applied"])
        self.assertEqual(report["pixel_audit"]["composite"]["reason"], "direct_full_canvas")

        # Even if local_composite is set, capability_scope model_only strictly blocks compositing.
        self.case["local_composite"] = True
        store(self.source/"capability_scope.json", {"model_only": True})
        self.build()
        direct.save(candidate)
        store(self.work/"readback.json", [{"key": "title", "observed": "Serum marker"}])
        self.invoke("finalize", "--revision", candidate)
        self.invoke("verify")
        report2 = read(self.out/"labels_check.json")
        self.assertFalse(report2["pixel_audit"]["composite"]["applied"])
        self.assertTrue(report2["visual_verified"] and report2["all_verified"])
        self.assertEqual({f.name for f in self.out.iterdir()},
                         {"figure.png", "labels_check.json", "result.json"})


if __name__ == "__main__":
    unittest.main()

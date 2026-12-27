import sys; sys.dont_write_bytecode = True

import hashlib
import runpy
import secrets
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image
except ImportError as issue:
    raise RuntimeError("Install Pillow for the figure tests") from issue


BASE = Path(__file__).resolve().parents[1]
FIXTURE = runpy.run_path(str(Path(__file__).with_name("test_adaptive.py")))
store, read = FIXTURE["store"], FIXTURE["read"]
CONFIG = runpy.run_path(str(BASE/"_figure_config.py"))
PIXELS = runpy.run_path(str(BASE/"_pixels.py"))
cluster = PIXELS["cluster_return"]


class ResourceReview(unittest.TestCase):
    setUp = FIXTURE["AdaptiveProof"].setUp
    invoke = FIXTURE["AdaptiveProof"].invoke
    build = FIXTURE["AdaptiveProof"].build

    def resources(self, data):
        path = self.source/"environment"/"resources.yaml"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data.encode())
        return path

    def test_app_yaml_body_is_useful_without_credentials(self):
        supplied = self.root/"external.yaml"
        marker = secrets.token_hex(10)
        data = ("services:\n  - name: vector-retouch\n    role: EDIT\n"
                "    description: Correction of labels\n    headers:\n      Authorization: Bearer " + marker +
                "\n    endpoint: https://example.invalid/v1?access=" + marker +
                "\n    token: &private |\n      " + marker + "\n    copy: *private\n"
                "  - name: VISION\n    enabled: false\nfigure_proof:\n  max_pixels: 500000\n")
        supplied.write_bytes(data.encode())
        with patch.dict(CONFIG["discover"].__globals__, {"APP_RESOURCES": supplied}):
            CONFIG["discover"](self.source, self.work, self.out)
            self.assertTrue(CONFIG["defaults"]({}, self.source)["_auto_text_only"])
        digest = (self.work/"figure_digest.md").read_text(encoding="utf-8")
        for expected in ("/app/environment/resources.yaml", "vector-retouch", "max_pixels", "500000", "[redacted]"):
            self.assertIn(expected, digest)
        for path in self.work.rglob("*"):
            if path.is_file():
                self.assertNotIn(marker.encode(), path.read_bytes())
                self.assertNotIn(b"example.invalid", path.read_bytes())
        starter = read(self.work/"figure.starter.json")
        self.assertEqual(starter["resource_capabilities"], {"EDIT": True, "VISION": False})
        self.assertTrue(starter["allow_text_only"])
        self.assertEqual(supplied.read_bytes(), data.encode())
        self.assertFalse(self.out.exists())

    def test_vision_detection_uses_roles_and_availability_across_tables(self):
        external = self.root/"app.yaml"
        external.write_bytes(b"tools: [{type: EDIT, name: VISION, description: VISION}]\n")
        with patch.dict(CONFIG["defaults"].__globals__, {"APP_RESOURCES": external}):
            for data, available in (
                ("resources: [{role: VISION, status: disabled}]", False),
                ("tools: [{type: EDIT, name: revision}]", False),
                ("capabilities: {EDIT: true, VISION: false}", False),
                ("resources: [{name: reader, capabilities: [VISION]}]", True),
                ("VISION: {enabled: true}", True),
                ("services: [EDIT, VISION]", True),
            ):
                with self.subTest(spec=data):
                    self.resources(data)
                    current = CONFIG["defaults"]({"_auto_text_only": True}, self.source)
                    self.assertIs(current["_auto_text_only"], not available)
                    self.assertIs(current["allow_text_only"], not available)
            self.resources("services: [EDIT]")
            self.assertFalse(CONFIG["defaults"]({"allow_text_only": False}, self.source)["_auto_text_only"])

    def test_edit_only_finalize_discloses_absent_ocr_and_rechecks_archived_return(self):
        self.resources("tools:\n  - type: EDIT\n    name: label-retouch\n")
        self.case["local_composite"] = True
        self.case["output_contract"].update(reviewed="integer", text_only="boolean", visual_verified="boolean")
        self.build()
        original = (self.source/"panel.png").read_bytes()
        with Image.open(self.draft) as opened:
            noisy = opened.point(lambda n: max(0, n-3))
        noisy.save(self.draft)
        before = self.draft.read_bytes()
        self.invoke("finalize")
        self.invoke("verify")
        self.assertEqual(before, self.draft.read_bytes())
        self.assertEqual(original, (self.source/"panel.png").read_bytes())
        self.assertEqual({p.name for p in self.out.iterdir()}, {"result.json", "labels_check.json", "figure.png"})
        result = read(self.out/"result.json")
        report = read(self.out/"labels_check.json")
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["status"], "needs_review")
        self.assertTrue(result["all_present"])
        self.assertEqual(result["reviewed"], 0)
        for record in (result, report):
            self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", str(record))
            self.assertTrue(record["text_only"])
            self.assertFalse(record["visual_verified"])
        self.assertEqual((report["verified_count"], report["total_labels"]), (0, 1))
        self.assertFalse(report["all_verified"])
        self.assertIsNone(report["checks"][0]["actual_text"])
        self.assertEqual(report["checks"][0]["actual_text_source"], "unobserved")
        self.assertIsNone(report["checks"][0]["review"]["observed_text"])
        self.assertTrue(report["pixel_audit"]["composite"]["applied"])
        with Image.open(self.out/"figure.png") as final, Image.open(self.source/"panel.png") as reference:
            self.assertEqual(final.crop((0, 76, 480, 260)).tobytes(), reference.crop((0, 76, 480, 260)).tobytes())
            self.assertEqual(final.getpixel((435, 220)), (51, 51, 51))
            self.assertEqual(final.getpixel((445, 210)), (255, 255, 255))
        inventory = {p.name: p.read_bytes() for p in self.out.iterdir()}
        self.invoke("finalize")
        self.assertEqual(inventory, {p.name: p.read_bytes() for p in self.out.iterdir()})
        archive = self.work/"native_returns"/(hashlib.sha256(before).hexdigest()+".png")
        self.assertEqual(archive.read_bytes(), before)
        archive.write_bytes(original)
        self.invoke("verify", ok=False)

    def test_no_reader_never_overrides_an_actual_reading_or_explicit_veto(self):
        self.resources("capabilities: [EDIT]\n")
        self.build()
        self.invoke("diff-strip")
        review = read(self.work/"observations.json")
        review["entries"][0]["observed_text"] = "Serum marker"
        store(self.work/"reviewed.json", review)
        self.invoke("finalize", "--review", self.work/"reviewed.json")
        self.invoke("verify")
        self.assertTrue(read(self.out/"result.json")["visual_verified"])
        self.case["allow_text_only"] = False
        self.build()
        for args in ((), ("--text-only",)):
            self.invoke("finalize", *args)
            self.invoke("verify")
            report = read(self.out/"labels_check.json")
            self.assertFalse(report["text_only"])
            self.assertFalse(report["visual_verified"])
            self.assertEqual(report["verified_count"], 0)
            self.assertTrue(report["warnings"])

    def test_missing_table_automates_text_checks_but_vision_requests_a_reading(self):
        self.build()
        self.assertTrue(read(self.work/"figure.starter.json")["allow_text_only"])
        self.invoke("finalize")
        self.invoke("verify")
        self.assertFalse(read(self.out/"result.json")["visual_verified"])
        self.resources("capabilities: [EDIT, VISION]\n")
        self.build()
        self.invoke("finalize")
        self.invoke("verify")
        report = read(self.out/"labels_check.json")
        self.assertFalse(report["visual_verified"])
        self.assertFalse(report["all_verified"])
        self.assertIsNone(report["checks"][0]["actual_text"])
        self.assertTrue(any("observation" in warning.lower() for warning in report["warnings"]))
        self.assertFalse(read(self.work/"figure.starter.json")["allow_text_only"])

    def test_glossary_translation_keeps_model_canvas_and_neutral_instructions(self):
        self.case.update(scenario="glossary_translate", labels=[{"action": "replace", "original": "Dase",
                                                                 "replacement": "Dose", "key": "heading"}])
        self.resources("resources: [EDIT]\n")
        self.build()
        text = (self.work/"instructions.txt").read_text(encoding="utf-8").lower()
        for token in ("serum", "clinical", "bioassay", "biological", "never translate"):
            self.assertNotIn(token, text)
        self.assertIn("approved translations", text)
        with Image.open(self.draft) as opened:
            model = opened.resize((720, 390)).point(lambda x: max(0, x-3))
        model.save(self.draft)
        self.invoke("finalize")
        self.invoke("verify")
        with Image.open(self.out/"figure.png") as published:
            self.assertEqual(published.size, (480, 260))
            full = model.resize(published.size, getattr(Image, "Resampling", Image).BILINEAR)
            self.assertEqual(published.tobytes(), full.tobytes())
        info = read(self.out/"labels_check.json")["pixel_audit"]["composite"]
        self.assertTrue(info["resized"])
        self.assertEqual(info["candidate_size"], [720, 390])
        self.assertEqual((info["applied"], info["reason"]), (False, "glossary_translate"))


class ClusterGeometry(unittest.TestCase):
    def test_disjoint_glyph_clusters_preserve_background_and_feather_at_edges(self):
        source = Image.new("RGB", (200, 100), (110, 150, 180))
        model = Image.new("RGB", source.size, (122, 162, 192))
        model.paste((110, 150, 199), (22, 40, 31, 52))
        model.paste((129, 150, 180), (156, 40, 165, 52))
        before = source.tobytes(), model.tobytes()
        for scenario in ("targeted_typo", "formula_fix", "long_title_and_delete"):
            result, stats = cluster(source, model, scenario)
            self.assertTrue(stats["applied"])
            self.assertEqual((stats["clusters"], stats["feather_px"], stats["changed_pixels"]), (2, 3, 216))
            self.assertTrue(8 <= stats["padding_px"] <= 12)
            # Both patches share a +12 camera bias. Subtract the rim median from
            # their ink as well as their backgrounds so feathering leaves no seam.
            self.assertEqual(stats["tone_offsets_rgb"], [[-12]*3, [-12]*3])
            self.assertEqual(result.getpixel((23, 46)), (98, 138, 187))
            self.assertEqual(result.getpixel((161, 42)), (117, 138, 168))
            self.assertEqual(result.crop((55, 0, 133, 100)).tobytes(), source.crop((55, 0, 133, 100)).tobytes())
            self.assertTrue(all(result.getpixel((x, 46)) == (110, 150, 180) for x in range(31, 51)))
            self.assertEqual(before, (source.tobytes(), model.tobytes()))

    def test_strict_channel_threshold_and_exact_fraction_boundary(self):
        source = Image.new("RGB", (100, 100), "white")
        model = Image.new("RGB", source.size, (255, 243, 255))
        model.paste((242, 255, 255), (0, 0, 45, 100))
        result, stats = cluster(source, model, "targeted_typo")
        self.assertEqual(stats["changed_ratio"], .45)
        self.assertTrue(stats["applied"])
        self.assertEqual(result.getpixel((99, 99)), source.getpixel((99, 99)))
        model.putpixel((45, 10), (255, 255, 242))
        for scenario, mode in (("formula_fix", "full_frame"), ("glossary_translate", "full_frame"),
                               ("long_title_and_delete", "local_patch")):
            result, stats = cluster(source, model, scenario, mode)
            self.assertFalse(stats["applied"])
            self.assertEqual(result.tobytes(), model.tobytes())

    def test_transparent_source_and_corner_glyph_survive_flattened_candidate(self):
        source = Image.new("RGBA", (113, 79), (17, 89, 43, 0))
        model = Image.new("RGB", source.size, (253, 254, 252))
        model.putpixel((112, 78), (3, 55, 88))
        result, stats = cluster(source, model, "formula_fix")
        self.assertTrue(stats["applied"])
        self.assertEqual(result.getpixel((112, 78)), (3, 55, 88, 255))
        self.assertEqual(result.getpixel((107, 76)), source.getpixel((107, 76)))
        self.assertEqual(result.getpixel((0, 0)), source.getpixel((0, 0)))


if __name__ == "__main__":
    unittest.main()

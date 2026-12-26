import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).with_name("_revision_cli.py")))["Scratch"]

import contextlib
import hashlib
import io
import json
import os
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

with contextlib.redirect_stdout(sys.stderr):
    try:
        import pymupdf as pdf
    except ImportError:
        try:
            import fitz as pdf
        except ImportError as exc:
            raise RuntimeError("PyMuPDF is required by the PDF fixture") from exc
try:
    from pptx import Presentation
    from PIL import Image
except ImportError as exc:
    raise RuntimeError("Install python-pptx and Pillow for figure tests") from exc


TOOLS = Path(__file__).resolve().parents[1]
run_cli = runpy.run_path(str(Path(__file__).with_name("_revision_cli.py")))["command"]


class ClinicalComposition(unittest.TestCase):
    def setUp(self):
        tmp = Scratch()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src, self.work, self.dest = [root / key for key in ("paper", "work", "release")]
        self.src.mkdir()
        self.case = {"case_id": "SERUM-TRIAL-007",
                     "compose": [{"heading": "Serum concentration by dose", "points": ["Baseline analysis"]},
                                 {"heading": "CRP reached 3.5 mg/L", "points": ["The active arm had 18 participants."],
                                  "figure": "curve.png"}],
                     "output_contract": {"properties": {"slides": {"type": "integer"}, "deck": {"type": "string"}}},
                     "deck_links": {"slides": "slide_count"}}
        (self.src / "task.md").write_bytes(b"Report serum measurements by treatment arm.\n")
        self.declare()
        with pdf.open() as doc:
            page = doc.new_page(width=300, height=200)
            page.insert_text((20, 24), "Serum CRP at 24 h")
            page.draw_line((25, 55), (150, 90), color=(0, 0.4, 0.7), width=2)
            page.draw_line((150, 90), (210, 120), color=(0, 0.4, 0.7), width=2)
            page.get_pixmap().save(str(self.src / "curve.png"))
            doc.save(str(self.src / "report.pdf"))

    def declare(self):
        (self.src / "case.json").write_bytes(json.dumps(self.case, allow_nan=False).encode())

    def command(self, action, *options, ok=True, stdlib=False):
        args = [TOOLS / "revise.py", action, "--stage", self.work, *options]
        if action == "audit":
            args = [TOOLS / "audit_revisions.py"]
            stdlib = True
        proc = run_cli(self.src.parent, [*args, "--inbox", self.src, "--publish", self.dest], stdlib=stdlib)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        self.assertNotIn(b"Traceback", proc.stderr)

    def test_generation_cleanup_and_audit_without_work_directory(self):
        self.command("inspect")
        self.command("patch")
        self.command("pack-repro")
        self.work.rename(self.work.with_name("old-work"))
        self.command("audit")
        final = self.dest / "revised.pptx"
        deck = Presentation(str(final))
        self.assertEqual(deck.slides[1].shapes[0].text, "CRP reached 3.5 mg/L")
        self.assertEqual(deck.slides[1].shapes[-1].image.blob, (self.src / "curve.png").read_bytes())
        self.assertEqual(json.loads((self.dest / "result.json").read_bytes())["slides"], 2)

    def test_pdf_region_is_rendered_at_requested_scale(self):
        self.command("inspect")
        self.command("extract-figs", "--pdf", "report.pdf", "--page", "1",
                     "--region", "0", "0", "216", "144", "--dpi", "300")
        crop, = json.loads((self.work / "figures.json").read_bytes())
        with Image.open(self.work / crop["file"]) as image:
            self.assertEqual(image.size, (900, 600))
            self.assertLess(image.convert("L").getextrema()[0], 255)
        self.command("extract-figs", "--pdf", "report.pdf", "--page", "1",
                     "--region", "0", "0", "301", "144", ok=False)

    def test_ambiguous_mode_and_traversal_fail_closed(self):
        self.case["source_deck"] = "unknown.pptx"
        self.declare()
        self.command("inspect", ok=False)
        del self.case["source_deck"]
        self.case["compose"][1]["figure"] = "../curve.png"
        self.declare()
        self.command("inspect", ok=False)
        self.assertEqual(json.loads((self.dest / "result.json").read_bytes())["status"], "partial")

    def test_stdlib_composition_with_cjk_escaped_text_and_jpeg(self):
        with Image.open(self.src/"curve.png") as img:
            img.convert("RGB").save(self.src/"serum.jpg", format="JPEG")
        self.case["compose"][0]["heading"] = "血清 CRP & IL-6"
        self.case["compose"][1]["figure"] = "serum.jpg"
        self.declare()
        self.command("inspect", stdlib=True)
        deck_file = self.work/"versions/v0/deck.pptx"
        first = deck_file.read_bytes()
        self.command("inspect")
        self.assertEqual(first, deck_file.read_bytes())
        deck = Presentation(str(deck_file))
        self.assertEqual(deck.slides[0].shapes[0].text, "血清 CRP & IL-6")
        picture = deck.slides[1].shapes[-1]
        self.assertEqual(picture.image.blob, (self.src/"serum.jpg").read_bytes())
        self.assertAlmostEqual(picture.width/picture.height, 1.5, places=5)

    def test_rotated_pdf_uses_visible_page_coordinates(self):
        with pdf.open(str(self.src/"report.pdf")) as doc:
            doc[0].set_rotation(90)
            doc.save(str(self.src/"rotated.pdf"))
        self.command("inspect")
        self.command("extract-figs", "--pdf", "rotated.pdf", "--page", "1",
                     "--region", "155", "10", "195", "175", "--dpi", "288")
        crop, = json.loads((self.work/"figures.json").read_bytes())
        with Image.open(self.work/crop["file"]) as image:
            self.assertEqual(image.size, (160, 660))
            self.assertLess(image.convert("L").getextrema()[0], 128)


class ReviewRenderer(unittest.TestCase):
    """Exercise the real PDF read-back without launching an office application."""

    def setUp(self):
        tmp = Scratch()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.render = runpy.run_path(str(TOOLS / "_record.py"))["render_review"]
        slides = Presentation()
        cover = slides.slides.add_slide(slides.slide_layouts[0])
        cover.shapes.title.text = "Serum CRP"
        stream = io.BytesIO()
        slides.save(stream)
        self.deck = stream.getvalue()

    def proof(self, blank=False, count=1, release=None, expected_timeout=None):
        def convert(cmd, **kwargs):
            if expected_timeout is not None:
                self.assertEqual(kwargs["timeout"], expected_timeout)
            folder = Path(kwargs["cwd"])
            self.assertIn("--headless", cmd)
            self.assertIn("--norestore", cmd)
            self.assertIn("--nolockcheck", cmd)
            self.assertIn("-env:UserInstallation=" + (folder / "profile").as_uri(), cmd)
            self.assertEqual(Path(cmd[-1]).read_bytes(), self.deck)
            with pdf.open() as doc:
                page = doc.new_page(width=320, height=180)
                if not blank:
                    page.insert_text((15, 45), "Serum CRP")
                doc.save(str(folder / "preview.pdf"))
            return subprocess.CompletedProcess(cmd, 0)

        with patch("shutil.which", return_value="mock-office"), patch.object(subprocess, "run", side_effect=convert):
            return self.render(self.deck, self.work, count, publish=release)

    def test_office_timeout_defaults_to_ninety_and_accepts_an_override(self):
        with patch.dict(os.environ):
            os.environ.pop("SOFFICE_TIMEOUT", None)
            self.assertEqual(self.proof(expected_timeout=90)["mode"], "rendered")
            os.environ["SOFFICE_TIMEOUT"] = "47"
            self.assertEqual(self.proof(expected_timeout=47)["mode"], "rendered")

    def test_office_success_reads_pixels_and_binds_preview_to_deck(self):
        record = self.proof()
        self.assertEqual(record["mode"], "rendered")
        self.assertEqual(record["deck_sha256"], hashlib.sha256(self.deck).hexdigest())
        self.assertEqual(record["pdf_sha256"], hashlib.sha256((self.work / "visual_review.pdf").read_bytes()).hexdigest())
        self.assertEqual(record["pages"][0]["words"], 2)
        self.assertEqual(record["pages"][0]["warnings"], [])
        self.assertEqual(record, json.loads((self.work / "visual_review.json").read_bytes()))

    def test_rendered_pdf_and_slide_previews_are_part_of_the_audited_release(self):
        release = self.work / "review"
        record = self.proof(release=release)
        self.assertEqual(record["pdf"], "visual_review.pdf")
        self.assertEqual(record["previews"], ["previews/slide-001.png"])
        audit = runpy.run_path(str(TOOLS / "audit_revisions.py"))
        inventory = audit["file_inventory"](release)
        self.assertEqual(audit["proof_inventory"]({}, record, release, inventory), set(inventory))
        (release / record["previews"][0]).write_bytes(b"incorrect serum preview")
        with self.assertRaisesRegex(ValueError, "PNG preview"):
            audit["proof_inventory"]({}, record, release, audit["file_inventory"](release))

    def test_blank_or_missing_slides_block_publication(self):
        for options in ({"blank": True}, {"count": 2}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "candidate was withheld"):
                self.proof(**options)

    def test_unavailable_office_records_xml_only_unless_render_is_required(self):
        with patch("shutil.which", return_value=None), patch.object(subprocess, "run") as launch:
            with contextlib.redirect_stderr(io.StringIO()):
                review = self.render(self.deck, self.work, 1)
            self.assertEqual(review["mode"], "xml-only")
            self.assertIn("LibreOffice", review["reason"])
            with self.assertRaisesRegex(ValueError, "full slide render"):
                self.render(self.deck, self.work, 1, required=True)
            launch.assert_not_called()
        self.assertFalse((self.work / "visual_review.pdf").exists())


if __name__ == "__main__":
    unittest.main()

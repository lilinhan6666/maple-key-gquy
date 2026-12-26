import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import hashlib
import io
import json
import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from PIL import Image
    from pptx import Presentation
    from pptx.util import Inches
except ImportError as exc:
    raise RuntimeError("Install python-pptx and Pillow for the fixture and independent Office read-back") from exc


FIXTURE = runpy.run_path(str(Path(__file__).resolve().with_name("test_transplant.py")))
TOOLS = Path(__file__).resolve().parents[1]


class NativeOfficeFallback(unittest.TestCase):
    def setUp(self):
        folder = Scratch()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.inbox = self.root/"trial"
        FIXTURE["trial"](self.inbox)
        self.out = self.root/"results"
        self.source = self.inbox/"assay.pptx"

    def run_tool(self, action, ok=True):
        args = [TOOLS/"transplant.py", action, "--stage", self.root/"work"]
        if action == "audit":
            args = [TOOLS/"audit_ooxml.py"]
        result = subprocess.run([sys.executable, "-B", "-S", *args, "--inbox", self.inbox, "--publish", self.out],
                                cwd=self.root, timeout=50, capture_output=True, env={**os.environ, "PATH": ""})
        self.assertEqual(result.returncode == 0, ok, (result.stdout, result.stderr))
        self.assertNotIn(b"Traceback", result.stderr)

    def test_without_site_packages_preserves_dark_table_original_png_and_locks(self):
        before = FIXTURE["inventory"](self.inbox)
        self.run_tool("probe-template")
        self.run_tool("adapt-slides")
        self.run_tool("audit")
        self.assertEqual(before, FIXTURE["inventory"](self.inbox))
        file = self.out/"adapted.pptx"
        deck = Presentation(str(file))
        self.assertEqual(len(deck.slides), 2)
        self.assertEqual(deck.slides[0].shapes[0].text, "Serum TNF response")
        table = deck.slides[1].shapes[1].table
        self.assertEqual([table.cell(i, 1).text for i in (1, 2)], ["3.70", "3.70"])
        self.assertEqual(deck.slides[1].shapes[2].image.blob, FIXTURE["dose_panel"]())
        original = FIXTURE["unpack"](self.inbox/"clinic.pptx")
        final = FIXTURE["unpack"](file)
        for name, blob in original.items():
            if name.startswith(("ppt/slideMasters/", "ppt/theme/", "ppt/slideLayouts/")):
                self.assertEqual(final[name], blob, name)
        self.assertNotIn(b"Example clinical assay to replace", b"".join(final.values()))

    def test_wide_empty_template_with_jpeg_and_grouped_bilingual_text(self):
        deck = Presentation()
        deck.slide_width = 12192000
        deck.save(str(self.inbox/"clinic.pptx"))
        study = Presentation()
        slide = study.slides.add_slide(study.slide_layouts[6])
        group = slide.shapes.add_group_shape()
        note = group.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
        note.text = "血清 CRP & IL-6\nEC50 < 2.0 nM"
        stream = io.BytesIO()
        with Image.open(io.BytesIO(FIXTURE["dose_panel"]())) as image:
            image.save(stream, "JPEG", progressive=True)
        slide.shapes.add_picture(io.BytesIO(stream.getvalue()), Inches(1), Inches(3), Inches(5))
        study.save(str(self.source))
        self.run_tool("adapt-slides")
        self.run_tool("audit")
        final = Presentation(str(self.out/"adapted.pptx"))
        self.assertEqual(final.slide_width, 12192000)
        self.assertEqual(final.slides[0].shapes[0].text, note.text)
        picture = final.slides[0].shapes[1]
        self.assertEqual(picture.image.blob, stream.getvalue())
        self.assertAlmostEqual(picture.width/picture.height, 2, places=5)

    def test_template_auto_discovery_prefers_potx_and_explicit_names_win(self):
        config = self.inbox/"case.json"
        case = json.loads(config.read_bytes())
        case.pop("template")
        case.pop("source_deck")
        (self.inbox/"clinic.pptx").rename(self.inbox/"serum-master.potx")
        self.source.rename(self.inbox/"00-starting-draft.pptx")
        (self.inbox/"unused.pptx").write_bytes(b"unused attachment")
        (self.inbox/"other-theme.pptx").write_bytes(b"secondary template")
        config.write_bytes(json.dumps(case).encode())
        self.run_tool("inspect")
        starter = json.loads((self.root/"work"/"starter.json").read_bytes())
        self.assertEqual(starter["template"], "serum-master.potx")
        self.assertEqual(starter["source_deck"], "00-starting-draft.pptx")
        self.run_tool("probe-template")
        self.run_tool("adapt-slides")
        self.run_tool("audit")
        deck = Presentation(str(self.out/"adapted.pptx"))
        self.assertEqual(deck.slides[0].shapes[0].text, "Serum TNF response")
        case["template"] = "unused.pptx"
        config.write_bytes(json.dumps(case).encode())
        self.run_tool("probe-template", ok=False)

    def test_merged_cells_stop_instead_of_publishing_an_incomplete_slide(self):
        deck = Presentation(str(self.source))
        table = deck.slides[1].shapes[1].table
        table.cell(1, 1).merge(table.cell(2, 1))
        deck.save(str(self.source))
        self.run_tool("adapt-slides", ok=False)
        self.assertEqual(json.loads((self.out/"result.json").read_bytes())["status"], "partial")
        self.assertFalse((self.out/"adapted.pptx").exists())

    def test_public_review_is_bound_and_checked_without_optional_packages(self):
        source = self.inbox/"case.json"
        case = json.loads(source.read_bytes())
        for requested in (False, True):
            with self.subTest(render_mode_requested=requested):
                self.out = self.root/("requested" if requested else "unrequested")
                if requested:
                    case["output_contract"]["render_mode"] = "string"
                    source.write_bytes(json.dumps(case).encode())
                self.run_tool("adapt-slides")
                self.run_tool("audit")
                result = json.loads((self.out/"result.json").read_bytes())
                self.assertEqual(result["status"], "completed")
                if requested:
                    self.assertEqual(result["render_mode"], "xml-only")
                index = self.out/"transplant.json"
                record = json.loads(index.read_bytes())
                proof = record["visual_review"]
                self.assertEqual(proof["mode"], "xml-only")
                self.assertEqual(proof["deck_sha256"], hashlib.sha256((self.out/"adapted.pptx").read_bytes()).hexdigest())
                proof["deck_sha256"] = "0"*64
                index.write_bytes(json.dumps(record).encode())
                self.run_tool("audit", ok=False)

    def test_public_review_must_be_rendered_when_required(self):
        source = self.inbox/"case.json"
        case = json.loads(source.read_bytes())
        case["require_render"] = True
        source.write_bytes(json.dumps(case).encode())
        self.run_tool("adapt-slides", ok=False)
        status = json.loads((self.out/"result.json").read_bytes())
        self.assertEqual(status["case_id"], case["case_id"])
        self.assertEqual(status["status"], "partial")
        self.assertIs(status["all_present"], False)
        self.assertFalse((self.out/"adapted.pptx").exists())
        self.assertFalse((self.out/"transplant.json").exists())


if __name__ == "__main__":
    unittest.main()

import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).with_name("_local_cli.py")))["Scratch"]

import io
import json
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from pptx import Presentation
    from pptx.util import Inches
except ImportError as exc:
    raise RuntimeError("Install python-pptx to build clinical template fixtures") from exc


P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
CLI = Path(__file__).resolve().parents[1] / "transplant.py"
LOCAL = _loader.run_path(str(Path(__file__).with_name("_local_cli.py")))["local_cli"]


class PharmacologyTemplate(unittest.TestCase):
    def setUp(self):
        folder = Scratch()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.src, self.work, self.dest = [root/d for d in ("intake", "scratch", "release")]
        self.src.mkdir()
        self.case = {"case_id": "EC50-TEMPLATE-18", "template": "serum.pptx", "source_deck": "drug.pptx",
                     "output_contract": {"deck": "string", "slide_count": "integer"}}
        (self.src/"task.md").write_bytes(b"Preserve the serum biomarker trial logo and header.\n")
        layout = Presentation()
        self.w, self.h = int(layout.slide_width), int(layout.slide_height)
        stream = io.BytesIO()
        layout.save(stream)
        with zipfile.ZipFile(stream) as deck:
            self.parts = {name: deck.read(name) for name in deck.namelist()}
        title = layout.slides.add_slide(layout.slide_layouts[6])
        title.shapes.add_textbox(Inches(1), Inches(2), Inches(7), Inches(1)).text = "EC50 in serum"
        layout.save(str(self.src/"drug.pptx"))

    def call(self, action="probe-template", ok=True):
        # Repacking the template can change ZIP timestamps and invalidate the saved probe.
        # Use the same input files throughout each probe and adaptation pair.
        if action == "probe-template":
            with zipfile.ZipFile(self.src/"serum.pptx", "w") as deck:
                for name, blob in self.parts.items():
                    deck.writestr(zipfile.ZipInfo(name), blob)
            (self.src/"case.json").write_bytes(json.dumps(self.case, allow_nan=False).encode())
        result = LOCAL(self.src.parent, CLI, action, "--inbox", self.src, "--stage", self.work,
                       "--publish", self.dest)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        if ok:
            return json.loads((self.work/"profile.json").read_bytes())
        partial = json.loads((self.dest/"result.json").read_bytes())
        self.assertIs(partial["contract_valid"], False)
        self.assertEqual(partial["artifacts"], [])
        self.assertCountEqual(partial["output_contract_check"]["needs_agent_mapping"], ["deck", "slide_count"])
        self.assertEqual({r["path"] for r in partial["sources"]}, {f.name for f in self.src.iterdir()})
        envelope = {"artifacts", "sources", "output_contract_check", "contract_valid", "change_record", "warnings"}
        self.assertEqual({k: v for k, v in partial.items() if k not in envelope}, {"case_id": self.case["case_id"], "status": "partial", "all_present": False,
                                   "provenance": "case.json", "uncertainty": "Evidence verification pending.",
                                   "deck": None, "slide_count": None})

    def test_theme_override_and_clipped_regions(self):
        name = "ppt/slideLayouts/slideLayout7.xml"
        tree = ET.fromstring(self.parts[name])
        mapping = tree.find(P+"clrMapOvr")
        mapping.clear()
        ET.SubElement(mapping, A+"overrideClrMapping", bg1="dk1")
        self.parts[name] = ET.tostring(tree)
        self.case["keep_out"] = [[-50, 0, self.w+100, 561000], [self.w+20, 3000, 1, 1],
                                 [self.w-400000, self.h-600000, 850000, 850000]]
        profile = self.call()
        self.assertEqual(profile["background"], "000000")
        self.assertEqual(profile["zones"], [[0, 0, self.w, 561000],
                                            [self.w-400000, self.h-600000, 400000, 600000]])
        x, y, w, h = profile["safe"]
        self.assertGreaterEqual(y, 561000)
        self.assertTrue(x+w <= self.w-400000 or y+h <= self.h-600000)

    def test_invalid_layout_and_fully_occupied_canvas_fail_early(self):
        for index in (0, -1, 99, True):
            with self.subTest(layout=index):
                self.case["layout"] = index
                self.call(ok=False)
        self.case["layout"] = 7
        self.case["keep_out"] = [[0, 0, self.w, self.h]]
        self.call(ok=False)

    def test_unresolved_background_cannot_be_assumed_white(self):
        member = "ppt/slideMasters/slideMaster1.xml"
        tree = ET.fromstring(self.parts[member])
        tree.find(P+"cSld/"+P+"bg/"+P+"bgRef").set("idx", "1002")
        self.parts[member] = ET.tostring(tree)
        self.call(ok=False)

    def test_saved_probe_cannot_be_used_with_another_brief(self):
        self.assertEqual(self.call()["background"], "FFFFFF")
        (self.src/"task.md").write_bytes(b"Revised dose-response trial logo placement.\n")
        self.call("adapt-slides", ok=False)
        self.assertFalse((self.dest/"adapted.pptx").exists())

    def test_long_title_and_body_use_the_bound_slots_with_explicit_positions(self):
        study = Presentation()
        slide = study.slides.add_slide(study.slide_layouts[1])
        title = ("Changes in serum C-reactive protein across randomized treatment groups "
                 "after exposure to the investigational agent at two prespecified follow-up visits")
        slide.shapes.title.text = title
        slide.placeholders[1].text = "All eligible participants contributed one baseline sample."
        empty = study.slides.add_slide(study.slide_layouts[1])
        empty.placeholders[1].text = "Serum CRP levels in the control arm."
        study.save(str(self.src/"drug.pptx"))
        self.case.update(layout=2)
        self.call()
        self.call("adapt-slides")
        with zipfile.ZipFile(self.dest/"adapted.pptx") as deck:
            page = ET.fromstring(deck.read("ppt/slides/slide1.xml"))
            shapes = page.findall(".//"+P+"sp")
            self.assertEqual(len(shapes), 2)
            for shape in shapes:
                self.assertIsNotNone(shape.find(P+"nvSpPr/"+P+"nvPr/"+P+"ph"))
                transform = shape.find(P+"spPr/"+A+"xfrm")
                self.assertIsNotNone(transform.find(A+"off"))
                self.assertGreater(int(transform.find(A+"ext").get("cy")), 0)
                body = shape.find(P+"txBody/"+A+"bodyPr")
                self.assertEqual((body.get("wrap"), body.get("anchor")), ("square", "ctr"))
            size = int(shapes[0].find(".//"+A+"rPr").get("sz"))
            self.assertTrue(1400 <= size < 2800)
            self.assertEqual("".join(n.text for n in shapes[0].iter(A+"t")), title)
            empty_page = ET.fromstring(deck.read("ppt/slides/slide2.xml"))
            self.assertEqual(len(empty_page.findall(".//"+P+"sp")), 1)
            self.assertFalse(any(n.get("name") == "Title 1" for n in empty_page.iter(P+"cNvPr")))

    def test_no_sample_slides_and_nondefault_layout(self):
        self.case.update(layout=2, keep_out=[[0, 0, 200000, self.h]])
        self.assertEqual(self.call()["layout"], 2)
        submitted = (self.src/"serum.pptx").read_bytes()
        self.call("adapt-slides")
        self.assertEqual((self.src/"serum.pptx").read_bytes(), submitted)
        slide = Presentation(str(self.dest/"adapted.pptx")).slides[0]
        self.assertEqual(str(slide.slide_layout.part.partname), "/ppt/slideLayouts/slideLayout2.xml")
        self.assertEqual([shape.text for shape in slide.shapes], ["EC50 in serum"])


if __name__ == "__main__":
    unittest.main()

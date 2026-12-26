import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).with_name("_local_cli.py")))["Scratch"]

import copy
import hashlib
import io
import json
import os
import runpy
import shutil
import subprocess
import unittest
import zipfile
from contextlib import nullcontext, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.dom import minidom

try:
    from PIL import Image, ImageDraw
except ImportError as exc:
    raise RuntimeError("Install Pillow to create the assay panel") from exc

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.oxml.ns import qn
    from pptx.util import Inches
except ImportError as exc:
    raise RuntimeError("Install python-pptx to exercise native presentation migration") from exc


TOOLBOX = Path(__file__).resolve().parents[1] / "transplant.py"
AUDITOR = TOOLBOX.with_name("audit_ooxml.py")
CLI = runpy.run_path(str(Path(__file__).with_name("_local_cli.py")))
LOCAL = CLI["local_cli"]
DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"
PRES = "http://schemas.openxmlformats.org/presentationml/2006/main"
IDENTITY = "TNF-α-023"
BACKGROUND = "122238"
HEADER = [0, 0, Inches(12), Inches(0.625)]
FOOT = [0, Inches(7.1), Inches(12), Inches(0.4)]
SLIDE = "ppt/slides/slide2.xml"


def contents(file):
    return json.loads(file.read_bytes())


def encode(file, data):
    file.write_bytes((json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))


def inventory(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def unpack(file):
    with zipfile.ZipFile(file) as package:
        return {part: package.read(part) for part in package.namelist()}


def replace_part(file, parts, part, replacement):
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in parts.items():
            package.writestr(name, replacement if name == part else data)


def dose_panel():
    raw = io.BytesIO()
    panel = Image.new("RGB", (320, 160), "#FFFFFF")
    ink = ImageDraw.Draw(panel)
    ink.line([(14, 10), (14, 146), (301, 146)], fill="#273F58", width=3)
    ink.line([(14, 132), (45, 126), (73, 114), (126, 71), (188, 35),
              (235, 27), (295, 24)], fill="#118784", width=5)
    panel.save(raw, "PNG")
    return raw.getvalue()


def laboratory_template(file):
    deck = Presentation()
    deck.slide_width = Inches(12)
    master = deck.slide_master
    master.background.fill.solid()
    master.background.fill.fore_color.rgb = RGBColor.from_string(BACKGROUND)
    example = deck.slides.add_slide(deck.slide_layouts[6])
    sample = example.shapes.add_textbox(Inches(1), Inches(2), Inches(8), Inches(1))
    sample.text = "Example clinical assay to replace"
    stripe = example.shapes.add_shape(MSO_SHAPE.RECTANGLE, *HEADER)
    stripe.name = "Clinical pharmacology header"
    stripe.fill.solid()
    stripe.fill.fore_color.rgb = RGBColor.from_string("006B77")
    decoration = copy.deepcopy(stripe._element)
    decoration.find(".//" + qn("p:cNvPr")).set("id", "83")
    master.shapes._spTree.append(decoration)
    deck.save(str(file))


def starting_material(file):
    deck = Presentation()
    cover, findings = [deck.slides.add_slide(deck.slide_layouts[6]) for _ in range(2)]
    heading = cover.shapes.add_textbox(Inches(0.7), Inches(0.15), Inches(8.3), Inches(1))
    heading.text = "Serum TNF response"
    text = findings.shapes.add_textbox(Inches(0.5), Inches(0.1), Inches(9), Inches(1))
    text.text = "EC50 at 37 °C, pH 7.4"
    table = findings.shapes.add_table(3, 2, Inches(0.5), Inches(1.5), Inches(4.3), Inches(2.2)).table
    for i, values in enumerate((("Cohort", "EC50 (nM)"), ("Arm A", "3.70"), ("Arm B", "3.70"))):
        for j, label in enumerate(values):
            table.cell(i, j).text = label
    findings.shapes.add_picture(io.BytesIO(dose_panel()), Inches(5.2), Inches(1.5), width=Inches(4.2))
    deck.save(str(file))


def trial(folder):
    folder.mkdir()
    (folder / "task.md").write_bytes(b"Transfer both serum assay slides and retain all EC50 readings.\n")
    laboratory_template(folder / "clinic.pptx")
    starting_material(folder / "assay.pptx")
    encode(folder / "case.json", {
        "case_id": IDENTITY, "template": "clinic.pptx", "source_deck": "assay.pptx",
        "keep_out": [FOOT], "output_contract": {"Report file": "string", "Pages": "integer",
                                                "layout": "integer", "background": "string"},
        "deck_links": {"Report file": "deck", "Pages": "slide_count"}})


def execute(base, *args, ok=True):
    # Preserve a fresh, site-free interpreter for positive audits and standalone CLI checks.
    if args[0] == "-S" or args == (TOOLBOX, "--help"):
        run = subprocess.run([sys.executable, "-B", *args], cwd=base, capture_output=True, timeout=45,
                             env=CLI["environment"](base))
    else:
        run = LOCAL(base, *args)
    if (run.returncode == 0) != ok or b"Traceback" in run.stderr:
        raise AssertionError((args, run.returncode, run.stdout, run.stderr))
    return run.stdout


def operate(base, command, ok=True):
    return execute(base, TOOLBOX, command, "--inbox", "attachments", "--stage", "scratch",
                   "--publish", "publication", ok=ok)


def first(root, namespace, tag):
    return root.getElementsByTagNameNS(namespace, tag)[0]


class NativeTransplantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = Scratch()
        cls.addClassCleanup(directory.cleanup)
        cls.golden = Path(directory.name)
        original = cls.golden / "attachments"
        trial(original)
        cls.baseline = inventory(original)
        operate(cls.golden, "probe-template")
        cls.checkpoint = contents(cls.golden / "publication" / "result.json")
        operate(cls.golden, "extract-media")
        operate(cls.golden, "adapt-slides")

    def setUp(self):
        directory = Scratch()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copytree(self.golden, self.root, dirs_exist_ok=True)
        self.source = self.root / "attachments"
        self.work = self.root / "scratch"
        self.out = self.root / "publication"
        self.deck = self.out / "adapted.pptx"
        self.original = unpack(self.deck)

    def verify(self, ok=True):
        flags = ["-S"] if ok else []
        execute(self.root, *flags, AUDITOR, "--inbox", self.source, "--publish", self.out, ok=ok)

    def forge(self, dom, name=SLIDE):
        replace_part(self.deck, self.original, name, dom.toxml(encoding="utf-8"))
        self.verify(ok=False)

    def test_cli_help_lists_every_operation(self):
        help_text = execute(self.root, TOOLBOX, "--help")
        for command in ("probe-template", "extract-media", "adapt-slides"):
            self.assertIn(command.encode(), help_text)
            execute(self.root, TOOLBOX, command, "--help")
        execute(self.root, "-S", AUDITOR, "--help")

    def test_probe_reads_inherited_fill_and_keeps_both_edge_bands_clear(self):
        self.assertEqual(self.checkpoint["status"], "partial")
        self.assertEqual(self.checkpoint["case_id"], IDENTITY)
        profile = contents(self.work / "profile.json")
        self.assertEqual(profile["layout"], 7)
        self.assertEqual(profile["background"], BACKGROUND)
        self.assertIn(HEADER, profile["zones"])
        self.assertIn(FOOT, profile["zones"])
        x, y, width, height = profile["safe"]
        self.assertGreaterEqual(y, HEADER[3])
        self.assertLessEqual(y + height, FOOT[1])
        self.assertTrue(x >= 0 and width > 0 and height > 0)
        self.assertLessEqual(x + width, profile["width"])
        self.assertTrue(contents(self.work / "media.json"))
        self.assertIn(hashlib.sha256(dose_panel()).hexdigest(), inventory(self.work).values())

    def test_native_results_preserve_each_value_picture_and_template_part(self):
        self.verify()
        self.assertEqual(self.baseline, inventory(self.source))
        receipt = contents(self.out / "result.json")
        self.assertIs(receipt["contract_valid"], True)
        self.assertEqual(receipt["output_contract_check"]["needs_agent_mapping"], [])
        self.assertEqual({f["path"]: f["sha256"] for f in receipt["sources"]},
                         {p.relative_to(self.source).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in self.source.rglob("*") if p.is_file()})
        artifacts = {f["path"]: f["sha256"] for f in receipt["artifacts"]}
        self.assertEqual(artifacts, {p.relative_to(self.out).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                     for p in self.out.rglob("*") if p.is_file() and p.name != "result.json"})
        self.assertEqual(receipt["change_record"]["artifact_count"], len(artifacts))
        self.assertTrue(any("LibreOffice" in warning for warning in receipt["warnings"]))
        envelope = {"artifacts", "sources", "output_contract_check", "contract_valid", "change_record", "warnings"}
        self.assertEqual({k: v for k, v in receipt.items() if k not in envelope}, {
            "case_id": IDENTITY, "status": "completed", "all_present": True,
            "provenance": "transplant.json",
            "uncertainty": 'Contrast is calculated from solid fills. Local font metrics may affect line breaks.',
            "Report file": self.deck.name,
            "Pages": 2, "layout": 7, "background": BACKGROUND})
        manifest = contents(self.out / "transplant.json")
        self.assertEqual(manifest["visual_review"]["mode"], "xml-only")
        self.assertNotIn("visual_review.pdf", inventory(self.work))
        self.assertEqual(manifest["source_hashes"], self.baseline)
        template = unpack(self.source / "clinic.pptx")
        for part, data in template.items():
            if part.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")) and part.endswith(".xml"):
                self.assertEqual(self.original[part], data, part)
                self.assertEqual(manifest["locks"][part], hashlib.sha256(data).hexdigest())
        reopened = Presentation(str(self.deck))
        self.assertEqual(len(reopened.slides), 2)
        for slide in reopened.slides:
            self.assertEqual(str(slide.slide_layout.part.partname), "/" + manifest["profile"]["layout_part"])
            for shape in slide.shapes:
                self.assertGreaterEqual(shape.top, HEADER[3])
                self.assertLessEqual(shape.top + shape.height, FOOT[1])
            for name in ("normAutofit", "spAutoFit"):
                self.assertFalse(slide._element.findall(".//" + qn("a:" + name)))
        table = next(shape.table for shape in reopened.slides[1].shapes if shape.has_table)
        self.assertEqual([table.cell(i, 1).text for i in (1, 2)], ["3.70", "3.70"])
        picture = next(shape for shape in reopened.slides[1].shapes if shape._element.tag == qn("p:pic"))
        self.assertEqual(picture.image.blob, dose_panel())
        self.assertLessEqual(abs(picture.width / picture.height / 2 - 1), 0.02)
        self.assertNotIn(IDENTITY, reopened.slides[0]._element.xml)

    def test_one_byte_change_to_any_template_family_fails(self):
        for part in ("ppt/slideMasters/slideMaster1.xml", "ppt/slideLayouts/slideLayout7.xml",
                     "ppt/theme/theme1.xml"):
            with self.subTest(part=part):
                replace_part(self.deck, self.original, part, self.original[part] + b"\n")
                self.verify(ok=False)

    def test_link_to_a_different_layout_fails_even_when_all_locks_match(self):
        path = "ppt/slides/_rels/slide2.xml.rels"
        before = self.original[path]
        after = before.replace(b"slideLayout7.xml", b"slideLayout4.xml")
        self.assertNotEqual(before, after)
        replace_part(self.deck, self.original, path, after)
        self.verify(ok=False)

    def test_autofit_is_rejected_in_textboxes_and_table_cells(self):
        for frame, option in (("sp", "normAutofit"), ("tbl", "spAutoFit")):
            with self.subTest(option=option):
                dom = minidom.parseString(self.original[SLIDE])
                owner = first(dom, PRES if frame == "sp" else DRAW, frame)
                body = first(owner, DRAW, "bodyPr")
                for node in list(body.getElementsByTagNameNS(DRAW, "noAutofit")):
                    body.removeChild(node)
                body.appendChild(dom.createElementNS(DRAW, "a:" + option))
                self.forge(dom)

    def test_transparent_table_below_contrast_threshold_fails(self):
        dom = minidom.parseString(self.original[SLIDE])
        cell = first(dom, DRAW, "tc")
        self.assertIsNotNone(first(first(cell, DRAW, "tcPr"), DRAW, "noFill"))
        # Gray on the inherited dark navy gives approximately 4.457 to one.
        first(first(cell, DRAW, "rPr"), DRAW, "srgbClr").setAttribute("val", "878787")
        self.forge(dom)

    def test_picture_just_beyond_two_percent_distortion_fails(self):
        dom = minidom.parseString(self.original[SLIDE])
        bounds = first(first(first(dom, PRES, "pic"), DRAW, "xfrm"), DRAW, "ext")
        bounds.setAttribute("cx", str(round(2 * int(bounds.getAttribute("cy")) * 0.978)))
        self.forge(dom)

    def test_header_collision_fails_even_with_forged_profile(self):
        dom = minidom.parseString(self.original[SLIDE])
        first(first(dom, PRES, "sp"), DRAW, "off").setAttribute("y", "0")
        self.forge(dom)
        record = self.out / "transplant.json"
        data = contents(record)
        data["profile"]["zones"] = [FOOT]
        data["profile"]["safe"] = [0, 0, Inches(12), FOOT[1]]
        encode(record, data)
        self.verify(ok=False)

    def test_losing_one_repeated_concentration_fails(self):
        dom = minidom.parseString(self.original[SLIDE])
        matches = [t for t in dom.getElementsByTagNameNS(DRAW, "t")
                   if t.firstChild and t.firstChild.data == "3.70"]
        self.assertEqual(len(matches), 2)
        matches[0].firstChild.data = ""
        self.forge(dom)

    def test_cover_cannot_show_the_case_identifier(self):
        part = "ppt/slides/slide1.xml"
        dom = minidom.parseString(self.original[part])
        first(dom, DRAW, "t").firstChild.data += " " + IDENTITY
        self.forge(dom, part)

    def test_incorrect_bound_result_and_changed_inputs_fail_independently(self):
        record = self.out / "result.json"
        initial = contents(record)
        for wrong in ({"Pages": 3}, {"Report file": "old.pptx"}, {"case_id": IDENTITY.lower()}):
            with self.subTest(wrong=wrong):
                encode(record, {**initial, **wrong})
                self.verify(ok=False)
        encode(record, initial)
        (self.source / "task.md").write_bytes(b"Revised serum assay brief.\n")
        self.verify(ok=False)

    def test_bad_layout_leaves_an_honest_partial_result(self):
        settings = self.source / "case.json"
        encode(settings, dict(contents(settings), layout=999))
        operate(self.root, "probe-template", ok=False)
        result = contents(self.out / "result.json")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["case_id"], IDENTITY)


class RenderReviewTests(unittest.TestCase):
    def setUp(self):
        folder = Scratch()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        source = self.work / "serum.pptx"
        starting_material(source)
        self.deck = source.read_bytes()
        self.review = runpy.run_path(str(TOOLBOX.with_name("_record.py")))["render_review"]

    def check_pages(self, pages, required=False, expected_timeout=None):
        def convert(cmd, **options):
            if expected_timeout is not None:
                self.assertEqual(options["timeout"], expected_timeout)
            self.assertIn("--headless", cmd)
            self.assertIn("--norestore", cmd)
            self.assertIn("--nolockcheck", cmd)
            self.assertIn("pdf:impress_pdf_Export", cmd)
            self.assertEqual(Path(cmd[-1]).read_bytes(), self.deck)
            destination = Path(options["cwd"])
            self.assertIn("-env:UserInstallation=" + (destination/"profile").as_uri(), cmd)
            (destination/"preview.pdf").write_bytes(b"%PDF-1.7\n% serum EC50 mock proof\n")
            return subprocess.CompletedProcess(cmd, 0)

        pdf = Mock()
        pdf.open.return_value = nullcontext(pages)
        with patch.dict(sys.modules, {"pymupdf": pdf}), patch.object(shutil, "which", return_value="mock-office"), \
                patch.object(subprocess, "run", side_effect=convert) as office, redirect_stderr(io.StringIO()):
            result = self.review(self.deck, self.work, 2, required)
        office.assert_called_once()
        pdf.open.assert_called_once_with(stream=(self.work/"visual_review.pdf").read_bytes(), filetype="pdf")
        return result

    @staticmethod
    def page(blank=False, extra=()):
        page = Mock()
        page.rect = SimpleNamespace(width=320, height=180)
        page.get_pixmap.return_value = SimpleNamespace(is_unicolor=blank, samples=b"EC50 assay raster")
        page.get_text.return_value = [] if blank else [(10, 10, 80, 35, "Serum", 1, 1, 1), *extra]
        return page

    def test_office_timeout_defaults_to_ninety_and_accepts_an_override(self):
        with patch.dict(os.environ):
            os.environ.pop("SOFFICE_TIMEOUT", None)
            self.check_pages([self.page(), self.page()], expected_timeout=90)
            os.environ["SOFFICE_TIMEOUT"] = "47"
            self.check_pages([self.page(), self.page()], expected_timeout=47)

    def test_rendered_pages_are_read_back_and_bound_to_the_deck(self):
        pages = [self.page(), self.page()]
        result = self.check_pages(pages, required=True)
        self.assertEqual(result["mode"], "rendered")
        self.assertEqual(result["deck_sha256"], hashlib.sha256(self.deck).hexdigest())
        self.assertEqual(result, contents(self.work/"visual_review.json"))
        self.assertEqual([row["warnings"] for row in result["pages"]], [[], []])
        for page in pages:
            page.get_pixmap.assert_called_once_with(dpi=96, alpha=False)
            page.get_text.assert_called_once_with("words")

    def test_missing_and_blank_pages_are_rejected_even_when_rendering_is_optional(self):
        for pages in ([self.page()], [self.page(), self.page(blank=True)]):
            with self.subTest(count=len(pages)), self.assertRaisesRegex(ValueError, "slide count changed"):
                self.check_pages(pages)

    def test_strict_mode_rejects_rendered_overlap_and_overflow(self):
        pages = [self.page(), self.page(extra=[(12, 11, 80, 35, "EC50", 2, 1, 1),
                                              (310, 50, 352, 65, "nM", 3, 1, 1)])]
        result = self.check_pages(pages)
        self.assertEqual(result["pages"][1]["warnings"], ["overflow", "overlap"])
        with self.assertRaisesRegex(ValueError, "layout problem"):
            self.check_pages(pages, required=True)

    def test_missing_converter_never_starts_a_process(self):
        with patch.object(shutil, "which", return_value=None), patch.object(subprocess, "run") as office, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(self.review(self.deck, self.work, 2)["mode"], "xml-only")
            with self.assertRaisesRegex(ValueError, "full slide render"):
                self.review(self.deck, self.work, 2, required=True)
        office.assert_not_called()


if __name__ == "__main__":
    unittest.main()

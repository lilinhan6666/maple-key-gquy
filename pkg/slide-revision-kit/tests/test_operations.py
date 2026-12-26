import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).with_name("_revision_cli.py")))["Scratch"]

import hashlib
import io
import json
import runpy
import subprocess
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from PIL import Image, ImageDraw
except ImportError as exc:
    raise RuntimeError("Install Pillow to build the serum curve fixture") from exc

try:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches, Pt
except ImportError as exc:
    raise RuntimeError("Install python-pptx to build the editable trial fixture") from exc


TOOLS = Path(__file__).resolve().parents[1]
CLI = runpy.run_path(str(Path(__file__).with_name("_revision_cli.py")))
run_cli = CLI["command"]
RUN_ID = "CRP-revision-β-019"
NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
      "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
      "x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(file):
    return json.loads(file.read_bytes())


def package(source):
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def rebuild(parts):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in parts.items():
            archive.writestr(name, payload)
    return stream.getvalue()


def uniform_signature(node):
    return (node.tag, sorted(node.attrib.items()), (node.text or "").strip(),
            [uniform_signature(child) for child in node])


def clinical_curve():
    panel = Image.new("RGB", (240, 140), "white")
    pen = ImageDraw.Draw(panel)
    pen.line([(18, 10), (18, 124), (227, 124)], fill="#213744", width=2)
    dose = [(28, 21), (77, 36), (124, 60), (167, 91), (210, 108)]
    pen.line(dose, fill="#046faf", width=3)
    for x, y in dose:
        pen.ellipse((x-3, y-3, x+3, y+3), fill="#182b3d")
    image = io.BytesIO()
    panel.save(image, "PNG")
    return image.getvalue()


def trial_presentation(path):
    slides = Presentation()
    cover, results, appendix = [slides.slides.add_slide(slides.slide_layouts[6]) for _ in range(3)]
    title = cover.shapes.add_textbox(Inches(0.5), Inches(1), Inches(8.9), Inches(1.4))
    para = title.text_frame.paragraphs[0]
    for caption, color in (("血清 Serum ", "204C72"), ("CRP at 24 h", "007E83")):
        run = para.add_run()
        run.text = caption
        run.font.bold = True
        run.font.size = Pt(28)
        run.font.color.rgb = RGBColor.from_string(color)
        props = run._r.get_or_add_rPr()
        east = OxmlElement("a:ea")
        east.set("typeface", "Microsoft YaHei")
        props.append(east)
    page = cover.shapes.add_textbox(Inches(9), Inches(6.8), Inches(0.5), Inches(0.3))
    field = OxmlElement("a:fld")
    field.set("id", "{A06B6A23-7AA3-4E52-8BD1-0010A0B0C0DE}")
    field.set("type", "slidenum")
    attrs = OxmlElement("a:rPr")
    attrs.set("lang", "en-US")
    field.append(attrs)
    number = OxmlElement("a:t")
    number.text = "1"
    field.append(number)
    page.text_frame.paragraphs[0]._p.append(field)
    unused = cover.shapes.add_textbox(Inches(2), Inches(4), Inches(4), Inches(1))
    placeholder = OxmlElement("p:ph")
    placeholder.set("type", "body")
    placeholder.set("idx", "14")
    unused._element.find(qn("p:nvSpPr")).find(qn("p:nvPr")).append(placeholder)
    tab = results.shapes.add_table(3, 2, Inches(0.2), Inches(1.2), Inches(4.2), Inches(2))
    for r, row in enumerate((("Arm", "CRP (mg/L)"), ("Active", "2.5"), ("Control", "4.5"))):
        for c, cell in enumerate(row):
            tab.table.cell(r, c).text = cell
    data = CategoryChartData()
    data.categories = ["Active", "Control"]
    data.add_series("CRP (mg/L)", (2.5, 4.5))
    graph = results.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(4.6), Inches(0.7),
                                      Inches(5.1), Inches(4.4), data)
    foot = appendix.shapes.add_textbox(Inches(0.7), Inches(0.4), Inches(8), Inches(1))
    foot.text = "Serum IC50 in the dose cohort was 12.90 nM"
    png = clinical_curve()
    appendix.shapes.add_picture(io.BytesIO(png), Inches(1), Inches(2), width=Inches(5.2))
    slides.save(str(path))
    return {"cover": title.shape_id, "table": tab.shape_id, "chart": graph.shape_id,
            "page": page.shape_id, "png": png}


class TrialRevisionCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Build one source archive. Every case gets its own mutable copy.
        with Scratch() as directory:
            path = Path(directory)/"trial.pptx"
            cls.original_ids = trial_presentation(path)
            cls.original_deck = path.read_bytes()
        cls.verified_trial = None

    def setUp(self):
        temp = Scratch()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inbox, self.stage, self.dest = [self.root / name for name in ("trial", "work", "final")]
        self.inbox.mkdir()
        self.source = self.inbox / "trial.pptx"
        self.ids = self.original_ids.copy()
        self.source.write_bytes(self.original_deck)
        (self.inbox / "task.md").write_bytes(
            b"Correct the serum heading, synchronize CRP readings and retain the dose appendix.\n")
        self.options = ["--inbox", self.inbox, "--publish", self.dest]
        self.title = {"op": "text", "slide": 1, "shape": self.ids["cover"],
                      "old": "Serum CRP", "new": "Circulating CRP"}
        self.synced = {"op": "sync", "slide": 2, "shape": self.ids["table"], "row": 2,
                       "column": 2, "old": "2.5", "new": "1.75", "chart_shape": self.ids["chart"],
                       "series": 1, "point": 1}
        self.second = dict(self.title, old="at 24 h", new="after 24 h")
        self.case = {"case_id": RUN_ID, "source_deck": "trial.pptx", "filename": "final.pptx",
                     "revisions": [[self.title, self.synced], [self.second]],
                     "output_contract": {"File": "string", "K": "integer"},
                     "deck_links": {"File": "deck", "K": "revision_count"}}
        self.save_case()
        self.original_case = (self.inbox/"case.json").read_bytes()

    def save_case(self):
        (self.inbox / "case.json").write_bytes((json.dumps(self.case, ensure_ascii=False, allow_nan=False) + "\n").encode())

    def invoke(self, *args, ok=True):
        proc = subprocess.run([sys.executable, "-B", *args], cwd=self.root, env=CLI["environment"](self.root),
                              capture_output=True, timeout=45)
        diagnostic = (args, proc.stdout, proc.stderr)
        self.assertNotIn(b"Traceback", proc.stderr, diagnostic)
        if ok is not None:
            self.assertEqual(proc.returncode == 0, ok, diagnostic)
        return proc.returncode

    def local_cli(self, script, *args, ok=True):
        proc = run_cli(self.root, [TOOLS / script, *args])
        self.assertNotIn(b"Traceback", proc.stderr)
        if ok is not None:
            self.assertEqual(proc.returncode == 0, ok, (proc.args, proc.stdout, proc.stderr))
        return proc.returncode

    def run_step(self, verb, *args, ok=True):
        return self.local_cli("revise.py", verb, *self.options, "--stage", self.stage, *args, ok=ok)

    def audit(self, ok=True):
        # pack-repro, the separate replay and the release tests run the auditor under -S.
        return self.local_cli("audit_revisions.py", *self.options, ok=ok)

    def version(self, n):
        return self.dest / "versions" / f"v{n}" / "deck.pptx"

    def partial(self):
        checkpoint = read_json(self.dest / "result.json")
        self.assertEqual(checkpoint["status"], "partial")
        self.assertEqual(checkpoint["case_id"], RUN_ID)

    def prepare(self):
        self.run_step("inspect")
        self.partial()
        for n in range(1, len(self.case["revisions"])+1):
            self.run_step("patch", "--round", str(n))
        self.run_step("diff")

    def finish(self):
        before = {path.name: digest(path.read_bytes()) for path in self.inbox.iterdir()}
        default = ((self.inbox/"case.json").read_bytes() == self.original_case
                   and self.source.read_bytes() == self.original_deck and len(before) == 3)
        if default and self.verified_trial is not None:
            for rel, payload in self.verified_trial.items():
                path = self.root/rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
        else:
            self.prepare()
            self.run_step("pack-repro")
        self.audit()
        if default and self.verified_trial is None:
            type(self).verified_trial = {p.relative_to(self.root): p.read_bytes()
                                          for folder in (self.stage, self.dest)
                                          for p in folder.rglob("*") if p.is_file()}
        self.assertEqual(before, {path.name: digest(path.read_bytes()) for path in self.inbox.iterdir()})
        return package((self.dest / "final.pptx").read_bytes())

    def check_numbers(self, parts, active, control):
        expected = [Decimal(active), Decimal(control)]
        slide = ET.fromstring(parts["ppt/slides/slide2.xml"])
        table = slide.find(".//a:tbl", NS)
        rows = table.findall("a:tr", NS)
        figures = ["".join(node.text or "" for node in row.findall("a:tc", NS)[1].findall(".//a:t", NS))
                   for row in rows[1:]]
        self.assertEqual(list(map(Decimal, figures)), expected)
        graph = ET.fromstring(parts["ppt/charts/chart1.xml"])
        cache = graph.findall(".//c:ser/c:val/c:numRef/c:numCache/c:pt/c:v", NS)
        self.assertEqual([Decimal(v.text) for v in cache], expected)
        book, = [entry for k, entry in parts.items() if k.endswith(".xlsx")]
        sheet = ET.fromstring(package(book)["xl/worksheets/sheet1.xml"])
        actual = [Decimal(sheet.find(f".//x:c[@r='B{r}']/x:v", NS).text) for r in (2, 3)]
        self.assertEqual(actual, expected)

    def test_prior_revisions_styles_fields_and_untouched_slide(self):
        final = self.finish()
        receipt = read_json(self.dest / "result.json")
        self.assertIs(receipt["contract_valid"], True)
        self.assertEqual(receipt["output_contract_check"]["needs_agent_mapping"], [])
        self.assertEqual({f["path"]: f["sha256"] for f in receipt["sources"]},
                         {p.relative_to(self.inbox).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in self.inbox.rglob("*") if p.is_file()})
        artifacts = {f["path"]: f["sha256"] for f in receipt["artifacts"]}
        self.assertEqual(artifacts, {p.relative_to(self.dest).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                     for p in self.dest.rglob("*") if p.is_file() and p.name != "result.json"})
        self.assertEqual(receipt["change_record"]["artifact_count"], len(artifacts))
        self.assertTrue(any("LibreOffice" in warning for warning in receipt["warnings"]))
        envelope = {"artifacts", "sources", "output_contract_check", "contract_valid", "change_record", "warnings"}
        self.assertEqual({k: v for k, v in receipt.items() if k not in envelope}, {"case_id": RUN_ID, "status": "completed", "all_present": True,
            "provenance": "content_map.json",
            "uncertainty": 'Edit validation preserves supplied evidence. Rendering can vary with fonts and software.',
            "File": "final.pptx", "K": 2})
        self.assertEqual(self.version(0).read_bytes(), self.source.read_bytes())
        self.assertEqual(self.version(2).read_bytes(), (self.dest / "final.pptx").read_bytes())
        previous, first = [package(self.version(i).read_bytes()) for i in (0, 1)]
        self.assertEqual(first["ppt/slides/slide2.xml"], final["ppt/slides/slide2.xml"])
        for archive in (first, final):
            self.assertEqual(previous["ppt/slides/slide3.xml"], archive["ppt/slides/slide3.xml"])
            self.check_numbers(archive, "1.75", "4.5")
        self.check_numbers(previous, "2.5", "4.5")
        cover0, cover1, cover2 = [ET.fromstring(archive["ppt/slides/slide1.xml"])
                                   for archive in (previous, first, final)]
        original_props = cover0.findall(".//a:r/a:rPr", NS)
        self.assertEqual(len(original_props), 2)
        self.assertTrue(all(p.get("b") == "1" and p.find("a:ea", NS) is not None for p in original_props))
        for cover in (cover1, cover2):
            self.assertEqual(list(map(uniform_signature, cover.findall(".//a:r/a:rPr", NS))),
                             list(map(uniform_signature, original_props)))
            self.assertEqual(uniform_signature(cover.find(".//a:fld", NS)),
                             uniform_signature(cover0.find(".//a:fld", NS)))
            self.assertFalse(cover.findall(".//p:ph", NS))
        self.assertTrue(cover0.findall(".//p:ph", NS))
        for cover, expected in ((cover1, "血清 Circulating CRP at 24 h"),
                                (cover2, "血清 Circulating CRP after 24 h")):
            snippets = [n.text or "" for n in cover.findall(".//a:r/a:t", NS)]
            title = "".join(snippets)
            self.assertEqual(title, expected)
            self.assertEqual(snippets[0], "血清 Circulating ")
            self.assertTrue(snippets[1].startswith("CRP "))
            self.assertNotIn(RUN_ID, title)
        for name in ("content_map.json", "change_log.md", "reproduce.sh"):
            self.assertTrue((self.dest / name).read_bytes().strip(), name)
        self.assertTrue(read_json(self.dest / "content_map.json"))
        shell = (self.dest / "reproduce.sh").read_text(encoding="utf-8")
        self.assertIn("python3", shell)
        self.assertNotIn(str(self.root), shell)
        reopened = Presentation(str(self.dest / "final.pptx"))
        self.assertEqual(len(reopened.slides), 3)
        self.assertEqual(list(reopened.slides[1].shapes[1].chart.series[0].values), [1.75, 4.5])

    def test_extract_preserves_the_only_source_curve(self):
        self.run_step("inspect")
        self.run_step("extract-figs")
        record, = read_json(self.stage / "figures.json")
        self.assertEqual((self.stage / record["file"]).read_bytes(), self.ids["png"])
        self.assertEqual(digest(self.ids["png"]), record["sha256"])
        self.assertEqual(package(self.source.read_bytes())[record["part"]], self.ids["png"])
        self.partial()

    def test_published_reproduction_bundle_rebuilds_the_same_slide_parts(self):
        final = self.finish()
        rerun = self.root / "reproduced"
        replay = self.dest / "replay"
        self.invoke(replay / "revise.py", "rebuild", "--inbox", self.inbox,
                    "--stage", self.root / "rebuild-work", "--publish", rerun,
                    "--rounds", replay / "rounds.json")
        self.invoke("-S", TOOLS / "audit_revisions.py", "--inbox", self.inbox, "--publish", rerun)
        self.assertEqual(package((rerun / "final.pptx").read_bytes()), final)
        self.assertEqual(read_json(rerun / "result.json"), read_json(self.dest / "result.json"))

    def test_stale_or_formula_driven_workbook_cannot_be_silently_overwritten(self):
        original = package(self.source.read_bytes())
        name, = [key for key in original if key.endswith(".xlsx")]
        worksheet = "xl/worksheets/sheet1.xml"
        for substitution in (b"<v>8.5</v>", b"<f>5/2</f><v>2.5</v>"):
            with self.subTest(replacement=substitution):
                parts = dict(original)
                book = package(parts[name])
                self.assertIn(b"<v>2.5</v>", book[worksheet])
                book[worksheet] = book[worksheet].replace(b"<v>2.5</v>", substitution, 1)
                parts[name] = rebuild(book)
                self.source.write_bytes(rebuild(parts))
                if not self.run_step("inspect", ok=None):
                    self.run_step("patch", "--round", "1", ok=False)
                self.partial()

    def test_cell_and_chart_operations_on_the_second_row(self):
        cell = {"op": "cell", "slide": 2, "shape": self.ids["table"], "row": 3, "column": 2,
                "old": "4.5", "new": "4.25"}
        point = {"op": "chart", "slide": 2, "shape": self.ids["chart"], "series": 1, "point": 2,
                 "old": "4.5", "new": "4.25"}
        self.case["revisions"] = [[cell, point]]
        self.save_case()
        self.check_numbers(self.finish(), "2.5", "4.25")

    def test_internal_part_references_decode_utf8_and_reject_external_or_ambiguous_paths(self):
        for module in ("_surgery.py", "audit_revisions.py"):
            decode = runpy.run_path(str(TOOLS / module))["part_name"]
            self.assertEqual(decode("../media/Serum%20%CE%B2.png"), "../media/Serum β.png")
            for invalid in ("//server/assay.xml", "file:other", "%2fcase", "%5cpart", "%2X", "assay%00"):
                with self.subTest(module=module, reference=invalid), self.assertRaises(ValueError):
                    decode(invalid)

    def test_numeric_multi_point_round_uses_final_workbook(self):
        second = dict(self.synced, row=3, point=2, old=4.5, new=3)
        edits = [dict(self.synced, old=2.5, new=1.25), second,
                 dict(self.synced, old=1.25, new=0.75)]
        self.case["revisions"] = [edits]
        self.save_case()
        final = self.finish()
        self.check_numbers(final, "0.75", "3")
        self.assertEqual(read_json(self.dest / "content_map.json")["rounds"][0], edits)

    def test_unedited_stale_neighbor_in_final_workbook_is_detected(self):
        original = package(self.source.read_bytes())
        name, = [key for key in original if key.endswith(".xlsx")]
        sheet = "xl/worksheets/sheet1.xml"
        book = package(original[name])
        self.assertIn(b"<v>4.5</v>", book[sheet])
        book[sheet] = book[sheet].replace(b"<v>4.5</v>", b"<v>4.9</v>", 1)
        original[name] = rebuild(book)
        self.source.write_bytes(rebuild(original))
        self.run_step("inspect")
        self.run_step("patch", "--round", "1", ok=False)
        self.partial()

    def test_notes_inspection_never_creates_notes_and_edit_preserves_other_shapes(self):
        deck = Presentation(str(self.source))
        deck.slides[1].notes_slide.notes_text_frame.text = "Confirm serum CRP at 24 h."
        deck.save(str(self.source))
        original = package(self.source.read_bytes())
        self.case["revisions"] = [[{"op": "notes", "slide": 2, "old": "Confirm", "new": "Review"}]]
        self.save_case()
        final = self.finish()
        self.assertEqual(sorted(original), sorted(final))
        entries = read_json(self.stage / "objects.json")
        self.assertEqual([e["notes"] for e in entries], ["", "Confirm serum CRP at 24 h.", ""])
        saved = Presentation(str(self.dest / "final.pptx"))
        self.assertFalse(saved.slides[0].has_notes_slide)
        self.assertEqual(saved.slides[1].notes_slide.notes_text_frame.text, "Review serum CRP at 24 h.")
        self.assertEqual(final["ppt/slides/slide2.xml"], original["ppt/slides/slide2.xml"])

    def test_create_missing_notes_without_altering_other_slides_or_master(self):
        phrase = "Interpret the prespecified 24 h endpoint with its paired denominator."
        original = package(self.source.read_bytes())
        self.case["revisions"] = [[{"op": "notes", "slide": 2, "old": "", "new": phrase}]]
        self.save_case()
        final = self.finish()
        deck = Presentation(str(self.dest / "final.pptx"))
        self.assertEqual(deck.slides[1].notes_slide.notes_text_frame.text, phrase)
        self.assertFalse(deck.slides[0].has_notes_slide)
        for part in original:
            if part.startswith(("ppt/slideMasters/", "ppt/theme/", "ppt/slides/slide")):
                self.assertEqual(final[part], original[part], part)
        self.assertEqual([name for name in final if name.startswith("ppt/notesSlides/notesSlide")],
                         ["ppt/notesSlides/notesSlide1.xml"])

    def test_wrong_order_and_changed_deck_are_rejected(self):
        self.run_step("inspect")
        self.run_step("patch", "--round", "2", ok=False)
        self.partial()
        self.source.write_bytes(self.source.read_bytes() + b"revised trial data")
        self.run_step("patch", "--round", "1", ok=False)
        self.partial()

    def test_bad_edits_never_publish_a_complete_revision(self):
        for kind, edit in (("unapproved change", dict(self.second, new="at 27 h")),
                           ("stale CRP", dict(self.synced, old="90.5")),
                           ("field text", dict(self.title, shape=self.ids["page"], old="1", new="2")),
                           ("bad point", dict(self.synced, point=0)),
                           ("stale text", dict(self.title, old="Missing treatment")),
                           ("case on cover", dict(self.title, new=RUN_ID))):
            with self.subTest(problem=kind):
                self.case["revisions"] = [[edit]]
                self.save_case()
                if self.run_step("inspect", ok=None) == 0:
                    code = self.run_step("patch", "--round", "1", ok=None)
                    if code == 0:
                        code = self.run_step("pack-repro", ok=None)
                    self.assertNotEqual(code, 0)
                self.partial()

    def test_missing_contract_field_leaves_original_checkpoint(self):
        self.case["output_contract"]["UncollectedIC50"] = "number"
        self.save_case()
        self.prepare()
        self.run_step("pack-repro", ok=False)
        self.partial()
        self.audit(ok=False)

    def test_standalone_replay_rejects_revised_workbook_and_locked_content(self):
        final = self.finish()
        top = self.dest / "final.pptx"
        original = top.read_bytes()
        book_name, = [k for k in final if k.endswith(".xlsx")]
        for kind in ("embedded", "cache", "number", "style", "field", "locked"):
            with self.subTest(drift=kind):
                parts = dict(final)
                if kind == "embedded":
                    book = package(parts[book_name])
                    sheet = "xl/worksheets/sheet1.xml"
                    book[sheet] = book[sheet].replace(b"1.75", b"8.75", 1)
                    parts[book_name] = rebuild(book)
                else:
                    part, old, revised = {
                        "cache": ("ppt/charts/chart1.xml", b"1.75", b"8.75"),
                        "number": ("ppt/slides/slide2.xml", b"1.75", b"2.75"),
                        "style": ("ppt/slides/slide1.xml", b"204C72", b"777777"),
                        "field": ("ppt/slides/slide1.xml", b"slidenum", b"datetime"),
                        "locked": ("ppt/slides/slide3.xml", b"12.90", b"12.91"),
                    }[kind]
                    self.assertIn(old, parts[part])
                    parts[part] = parts[part].replace(old, revised, 1)
                try:
                    payload = rebuild(parts)
                    top.write_bytes(payload)
                    self.version(2).write_bytes(payload)
                    self.audit(ok=False)
                finally:
                    top.write_bytes(original)
                    self.version(2).write_bytes(original)
        for file in (self.version(1), self.dest / "change_log.md", self.dest / "content_map.json",
                     self.dest / "reproduce.sh", self.dest / "result.json"):
            with self.subTest(deleted=file.name):
                contents = file.read_bytes()
                try:
                    file.unlink()
                    self.audit(ok=False)
                finally:
                    file.write_bytes(contents)
        self.audit()

    def test_tools_advertise_each_atomic_command(self):
        self.invoke(TOOLS / "revise.py", "--help")
        self.invoke("-S", TOOLS / "audit_revisions.py", "--help")
        for command in ("inspect", "extract-figs", "patch", "diff", "pack-repro"):
            self.local_cli("revise.py", command, "--help")

    def test_reorder_edit_and_delete_follow_current_positions(self):
        title = {k: v for k, v in self.title.items() if k != "shape"}
        title["slide"] = 2
        self.case["revisions"] = [[{"op": "reorder", "order": [3, 1, 2]}, title],
                                  [{"op": "delete", "slide": 3}]]
        self.save_case()
        before = package(self.source.read_bytes())
        final = self.finish()
        self.assertEqual(before["ppt/slides/slide3.xml"], final["ppt/slides/slide3.xml"])
        self.assertNotIn("ppt/slides/slide2.xml", final)
        self.assertFalse(any(k.endswith(".xlsx") or k.startswith("ppt/charts/") for k in final))
        deck = Presentation(str(self.dest/"final.pptx"))
        self.assertEqual(len(deck.slides), 2)
        self.assertIn("12.90 nM", deck.slides[0].shapes[0].text)
        self.assertIn("Circulating CRP", deck.slides[1].shapes[0].text)
        self.assertIn("2 -> deleted", (self.dest/"change_log.md").read_text(encoding="utf-8"))
        entries = read_json(self.dest/"content_map.json")["versions"]
        self.assertEqual([entry["source_positions"] for entry in entries],
                         [[1, 2, 3], [2, 3, 1], [2, None, 1]])
        self.run_step("diff", "--start", "0", "--end", "2")
        diff = read_json(self.stage/"comparison.json")
        self.assertEqual(diff["slide_map"], [2, None, 1])
        self.assertEqual(diff["slide_xml_changes"], [2])
        replay = self.dest/"replay"
        rerun = self.root/"repeated"
        self.invoke("-S", replay/"revise.py", "rebuild", "--inbox", self.inbox,
                    "--stage", self.root/"fresh", "--publish", rerun, "--rounds", replay/"rounds.json")
        self.assertEqual((rerun/"final.pptx").read_bytes(), (self.dest/"final.pptx").read_bytes())

    def test_reorder_only_keeps_every_retained_slide_byte_for_byte(self):
        self.case["revisions"] = [[], [{"op": "reorder", "order": [2, 3, 1]}]]
        self.save_case()
        final = self.finish()
        original = package(self.version(1).read_bytes())
        self.assertEqual([name for name in final if final[name] != original[name]], ["ppt/presentation.xml"])
        record = self.dest/"content_map.json"
        data = read_json(record)
        self.assertEqual(data["versions"][2]["source_positions"], [3, 1, 2])
        data["versions"][2]["source_positions"] = [1, 2, 3]
        record.write_bytes(json.dumps(data, allow_nan=False).encode())
        self.audit(False)

    def test_invalid_sequence_rolls_back_without_a_new_revision(self):
        for operations in ([{"op": "reorder", "order": [1, 1, 2]}],
                           [{"op": "reorder", "order": [True, 2, 3]}],
                           [{"op": "delete", "slide": 0}], [{"op": "delete", "slide": 1}]*3,
                           [self.title, {"op": "delete", "slide": 1}]):
            with self.subTest(edits=operations):
                self.case["revisions"] = [operations]
                self.save_case()
                self.run_step("inspect")
                frozen = (self.stage/"revision_state.json").read_bytes()
                self.run_step("patch", ok=False)
                self.assertEqual(frozen, (self.stage/"revision_state.json").read_bytes())
                self.assertEqual((self.stage/"versions/v0/deck.pptx").read_bytes(), self.source.read_bytes())
                self.assertFalse((self.stage/"versions/v1/deck.pptx").exists())

    def test_hyperlink_runs_keep_links_and_disable_auto_shrink_on_edited_page(self):
        deck = Presentation(str(self.source))
        frame = deck.slides[0].shapes[0].text_frame
        frame.paragraphs[0].runs[1].hyperlink.address = "https://example.org/serum-crp"
        deck.save(str(self.source))
        before = package(self.source.read_bytes())
        final = self.finish()
        rel = "ppt/slides/_rels/slide1.xml.rels"
        self.assertEqual(final[rel], before[rel])
        root = ET.fromstring(final["ppt/slides/slide1.xml"])
        self.assertIsNotNone(root.find(".//a:rPr/a:hlinkClick", NS))
        edited, untouched = root.findall(".//p:sp", NS)
        self.assertFalse(edited.findall(".//a:spAutoFit", NS) + edited.findall(".//a:normAutofit", NS))
        prior = ET.fromstring(before["ppt/slides/slide1.xml"]).findall(".//p:sp", NS)[1]
        self.assertEqual(uniform_signature(untouched), uniform_signature(prior))

    def test_deleting_a_hyperlink_destination_is_not_silent(self):
        deck = Presentation(str(self.source))
        deck.slides[0].shapes[0].click_action.target_slide = deck.slides[2]
        deck.save(str(self.source))
        self.case["revisions"] = [[{"op": "delete", "slide": 3}]]
        self.save_case()
        self.run_step("inspect")
        self.run_step("patch", ok=False)
        self.partial()
        self.assertFalse((self.stage/"versions/v1/deck.pptx").exists())


if __name__ == "__main__":
    unittest.main()

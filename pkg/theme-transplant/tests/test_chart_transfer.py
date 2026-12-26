import sys; sys.dont_write_bytecode = True

import io
import runpy
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

try:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData, XyChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_TICK_LABEL_POSITION
    from pptx.util import Inches
except ImportError as error:
    raise RuntimeError("Install python-pptx for the chart migration tests") from error


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIXTURE = runpy.run_path(str(ROOT/"tests"/"test_transplant.py"))
LAYOUT = runpy.run_path(str(ROOT/"_layout.py"))
CHECK = runpy.run_path(str(ROOT/"audit_ooxml.py"))
PROBE = runpy.run_path(str(ROOT/"transplant.py"))["probe"]
Scratch = FIXTURE["Scratch"]


def archive(parts):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for path, data in parts.items():
            package.writestr(path, data)
    return output.getvalue()


def assay_study(path):
    presentation = Presentation()
    study = presentation.slides.add_slide(presentation.slide_layouts[6])
    study.shapes.add_textbox(0, 0, Inches(7), Inches(1)).text = "Change in serum CRP"
    data = CategoryChartData()
    data.categories = ["Baseline", "Day 7", "Day 14"]
    data.add_series("Arm A", (0, -3.25, -2.75))
    data.add_series("Arm B", (0, None, 1.25))
    plot = study.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, Inches(1),
                                  Inches(7), Inches(4), data).chart
    plot.has_title = True
    plot.chart_title.text_frame.text = "Mean difference (mg/L)"
    study.notes_slide.notes_text_frame.text = "Use paired observations.\nArm B has no reading on day 7."
    follow_up = presentation.slides.add_slide(presentation.slide_layouts[6])
    pairs = XyChartData()
    series = pairs.add_series("Change vs exposure")
    for x, y in ((0.5, -2.5), (1.5, -4.75), (3.25, 1.75)):
        series.add_data_point(x, y)
    follow_up.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, 0, 0, Inches(7), Inches(4), pairs)
    presentation.save(str(path))


class ChartTransfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Scratch()
        cls.addClassCleanup(folder.cleanup)
        cls.base = Path(folder.name)
        inbox = cls.base/"attachments"
        FIXTURE["trial"](inbox)
        assay_study(inbox/"assay.pptx")
        cls.source = (inbox/"assay.pptx").read_bytes()
        cls.template = (inbox/"clinic.pptx").read_bytes()
        cls.profile = PROBE(cls.template, FIXTURE["contents"](inbox/"case.json"))[0]
        FIXTURE["operate"](cls.base, "adapt-slides")
        cls.deck = (cls.base/"publication"/"adapted.pptx").read_bytes()
        cls.original = CHECK["package"](cls.source)
        cls.migrated = CHECK["package"](cls.deck)
        cls.page = CHECK["sequence"](cls.migrated)[0]

    def check_chart(self, blob):
        deck = Presentation(io.BytesIO(blob))
        chart = deck.slides[0].shapes[1].chart
        self.assertEqual(chart.chart_title.text_frame.text, "Mean difference (mg/L)")
        self.assertEqual(chart.category_axis.tick_label_position, XL_TICK_LABEL_POSITION.LOW)
        self.assertEqual(list(chart.plots[0].categories), ["Baseline", "Day 7", "Day 14"])
        self.assertEqual(chart.series[0].values, (0.0, -3.25, -2.75))
        self.assertEqual(chart.series[1].values, (0.0, None, 1.25))
        self.assertEqual(deck.slides[0].notes_slide.notes_text_frame.text,
                         "Use paired observations.\nArm B has no reading on day 7.")
        self.assertFalse(deck.slides[1].has_notes_slide)
        scatter = deck.slides[1].shapes[0].chart
        self.assertEqual(scatter.category_axis.tick_label_position, XL_TICK_LABEL_POSITION.LOW)
        self.assertEqual(scatter.series[0].values, (-2.5, -4.75, 1.75))
        package = CHECK["package"](blob)
        for before, after in zip(CHECK["sequence"](self.original), CHECK["sequence"](package)):
            self.assertEqual(CHECK["content"](self.original, before),
                             CHECK["content"](package, after, self.profile))
            self.assertEqual(CHECK["speaker_body"](self.original, before),
                             CHECK["speaker_body"](package, after, True))
        self.assertEqual(CHECK["original_locks"](CHECK["package"](self.template)),
                         CHECK["original_locks"](package))

    def test_signed_category_and_xy_series_keep_workbooks_and_notes(self):
        self.check_chart(self.deck)
        FIXTURE["execute"](self.base, "-S", ROOT/"audit_ooxml.py", "--inbox", "attachments",
                           "--publish", "publication")

    def test_standard_library_migration_keeps_editable_charts(self):
        migrate = LAYOUT["migrate"]
        with patch.dict(migrate.__globals__, {"Presentation": None}):
            output = migrate(self.template, self.source, self.profile)
        self.check_chart(output)

    def test_audit_rejects_axis_and_cached_value_changes(self):
        part = next(k for k, data in self.migrated.items()
                    if k.startswith("ppt/charts/") and b"-3.25" in data)
        for old, new in ((b'val="low"', b'val="nextTo"'), (b"-3.25", b"3.25")):
            with self.subTest(change=old):
                altered = dict(self.migrated)
                self.assertIn(old, altered[part])
                altered[part] = altered[part].replace(old, new, 1)
                with self.assertRaises(ValueError):
                    CHECK["content"](altered, self.page, self.profile)

    def test_audit_rejects_a_workbook_edit_even_when_caches_are_intact(self):
        altered = dict(self.migrated)
        for part, value in altered.items():
            if not part.endswith(".xlsx"):
                continue
            book = CHECK["package"](value)
            sheet = "xl/worksheets/sheet1.xml"
            if b"-3.25" in book[sheet]:
                book[sheet] = book[sheet].replace(b"-3.25", b"5.25")
                altered[part] = archive(book)
                break
        else:
            self.fail("Expected an embedded measurement worksheet")
        with self.assertRaisesRegex(ValueError, "differs from Excel"):
            CHECK["content"](altered, self.page, self.profile)


if __name__ == "__main__":
    unittest.main()

"""Unit tests for 3-way chart XML + embedded .xlsx sync, insert/delete/reorder slides, and template build."""

import sys

sys.dont_write_bytecode = True

import io
import tempfile
import unittest
import zipfile
from pathlib import Path

try:
    import pptx  # type: ignore
    from pptx.chart.data import CategoryChartData  # type: ignore
    from pptx.enum.chart import XL_CHART_TYPE  # type: ignore
    from pptx.util import Inches  # type: ignore
except ImportError:
    pptx = None

try:
    import openpyxl  # type: ignore
except ImportError:
    openpyxl = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.chart_and_slides import apply_surgical_edits, build_new_from_template
from lib.ooxml_scalpel import extract_deck_structure


class TestChartXlsxAndSlideOps(unittest.TestCase):
    def test_chart_xml_and_embedded_xlsx_three_way_sync(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "chart.pptx"
            dst = root / "chart_updated.pptx"
            prs = pptx.Presentation()
            sl = prs.slides.add_slide(prs.slide_layouts[-1])
            cd = CategoryChartData()
            cd.categories = ["300K", "380K"]
            cd.add_series("PCE", [18.0, 20.0])
            sl.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1), Inches(6), Inches(4), cd)
            prs.save(str(src))

            apply_surgical_edits(
                src,
                dst,
                {
                    "operations": [
                        {
                            "op": "update_chart",
                            "slide": 1,
                            "chart_index": 0,
                            "categories": ["300K", "350K", "380K", "Aged-Delta"],
                            "series": [{"name": "PCE (%)", "values": [19.6, 22.0, 24.6, -1.4]}],
                        }
                    ]
                },
            )
            with zipfile.ZipFile(dst, "r") as zf:
                cxml = zf.read("ppt/charts/chart1.xml").decode("utf-8")
                self.assertIn("24.6", cxml)
                self.assertIn("-1.4", cxml)
                self.assertIn('invertIfNegative val="0"', cxml)
                self.assertIn('crosses val="autoZero"', cxml)
                xlsx_names = [n for n in zf.namelist() if n.startswith("ppt/embeddings/") and n.endswith(".xlsx")]
                self.assertEqual(len(xlsx_names), 1)
                if openpyxl is not None:
                    wb = openpyxl.load_workbook(io.BytesIO(zf.read(xlsx_names[0])))
                    ws = wb.active
                    vals = [ws.cell(row=r, column=2).value for r in range(2, 6)]
                    self.assertEqual(vals, [19.6, 22.0, 24.6, -1.4])

    def test_insert_delete_reorder_and_build_from_template(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tmpl = root / "tmpl.pptx"
            built = root / "built.pptx"
            prs = pptx.Presentation()
            prs.save(str(tmpl))

            res_b = build_new_from_template(
                tmpl,
                built,
                {"slides": [{"title": "S1"}, {"title": "S2"}, {"title": "S3"}]},
            )
            self.assertEqual(res_b["slide_count"], 3)

            # Insert S4, delete S2, reorder [1, 3, 2] -> [S1, S4, S3]
            out = root / "reordered.pptx"
            apply_surgical_edits(
                built,
                out,
                {
                    "operations": [
                        {"op": "insert_slide", "title": "S4"},
                        {"op": "delete_slide", "slide": 2},
                        {"op": "reorder_slides", "new_order": [1, 3, 2]},
                    ]
                },
            )
            st = extract_deck_structure(out)
            self.assertEqual(st["slide_count"], 3)
            titles = [sl["texts"][0] for sl in st["slides"]]
            self.assertEqual(titles, ["S1", "S4", "S3"])


if __name__ == "__main__":
    unittest.main()

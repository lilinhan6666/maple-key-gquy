import sys; sys.dont_write_bytecode = True

import io
import json
import runpy
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from pptx import Presentation
    from pptx.enum.chart import XL_TICK_LABEL_POSITION
except ImportError as exc:
    raise RuntimeError("Install python-pptx to check the clinical measurement fixtures") from exc


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
REVISION = runpy.run_path(str(ROOT/"revise.py"))
AUDIT = runpy.run_path(str(ROOT/"audit_revisions.py"))
RUN = runpy.run_path(str(Path(__file__).with_name("_revision_cli.py")))["command"]
NS = AUDIT["NS"]


def assay_pages():
    return [{"heading": "Fasting blood samples at week 4"},
            {"heading": "Serum CRP fell in the active arm",
             "points": ["Serum biomarker by randomized arm"],
             "table": {"headers": ["Arm", "Change (mg/L)"], "rows": [["Control", 0.3], ["Active", -1.4]]},
             "chart": {"type": "column", "categories": ["Control", "Active"],
                       "series": [{"name": "CRP change (mg/L)", "values": [0.3, -1.4]}]}}]


class ClinicalMeasurements(unittest.TestCase):
    def setUp(self):
        self.plan = assay_pages()

    def check_parts(self, parts):
        AUDIT["verify_composition"](ROOT, {}, self.plan, parts, AUDIT["sequence"](parts))

    def test_editable_three_rules_and_signed_chart_stay_synchronized(self):
        with REVISION["Scratch"]() as folder:
            base = Path(folder)
            source, stage, out = [base/name for name in ("source", "study", "slides")]
            source.mkdir()
            case = {"case_id": "TNF-024", "compose": self.plan, "output_contract": {"deck": "string"},
                    "revisions": [[{"op": "sync", "slide": 2, "shape": 4, "row": 3, "column": 2,
                                    "chart_shape": 5, "series": 1, "point": 2, "old": -1.4, "new": -1.8}]]}
            (source/"case.json").write_bytes(json.dumps(case, allow_nan=False).encode())
            (source/"task.md").write_bytes(b"Correct the signed active-arm measurement in both views.")
            for step in ("inspect", "patch"):
                result = RUN(base, [ROOT/"revise.py", step, "--inbox", source, "--stage", stage, "--publish", out])
                self.assertEqual(result.returncode, 0, result.stderr)
            before, after = [(stage/f"versions/v{i}/deck.pptx").read_bytes() for i in range(2)]
            self.assertEqual(before, REVISION["compose"](self.plan, source, {}))
            parts = AUDIT["package"](before)
            self.check_parts(parts)
            final = AUDIT["package"](after)
            AUDIT["verify_revision"](parts, final, AUDIT["sequence"](final), case["revisions"][0], case["case_id"])
            slide = Presentation(io.BytesIO(after)).slides[1]
            table, chart = slide.shapes[2].table, slide.shapes[3].chart
            self.assertEqual(table.cell(2, 1).text, "-1.8")
            self.assertEqual(chart.series[0].values, (0.3, -1.8))
            self.assertEqual(chart.category_axis.tick_label_position, XL_TICK_LABEL_POSITION.LOW)
            self.assertFalse(chart.series[0].invert_if_negative)
            xml = ET.fromstring(final["ppt/slides/slide2.xml"])
            for tag, count in (("lnT", 2), ("lnB", 4), ("lnL", 0), ("lnR", 0)):
                self.assertEqual(len(xml.findall(".//a:tcPr/a:"+tag+"/a:solidFill", NS)), count)

    def test_independent_audit_rejects_border_cache_category_and_workbook_tampering(self):
        source = AUDIT["package"](REVISION["compose"](self.plan, ROOT, {}))
        self.check_parts(source)
        sheet = next(k for k in source if k.endswith(".xlsx"))
        for path, nested, old, new in (
                ("ppt/slides/slide2.xml", None, b'a:lnT w="19050"', b'a:lnT w="0"'),
                ("ppt/slides/slide2.xml", None, b">-1.4<", b">1.4<"),
                ("ppt/charts/chart1.xml", None, b">-1.4<", b">1.4<"),
                ("ppt/charts/chart1.xml", None, b'tickLblPos val="low"', b'tickLblPos val="nextTo"'),
                (sheet, "xl/worksheets/sheet1.xml", b">-1.4<", b">1.4<"),
                (sheet, "xl/sharedStrings.xml", b">Control<", b">Other<")):
            with self.subTest(path=path, member=nested, change=new):
                parts = source.copy()
                payload = AUDIT["package"](source[path]) if nested else parts
                key = nested or path
                self.assertIn(old, payload[key])
                payload[key] = payload[key].replace(old, new, 1)
                if nested:
                    parts[path] = REVISION["archive"](payload)
                with self.assertRaises(ValueError):
                    self.check_parts(parts)

    def test_distinct_chart_families_and_rejection_of_ambiguous_measurements(self):
        chart = self.plan[1]["chart"]
        chart["series"].append({"name": "Secondary endpoint", "values": [-0.5, 0]})
        for family in ("bar", "line"):
            chart["type"] = family
            self.check_parts(AUDIT["package"](REVISION["compose"](self.plan, ROOT, {})))
        for values in ([1], [True, 1], [1, float("nan")]):
            chart["series"][0]["values"] = values
            with self.assertRaises(ValueError):
                REVISION["compose"](self.plan, ROOT, {})
        self.plan = assay_pages()
        self.plan[1]["table"]["rows"][0].pop()
        with self.assertRaises(ValueError):
            REVISION["compose"](self.plan, ROOT, {})


if __name__ == "__main__":
    unittest.main()

import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import json
import runpy
import sqlite3
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from PIL import Image
except ImportError as exc:
    raise RuntimeError("Install Pillow to examine the print raster") from exc


HELPERS = runpy.run_path(str(Path(__file__).with_name("test_charts.py")))
write_json, perform, check = [HELPERS[k] for k in ("write_json", "perform", "check")]


class PublicationBoundaries(unittest.TestCase):
    def setUp(self):
        temp = Scratch(prefix="CRP readout ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.case = HELPERS["prepare"](self.root)
        self.inbox, self.out = self.root/"input", self.root/"output"
        self.settings = self.inbox/"case.json"

    def step(self, command, ok=True):
        result = perform(self.root, command)
        self.assertEqual(result.returncode == 0, ok, (command, result.stdout, result.stderr))

    def finish(self):
        write_json(self.settings, self.case)
        self.step("render-chart")
        self.step("write-caption")
        verdict = check(self.root)
        self.assertEqual(verdict.returncode, 0, verdict.stderr)
        return json.loads((self.out/"plot.json").read_bytes())

    def test_fractional_print_height_rounds_up_and_zero_means_are_retained(self):
        self.case.update(dpi=301, error="none")
        (self.inbox/"serum.csv").write_bytes(b"arm,change\nControl,0\nActive,-1\nActive,1\n")
        summary = self.finish()["summary"]
        self.assertEqual([p["y"] for p in summary["points"]], [0, 0])
        svg = ET.fromstring((self.out/"figure.svg").read_bytes())
        self.assertEqual(len(svg.findall(".//*[@id='zero']")), 1)
        with Image.open(self.out/"figure.png") as im:
            self.assertEqual(im.size, (2408, 1606))
            self.assertAlmostEqual(im.info["dpi"][0], 301, delta=0.03)

    def test_nested_result_selectors_resolve_from_a_single_observation(self):
        self.case.update(kind="scatter", error="none", x="dose", x_label="Dose (mg)",
                         output_contract={"Files": "array", "Stats": "object"},
                         figure_links={"Files": ["svg", "png", "caption"], "Stats": {"Raw count": "/n"}})
        (self.inbox/"serum.csv").write_bytes(b"dose,change\n1.5,-0.7\n")
        self.finish()
        result = json.loads((self.out/"result.json").read_bytes())
        self.assertEqual(result["Files"], ["figure.svg", "figure.png", "caption.txt"])
        self.assertEqual(result["Stats"], {"Raw count": 1})

    def test_database_views_and_misspelled_fields_fail_without_mutating_the_source(self):
        db = self.inbox/"assay #11.db"
        connection = sqlite3.connect(db)
        try:
            connection.executescript('CREATE TABLE observations(arm TEXT, change REAL);'
                                     'INSERT INTO observations VALUES (\'Active\', 2.1);'
                                     'CREATE VIEW derived AS SELECT * FROM observations;')
            connection.commit()
        finally:
            connection.close()
        before = db.read_bytes()
        self.case.update(source=db.name, table="derived", error="none")
        write_json(self.settings, self.case)
        self.step("profile", False)
        self.case.update(table="observations", y="changes")
        write_json(self.settings, self.case)
        self.step("profile", False)
        self.case["y"] = "change"
        self.finish()
        self.assertEqual(before, db.read_bytes())

    def test_draft_must_match_the_current_source_and_render(self):
        self.step("profile")
        self.step("render-chart")
        raster = self.root/"work/figure.png"
        raster.write_bytes(raster.read_bytes()[:-15])
        self.step("write-caption", False)
        self.assertFalse((self.out/"plot.json").exists())
        (self.inbox/"serum.csv").write_bytes(b"arm,change\nActive,0\nActive,1\n")
        self.step("render-chart", False)
        self.assertEqual(json.loads((self.out/"result.json").read_bytes())["status"], "partial")

    def test_all_six_categories_get_unique_native_grayscale_shapes(self):
        self.case["error"] = "none"
        series = "arm,change\n" + "".join(f"Arm {i},{-i}\n" for i in range(1, 7))
        (self.inbox/"serum.csv").write_bytes(series.encode())
        self.finish()
        vector = ET.fromstring((self.out/"figure.svg").read_bytes())
        forms = {p.get("d") for p in vector.findall(".//*[@class='symbol']")}
        self.assertEqual(len(forms), 6)
        baseline = float(vector.find(".//*[@id='zero']").get("y1"))
        for bar in vector.findall(".//*[@class='bar']"):
            self.assertAlmostEqual(float(bar.get("y")), baseline)


if __name__ == "__main__":
    unittest.main()

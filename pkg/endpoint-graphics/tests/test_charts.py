import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import hashlib
import io
import json
import math
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from PIL import Image
except ImportError as exc:
    raise RuntimeError("Install Pillow to inspect the publication figures") from exc


TOOLS = Path(__file__).resolve().parents[1]
CLI = TOOLS/"figure.py"
AUDITOR = TOOLS/"audit_figure.py"
STEPS = ("profile", "render-chart", "write-caption")
S = "{http://www.w3.org/2000/svg}"
SAMPLES = ("patient,arm,change\n001,Active,-1\n002,Control,1\n003,Active,-3\n"
           "004,Control,3\n005,Control,3\n006,Control,5\n")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(root):
    return {path.relative_to(root).as_posix(): digest(path.read_bytes())
            for path in root.rglob("*") if path.is_file()}


def payload(path):
    return json.loads(path.read_bytes())


def write_json(path, data):
    path.write_bytes((json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8"))


def prepare(root):
    src = root/"input"
    src.mkdir()
    case = {"case_id": "CRP-β-006", "source": "serum.csv", "x": "arm", "y": "change",
            "kind": "bar", "error": "sd", "title": "Change in serum CRP by treatment arm",
            "x_label": "Treatment arm", "y_label": "Change in CRP (mg/L)",
            "output_contract": {"SVG": "string", "png": "string", "caption": "string", "N": "integer",
                                "point_count": "integer", "dpi": "integer", "kind": "string",
                                "error": "string", "index": "string"},
            "figure_links": {"SVG": "svg", "N": "n"}}
    write_json(src/"case.json", case)
    (src/"task.md").write_bytes(b"Visualize the clinical assay measurements with the specified uncertainty.\n")
    (src/"serum.csv").write_bytes(SAMPLES.encode())
    return case


def execute(root, *args):
    result = subprocess.run([sys.executable, "-B", *args], cwd=root, capture_output=True, timeout=60)
    if b"Traceback" in result.stderr:
        raise AssertionError((result.args, result.stderr))
    return result


def perform(root, command):
    return execute(root, CLI, command, "--inbox", "input", "--stage", "work", "--publish", "output")


def pipeline(root):
    for command in STEPS:
        job = perform(root, command)
        if job.returncode:
            raise AssertionError((command, job.stdout, job.stderr))


def read_table(root):
    return payload(root/"output/plot.json")["summary"]


def check(root, full=False):
    return execute(root, *([] if full else ["-S"]), AUDITOR, "--inbox", "input", "--publish", "output")


def at(tree, name):
    node = tree.find(".//*[@id='" + name + "']")
    if node is None:
        raise AssertionError("Missing visible SVG element " + name)
    return node


class ClinicalEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Scratch()
        cls.addClassCleanup(source.cleanup)
        cls.golden = Path(source.name)
        cls.initial = prepare(cls.golden)
        cls.inputs = inventory(cls.golden/"input")
        for action in STEPS:
            result = perform(cls.golden, action)
            if result.returncode:
                raise AssertionError((action, result.stdout, result.stderr))
            if action == "profile":
                cls.checkpoint = payload(cls.golden/"output/result.json")
                cls.profile = payload(cls.golden/"work/profile.json")

    def setUp(self):
        tmp = Scratch()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src, self.out = self.base/"input", self.base/"output"
        for part in ("input", "output"):
            shutil.copytree(self.golden/part, self.base/part)
        self.manifest = self.out/"plot.json"
        self.svg, self.png, self.caption = (self.out/name for name in ("figure.svg", "figure.png", "caption.txt"))

    def audit(self, valid=True, full=False):
        result = check(self.base, full)
        self.assertEqual(result.returncode == 0, valid, result.stderr)

    def reject(self, **change):
        data = change.pop("csv_data", SAMPLES)
        with Scratch() as folder:
            root = Path(folder)
            case = prepare(root)
            case.update(change)
            write_json(root/"input/case.json", case)
            (root/"input/serum.csv").write_bytes(data.encode())
            frozen = inventory(root/"input")
            for step in STEPS:
                job = perform(root, step)
                if job.returncode:
                    checkpoint = payload(root/"output/result.json")
                    self.assertEqual(checkpoint["case_id"], case["case_id"])
                    self.assertEqual(checkpoint["status"], "partial")
                    self.assertEqual(inventory(root/"input"), frozen)
                    self.assertFalse((root/"output/figure.png").exists())
                    return
            self.fail("An invalid assay case reached publication")

    def reseal(self, key, name, replacement):
        name.write_bytes(replacement)
        info = payload(self.manifest)
        info[key] = digest(replacement)
        write_json(self.manifest, info)
        self.audit(False)

    def forge_svg(self, selector, attribute, replacement):
        tree = ET.fromstring(self.svg.read_bytes())
        node = tree.find(selector)
        self.assertIsNotNone(node)
        self.assertIn(attribute, node.attrib)
        self.assertNotEqual(node.attrib[attribute], replacement)
        node.set(attribute, replacement)
        self.reseal("svg_sha256", self.svg, ET.tostring(tree, encoding="utf-8"))

    def test_help_and_reopen_without_working_files(self):
        for args in ((CLI, "--help"), ("-S", AUDITOR, "--help")):
            self.assertEqual(execute(self.base, *args).returncode, 0)
        for action in STEPS:
            self.assertEqual(execute(self.base, CLI, action, "--help").returncode, 0)
        self.assertFalse((self.base/"work").exists())
        self.audit()
        self.audit(full=True)

    def test_profile_identity_and_dynamic_contract(self):
        self.assertEqual(self.checkpoint["status"], "partial")
        self.assertEqual(self.checkpoint["case_id"], self.initial["case_id"])
        self.assertEqual(self.profile["n"], 6)
        self.assertEqual(self.profile["kind"], "bar")
        self.assertEqual(self.inputs, inventory(self.src))
        self.assertEqual(payload(self.manifest)["source_hashes"], self.inputs)
        self.assertEqual(set(inventory(self.out)), {"plot.json", "result.json", "figure.png", "figure.pdf",
                                                   "figure.svg", "caption.txt"})
        receipt = payload(self.out/"result.json")
        self.assertTrue(receipt["contract_valid"])
        self.assertEqual(receipt["output_contract_check"]["needs_agent_mapping"], [])
        self.assertTrue(receipt["artifacts"] and receipt["sources"])
        self.assertIsInstance(receipt["warnings"], list)
        self.assertEqual({k: receipt[k] for k in receipt["output_contract_check"]["computed_fields"]}, {
            "case_id": self.initial["case_id"], "status": "completed", "all_present": True,
            "provenance": "plot.json",
            "uncertainty": 'N counts observations. Interval estimates assume independent rows within each plotted group.',
            "SVG": "figure.svg",
            "png": "figure.png", "caption": "caption.txt", "index": "plot.json",
            "N": 6, "point_count": 2, "dpi": 300, "kind": "bar", "error": "sd"})

    def test_unequal_treatment_arms_keep_exact_counts_and_sample_sd(self):
        summary = read_table(self.base)
        self.assertEqual(summary["n"], 6)
        self.assertEqual(summary["error"], "sd")
        a, b = summary["points"]
        self.assertEqual((a["x"], a["n"], a["y"]), ("Active", 2, -2))
        self.assertEqual((b["x"], b["n"], b["y"]), ("Control", 4, 3))
        self.assertAlmostEqual(a["error"], math.sqrt(2))
        self.assertAlmostEqual(b["error"], math.sqrt(8/3))
        caption = self.caption.read_text(encoding="utf-8")
        for phrase in ("N = 6 observations.", "sample standard deviation (SD)", "(n = 2)", "(n = 4)"):
            self.assertIn(phrase, caption)

    def test_signed_bars_share_a_zero_baseline_and_distinct_symbols(self):
        tree = ET.fromstring(self.svg.read_bytes())
        self.assertEqual(tree.get("viewBox"), "0 0 1200 800")
        zero = at(tree, "zero")
        baseline = float(zero.get("y1"))
        self.assertEqual(baseline, float(zero.get("y2")))
        symbols = []
        for number, hue in enumerate(("#0072B2", "#D55E00"), 1):
            datum = at(tree, f"datum-{number}")
            rect = datum.find(S+"rect[@class='bar']")
            self.assertEqual(rect.get("fill"), hue)
            top, height = float(rect.get("y")), float(rect.get("height"))
            self.assertGreater(height, 0)
            self.assertAlmostEqual(top if number == 1 else top+height, baseline, delta=0.01)
            symbols.append(datum.find(S+"path[@class='symbol']").attrib["d"])
            self.assertEqual(len(datum.findall(S+"line[@class='cap']")), 2)
        self.assertNotEqual(*symbols)

    def test_title_axes_and_categories_are_native_text(self):
        tree = ET.fromstring(self.svg.read_bytes())
        for name, expected in (("title", self.initial["title"]), ("x-label", self.initial["x_label"]),
                               ("y-label", self.initial["y_label"]), ("category-1", "Active"),
                               ("category-2", "Control")):
            item = at(tree, name)
            self.assertEqual(item.tag, S+"text")
            self.assertEqual("".join(item.itertext()), expected)

    def test_png_has_real_print_pixels_and_physical_resolution(self):
        with Image.open(self.png) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (2400, 1600))
            for resolution in image.info["dpi"]:
                self.assertAlmostEqual(resolution, 300, delta=0.03)
            gray = image.convert("L")
            low, high = gray.getextrema()
            self.assertGreater(high-low, 100)
            self.assertGreater(sum(gray.histogram()[:215]), 10000)

    def test_unordered_categories_reject_pie(self):
        self.reject(kind="pie")

    def test_dpi_floor_and_fractional_dpi(self):
        for dpi in (299, 300.5):
            with self.subTest(dpi=dpi):
                self.reject(dpi=dpi)

    def test_missing_and_nonfinite_observations_are_never_dropped(self):
        for invalid in ("", "NaN", "Inf", "-Infinity", "<LOD"):
            with self.subTest(value=invalid):
                self.reject(csv_data=SAMPLES.replace("Active,-1", "Active,"+invalid))

    def test_sem_needs_replicates_in_every_arm(self):
        self.reject(error="sem", csv_data=SAMPLES.replace("003,Active,-3\n", ""))

    def test_ordered_x_and_uncertainty_rules(self):
        self.reject(kind="line")
        self.reject(kind="scatter", x="patient", error="ci95")
        self.reject(kind="bar", error="range")
        self.reject(kind="line", x="patient", y="change", error="none",
                    csv_data="patient,arm,change\n1,Active,2\n1,Active,3\n")

    def test_unbound_output_name_prevents_release(self):
        self.reject(output_contract={"Novel endpoint": "number"}, figure_links={})

    def test_resealed_bar_height_drift_is_detected(self):
        self.forge_svg(".//*[@id='datum-1']/*[@class='bar']", "height", "11.23")

    def test_resealed_zero_and_uncertainty_geometry_are_checked(self):
        self.forge_svg(".//*[@id='zero']", "y1", "42")
        shutil.copyfile(self.golden/"output/figure.svg", self.svg)
        self.forge_svg(".//*[@id='datum-1']/*[@class='error']", "y2", "600.125")

    def test_resealed_color_and_grayscale_substitution_are_checked(self):
        self.forge_svg(".//*[@id='datum-1']/*[@class='bar']", "fill", "#FF0000")
        shutil.copyfile(self.golden/"output/figure.svg", self.svg)
        first = at(ET.fromstring(self.svg.read_bytes()), "datum-1").find(S+"path[@class='symbol']")
        self.forge_svg(".//*[@id='datum-2']/*[@class='symbol']", "d", first.attrib["d"])

    def test_resealed_axis_unit_change_is_detected(self):
        original = self.svg.read_bytes()
        replacement = original.replace(b"mg/L", b"g/L")
        self.assertNotEqual(replacement, original)
        self.reseal("svg_sha256", self.svg, replacement)

    def test_resealed_blank_image_at_correct_resolution_is_detected(self):
        stream = io.BytesIO()
        Image.new("RGB", (2400, 1600), "white").save(stream, format="PNG", dpi=(300, 300))
        self.reseal("png_sha256", self.png, stream.getvalue())

    def test_resealed_low_resolution_image_with_original_pixels_is_detected(self):
        stream = io.BytesIO()
        with Image.open(self.png) as image:
            image.save(stream, format="PNG", dpi=(72, 72))
        self.reseal("png_sha256", self.png, stream.getvalue())

    def test_changed_caption_and_wrong_n_fail_independently(self):
        text = self.caption.read_text(encoding="utf-8")
        for old, new in (("N = 6", "N = 8"), ("sample standard deviation", "standard error of the mean")):
            self.assertIn(old, text)
            self.caption.write_bytes(text.replace(old, new).encode())
            self.audit(False)
        self.caption.write_bytes(text.encode())
        result = self.out/"result.json"
        data = payload(result)
        for delta in ({"N": 2}, {"case_id": self.initial["case_id"].lower()}, {"SVG": "other.svg"}):
            write_json(result, {**data, **delta})
            self.audit(False)

    def test_changed_measurements_fail_even_with_resealed_input_digest(self):
        sample = self.src/"serum.csv"
        sample.write_bytes(SAMPLES.replace("003,Active,-3", "003,Active,-9").encode())
        record = payload(self.manifest)
        record["source_hashes"][sample.name] = digest(sample.read_bytes())
        write_json(self.manifest, record)
        self.audit(False)

    def test_summary_and_unrequested_file_drift_fail(self):
        info = payload(self.manifest)
        info["summary"]["points"][1]["error"] = 0.0
        write_json(self.manifest, info)
        self.audit(False)
        shutil.copyfile(self.golden/"output/plot.json", self.manifest)
        (self.out/"serum.tmp").write_bytes(b"Draft assay values")
        self.audit(False)


class PharmacologyCurves(unittest.TestCase):
    def setUp(self):
        tmp = Scratch()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = prepare(self.root)
        self.src, self.out = self.root/"input", self.root/"output"
        self.case.update(x="dose", y="response", x_label="Dose (mg)", y_label="Change in serum CRP (mg/L)",
                         title="Serum response across dose levels", group="treatment")

    def run_valid(self):
        write_json(self.src/"case.json", self.case)
        before = inventory(self.src)
        pipeline(self.root)
        audited = check(self.root)
        self.assertEqual(audited.returncode, 0, audited.stderr)
        self.assertEqual(inventory(self.src), before)
        return read_table(self.root), ET.fromstring((self.out/"figure.svg").read_bytes())

    def test_sqlite_grouped_line_preserves_read_only_table_and_ci95(self):
        self.case.update(kind="line", error="ci95", source="dose trial.sqlite", table="serum readings", dpi=360)
        database = self.src/self.case["source"]
        connection = sqlite3.connect(database)
        try:
            connection.execute('CREATE TABLE "serum readings" (treatment TEXT, dose REAL, response REAL)')
            connection.executemany('INSERT INTO "serum readings" VALUES (?,?,?)', [
                ("Agent B", 10, -5), ("Agent A", 10, -2), ("Agent B", 2, -1), ("Agent A", 2, 1),
                ("Agent A", 2, 3), ("Agent A", 10, 0), ("Agent B", 2, -3), ("Agent B", 10, -7)])
            connection.commit()
        finally:
            connection.close()
        (self.src/"serum.csv").unlink()
        summary, tree = self.run_valid()
        self.assertEqual(summary["n"], 8)
        self.assertEqual([(p["group"], p["x"], p["y"], p["n"]) for p in summary["points"]],
                         [("Agent B", "2.0", -2, 2), ("Agent B", "10.0", -6, 2),
                          ("Agent A", "2.0", 2, 2), ("Agent A", "10.0", -1, 2)])
        for entry in summary["points"]:
            self.assertAlmostEqual(entry["error"], 1.96)
        caption = (self.out/"caption.txt").read_text(encoding="utf-8")
        self.assertIn("N = 8 observations.", caption)
        self.assertIn("95% confidence intervals", caption)
        self.assertIn("1.96 SEM", caption)
        self.assertEqual(len(re.findall(r"\(n = 2\)", caption)), 4)
        self.assertNotEqual(at(tree, "series-1").get("stroke-dasharray"),
                            at(tree, "series-2").get("stroke-dasharray"))
        for i, group in enumerate(("Agent B", "Agent A"), 1):
            self.assertEqual(at(tree, f"legend-{i}").text, group)
        with Image.open(self.out/"figure.png") as image:
            self.assertEqual(image.size, (2880, 1920))
            self.assertAlmostEqual(image.info["dpi"][0], 360, delta=0.03)
        self.assertFalse(list(self.src.glob("*-journal")))

    def test_scatter_retains_individuals_even_with_identical_doses(self):
        self.case.update(kind="scatter", error="none")
        (self.src/"serum.csv").write_bytes(b"treatment,dose,response\nActive,2,1.5\nControl,4,3\n"
                                            b"Active,2,2.5\nControl,1,-2\n")
        summary, tree = self.run_valid()
        self.assertEqual(summary["n"], 4)
        observed = [(p["group"], p["x"], p["y"], p["n"]) for p in summary["points"]]
        self.assertEqual(observed, [("Active", "2.0", 1.5, 1), ("Active", "2.0", 2.5, 1),
                                    ("Control", "1.0", -2, 1), ("Control", "4.0", 3, 1)])
        self.assertFalse(tree.findall(".//*[@class='error']"))
        self.assertIn("No error bars.", (self.out/"caption.txt").read_text(encoding="utf-8"))
        self.assertEqual(len([node for node in tree.iter(S+"g") if node.get("id", "").startswith("datum-")]), 4)

    def test_sem_uses_replicates_per_concentration(self):
        self.case.update(kind="line", error="sem")
        self.case.pop("group")
        (self.src/"serum.csv").write_bytes(b"dose,response\n1,1\n1,3\n10,0\n10,4\n10,8\n")
        summary, _ = self.run_valid()
        first, second = summary["points"]
        self.assertEqual((first["n"], second["n"]), (2, 3))
        self.assertAlmostEqual(first["error"], 1.0)
        self.assertAlmostEqual(second["error"], 4/math.sqrt(3))
        self.assertIn("standard error of the mean (SEM)", (self.out/"caption.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

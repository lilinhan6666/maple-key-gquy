import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import copy
import csv
import json
import runpy
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch


BASE = Path(__file__).resolve().parents[1]
DEMO = runpy.run_path(str(BASE/"dryrun"/"run_dryrun.py"))
STEPS = DEMO["ACTIONS"]


class PrespecifiedPipeline(unittest.TestCase):
    def setUp(self):
        temporary = Scratch(prefix="CRP study ")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.inbox, self.work, self.out = (self.folder/s for s in ("raw", "analysis", "public"))
        self.case = DEMO["case_files"](self.inbox)
        self.data = self.inbox/"serum.csv"
        self.flags = ["--inbox", self.inbox, "--stage", self.work, "--publish", self.out]
        self.arm = DEMO["PRODUCER"] == "infer.py"
        self.output = self.out/("findings.json" if self.arm else "estimates.json")

    def invoke(self, action, *extra, ok=True):
        cmd = [BASE/DEMO["AUDITOR"]] if action == "audit" else [BASE/DEMO["PRODUCER"], action]
        # Keep numerical modules loaded between protocol checks. The work-plan tests,
        # guard probes and Harbor workflow separately exercise fresh CLI processes.
        stdout, stderr = StringIO(), StringIO()
        argv = [str(item) for item in (*cmd, *self.flags, *extra)]
        with patch.object(sys, "argv", argv), redirect_stdout(stdout), redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as stop:
                runpy.run_path(argv[0], run_name="__main__")
        self.assertNotIn("Traceback", stderr.getvalue(), stderr.getvalue())
        self.assertEqual(stop.exception.code, 0 if ok else 2, (cmd, stdout.getvalue(), stderr.getvalue()))

    def write(self):
        (self.inbox/"case.json").write_bytes(json.dumps(self.case, allow_nan=False).encode("utf-16"))

    def finish(self):
        self.write()
        source = {p.name: p.read_bytes() for p in self.inbox.iterdir()}
        for step in STEPS:
            self.invoke(step)
        self.invoke("audit")
        self.assertEqual(source, {p.name: p.read_bytes() for p in self.inbox.iterdir()})
        self.assertEqual(len(list((self.work/"checkpoints").glob("*.json"))), len(STEPS))
        receipt = json.loads((self.out/"result.json").read_bytes())
        self.assertTrue(receipt["all_present"])
        return receipt

    def database(self):
        with self.data.open(encoding="utf-8", newline="") as f:
            records = list(csv.reader(f))[1:]
        path = self.inbox/"trial.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE biomarker (patient TEXT, arm_code INTEGER, pre REAL, post REAL, dose REAL)")
            db.executemany("INSERT INTO biomarker VALUES(?,?,?,?,?)", records)
            db.commit()
        self.case.pop("trial_table")
        self.case["database"] = path.name
        self.case["sql_queries"] = [{"name": "study", "sql": "WITH c AS (SELECT * FROM biomarker) SELECT * FROM c"},
                                    {"name": "balance", "sql": "SELECT arm_code, count(*) AS n FROM biomarker GROUP BY arm_code"}]
        self.case["query"] = "study"
        return path

    def test_all_planned_methods_and_clinical_review_files(self):
        self.case["column_roles"] = {"pre": "quantitative", "post": "quantitative", "arm_code": "categorical"}
        analyses = [{"analysis_id": "summary", "method": "describe", "outcome": "pre"},
                    {"analysis_id": "choice", "method": "auto", "outcome": "post", "group": "arm_code"},
                    {"analysis_id": "dose_model", "method": "ols", "predictors": ["dose", "pre"], "outcome": "post"},
                    {"analysis_id": "status", "method": "fisher", "group": "arm_code",
                     "outcome": "responder", "event": "yes"},
                    {"analysis_id": "grades", "method": "chi_square", "group": "stratum", "outcome": "grade"}]
        for method in ("student_t", "welch_t", "mann_whitney", "anova", "welch_anova", "kruskal"):
            arm = "arm_code" if method in ("student_t", "welch_t", "mann_whitney") else "stratum"
            analyses.append({"analysis_id": method, "method": method, "outcome": "post", "group": arm})
        for method in ("paired_t", "wilcoxon"):
            analyses.append({"analysis_id": method, "method": method, "before": "pre", "after": "post"})
        for method in ("pearson", "spearman"):
            analyses.append({"analysis_id": method, "method": method, "x": "dose", "y": "change"})
        self.case["analyses"] = analyses
        self.case["output_contract"] = {"count": {"type": "integer"}, "strength": "tests.grades.cramers_v",
                                        "group_role": {"type": ["string", "null"], "selector": "column_roles.arm_code"},
                                        "required_files": ["figures/*.svg"]}
        self.case["field_links"] = {"count": "analysis_count"}
        with self.data.open("w", newline="", encoding="utf-8") as sheet:
            writer = csv.writer(sheet, lineterminator="\n")
            writer.writerow(["patient", "arm_code", "stratum", "pre", "post", "dose", "responder", "grade"])
            for i in range(60):
                writer.writerow([str(i), 1+i%2, "ABC"[i%3], 15+i%7, "" if i == 0 else 10+i%9+i/17,
                                 i*.25, "yes" if i%5 < 2 else "no", ["low", "mid", "high"][(i//3+i%2)%3]])
        receipt = self.finish()
        self.assertEqual(receipt["count"], 15)
        self.assertEqual(receipt["group_role"], "categorical")
        self.assertTrue(0 <= receipt["strength"] <= 1)
        evidence = json.loads((self.out/"analysis_evidence.json").read_bytes())
        tests = {entry["analysis_id"]: entry for entry in evidence["analyses"]}
        self.assertEqual(tests["choice"]["method"], "welch_t")
        self.assertEqual(tests["grades"]["df"], 4)
        self.assertAlmostEqual(receipt["strength"]**2, tests["grades"]["statistic"]/120)
        self.assertEqual(tests["paired_t"]["n"], 59)
        self.assertIn("reset2", json.loads((self.out/"assumptions.json").read_bytes())["dose_model"])
        def table(filename):
            with (self.out/filename).open(encoding="utf-8", newline="") as file:
                return list(csv.DictReader(file))
        self.assertEqual(table("raw_snapshot.csv")[0]["post"], "")
        self.assertNotIn("change", table("raw_snapshot.csv")[0])
        self.assertEqual(table("cleaned.csv")[0]["change"], "")
        self.assertEqual(table("row_quality.csv")[0]["missing"], "post")
        self.assertEqual(len(table("posthoc.csv")), 9)
        self.assertTrue(table("descriptives.csv"))
        svg = self.out/"figures"/"overview.svg"
        self.assertIn(b"<svg", svg.read_bytes())
        svg.write_bytes(svg.read_bytes().replace(b"Included observations", b"Misreported observations"))
        self.invoke("audit", ok=False)

    def test_multilevel_predictor_warning_and_robust_qc(self):
        self.case["analyses"] = [
            {"analysis_id": "m", "method": "ols", "outcome": "post", "predictors": ["arm_code", "dose"]}]
        self.case["output_contract"] = {"warnings": "array"}
        self.data.write_bytes(self.data.read_bytes().replace(b",4.0\n", b",1000\n"))
        result = self.finish()
        self.assertTrue(any("arm_code has 2 integer levels" in s for s in result["warnings"]))
        self.assertIn(b"modified_z", (self.out/"row_quality.csv").read_bytes())
        self.assertIn(b"tukey", (self.out/"row_quality.csv").read_bytes())

    def test_read_only_schema_introspection_with_authorizer(self):
        path = self.database()
        before = path.read_bytes()
        with patch.object(sys, "path", [str(BASE), *sys.path]):
            source = runpy.run_path(str(BASE/"_study.py"))["source_rows"]
        rows = source(self.inbox, {path.name: True}, path.name, "PRAGMA table_info('biomarker')")
        self.assertEqual([r["name"] for r in rows], ["patient", "arm_code", "pre", "post", "dose"])
        for sql in ("PRAGMA query_only=OFF", "PRAGMA user_version", "PRAGMA table_info = biomarker"):
            with self.assertRaises((ValueError, sqlite3.Error)):
                source(self.inbox, {path.name: True}, path.name, sql)
        self.assertEqual(before, path.read_bytes())

    def test_sql_replay_derived_endpoint_and_restricted_inventory(self):
        self.database()
        self.case["output_contract"]["allowed_files"] = ["result.json", "reproduce.py"]
        self.assertEqual(self.finish()["pairs"], 15)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"result.json", "reproduce.py"})
        queries = json.loads((self.work/"evidence"/"queries.json").read_bytes())
        self.assertEqual([int(r["n"]) for r in queries["balance"]], [8, 8])
        self.assertTrue((self.work/"evidence"/"analytic.csv").is_file())
        replay = self.folder/"repeated"
        subprocess.run([sys.executable, "-B", self.out/"reproduce.py", "--inbox", self.inbox, "--stage",
                        self.folder/"fresh", "--publish", replay], check=True, cwd=self.folder, capture_output=True)
        self.assertEqual((replay/"result.json").read_bytes(), (self.out/"result.json").read_bytes())
        (self.work/"evidence"/"members.csv").write_bytes(b"analysis_id,subject\nresponse,extra\n")
        self.invoke("audit", ok=False)

    def test_guard_rejects_unsafe_derivations_and_database_effects(self):
        path = self.database()
        with patch.object(sys, "path", [str(BASE), *sys.path]):
            module = runpy.run_path(str(BASE/"_study.py"))
        before = path.read_bytes()
        for sql in ("DELETE FROM biomarker", "PRAGMA user_version=9", "ATTACH ':memory:' AS extra",
                    "WITH t AS (SELECT 1) DELETE FROM biomarker", "SELECT * FROM biomarker; DROP TABLE biomarker"):
            with self.subTest(sql=sql), self.assertRaises((ValueError, sqlite3.Error)):
                module["source_rows"](self.inbox, {path.name: True}, path.name, sql)
        for op in ("open('untrusted')", "dose.__class__", "dose[0]", "dose**100", "unknown + 2"):
            with self.subTest(op=op), self.assertRaises(ValueError):
                module["formula"](op, {"dose": "2"})
        self.assertEqual(before, path.read_bytes())
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL").fetchone()
        with self.assertRaisesRegex(ValueError, "WAL"):
            module["source_rows"](self.inbox, {path.name: True}, path.name, "SELECT * FROM biomarker")

    def test_member_plot_and_raw_numerical_tampering_are_independently_detected(self):
        self.case["analyses"].extend([
            {"analysis_id": "r", "method": "pearson", "x": "dose", "y": "post"},
            {"analysis_id": "signed", "method": "wilcoxon", "before": "pre", "after": "post"}])
        self.case["output_contract"]["adjusted"] = "tests.r.p_holm"
        result = self.finish()
        self.assertIn("adjusted", result)
        self.assertEqual(result["pairs"], 15)
        source = self.output.read_bytes()
        record = json.loads(source)
        self.assertNotIn("P04", record["analyses"][0]["members"])
        for key in ("p_value", "ci_half_width", "n"):
            altered = copy.deepcopy(record)
            altered["analyses"][0][key] += 0.15 if key != "n" else 2
            self.output.write_bytes(json.dumps(altered, allow_nan=False).encode())
            self.invoke("audit", ok=False)
        self.output.write_bytes(source)
        for name in ("members.csv", "points.csv", "comparison.svg"):
            file = self.out/name
            original = file.read_bytes()
            self.assertIn(b"P01", original)
            file.write_bytes(original.replace(b"P01", b"P04", 1))
            self.invoke("audit", ok=False)
            file.write_bytes(original)
        self.invoke("audit")

    def test_classification_precedes_derivation_and_failed_ledger_is_not_used(self):
        self.case["derive"]["response_ratio"] = "post / (pre - pre)"
        self.case["output_contract"]["role"] = "columns.headings.arm_code.role"
        receipt = self.finish()
        self.assertEqual(receipt["role"], "coded_group")
        self.assertTrue(any("undefined" in item for item in receipt["warnings"]))
        profile = json.loads((self.out/"columns.json").read_bytes())
        self.assertNotIn("response_ratio", profile["headings"])
        (self.work/"columns.json").write_bytes(b"{}\n")
        self.invoke(STEPS[-1], ok=False)
        self.assertEqual(json.loads((self.out/"result.json").read_bytes())["status"], "partial")

    def test_exact_duplicate_retention_is_a_separate_rerun(self):
        data = self.data.read_bytes()
        self.data.write_bytes(data+data.splitlines(keepends=True)[1])
        receipt = self.finish()
        bundle = json.loads(self.output.read_bytes())
        self.assertEqual(receipt["pairs"], 15)
        self.assertEqual(bundle["analyses"][1]["n"], 15)
        self.assertEqual(bundle["retained_duplicates"]["analyses"][0]["n"], 16)
        self.assertEqual(len(bundle["retained_duplicates"]["analyses"]), 2)
        self.assertTrue(any("Duplicate" in w for w in receipt["warnings"]))

    def test_exploration_flags_integer_codes_without_choosing_an_untested_contrast(self):
        self.case.pop("analyses")
        self.case["mode"] = "exploratory"
        self.case["output_contract"] = {"role": "columns.headings.arm_code.role", "report": "string"}
        receipt = self.finish()
        self.assertEqual(receipt["role"], "coded_group")
        results = json.loads(self.output.read_bytes())["analyses"]
        self.assertTrue(results and all(r["method"] == "describe" for r in results))
        self.assertTrue(any("Exploratory" in note for note in receipt["warnings"]))


if __name__ == "__main__":
    unittest.main()

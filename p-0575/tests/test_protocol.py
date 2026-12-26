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
from contextlib import closing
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
        status = subprocess.run([sys.executable, "-B", *cmd, *self.flags, *extra], cwd=self.folder,
                                capture_output=True, timeout=90)
        self.assertNotIn(b"Traceback", status.stderr, status.stderr)
        self.assertEqual(status.returncode, 0 if ok else 2, (cmd, status.stderr))
        return status

    def write(self):
        (self.inbox/"case.json").write_bytes(json.dumps(self.case).encode("utf-16"))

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
            self.output.write_bytes(json.dumps(altered).encode())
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

    def test_one_to_one_join_reconciles_a_mirror_and_records_missing_subjects(self):
        self.case.pop("trial_table")
        roster = self.inbox/"arms.csv"
        roster.write_bytes(("patient,arm_code\n"+"".join(f"P{i:02d},{1+i%2}\n" for i in range(1, 18))).encode())
        (self.inbox/"copy.csv").write_bytes(self.data.read_bytes())
        self.case["join"] = {"roster": "arms.csv", "readings": "serum.csv", "mirror": ["copy.csv"], "key": "patient"}
        receipt = self.finish()
        self.assertEqual(receipt["pairs"], 15)
        lost = json.loads((self.out/"exclusions.json").read_bytes())
        self.assertTrue(any(item["subject"] == "P17" and item["reason"] == "missing_measurement" for item in lost))
        for path in (roster, self.data):
            body = path.read_bytes()
            path.write_bytes(body+body.splitlines(keepends=True)[1])
        self.invoke("scan")
        self.invoke("join-clean", ok=False)

    def test_repeated_visits_do_not_inflate_paired_members_and_hydrate_metrics(self):
        self.case.pop("trial_table")
        self.case.pop("derive")
        self.case["join"] = dict(roster="roster.csv", readings="serum.csv", key="patient", cardinality="1:m")
        self.case["analyses"] = [
            {"analysis_id": "pair", "method": "paired_t", "outcome": "crp", "time": "visit",
             "levels": ["pre", "post"]},
            {"analysis_id": "visits", "method": "describe", "outcome": "crp",
             "observation_key": ["patient", "visit"]}]
        self.case["output_contract"] = {"pairs": "tests.pair.n", "all_visits": "tests.visits.n"}
        self.case["report_metrics"] = {"effect": "tests.pair.estimate"}
        (self.inbox/"report_template.md").write_bytes(b"Pairs {{pairs}}, observations {{all_visits}}, change {{effect}}.")
        (self.inbox/"roster.csv").write_bytes(b"patient,arm\nA,H\nB,H\nC,L\n")
        self.data.write_bytes(b"patient,visit,crp\nA,pre,5\nA,post,3\nB,pre,8\nB,post,4\nC,pre,7\n")
        receipt = self.finish()
        self.assertEqual((receipt["pairs"], receipt["all_visits"]), (2, 5))
        self.assertIn(b"Pairs 2, observations 5, change -3.0.", (self.out/"comparison.md").read_bytes())
        png = self.out/"comparison.png"
        self.assertTrue(png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        png.write_bytes(png.read_bytes()[:-12])
        self.invoke("audit", ok=False)

    def test_many_to_one_and_forbidden_many_to_many(self):
        self.case.pop("trial_table")
        self.case.pop("derive")
        self.case["join"] = dict(roster="roster.csv", readings="serum.csv", key="patient", cardinality="m:1")
        self.case["analyses"] = [{"analysis_id": "readings", "method": "describe", "outcome": "crp",
                                 "observation_key": "sample"}]
        self.case["output_contract"] = {"count": "tests.readings.n"}
        (self.inbox/"roster.csv").write_bytes(b"patient,sample,crp\nA,A1,1\nA,A2,3\nB,B1,9\n")
        self.data.write_bytes(b"patient,arm\nA,H\nB,L\n")
        self.assertEqual(self.finish()["count"], 3)
        self.data.write_bytes(self.data.read_bytes()+b"A,H\n")
        for relation in ("m:1", "1:m", "m:m", "1:1"):
            self.case["join"]["cardinality"] = relation
            self.write()
            self.invoke("scan")
            self.invoke("join-clean", ok=False)

    def test_conflicting_mirrors_never_expand_the_analysis(self):
        (self.inbox/"copy.csv").write_bytes(self.data.read_bytes().replace(b"P02", b"P01", 1))
        self.case["mirrors"] = ["copy.csv"]
        self.write()
        self.invoke("scan")
        self.invoke("join-clean", ok=False)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()

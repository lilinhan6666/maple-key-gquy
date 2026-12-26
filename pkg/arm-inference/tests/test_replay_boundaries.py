import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import hashlib
import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]


def persist(path, data):
    path.write_bytes((json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))


def load(path):
    return json.loads(path.read_bytes())


class IndependentReplay(unittest.TestCase):
    def setUp(self):
        tmp = Scratch()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.raw, self.work, self.out = [self.base / k for k in ("trial", "work", "delivery")]
        (self.raw / "environment").mkdir(parents=True)
        (self.raw / "environment" / "resources.yaml").write_bytes(b"endpoint: synthetic_concentration\n")
        (self.raw / "task.md").write_bytes(b"Compare serum marker by treatment arm and clinical response.\n")
        self.case = {
            "case_id": 1007,
            "output_contract": {"type": "object", "properties": {
                "arm.study": {"type": "object", "required": ["estimate", "sizes"], "properties": {
                    "estimate": {"type": "number"}, "sizes": {"type": "array", "items": {"type": "integer"}}},
                              "additionalProperties": False},
                "events": {"type": "array"}, "report": {"type": "string"}}}}
        persist(self.raw / "case.json", self.case)
        self.table = self.raw / "CRP.csv"
        self.table.write_bytes(
            "participant,assignment,serum,improved\n"
            "001,A/B & β,0.125,Y\n002,A/B & β,0.25,Y\n003,A/B & β,0.75,Y\n004,A/B & β,0.875,Y\n"
            "005,P|O,1.2,N\n006,P|O,1.4,Y\n007,P|O,1.7,N\n008,P|O,2.4,N\n"
            "009,P|O,ND,\n010,extension,15,Y\n".encode("utf-8"))
        shared = {"arm": "assignment", "levels": ["A/B & β", "P|O"], "family": "clinical"}
        self.questions = [dict(shared, tag="mean", method="welch", response="serum"),
                          dict(shared, tag="status", method="fisher", response="improved", event="Y")]
        self.links = {"arm.study": {"estimate": "/tests/mean/groups/A~1B & β/average",
                                    "sizes": ["/tests/mean/groups/A~1B & β/n", "tests.mean.groups.P|O.n"]}}
        persist(self.base / "assignment.json", self.links)
        self.common = ["--inbox", self.raw, "--publish", self.out]

    def run_cli(self, *argv, ok=True):
        proc = subprocess.run([sys.executable, "-B", *argv], cwd=self.base, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(proc.returncode == 0, ok, str(argv) + "\n" + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc

    def step(self, name, *options, ok=True):
        return self.run_cli(TOOLS / "infer.py", name, *self.common, "--stage", self.work, *options, ok=ok)

    def audit(self, ok=True):
        return self.run_cli("-S", TOOLS / "recompute_check.py", *self.common, ok=ok)

    def inspect(self):
        self.step("inspect-cols", "--table", "CRP.csv")

    def fit(self):
        self.inspect()
        arguments = [part for item in self.questions for part in ("--test", json.dumps(item, allow_nan=False))]
        self.step("run-tests", *arguments)

    def publish(self, ok=True):
        self.step("make-report", "--links", self.base / "assignment.json", "--link",
                  "events=tests.status.cells", "--unit", "serum=mg/L", ok=ok)

    def test_failed_binding_retry_preserves_verified_delivery(self):
        def snapshot():
            return {path.relative_to(self.out).as_posix(): path.read_bytes()
                    for path in self.out.rglob("*") if path.is_file()}

        self.fit()
        self.publish()
        self.audit()
        before = snapshot()
        self.assertIs(json.loads(before["result.json"])["all_present"], True)
        self.step("make-report", "--links", self.base / "assignment.json", "--link",
                  "events=tests.status.cells", "--unit", "serum=mg/L", "--link",
                  "unexpected=tests.mean.p_raw", ok=False)
        self.assertEqual(snapshot(), before)
        self.audit()

    def test_zero_variance_retains_family_and_discloses_unavailable_probability(self):
        records = self.table.read_text(encoding="utf-8").splitlines()
        for i in range(1, 9):
            parts = records[i].split(",")
            parts[2] = "0" if i < 5 else "1"
            records[i] = ",".join(parts)
        self.table.write_bytes(("\n".join(records) + "\n").encode("utf-8"))
        self.fit()
        self.publish()
        self.audit()
        findings = load(self.out / "findings.json")
        result = findings["mean"]
        self.assertIsNone(result["p_raw"])
        self.assertIsNone(result["p_holm"])
        self.assertIsNone(result["hedges"][0]["g"])
        self.assertIn("Zero variance", (self.out / "interpretation.md").read_text(encoding="utf-8"))
        self.assertAlmostEqual(findings["status"]["p_holm"], min(1, 2*findings["status"]["p_raw"]))

    def test_four_screen_ledgers_utf16_and_rehashed_tampering(self):
        raw = self.table.read_text(encoding="utf-8").replace("participant", "患者编号")
        self.table.write_bytes((raw + raw.splitlines()[1] + "\n").encode("utf-16"))
        (self.raw / "case.json").write_bytes(json.dumps(self.case, allow_nan=False).encode("utf-16"))
        self.fit()
        self.publish()
        self.audit()
        self.assertEqual(load(self.out / "duplicates.json"), [{"first_record": 1, "record": 11}])
        self.assertIn({"record": 9, "column": "improved", "value": ""}, load(self.out / "missing.json"))
        self.assertIn({"record": 9, "column": "serum", "value": "ND"}, load(self.out / "mismatches.json"))
        self.assertIn({"record": 10, "column": "serum", "value": "15"}, load(self.out / "outliers.json"))
        receipt = self.out / "design.json"
        original_design = receipt.read_bytes()
        for name in ("missing.json", "duplicates.json", "mismatches.json", "outliers.json", "result.json"):
            path = self.out / name
            original = path.read_bytes()
            changed = [] if name != "result.json" else {**load(path), "all_present": False}
            persist(path, changed)
            altered = load(receipt)
            altered["file_sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
            persist(receipt, altered)
            self.audit(ok=False)
            path.write_bytes(original)
            receipt.write_bytes(original_design)
        self.audit()

    def test_external_selectors_report_and_zero_cell(self):
        self.fit()
        self.publish()
        self.audit()
        result = load(self.out / "result.json")
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], [])
        self.assertEqual({item["path"] for item in result["sources"]},
                         {"task.md", "case.json", "CRP.csv", "environment/resources.yaml"})
        self.assertEqual({k: result[k] for k in result["output_contract_check"]["computed_fields"]}, {"case_id": 1007, "status": "completed", "all_present": True,
                                  "provenance": "design.json",
                                  "uncertainty": "See findings.json for intervals, diagnostic limitations and Holm adjustment.",
                                  "arm.study": {"estimate": 0.5, "sizes": [4, 4]},
                                  "events": [[4, 0], [1, 3]], "report": "interpretation.md"})
        findings = load(self.out / "findings.json")
        self.assertIsNone(findings["status"]["odds_ratio"])
        lower, upper = findings["status"]["risk_ci95"]
        self.assertTrue(-1 <= lower < findings["status"]["risk_difference"] < upper <= 1)
        self.assertEqual(findings["mean"]["omitted"], [9, 10])
        self.assertIn("P\\|O", (self.out / "interpretation.md").read_text(encoding="utf-8"))
        self.assertIn("serum (mg/L)", (self.out / "interpretation.md").read_text(encoding="utf-8"))
        self.assertNotIn("rank test", (self.out / "interpretation.md").read_text(encoding="utf-8"))
        self.assertNotIn("synthetic_concentration", (self.out / "design.json").read_text(encoding="utf-8"))

    def test_coordinated_mean_change_with_new_hashes_fails_source_replay(self):
        self.fit()
        self.publish()
        doc = self.out / "interpretation.md"
        doc.write_bytes(doc.read_bytes().replace(b" | 0.5 | ", b" | 1.5 | "))
        finding = load(self.out / "findings.json")
        finding["mean"]["groups"]["A/B & β"]["average"] = 1.5
        persist(self.out / "findings.json", finding)
        result = load(self.out / "result.json")
        result["arm.study"]["estimate"] = 1.5
        persist(self.out / "result.json", result)
        design = load(self.out / "design.json")
        for name in design["file_sha256"]:
            design["file_sha256"][name] = hashlib.sha256((self.out / name).read_bytes()).hexdigest()
        persist(self.out / "design.json", design)
        for item in result["artifacts"]:
            data = (self.out / item["path"]).read_bytes()
            item.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
        persist(self.out / "result.json", result)
        failure = self.audit(ok=False)
        self.assertIn("arm statistics", failure.stderr)

    def test_stage_changes_stop_delivery_and_a_failed_new_fit_invalidates_old_results(self):
        self.inspect()
        plan = self.base / "questions.json"
        persist(plan, self.questions)
        self.step("run-tests", "--protocol", plan)
        self.publish()
        path = self.work / "findings.json"
        original = path.read_bytes()
        path.write_bytes(original + b"\n")
        self.publish(ok=False)
        self.assertEqual(load(self.out / "result.json")["status"], "partial")
        path.write_bytes(original)
        self.step("run-tests", "--test", "{}", ok=False)
        self.publish(ok=False)
        self.assertEqual(load(self.out / "result.json")["status"], "partial")
        self.step("run-tests", "--protocol", plan)
        self.publish()
        self.audit()

    def test_sqlite_snapshot_guards_and_bad_csv(self):
        source = self.raw / "trial #7.sqlite"
        with closing(sqlite3.connect(source)) as db:
            db.execute('CREATE TABLE "serum ""A""" (patient TEXT, arm_code INTEGER)')
            db.executemany('INSERT INTO "serum ""A""" VALUES (?,?)', [("01", 1), ("02", 2), ("03", 3)])
            db.commit()
        selector = 'trial #7.sqlite::serum "A"'
        before = source.read_bytes()
        self.step("inspect-cols", "--table", selector)
        self.assertEqual(load(self.work / "columns.json")["headings"]["arm_code"]["role"], "coded_group")
        self.step("inspect-cols", "--table", selector + "; DELETE FROM participants", ok=False)
        marker = self.raw / "trial #7.sqlite-wal"
        marker.write_bytes(b"not a closed trial snapshot")
        self.step("inspect-cols", "--table", selector, ok=False)
        self.assertEqual(source.read_bytes(), before)
        self.table.write_bytes(b"participant,serum,serum\n01,12,13\n")
        self.step("inspect-cols", "--table", "CRP.csv", ok=False)
        self.table.write_bytes(b"participant,serum\n01,12,13\n")
        self.step("inspect-cols", "--table", "CRP.csv", ok=False)
        self.step("inspect-cols", "--table", "../CRP.csv", ok=False)
        self.assertEqual(load(self.out / "result.json")["status"], "partial")

    def test_help_and_missing_numerical_runtime(self):
        for tool in TOOLS.glob("*.py"):
            with self.subTest(tool=tool.name):
                self.assertIn("usage", self.run_cli("-S", tool, "--help").stdout.lower())
        for action in ("inspect-cols", "run-tests", "make-report"):
            self.run_cli("-S", TOOLS / "infer.py", action, "--help")
        self.inspect()
        # Isolate the interpreter from both site packages and user import paths.
        self.run_cli("-E", "-S", TOOLS / "infer.py", "run-tests", *self.common, "--stage",
                     self.work, "--test", json.dumps(self.questions[0], allow_nan=False), "--test", json.dumps(self.questions[1], allow_nan=False))
        self.assertEqual(load(self.out / "result.json")["status"], "partial")
        self.publish()
        self.audit()
        mean = load(self.out / "findings.json")["mean"]
        self.assertTrue(any("NumPy and SciPy" in note for note in mean["notes"]))
        self.assertTrue(all(d is None for d in mean["shapiro"].values()))
        self.assertGreater(mean["p_raw"], 0)


if __name__ == "__main__":
    unittest.main()

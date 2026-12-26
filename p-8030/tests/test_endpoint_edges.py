import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import csv
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


BASE = Path(__file__).resolve().parents[1]


def put(path, text):
    path.write_bytes(text.encode("utf-8"))


class PharmacologyCases(unittest.TestCase):
    def setUp(self):
        isolated = Scratch()
        self.addCleanup(isolated.cleanup)
        self.root = Path(isolated.name)
        self.src, self.work, self.out = [self.root / s for s in ("case", "cache", "published")]
        (self.src / "environment").mkdir(parents=True)
        put(self.src / "environment" / "resources.yaml", "study: serum-exposure\n")
        put(self.src / "task.md", "Compare the serum IC50 results within the selected dose cohort.\n")
        self.manifest = {"case_id": 0, "output_contract": ["primary", "sensitivity", "excluded", "flagged"]}
        self.protocol()
        self.source("01,Placebo,0\n02,Placebo,0.00\n03,Drug,0e2\n")
        self.join = ["--roster", "ic50.csv", "--readings", "ic50.csv", "--key", "subject",
                     "--arm", "arm", "--value", "IC50", "--unit", "μM"]
        self.paths = ["--inbox", self.src, "--publish", self.out]

    def source(self, rows):
        put(self.src / "ic50.csv", "\ufeffsubject,arm,IC50\n" + rows)

    def protocol(self):
        put(self.src / "case.json", json.dumps(self.manifest))

    def launch(self, *args, fails=False):
        proc = subprocess.run([sys.executable, "-B", *args], cwd=self.root, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(proc.returncode == 0, not fails, str(args) + "\n" + proc.stdout + proc.stderr)
        self.assertNotIn("Traceback (most recent call last)", proc.stderr)
        return proc

    def step(self, action, *extra, fails=False):
        self.launch(BASE / "cohort.py", action, *self.paths, "--stage", self.work, *extra, fails=fails)

    def verify(self, fails=False):
        self.launch(BASE / "audit_delivery.py", *self.paths, fails=fails)

    def compute(self):
        self.step("scan")
        self.step("join-clean", *self.join)
        self.step("analyze")
        self.step("plot")

    def result(self):
        return json.loads((self.out / "result.json").read_bytes())

    def test_failed_binding_retry_preserves_verified_delivery(self):
        def snapshot():
            return {path.relative_to(self.out).as_posix(): path.read_bytes()
                    for path in self.out.rglob("*") if path.is_file()}

        self.compute()
        self.step("deliver")
        self.verify()
        before = snapshot()
        self.assertIs(json.loads(before["result.json"])["all_present"], True)
        self.step("deliver", "--bind", "unexpected=primary.count", fails=True)
        self.assertEqual(snapshot(), before)
        self.verify()

    def test_immutable_snapshots_utf16_and_replay(self):
        for file in ("task.md", "ic50.csv", "case.json"):
            path = self.src / file
            path.write_bytes(path.read_text(encoding="utf-8-sig").encode("utf-16"))
        self.compute()
        self.assertIs(self.result()["all_present"], False)
        self.step("deliver")
        self.verify()
        self.assertIs(self.result()["all_present"], True)
        index = self.work / "intake_index.json"
        vault = self.work / "checkpoints"
        chain = json.loads(index.read_bytes())["chain"]
        self.assertEqual(len(chain), 5)
        entries = [json.loads((vault / (digest + ".json")).read_bytes()) for digest in chain]
        self.assertEqual([e["step"] for e in entries], ["scan", "join-clean", "analyze", "plot", "deliver"])
        self.assertEqual([e["previous"] for e in entries], [None, *chain[:-1]])
        self.assertEqual(entries[4]["snapshot"]["analytic.csv"], (self.out / "analytic.csv").read_text())
        self.compute()
        self.step("deliver")
        self.assertEqual(json.loads(index.read_bytes())["chain"], chain)
        self.assertEqual(len(list(vault.iterdir())), 5)
        damaged = vault / (chain[2] + ".json")
        damaged.write_bytes(b"{}\n")
        self.step("plot", fails=True)
        self.assertIs(self.result()["all_present"], False)
        self.assertEqual(damaged.read_bytes(), b"{}\n")

    def test_auditor_rejects_false_readiness_or_provenance(self):
        self.compute()
        self.step("deliver")
        result = self.result()
        for key in ("all_present", "provenance", "uncertainty"):
            put(self.out / "result.json", json.dumps({**result, key: False}))
            self.verify(fails=True)

    def test_zero_ic50_and_constant_axis(self):
        self.compute()
        self.step("deliver")
        self.verify()
        result = self.result()
        self.assertIs(type(result["case_id"]), int)
        self.assertEqual(result["case_id"], 0)
        self.assertEqual(result["primary"]["count"], 3)
        self.assertEqual(result["sensitivity"]["mean"], 0)
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["excluded"], 0)
        self.assertNotIn("serum-exposure", (self.out / "trace.json").read_text(encoding="utf-8"))

    def test_every_exclusion_reason_and_inclusive_boundaries(self):
        self.source("001,A,NA\n002,A,NA\n003,A,NA\n004,A,NA\n005,A,NA\n006,A,NA\n007,,NA\n008,A,NA\n")
        data = [("001", "0", "Y"), ("002", "2.00", "Y"), ("003", "-0.0001", "Y"),
                ("004", "2.0001", "Y"), ("005", "ND", "Y"), ("006", "0", "N"),
                ("007", "1", "Y"), ("009", "1", "Y")]
        with closing(sqlite3.connect(self.src / "trial #7.db")) as db:
            db.execute('CREATE TABLE "day ""A""" (sample TEXT, EC50 TEXT, valid TEXT)')
            db.executemany('INSERT INTO "day ""A""" VALUES (?,?,?)', data)
            db.commit()
        with (self.src / "copy.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(["valid", "EC50", "sample"])
            for pid, value, flag in reversed(data):
                writer.writerow([flag, "2e0" if pid == "002" else value, pid])
        self.join = ["--roster", "ic50.csv", "--roster-copy", "ic50.csv",
                     "--readings", 'trial #7.db::day "A"', "--mirror", "copy.csv",
                     "--key", "subject", "--assay-key", "sample", "--arm", "arm", "--value", "EC50",
                     "--qc", "valid", "--accept", "Y", "--floor", "0", "--ceiling", "2", "--unit", "nM"]
        put(self.src / "task.md", "Compare EC50 among participants in the IC50 roster.\n")
        self.compute()
        self.step("deliver")
        self.verify()
        self.assertEqual(self.result()["primary"]["mean"], 1)
        self.assertEqual(self.result()["excluded"], 7)
        ledger = json.loads((self.out / "exclusions.json").read_bytes())
        self.assertEqual({x["participant"]: x["why"] for x in ledger},
                         {"003": "below_floor", "004": "above_ceiling", "005": "invalid_reading",
                          "006": "qc_rejected", "007": "empty_arm", "008": "no_reading",
                          "009": "no_roster"})

    def test_nested_evidence_unicode_pointer_and_immutable_case_mapping(self):
        self.source("01,A/B & β,0.125\n02,A/B & β,0.625\n03,Control | 1,1\n")
        self.manifest["output_contract"] = {
            "fields": [{"name": "Dose.readout", "type": "object", "additionalProperties": False,
                        "properties": {"arm/μ": {"type": "number"},
                                       "denominators": {"type": "array", "items": {"type": "integer"}}},
                        "required": ["arm/μ", "denominators"]}, {"name": "Unit", "type": "string"}]
        }
        self.manifest["cohort_bindings"] = {"Unit": "units"}
        self.protocol()
        self.compute()
        mapping = self.work / "clinical-map.json"
        put(mapping, json.dumps({"Dose.readout": {"arm/μ": "/primary/by_arm/A~1B & β/mean",
                                                  "denominators": ["primary.count", "sensitivity.count"]}}))
        self.step("deliver", "--bindings", mapping, "--bind", "Unit=endpoint", fails=True)
        self.step("deliver", "--bindings", mapping)
        self.verify()
        self.assertEqual(self.result()["Dose.readout"], {"arm/μ": 0.375, "denominators": [3, 3]})
        self.assertEqual(self.result()["Unit"], "μM")
        trace = self.out / "trace.json"
        payload = json.loads(trace.read_bytes())
        payload["wiring"]["Unit"] = "endpoint"
        put(trace, json.dumps(payload))
        result = self.result()
        result["Unit"] = "IC50"
        put(self.out / "result.json", json.dumps(result))
        self.verify(fails=True)

    def test_decimal_fence_included_and_small_arms_never_trimmed(self):
        self.source("01,A,0.1\n02,A,0.2\n03,A,0.3\n04,A,0.4\n05,A,0.7\n"
                    "06,B,1\n07,B,1\n08,B,200\n09,C,1\n10,C,1\n11,C,1\n12,C,1\n13,C,2\n")
        self.compute()
        self.step("deliver")
        self.verify()
        self.assertEqual(self.result()["flagged"], ["13"])
        self.assertEqual(self.result()["sensitivity"]["by_arm"]["A"]["count"], 5)
        self.assertEqual(self.result()["sensitivity"]["by_arm"]["B"]["count"], 3)

    def test_ledger_retained_when_no_reading_qualifies(self):
        self.source("01,A,ND\n02,B,\n03,B,NaN\n04,C,Infinity\n05,A,1e2000\n")
        self.step("scan")
        self.step("join-clean", *self.join)
        self.step("analyze", fails=True)
        self.assertEqual(len(json.loads((self.work / "exclusions.json").read_bytes())), 5)
        self.assertEqual(self.result()["status"], "partial")
        self.verify(fails=True)

    def test_failed_rejoin_cannot_publish_a_previous_cohort(self):
        self.compute()
        self.step("deliver")
        self.step("join-clean", *self.join, "--floor", "4", "--ceiling", "3", fails=True)
        self.step("deliver", fails=True)
        self.assertEqual(self.result()["status"], "partial")
        self.step("join-clean", *self.join)
        self.step("analyze")
        self.step("plot")
        self.step("deliver")
        self.verify()

    def test_contract_type_and_reserved_fields(self):
        self.manifest["output_contract"] = {"required_fields": {"N": "integer",
                                                              "case_id": "integer", "status": "string"}}
        self.protocol()
        self.compute()
        for assignment in ("N=primary", "N=unknown.mean", "status=units", "case_id=excluded"):
            with self.subTest(assignment=assignment):
                self.step("deliver", "--bind", assignment, fails=True)
                self.assertEqual(self.result()["status"], "partial")
        self.step("deliver", "--bind", "N=primary.count")
        self.assertEqual(self.result()["N"], 3)
        self.verify()

    def test_candidate_rejected_if_plot_geometry_or_staged_data_changes(self):
        self.compute()
        chart = self.work / "comparison.svg"
        original = chart.read_bytes()
        chart.write_bytes(original.replace(b' r="6"', b' r="0"', 1))
        self.step("deliver", fails=True)
        self.assertEqual(self.result()["status"], "partial")
        chart.write_bytes(original)
        analytic = self.work / "analytic.csv"
        analytic.write_bytes(analytic.read_bytes().replace(b"0.00", b"9.00"))
        self.step("deliver", fails=True)
        self.assertEqual(self.result()["status"], "partial")

    def test_auditor_detects_sub_float_precision_edits_and_false_counts(self):
        self.source("01,A,0.1\n02,A,0.2\n")
        self.compute()
        self.step("deliver")
        result = self.out / "result.json"
        original = result.read_bytes()
        for before, after in ((b"0.15", b"0.15000000000000000001"), (b'"count": 2', b'"count": true')):
            changed = original.replace(before, after, 1)
            self.assertNotEqual(changed, original)
            result.write_bytes(changed)
            self.verify(fails=True)

    def test_intake_before_table_failure_and_path_guards(self):
        self.source("01,A,2,3\n")
        self.step("scan", fails=True)
        self.assertEqual(self.result()["status"], "partial")
        self.source("01,A,1\n")
        self.step("scan")
        self.step("join-clean", *self.join, "--mirror", "../ic50.csv", fails=True)
        self.step("join-clean", *self.join, "--accept", "PASS", fails=True)
        self.launch(BASE / "cohort.py", "scan", *self.paths, "--stage", self.src / "cache", fails=True)
        self.assertFalse((self.src / "cache").exists())
        put(self.src / "task.md", "A revised serum biomarker request.\n")
        self.step("join-clean", *self.join, fails=True)

    def test_help_is_available_in_a_clean_directory(self):
        for tool in BASE.glob("*.py"):
            with self.subTest(tool=tool.name):
                self.assertIn("usage", self.launch(tool, "--help").stdout.lower())
        for command in ("scan", "join-clean", "analyze", "plot", "deliver"):
            self.launch(BASE / "cohort.py", command, "--help")
        self.assertEqual(os.listdir(self.root), ["case"])


if __name__ == "__main__":
    unittest.main()

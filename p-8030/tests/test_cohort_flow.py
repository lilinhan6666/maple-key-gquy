import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import csv
import hashlib
import json
import re
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree


TOOLS = Path(__file__).resolve().parents[1]
IDENTIFIER = "Serum-β/0007"
FIELDS = {
    "TrialN": "integer",
    "screened-N": "integer",
    "PerTreatment": "object",
    "medianMgPerL": "number",
}
BINDINGS = (
    "--bind", "TrialN=primary.count",
    "--bind", "screened-N=sensitivity.count",
    "--bind", "PerTreatment=primary.by_arm",
    "--bind", "medianMgPerL=sensitivity.median",
)
LINKAGE = (
    "--roster", "roster.csv", "--readings", "lab.sqlite::signals",
    "--mirror", "mirror.csv", "--key", "pid", "--arm", "arm",
    "--value", "serum", "--unit", "mg/L", "--qc", "qc", "--accept", "PASS",
)


def save_csv(path, header, records):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(records)


def save_json(path, payload):
    path.write_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


class SerumLinkageTests(unittest.TestCase):
    def setUp(self):
        folder = Scratch()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.inbox = self.root / "intake"
        self.inbox.mkdir()
        self.stage = Scratch(dir=self.root)
        self.addCleanup(self.stage.cleanup)
        self.publish = self.root / "release"
        self.paths = ("--inbox", self.inbox, "--publish", self.publish)
        self.declare(FIELDS)
        (self.inbox / "task.md").write_bytes(
            b"Compare serum concentrations by treatment arm with and without tail values.\n"
        )
        self.roster = [(f"{i:03}", "Active" if i <= 5 else "Placebo")
                       for i in range(1, 14) if i != 11]
        save_csv(self.inbox / "roster.csv", ("pid", "arm"), self.roster)
        self.readings = [(f"{i:03}", str(v), "PASS")
                         for i, v in enumerate((1, 2, 3, 4, 95, 6, 8, 10, 12), 1)]
        self.readings.extend([("011", "19", "PASS"), ("012", "23", "FAIL"),
                              ("013", "NaN", "PASS")])
        self.store_readings(self.readings)

    def declare(self, contract):
        save_json(self.inbox / "case.json", {"case_id": IDENTIFIER, "output_contract": contract})

    def store_readings(self, records):
        with closing(sqlite3.connect(self.inbox / "lab.sqlite")) as database:
            with database:
                database.execute("CREATE TABLE IF NOT EXISTS signals (pid TEXT, serum TEXT, qc TEXT)")
                database.execute("DELETE FROM signals")
                database.executemany("INSERT INTO signals VALUES (?, ?, ?)", records)
        save_csv(self.inbox / "mirror.csv", ("pid", "serum", "qc"), reversed(records))

    def fingerprints(self):
        return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in self.inbox.iterdir()}

    def invoke(self, script, *args, success=True):
        run = subprocess.run(
            [sys.executable, "-B", TOOLS / script, *args], cwd=self.root,
            capture_output=True, encoding="utf-8", errors="replace", timeout=30,
        )
        diagnostic = f"{script} {args!r}\n{run.stdout}\n{run.stderr}"
        if success:
            self.assertEqual(run.returncode, 0, diagnostic)
        else:
            self.assertNotEqual(run.returncode, 0, diagnostic)
            self.assertNotIn("Traceback (most recent call last)", run.stderr, diagnostic)

    def command(self, action, *options, success=True):
        self.invoke("cohort.py", action, *self.paths, "--stage", self.stage.name,
                    *options, success=success)

    def audit(self, success=True):
        self.invoke("audit_delivery.py", *self.paths, success=success)

    def read(self, filename):
        return json.loads((self.publish / filename).read_text(encoding="utf-8"))

    def checkpoint(self):
        interim = self.read("result.json")
        self.assertEqual(interim["case_id"], IDENTIFIER)
        self.assertEqual(interim["status"], "partial")

    def prepare(self):
        self.command("scan")
        self.checkpoint()
        self.command("join-clean", *LINKAGE)
        self.command("analyze")
        self.command("plot")

    def finish(self):
        self.prepare()
        self.command("deliver", *BINDINGS)
        self.stage.cleanup()
        self.audit()

    def test_portable_replay_keeps_custom_binding_order_and_all_artifact_bytes(self):
        self.finish()
        replica = self.root / "replica"
        run = subprocess.run([sys.executable, "-B", self.publish / "reproduce.py",
                              "--inbox", self.inbox, "--stage", self.root / "replay", "--publish", replica],
                             cwd=self.root, capture_output=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        for directory in (self.publish, replica):
            self.assertTrue((directory / "trace.json").is_file())
        self.assertEqual({p.name: p.read_bytes() for p in self.publish.iterdir()},
                         {p.name: p.read_bytes() for p in replica.iterdir()})

    def test_linkage_member_accounting_and_independent_replay(self):
        original = self.fingerprints()
        self.finish()
        self.assertEqual(self.fingerprints(), original)
        with (self.publish / "analytic.csv").open(encoding="utf-8", newline="") as stream:
            analytic = list(csv.DictReader(stream))
        self.assertEqual(len(analytic), 9)
        self.assertEqual({r["participant"] for r in analytic}, {f"{i:03}" for i in range(1, 10)})
        exclusions = self.read("exclusions.json")
        self.assertCountEqual([r["participant"] for r in exclusions], ["010", "011", "012", "013"])
        self.assertTrue(all(r["why"] for r in exclusions))
        estimates = self.read("estimates.json")
        self.assertEqual(estimates["flagged"], ["005"])
        self.assertEqual(estimates["primary"]["median"], 6)
        self.assertAlmostEqual(estimates["primary"]["mean"], 141 / 9)
        self.assertEqual(estimates["sensitivity"]["mean"], 5.75)
        self.assertEqual(estimates["sensitivity"]["by_arm"]["Active"]["mean"], 2.5)
        final = self.read("result.json")
        self.assertEqual(final["case_id"], IDENTIFIER)
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["TrialN"], 9)
        self.assertEqual(final["screened-N"], 8)
        self.assertEqual(final["medianMgPerL"], 5)
        self.assertEqual(final["PerTreatment"], estimates["primary"]["by_arm"])
        self.assertEqual(final["PerTreatment"]["Active"]["mean"], 21)
        self.assertEqual(final["PerTreatment"]["Placebo"]["count"], 4)
        ElementTree.parse(self.publish / "comparison.svg")

    def test_json_schema_properties(self):
        self.declare({"type": "object", "properties": {k: {"type": v} for k, v in FIELDS.items()},
                      "required": list(FIELDS)})
        self.finish()
        self.assertEqual(self.read("result.json")["screened-N"], 8)

    def test_unbound_requested_field_prohibits_completion(self):
        self.declare(list(FIELDS))
        self.prepare()
        self.command("deliver", *BINDINGS[:-2], success=False)
        self.checkpoint()
        self.audit(success=False)
        self.command("deliver", *BINDINGS)
        self.audit()

    def test_mirror_disagreement_fails_before_analysis(self):
        altered = list(self.readings)
        altered[1] = ("002", "3", "PASS")
        save_csv(self.inbox / "mirror.csv", ("pid", "serum", "qc"), altered)
        self.command("scan")
        self.command("join-clean", *LINKAGE, success=False)
        self.checkpoint()

    def test_duplicate_roster_id_cannot_change_denominator(self):
        save_csv(self.inbox / "roster.csv", ("pid", "arm"), self.roster + [self.roster[0]])
        self.command("scan")
        self.command("join-clean", *LINKAGE, success=False)
        self.checkpoint()

    def test_duplicate_biomarker_id_rejected_even_when_mirrored(self):
        self.store_readings(self.readings + [self.readings[1]])
        self.command("scan")
        self.command("join-clean", *LINKAGE, success=False)
        self.checkpoint()

    def test_disk_gate_rejects_individual_artifact_changes(self):
        self.finish()
        for name in ("result.json", "estimates.json", "exclusions.json", "trace.json",
                     "analytic.csv", "points.csv", "comparison.md", "comparison.svg"):
            with self.subTest(artifact=name):
                path = self.publish / name
                original = path.read_bytes()
                try:
                    if name == "result.json":
                        changed = self.read(name)
                        changed["PerTreatment"]["Placebo"]["mean"] += 0.001
                        save_json(path, changed)
                    elif name == "estimates.json":
                        changed = self.read(name)
                        changed["sensitivity"]["median"] += 0.001
                        save_json(path, changed)
                    elif name == "exclusions.json":
                        save_json(path, self.read(name)[1:])
                    elif name == "trace.json":
                        save_json(path, {})
                    elif name == "analytic.csv":
                        path.write_bytes(original.replace(b"95", b"96", 1))
                    else:
                        revised, count = re.subn(
                            rb"(?<![\w.])(?:21|2\.5|5\.75|95|9)(?![\w.])", b"91.25", original, count=1,
                        )
                        self.assertEqual(count, 1, name)
                        path.write_bytes(revised)
                    self.assertNotEqual(path.read_bytes(), original)
                    self.audit(success=False)
                finally:
                    path.write_bytes(original)
        self.audit()

    def test_replay_detects_post_delivery_source_revision_even_with_consistent_mirror(self):
        self.finish()
        self.store_readings([("001", "1.25", "PASS"), *self.readings[1:]])
        self.audit(success=False)


if __name__ == "__main__":
    unittest.main()

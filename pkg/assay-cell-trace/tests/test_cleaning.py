import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import csv
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]
HEADINGS = ("patient", "batch", "treatment", "serum")
CASE_NAME = "Biomarker-β/0009"
LINKS = {"N_kept": "counts.kept", "Review.N": "counts.conflicts",
         "RepeatN": "counts.duplicates", "Source-N": "counts.records",
         "SourceCells": "counts.coordinates"}


def save_json(path, content):
    path.write_bytes((json.dumps(content, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))


def table_bytes(rows, headings=HEADINGS):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(headings)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def source_rows():
    return [
        ("0001", "A", "Drug", "１２５０\u200b Â± ２５０ ng/mL"),
        ("0001", "A", "Drug", "1250.0 ± 250.00 ng/mL"),
        ("0001", "B", "Drug", "4500"),
        ("0002", "A", "Placebo", "300"),
        ("0002", "A", "Placebo", "301"),
        ("0002", "A", "Placebo", "300"),
        ("0003", "A", "Placebo", "0"),
        ("3", "A", "Placebo", "0"),
        ("0004", "A", "Drug", "２.５ Â± ０.１ Âµg/mL"),
        ("0005", "A", "Drug", "ND"),
    ]


class SerumCellReplay(unittest.TestCase):
    def setUp(self):
        parent = Scratch()
        self.addCleanup(parent.cleanup)
        self.root = Path(parent.name)
        self.source = self.root / "intake"
        self.publish = self.root / "released"
        self.stage = Scratch(dir=self.root)
        self.addCleanup(self.stage.cleanup)
        (self.source / "environment").mkdir(parents=True)
        (self.source / "environment" / "resources.yaml").write_bytes(b"study: serum_panel\n")
        (self.source / "task.md").write_bytes(
            b"Standardize serum concentrations per participant and batch. Keep clinical codes distinct.\n")
        self.case = {
            "case_id": CASE_NAME, "sheets": ["serum.csv"], "grain": "individual",
            "identity": ["patient"], "batches": ["batch"],
            "quantities": {"serum": {"assume": "ng/mL", "target": "mg/L"}},
            "output_contract": {name: "integer" for name in LINKS},
            "cell_links": LINKS.copy(),
        }
        self.manifest()
        self.data = self.source / "serum.csv"
        self.replace_source(source_rows())
        self.directories = ["--inbox", self.source, "--publish", self.publish]

    def manifest(self):
        save_json(self.source / "case.json", self.case)

    def replace_source(self, records):
        self.data.write_bytes(b"\xef\xbb\xbf" + table_bytes(records))

    def hashes(self):
        return {p.relative_to(self.source): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.source.rglob("*") if p.is_file()}

    def invoke(self, *args, ok=True):
        process = subprocess.run([sys.executable, "-B", "-S", *args], cwd=self.root,
                                 capture_output=True, encoding="utf-8", errors="replace", timeout=45)
        details = f"{args!r}\n{process.stdout}\n{process.stderr}"
        self.assertNotIn("Traceback (most recent call last)", process.stderr, details)
        if ok is not None:
            self.assertEqual(process.returncode == 0, ok, details)
        return process.returncode

    def step(self, action, ok=True):
        return self.invoke(TOOLS / "clean_grid.py", action, *self.directories,
                           "--stage", self.stage.name, ok=ok)

    def audit(self, ok=True):
        self.invoke(TOOLS / "audit_cells.py", *self.directories, ok=ok)

    def result(self):
        return json.loads((self.publish / "result.json").read_bytes())

    def checkpoint(self):
        progress = self.result()
        self.assertEqual(progress["case_id"], CASE_NAME)
        self.assertEqual(progress["status"], "partial")

    def complete(self):
        before = self.hashes()
        self.step("profile")
        self.checkpoint()
        for step in ("sanitize", "normalize", "dedup"):
            self.step(step)
        self.stage.cleanup()
        self.audit()
        self.assertEqual(before, self.hashes())
        self.assertEqual(self.result()["case_id"], CASE_NAME)
        self.assertEqual(self.result()["status"], "completed")

    def records(self, name="accepted.csv"):
        with (self.publish / name).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def ledger(self):
        rows = (self.publish / "coordinates.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(text) for text in rows]

    def test_cell_accounting_conflicts_and_reversible_unicode_repairs(self):
        self.complete()
        result = self.result()
        self.assertEqual({k: result[k] for k in LINKS},
                         {"N_kept": 6, "Review.N": 3, "RepeatN": 1, "Source-N": 10, "SourceCells": 40})
        self.assertEqual(result["Source-N"], result["N_kept"] + result["Review.N"] + result["RepeatN"])
        accepted = self.records()
        self.assertEqual(len(accepted), 6)
        by_id = {(r["patient"], r["batch"]): r for r in accepted}
        self.assertEqual(set(by_id), {("0001", "A"), ("0001", "B"), ("0003", "A"),
                                      ("3", "A"), ("0004", "A"), ("0005", "A")})
        for key, expected, spread in [(("0001", "A"), "1.25", "0.25"), (("0004", "A"), "2.5", "0.1")]:
            row = by_id[key]
            self.assertEqual(row["serum__state"], "observed")
            self.assertEqual(row["serum__unit"], "mg/L")
            self.assertEqual(Decimal(row["serum"]), Decimal(expected))
            self.assertEqual(Decimal(row["serum__spread"]), Decimal(spread))
        self.assertEqual(Decimal(by_id["0001", "B"]["serum"]), Decimal("4.5"))
        self.assertEqual(Decimal(by_id["0003", "A"]["serum"]), Decimal(0))
        self.assertEqual(by_id["0005", "A"]["serum"], "")
        conflicts = self.records("conflicts.csv")
        self.assertEqual([r["patient"] for r in conflicts], ["0002"] * 3)
        self.assertCountEqual([Decimal(r["serum"]) for r in conflicts],
                              [Decimal("0.3"), Decimal("0.301"), Decimal("0.3")])
        raw = {(i, key): value for i, record in enumerate(source_rows(), 1)
               for key, value in zip(HEADINGS, record)}
        cells = self.ledger()
        self.assertEqual(len(cells), len(raw))
        self.assertEqual({c["sheet"] for c in cells}, {"serum.csv"})
        self.assertEqual({(c["record"], c["column"]): c["raw"] for c in cells}, raw)
        self.assertTrue(all(c["disposition"] for c in cells))
        readings = {c["record"]: c for c in cells if c["column"] == "serum"}
        self.assertEqual(readings[1]["clean"], "1250 ± 250 ng/mL")
        self.assertIsInstance(readings[1]["changes"], list)
        self.assertTrue({"mojibake", "zero_width", "fullwidth"} <= set(readings[1]["changes"]))
        self.assertEqual(readings[2]["disposition"], "duplicate")
        self.assertEqual([readings[i]["disposition"] for i in (4, 5, 6)], ["conflict"] * 3)
        self.assertTrue(readings[9]["changes"])
        self.assertNotIn("Â", readings[9]["clean"])
        self.assertNotIn("\u200b", readings[1]["clean"])
        self.assertIsNone(readings[10]["value"])
        self.assertIsNone(readings[10]["spread"])
        self.assertIn("bom", (self.publish / "lineage.json").read_text(encoding="utf-8").lower())

    def test_no_imputation_and_distinct_missing_classes(self):
        values = [("0.00", "observed"), ("", "blank"), ("ND", "not_detected"),
                  ("<LOD", "below_lod"), ("<LOQ", "below_loq"), ("NA", "missing"),
                  ("-999", "sentinel"), ("<0.1", "censored"), ("bad", "invalid"),
                  ("1.5 nM", "unit_error"), ("0 ± 0 ng/mL", "observed")]
        self.replace_source([(f"{i:04}", "T1", "Drug", raw) for i, (raw, _) in enumerate(values, 1)])
        self.complete()
        rows = {r["patient"]: r for r in self.records()}
        cells = {c["record"]: c for c in self.ledger() if c["column"] == "serum"}
        self.assertEqual(len(rows), len(values))
        for index, (raw, state) in enumerate(values, 1):
            with self.subTest(assay_value=raw):
                record, cell = rows[f"{index:04}"], cells[index]
                self.assertEqual(record["serum__state"], state)
                self.assertEqual(cell["state"], state)
                self.assertEqual(cell["raw"], raw)
                if state == "observed":
                    self.assertEqual(Decimal(record["serum"]), 0)
                    self.assertEqual(Decimal(cell["value"]), 0)
                else:
                    self.assertEqual((record["serum"], record["serum__spread"]), ("", ""))
                    self.assertIsNone(cell["value"])
                    self.assertIsNone(cell["spread"])
        self.assertEqual(Decimal(cells[len(values)]["spread"]), 0)

    def test_across_export_dedup_uses_batch_and_normalized_concentration(self):
        self.replace_source([("0001", "B1", "Active", "1000 ng/mL"), ("0002", "B1", "Active", "2000")])
        other = self.source / "repeat.csv"
        other.write_bytes(table_bytes([("0001", "B1", "Active", "1.00 mg/L"),
                                       ("0002", "B2", "Active", "2000"), ("0002", "B1", "Active", "2001")]))
        self.case["sheets"].append(other.name)
        self.manifest()
        self.complete()
        self.assertEqual(self.result()["RepeatN"], 1)
        self.assertEqual(self.result()["Review.N"], 2)
        self.assertEqual(self.result()["N_kept"], 2)
        self.assertCountEqual([(r["patient"], r["batch"]) for r in self.records()],
                              [("0001", "B1"), ("0002", "B2")])
        self.assertEqual(len({(c["sheet"], c["record"], c["column"]) for c in self.ledger()}), 20)

    def test_ic50_dilution_keeps_decimal_significance_and_different_batches(self):
        self.case["quantities"] = {"serum": {"assume": "nM", "target": "µM"}}
        self.manifest()
        (self.source / "task.md").write_bytes(b"Normalize serum IC50 from nM to micromolar units by batch.\n")
        self.replace_source([
            ("0001", "B1", "Low dose", "12345678901234567890123456789.1200 ± 0.00060 nM"),
            ("0001", "B2", "Low dose", "1.2e3 ± 5e-2 nM"),
            ("0001", "B3", "Low dose", "1.2 ± -0.6 nM"),
        ])
        self.complete()
        by_batch = {r["batch"]: r for r in self.records()}
        self.assertEqual(by_batch["B1"]["serum"], "12345678901234567890123456.7891200")
        self.assertEqual(by_batch["B1"]["serum__spread"], "0.00000060")
        self.assertEqual(Decimal(by_batch["B2"]["serum"]), Decimal("1.2"))
        self.assertEqual(Decimal(by_batch["B2"]["serum__spread"]), Decimal("0.00005"))
        self.assertEqual(by_batch["B3"]["serum"], "")
        self.assertEqual(by_batch["B3"]["serum__state"], "invalid")

    def test_treatment_or_uncertainty_disagreement_is_a_conflict(self):
        self.replace_source([
            ("0001", "A", "Drug", "100 ± 4"),
            ("0001", "A", "Drug", "100 ± 5"),
            ("0002", "A", "Drug", "17"),
            ("0002", "A", "Placebo", "17"),
            ("0003", "A", "Drug", "ND"),
            ("0003", "A", "Drug", "NA"),
        ])
        self.complete()
        self.assertEqual(self.result()["RepeatN"], 0)
        self.assertEqual(self.result()["Review.N"], 6)
        self.assertEqual(self.records(), [])
        self.assertEqual({c["disposition"] for c in self.ledger()}, {"conflict"})

    def test_missing_patient_or_batch_is_never_merged(self):
        self.replace_source([("", "B1", "Drug", "2")] * 2 + [("0007", "", "Drug", "2")] * 2)
        self.complete()
        self.assertEqual(self.result()["RepeatN"], 0)
        self.assertEqual(self.result()["Source-N"], 4)
        self.assertEqual(self.result()["N_kept"], 4)
        self.assertEqual({c["disposition"] for c in self.ledger()}, {"incomplete"})
        self.assertEqual(len(self.ledger()), 16)
        self.assertEqual(len({c["record"] for c in self.ledger()}), 4)

    def test_aggregate_means_retain_uncertainty_without_population_estimates(self):
        self.case["grain"] = "aggregate"
        self.case["identity"] = ["treatment"]
        self.manifest()
        (self.source / "task.md").write_bytes(b"Clean the two arm summaries. Preserve the supplied dispersion.\n")
        self.replace_source([("summary", "B", "Drug", "21.2 ± 1.8 ng/mL"),
                             ("summary", "B", "Placebo", "18.2 ± 1.5 ng/mL")])
        self.complete()
        self.assertEqual(len(self.records()), 2)
        first = next(r for r in self.records() if r["treatment"] == "Drug")
        self.assertEqual(Decimal(first["serum"]), Decimal("0.0212"))
        self.assertEqual(Decimal(first["serum__spread"]), Decimal("0.0018"))
        self.assertEqual(self.result()["Source-N"], 2)
        self.assertEqual(set(self.result()), set(LINKS) | {"case_id", "status", "all_present", "provenance", "uncertainty", "warnings",
                                                                    "sources", "change_record", "artifacts", "output_contract_check", "contract_valid"})

    def test_unavailable_population_statistic_cannot_complete(self):
        self.case["grain"] = "aggregate"
        self.case["output_contract"]["TrialEffect"] = "number"
        self.case["cell_links"]["TrialEffect"] = "inference.p_value"
        self.manifest()
        for phase in ("profile", "sanitize", "normalize", "dedup"):
            if self.step(phase, ok=None):
                break
        else:
            self.fail("An unsupported population inference was supplied from summary rows")
        self.checkpoint()
        self.audit(ok=False)

    def test_integrity_gate_rejects_every_edited_artifact_and_omitted_cell(self):
        self.complete()
        for name in ("accepted.csv", "conflicts.csv", "coordinates.jsonl", "lineage.json", "result.json"):
            with self.subTest(artifact=name):
                path = self.publish / name
                saved = path.read_bytes()
                try:
                    if name.endswith(".csv"):
                        rows = self.records(name)
                        rows[0]["serum"] = "999.9"
                        headings = list(rows[0])
                        path.write_bytes(table_bytes(([r[k] for k in headings] for r in rows), headings))
                    elif name == "coordinates.jsonl":
                        records = saved.splitlines(keepends=True)
                        path.write_bytes(b"".join([records[1]] + records[1:]))
                    elif name == "lineage.json":
                        save_json(path, {})
                    else:
                        edited = self.result()
                        edited["N_kept"] += 1
                        save_json(path, edited)
                    self.assertNotEqual(saved, path.read_bytes())
                    self.audit(ok=False)
                finally:
                    path.write_bytes(saved)
        self.audit()
        # A byte-only revision to a validated source must also invalidate the release.
        self.data.write_bytes(self.data.read_bytes().replace(b"\xef\xbb\xbf", b"", 1))
        self.audit(ok=False)

    def test_unscanned_or_changed_source_cannot_continue(self):
        self.step("normalize", ok=False)
        self.step("profile")
        self.checkpoint()
        self.replace_source(source_rows() + [("0006", "B", "Drug", "21")])
        self.step("sanitize", ok=False)
        self.checkpoint()

    def test_help_without_site_packages(self):
        for script in ("clean_grid.py", "audit_cells.py"):
            self.invoke(TOOLS / script, "--help")
        for operation in ("profile", "sanitize", "normalize", "dedup"):
            self.invoke(TOOLS / "clean_grid.py", operation, "--help")


if __name__ == "__main__":
    unittest.main()

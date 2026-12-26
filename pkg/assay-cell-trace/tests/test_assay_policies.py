import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import csv
import json
import runpy
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(TOOLS), *sys.path]), patch.dict(sys.modules):
    for local in ("_receipts", "_quantities"):
        sys.modules.pop(local, None)
    GRID = runpy.run_path(str(TOOLS / "clean_grid.py"))
GATE = runpy.run_path(str(TOOLS / "audit_cells.py"))


def read_table(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def files(path):
    return {file.name: file.read_bytes() for file in path.iterdir()}


class AssayPolicies(unittest.TestCase):
    def setUp(self):
        directory = Scratch()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.raw = self.base / "inbox"
        self.raw.mkdir()
        (self.raw / "task.md").write_bytes(b"Review serum CRP per participant and retain all source rows.")
        self.case = {"case_id": "CRP-08", "sheets": ["trial.csv"], "identity": ["participant"],
                     "quantities": {"CRP": {"assume": "ng/mL", "target": "mg/L"}},
                     "output_contract": {"warnings": "array", "counts": "object"}}
        self.sequence = 0

    def deliver(self, rows, names=("participant", "CRP", "visit")):
        self.sequence += 1
        self.dest = self.base / ("release" + str(self.sequence))
        self.work = self.base / ("cleaning" + str(self.sequence))
        (self.raw / "case.json").write_bytes(json.dumps(self.case, ensure_ascii=False, allow_nan=False).encode())
        with (self.raw / "trial.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(names)
            writer.writerows(rows)
        self.before = files(self.raw)
        for phase in ("profile", "sanitize", "normalize", "dedup"):
            args = GRID["cli"]().parse_args([phase, "--inbox", str(self.raw), "--publish", str(self.dest),
                                             "--stage", str(self.work)])
            GRID["run"](args)
        GATE["replay"](self.raw, self.dest, self.work)
        self.assertEqual(files(self.raw), self.before)
        self.result = json.loads((self.dest / "result.json").read_bytes())
        self.assertEqual(self.result["status"], "completed")
        self.assertIs(self.result["all_present"], True)
        return read_table(self.dest / "accepted.csv")

    def test_five_classes_zero_guard_and_date_advisory(self):
        self.case["missing_codes"] = [0, "NONE"]
        self.case["quantities"]["CRP"]["soft_range"] = [0, 1]
        data = [(str(i), token, "02/04/2025" if i == 1 else "2025-04-02")
                for i, token in enumerate(["0", "0.0", "ND", "NONE", "<LOD", "bad", "5000", "0 ng/mL"])]
        result = self.deliver(data)
        self.assertEqual({r["CRP__class"] for r in result},
                         {"observed", "missing", "not_detected", "censored", "invalid"})
        self.assertEqual([Decimal(result[i]["CRP"]) for i in (0, 1, 7)], [0, 0, 0])
        self.assertEqual(result[1]["visit"], "02/04/2025")
        codes = [flag["code"] for flag in self.result["warnings"]]
        self.assertEqual(codes.count("ZERO_PROTECTED"), 3)
        self.assertIn("AMBIGUOUS_DATE", codes)
        self.assertIn("SOFT_RANGE", codes)
        self.assertEqual(Decimal(result[6]["CRP"]), 5)
        self.case["allow_zero_missing"] = True
        explicit = self.deliver(data)
        self.assertTrue(all(explicit[i]["CRP__state"] == "missing" for i in (0, 1, 7)))

    def test_protected_zero_reports_both_advisories_when_outside_soft_range(self):
        self.case["missing_codes"] = [0]
        self.case["quantities"]["CRP"]["soft_range"] = [1, 10]
        rows = self.deliver([("P01", "0.0", "day 7")])
        self.assertEqual(Decimal(rows[0]["CRP"]), 0)
        self.assertEqual(rows[0]["CRP__class"], "observed")
        self.assertCountEqual([w["code"] for w in self.result["warnings"]], ["ZERO_PROTECTED", "SOFT_RANGE"])

    def test_censor_bound_and_direction_survive_rescaling(self):
        self.case["quantities"]["CRP"].update(lod="2.50", uloq="1.75 mg/L", limits={"loq": 12})
        tokens = ("<LOD", ">ULOQ", "<12.0 ng/mL", "≥0.31 mg/L", "<LOQ")
        rows = self.deliver([(str(i), token, "day 7") for i, token in enumerate(tokens)])
        self.assertEqual([r["CRP"] for r in rows], [""]*5)
        self.assertEqual([r["CRP_bound"] for r in rows], ["0.00250", "1.75", "0.0120", "0.31", "0.012"])
        self.assertEqual([r["CRP__direction"] for r in rows], ["<", ">", "<", "≥", "<"])
        path = self.dest / "accepted.csv"
        path.write_bytes(path.read_bytes().replace(b"0.00250", b"0.00275"))
        with self.assertRaises(ValueError):
            GATE["replay"](self.raw, self.dest, self.work)

    def test_powers_typographic_exponents_and_affine_spread(self):
        self.case["quantities"] = {"power": {"assume": "mW", "target": "W"},
                                   "field": {"assume": "cm²", "target": "m²"},
                                   "density": {"assume": "cm⁻²", "target": "m⁻²"},
                                   "temperature": {"assume": "K", "target": "°C"}}
        rows = self.deliver([("P", "1.20×10⁻³ mW", "2.50 cm²", "4.2 cm⁻²", "310.15 ± 0.20 K")],
                            ("participant", "power", "field", "density", "temperature"))
        row = rows[0]
        self.assertEqual(row["power"], "0.00000120")
        self.assertEqual(row["field"], "0.000250")
        self.assertEqual(row["density"], "42000")
        self.assertEqual((row["temperature"], row["temperature__spread"]), ("37.00", "0.20"))

    def test_order_invariant_completeness_and_unresolved_ties(self):
        self.case["dedup_policy"] = "most_complete"
        data = [("Z", "250", ""), ("Z", "240", "day 3"), ("A", "0", "day 1"),
                ("Q", "5", "day 1"), ("Q", "6", "day 1")]
        rows = self.deliver(data)
        self.assertEqual([r["participant"] for r in rows], ["A", "Z"])
        self.assertEqual(rows[1]["CRP"], "0.240")
        self.assertEqual(self.result["counts"]["superseded"], 1)
        self.assertEqual(self.result["counts"]["conflicts"], 2)
        decisions = read_table(self.dest / "row_audit.csv")
        self.assertEqual(decisions[0]["representative_record"], "2")
        accepted = (self.dest / "accepted.csv").read_bytes()
        self.deliver(list(reversed(data)))
        self.assertEqual((self.dest / "accepted.csv").read_bytes(), accepted)
        self.assertEqual(len(read_table(self.dest / "conflicts.csv")), 2)

    def test_exact_hold_and_authority_preserve_alternatives(self):
        data = [("S", "4.2", "draft"), ("S", "4.2", "draft"), ("V", "10", "draft"), ("V", "12", "final")]
        self.case["dedup_policy"] = "exact"
        self.assertEqual(len(self.deliver(data)), 1)
        self.assertEqual(self.result["counts"]["duplicates"], 1)
        self.case["dedup_policy"] = "hold"
        self.assertEqual(self.deliver(data), [])
        self.assertEqual(len(read_table(self.dest / "conflicts.csv")), 4)
        self.case.update(dedup_policy="authority", authority={"column": "visit", "priority": ["final", "draft"]})
        rows = self.deliver(data)
        self.assertEqual([r["visit"] for r in rows], ["draft", "final"])
        self.assertEqual(self.result["counts"]["superseded"], 1)
        cells = [json.loads(line) for line in (self.dest / "coordinates.jsonl").read_bytes().splitlines()]
        self.assertEqual(len(cells), 12)
        self.assertTrue(all(c["representative"] == ["trial.csv", 4] for c in cells if c["record"] == 3))

    def test_standalone_reproduction_and_all_evidence_are_verifiable(self):
        self.deliver([("07", "450", "02-01-2025"), ("08", "<LOD", "baseline")])
        current = files(self.dest)
        self.assertEqual(len(current), 13)
        self.assertTrue({"missing.json", "duplicates.json", "outliers.json", "mismatches.json"} <= current.keys())
        report = current["report.md"].decode()
        self.assertIn("| CRP | observed | 1 |", report)
        self.assertNotIn("{'", report)
        rerun = self.base / "repeat"
        check = subprocess.run([sys.executable, "-B", "-S", self.dest / "reproduce.py", "--inbox", self.raw,
                                "--stage", self.base / "new work", "--publish", rerun],
                               capture_output=True, timeout=40, cwd=self.base)
        self.assertEqual(check.returncode, 0, check.stderr)
        repeated = files(rerun)
        updated = json.loads(repeated.pop("result.json"))
        computed = json.loads(current.pop("result.json"))
        self.assertEqual({k: updated[k] for k in computed}, computed)
        self.assertTrue(updated["contract_valid"])
        self.assertEqual(repeated, current)
        self.assertEqual(files(self.raw), self.before)
        for name in ("report.md", "row_audit.csv", "state_audit.csv", "reproduce.py"):
            with self.subTest(name=name):
                path = self.dest / name
                path.write_bytes(current[name] + b"unverified\n")
                with self.assertRaises(ValueError):
                    GATE["replay"](self.raw, self.dest, self.work)
                path.write_bytes(current[name])

    def test_restricted_output_still_audits_every_diverted_file(self):
        self.case["output_contract"] = {"allowed_files": ["accepted.csv", "result.json"],
                                        "fields": {"warnings": "array", "kept": "integer"}}
        self.case["cell_links"] = {"kept": "counts.kept"}
        self.deliver([("003", "0", " 01/02/25 ")])
        self.assertEqual(set(files(self.dest)), {"accepted.csv", "result.json"})
        self.assertEqual(len(files(self.work / "evidence")), 11)
        self.assertEqual(self.result["kept"], 1)
        self.assertEqual(self.result["warnings"][0]["code"], "AMBIGUOUS_DATE")
        table = self.work / "evidence" / "state_audit.csv"
        table.write_bytes(b"empty\n")
        with self.assertRaises(ValueError):
            GATE["replay"](self.raw, self.dest, self.work)

    def test_unverified_or_unrepresentable_contract_blocks_release(self):
        for allowed in (["report.md"], ["result.json", "../bad.csv"], ["result.json", "result.json"]):
            self.case["output_contract"] = {"allowed_files": allowed}
            with self.subTest(allowed=allowed), self.assertRaises(ValueError):
                self.deliver([("001", "10", "day 2")])
            self.assertEqual(json.loads((self.dest / "result.json").read_bytes())["status"], "partial")


if __name__ == "__main__":
    unittest.main()

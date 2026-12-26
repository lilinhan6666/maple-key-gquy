import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import csv
import json
import subprocess
import tempfile
import unittest
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]


class ClinicalGridGuards(unittest.TestCase):
    def setUp(self):
        sandbox = Scratch()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.raw, self.stage, self.out = [self.root / label for label in ("input", "work", "published")]
        self.raw.mkdir()
        self.case = {"case_id": 0, "output_contract": {"type": "object", "properties": {
            "readings": {"type": "object", "required": ["entries", "censored"],
                         "properties": {"entries": {"type": "integer"}, "censored": {"type": "integer"}}},
            "grain": {"type": "string"}}}}
        self.save_case()
        (self.raw / "task.md").write_bytes(b"Reconcile dose-arm summaries by lot.\n")
        self.sheet = self.raw / "dose.tsv"
        self.sheet.write_bytes(("\ufeffar\u200bm\tLot_ID\tIC50\tCRP\tcomment\r\n"
                                'treated\t001\t1000 nM\t<LOD\t"day 1\r\nvisit 2"\r\n'
                                'treated\t001\t1 µM\t<LOD\t"day 1\r\nvisit 2"\r\n'
                                "control\t002\t5.00 ± 0.30\t0.15 mg/dL\tvalid\r\n").encode())
        self.units = self.root / "units.json"
        self.units.write_bytes(json.dumps({"CRP": {"assume": "ng/mL", "target": "mg/L"},
                                           "IC50": {"assume": "nM", "target": "µM"}}).encode())
        self.links = self.root / "mapping.json"
        self.links.write_bytes(b'{"readings":{"entries":"counts.records","censored":"/states/CRP/below_lod"}}')
        self.dirs = ["--inbox", self.raw, "--publish", self.out]
        self.last = ["--key", "arm", "--batch", "Lot_ID", "--links", self.links]

    def save_case(self):
        (self.raw / "case.json").write_bytes(json.dumps(self.case, allow_nan=False).encode())

    def call(self, command, *args, ok=True):
        params = ([TOOLS / "audit_cells.py"] if command == "audit"
                  else [TOOLS / "clean_grid.py", command, "--stage", self.stage])
        process = subprocess.run([sys.executable, "-B", "-S", *params, *self.dirs, *args],
                                 capture_output=True, cwd=self.root, timeout=30)
        self.assertEqual(process.returncode == 0, ok, process.stderr)
        self.assertNotIn(b"Traceback", process.stderr)

    def prepare(self):
        self.call("profile", "--sheet", "dose.tsv", "--grain", "aggregate")
        self.call("sanitize")
        self.call("normalize", "--units", self.units)

    def test_failed_binding_retry_preserves_verified_delivery(self):
        def snapshot():
            return {path.relative_to(self.out).as_posix(): path.read_bytes()
                    for path in self.out.rglob("*") if path.is_file()}

        self.prepare()
        self.call("dedup", *self.last)
        self.call("audit")
        before = snapshot()
        self.assertIs(json.loads(before["result.json"])["all_present"], True)
        self.call("dedup", *self.last, "--link", "unexpected=counts.records", ok=False)
        self.assertEqual(snapshot(), before)
        self.call("audit")

    def test_utf16_interval_temperature_offset_and_case_sensitive_power(self):
        self.case["output_contract"] = {"grain": "string", "all_present": "boolean"}
        (self.raw / "case.json").write_bytes(json.dumps(self.case, allow_nan=False).encode("utf-16"))
        self.sheet.write_bytes(("arm\tLot_ID\t温度\t功率\n"
                                "A\t001\t37 ± 0.2 °C\t1 mW\n"
                                "B\t002\t[35,37] °C\t1 MW\n"
                                "C\t003\t50 to 20 °C\t-999\n"
                                "D\t004\t-5--3 °C\t2 mw\n").encode("utf-16"))
        specs = {"温度": {"assume": "°C", "target": "K"}, "功率": {"assume": "W", "target": "W"}}
        self.units.write_bytes(json.dumps(specs, allow_nan=False).encode("utf-16"))
        self.prepare()
        self.call("dedup", "--key", "arm", "--batch", "Lot_ID")
        self.call("audit")
        with (self.out / "accepted.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([r["Lot_ID"] for r in rows], ["001", "002", "003", "004"])
        self.assertEqual((rows[0]["温度"], rows[0]["温度__spread"]), ("310.15", "0.2"))
        self.assertEqual([r["功率"] for r in rows], ["0.001", "1000000", "", ""])
        self.assertEqual((rows[1]["温度"], rows[1]["温度__lower"], rows[1]["温度__upper"]),
                         ("", "308.15", "310.15"))
        self.assertEqual(rows[2]["温度__state"], "invalid")
        self.assertEqual(rows[3]["温度__lower"], "268.15")
        self.assertEqual(rows[3]["功率__state"], "unit_error")

    def test_commitment_flags_are_replayed_independently(self):
        self.prepare()
        path = self.out / "result.json"
        self.assertIs(json.loads(path.read_bytes())["all_present"], False)
        self.call("dedup", *self.last)
        result = json.loads(path.read_bytes())
        self.assertIs(result["all_present"], True)
        for key in ("all_present", "provenance", "uncertainty"):
            path.write_bytes(json.dumps({**result, key: False}, allow_nan=False).encode())
            self.call("audit", ok=False)

    def test_multiline_coordinates_and_reversed_quantity_order(self):
        self.prepare()
        self.call("dedup", *self.last)
        self.call("audit")
        receipt = json.loads((self.out / "result.json").read_bytes())
        self.assertTrue(receipt["contract_valid"])
        self.assertEqual(receipt["output_contract_check"]["needs_agent_mapping"], [])
        self.assertTrue(receipt["artifacts"] and receipt["sources"])
        self.assertIsInstance(receipt["warnings"], list)
        self.assertEqual({k: receipt[k] for k in receipt["output_contract_check"]["computed_fields"]}, {"case_id": 0, "status": "completed", "grain": "aggregate", "all_present": True,
                          "provenance": "lineage.json",
                          "uncertainty": "Reported spreads and intervals retain their source meaning. No imputation.",
                          "readings": {"entries": 3, "censored": 2}})
        with (self.out / "accepted.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["comment"], "day 1\r\nvisit 2")
        self.assertEqual(rows[1]["IC50__spread"], "0.00030")
        self.assertEqual(rows[1]["CRP"], "1.5")
        ledger = self.out / "coordinates.jsonl"
        data = [json.loads(line) for line in ledger.read_bytes().splitlines()]
        self.assertEqual(data[5]["representative"], ["dose.tsv", 1])
        self.assertEqual(len(data), 15)
        data[3]["value"] = "0"
        ledger.write_bytes(b"".join(json.dumps(cell, allow_nan=False).encode() + b"\n" for cell in data))
        self.call("audit", ok=False)

    def test_unit_mismatch_and_omitted_lot_must_stop_delivery(self):
        self.prepare()
        self.call("dedup", "--key", "arm", "--links", self.links, ok=False)
        self.units.write_bytes(b'{"CRP":{"assume":"mg/L","target":"nM"}}')
        self.call("normalize", "--units", self.units, ok=False)
        self.call("dedup", *self.last, ok=False)
        self.assertEqual(json.loads((self.out / "result.json").read_bytes())["status"], "partial")

    def test_type_mismatch_and_staged_rewrite(self):
        self.case["output_contract"]["properties"]["grain"] = {"type": "integer"}
        self.save_case()
        self.prepare()
        self.call("dedup", *self.last, ok=False)
        self.assertEqual(json.loads((self.out / "result.json").read_bytes())["status"], "partial")
        measured = self.stage / "measured_rows.json"
        measured.write_bytes(measured.read_bytes() + b"\n")
        self.call("dedup", *self.last, ok=False)

    def test_profile_rejects_ambiguous_headers_and_uneven_rows(self):
        for body in (b"patient,serum,serum\n001,1,2\n", b"patient,serum\n001,1,2\n",
                     "patient,serum,ser\u200bum\n001,1,2\n".encode()):
            with self.subTest(source=body):
                (self.raw / "arm.csv").write_bytes(body)
                self.call("profile", "--sheet", "arm.csv", ok=False)
        self.call("profile", "--sheet", "../dose.tsv", ok=False)
        self.call("profile", "--sheet", "dose.tsv", "--stage", self.raw / "scratch", ok=False)
        self.assertFalse((self.raw / "scratch").exists())


if __name__ == "__main__":
    unittest.main()

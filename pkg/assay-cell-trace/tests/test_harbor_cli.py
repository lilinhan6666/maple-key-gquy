import sys; sys.dont_write_bytecode = True

import csv
import json
import secrets
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]


def save(path, value):
    path.write_bytes(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())


class HarborCommands(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.gettempdir()) / f"bio_hcl_{secrets.token_hex(6)}"
        base.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, base, True)
        self.base = base.resolve()
        self.input, self.work, self.output = (self.base / name for name in ("input", "work", "output"))
        self.input.mkdir()
        self.work.mkdir()
        (self.input / "task.md").write_bytes(b"Review serum CRP by patient and lot, retaining censor limits.")
        (self.input / "serum.csv").write_bytes(
            b"patient,batch,CRP,visit\n001,A,0,03/04/2025\n002,A,<LOD,baseline\n"
            b"003,B,500 ng/mL,baseline\n003,B,0.5 mg/L,baseline\n")
        (self.input / "dictionary.tsv").write_bytes(b"code\tlabel\nP\tpatient\n")
        self.plan = self.work / "assay.json"
        self.values = self.work / "contract_values.json"
        save(self.values, {"reviewed_endpoint": "serum CRP"})
        self.options = {"table": "/input/serum.csv", "subject_id": "patient", "batch": "batch",
                        "notes": "Keep qualifiers", "comments": ["reviewed"], "case_id": "ignored",
                        "measurements": {"CRP": {"input_unit": "ng/mL", "target_unit": "mg/L", "lod": "2",
                                                  "description": "Serum measurement"}}}

    def manifest(self, contract):
        save(self.input / "case.json", {"case_id": "CRP-24", "output_contract": contract})

    def invoke(self, script, *args, long_names=False):
        roots = (["--inbox", self.input, "--stage", self.work, "--publish", self.output]
                 if long_names else ["--input", self.input, "--work", self.work, "--output", self.output])
        command = [sys.executable, "-B", TOOLS / script, *roots, *args]
        result = subprocess.run(command, cwd=self.base, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, (command, result.stdout, result.stderr))

    def receipt(self):
        return json.loads((self.output / "result.json").read_bytes())

    def test_every_guide_command_with_conditional_mapping(self):
        self.manifest({"kept": "integer", "warnings": "array",
                       "reviewed_endpoint": {"type": "string", "required": True}})
        guide = (TOOLS / "SKILL.md").read_text(encoding="utf-8")
        plan = json.loads(guide.split("```json\n", 1)[1].split("\n```", 1)[0])
        snippets = [shlex.split(line) for line in guide.splitlines() if line.startswith("python3 ")]
        self.assertEqual([parts[3] for parts in snippets], ["inspect", "build", "--finalize-values", "verify"])
        for python, switch, script, *args in snippets:
            self.assertEqual((python, switch), ("python3", "-B"))
            self.invoke(script.removeprefix("$TOOLBOX/"),
                        *(token.replace("/app/work", str(self.work)) for token in args))
            if args[0] == "inspect":
                starter = json.loads((self.work / "assay.starter.json").read_bytes())
                self.assertEqual(starter["sheets"], ["serum.csv"])
                self.assertEqual(starter["columns_by_sheet"]["serum.csv"], ["patient", "batch", "CRP", "visit"])
                self.assertEqual((starter["identity"], starter["batches"]), (["patient"], ["batch"]))
                save(self.plan, plan)
            elif args[0] == "build":
                self.assertEqual(self.receipt()["output_contract_check"]["needs_agent_mapping"], ["reviewed_endpoint"])
        final = self.receipt()
        self.assertEqual((final["kept"], final["status"]), (3, "completed"))
        self.assertTrue(final["contract_valid"])
        self.assertEqual(final["warnings"][0]["code"], "AMBIGUOUS_DATE")

    def test_rebuild_from_changed_plan_and_all_entry_points(self):
        self.manifest({"type": "object", "properties": {"counts": {"type": "object"},
                       "reviewed_endpoint": {"type": "string"}}, "required": ["counts", "reviewed_endpoint"]})
        file = self.work / "reviewed plan.json"
        save(file, self.options)
        common = ["--plan", file, "--finalize-values", self.values]
        self.invoke("clean_grid.py", "build", *common, long_names=True)
        self.assertEqual(self.receipt()["counts"]["duplicates"], 1)
        self.invoke("clean_grid.py", *common, "verify")
        self.invoke("audit_cells.py", "verify", *common)
        self.invoke("reproduce.py", *common)
        self.invoke(self.output / "reproduce.py", "verify", *common)
        self.options["dedup_policy"] = "hold"
        save(file, self.options)
        self.invoke("reproduce.py", "build", *common)
        self.invoke("audit_cells.py", "--plan", file)
        final = self.receipt()
        self.assertEqual((final["case_id"], final["counts"]["conflicts"]), ("CRP-24", 2))
        self.assertEqual(final["status"], "completed")
        self.invoke("clean_grid.py", "build", *common)
        self.assertEqual(self.receipt(), final)

    def test_custom_filenames_and_restricted_replay(self):
        save(self.plan, self.options)
        self.manifest({"accepted": "tables/clinical.csv", "report": "qc/summary.md",
                       "allowed_files": ["result.json", "tables/clinical.csv", "qc/summary.md"]})
        self.invoke("clean_grid.py", "--plan", self.plan)
        self.invoke("clean_grid.py", "verify")
        final = self.receipt()
        self.assertEqual(final["accepted"], "tables/clinical.csv")
        self.assertEqual(final["report"], "qc/summary.md")
        self.assertEqual(final["provenance"], "stage/evidence/lineage.json")
        self.assertTrue((self.output / final["report"]).read_bytes().startswith(b"# Assay"))
        with (self.output / final["accepted"]).open(encoding="utf-8", newline="") as stream:
            self.assertEqual([row["CRP"] for row in csv.DictReader(stream)], ["0.000", "", "0.500"])
        self.invoke("clean_grid.py", "build")
        self.assertEqual(self.receipt(), final)
        self.invoke("audit_cells.py")


if __name__ == "__main__":
    unittest.main()

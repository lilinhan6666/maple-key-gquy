import sys; sys.dont_write_bytecode = True

"""Run the published quickstart with the three Harbor mounts redirected to a temporary study."""
import json
import re
import runpy
import shlex
import sqlite3
import subprocess
import unittest
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
Scratch = runpy.run_path(str(ROOT/"_scratch.py"))["Scratch"]


def save(path, obj):
    path.write_text(json.dumps(obj, allow_nan=False), encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


class Quickstart(unittest.TestCase):
    def setUp(self):
        temp = Scratch()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.inbox, self.work, self.out = (self.base/name for name in ("input", "work area", "output"))
        self.inbox.mkdir()
        (self.inbox/"task.md").write_text("Compare paired serum measurements and dose response.", encoding="utf-8")
        (self.inbox/"serum.csv").write_bytes(
            b"patient,before_mg_L,after_mg_L,dose_mg\n"
            b"001,4.0,3.9,5\n002,5.2,4.6,10\n003,7.1,6.3,15\n004,3.8,3.9,5\n"
            b"005,5.5,4.4,20\n006,6.7,5.2,25\n007,5.1,,10\n001,4.0,3.9,5\n")
        self.receipt = self.out/"result.json"
        self.plan = self.work/"analysis.json"
        self.values = self.work/"contract_values.json"
        self.flags = ["--input", self.inbox, "--work", self.work, "--output", self.out]

    def cli(self, *args):
        proc = subprocess.run([sys.executable, "-B", *args], cwd=self.base, capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, 0, (args, proc.stdout, proc.stderr))

    def test_documented_commands_updated_plan_and_remapping(self):
        contract = {"type": "object", "required": ["pairs", "association_r", "report", "endpoint_label"],
                    "properties": {"pairs": {"type": "integer"}, "association_r": {"type": "number"},
                                   "report": {"type": "file", "value": "custom/analysis.md"},
                                   "endpoint_label": {"type": "string"}, "optional_comment": {"type": "string"}},
                    "required_files": ["custom/analysis.md"]}
        save(self.inbox/"case.json", {"case_id": "trial-17", "output_contract": contract})
        original = {p.name: p.read_bytes() for p in self.inbox.iterdir()}
        guide = (ROOT/"SKILL.md").read_text(encoding="utf-8")
        steps = re.findall(r"^python3 -B (.+)$", guide, re.M)
        self.assertEqual(len(steps), 5)
        for row in steps:
            script, *args = shlex.split(row)
            args = [part.replace("/app/work", str(self.work)) for part in args]
            flags = self.flags if "--stage" not in args else ["--input", self.inbox, "--output", self.out]
            self.cli(ROOT/Path(script).name, *args, *flags)
            if "inspect" in args:
                starter = read(self.work/"analysis.starter.json")
                self.assertEqual(starter["trial_table"], "serum.csv")
                self.assertEqual(starter["subject"], "patient")
                self.assertIn("dose_mg", starter["available_columns"]["serum.csv"])
                plan = json.loads(re.search(r"```json\n(.+?)\n```", guide, re.S).group(1))
                save(self.plan, plan)
            if "build" in args:
                self.assertEqual(read(self.receipt)["output_contract_check"]["needs_agent_mapping"], ["endpoint_label"])
                save(self.values, {"endpoint_label": "Serum CRP"})
        result = read(self.receipt)
        self.assertEqual(result["pairs"], 6)
        self.assertEqual(result["report"], "custom/analysis.md")
        self.assertTrue((self.out/result["report"]).is_file())
        self.assertEqual(result["status"], "completed")
        self.assertTrue(any("Duplicate" in v for v in result["warnings"]))
        plan = read(self.plan)
        plan["file"] = "/input/" + plan.pop("trial_table")
        plan["subject_id"] = plan.pop("subject")
        plan.update(case_id="ignored", notes="Revised family", comments=["Protocol confirmed"])
        plan["analyses"][1].update(method="spearman", description="Rank sensitivity")
        save(self.plan, plan)
        (self.work/"analysis_state.json").write_bytes(b"stale")
        for path in (self.work/"checkpoints").glob("*.json"):
            path.write_bytes(b"stale")
        mapping = ["--finalize-values", self.values]
        self.cli(ROOT/"infer.py", *self.flags, "--plan", self.plan, "build", *mapping)
        revised = read(self.receipt)
        self.assertEqual(revised["case_id"], "trial-17")
        self.assertTrue(revised["contract_valid"])
        self.assertNotEqual(revised["association_r"], result["association_r"])
        self.cli(ROOT/"infer.py", "deliver", *mapping, *self.flags)
        self.cli(ROOT/"infer.py", "verify", *mapping, *self.flags)
        self.cli(ROOT/"recompute_check.py", *self.flags, *mapping)
        self.cli(self.out/"reproduce.py", "verify", *self.flags, "--plan", self.plan)
        self.assertEqual(read(self.receipt), revised)
        self.assertEqual({p.name: p.read_bytes() for p in self.inbox.iterdir()}, original)

    def test_sqlite_headers_and_standalone_paths(self):
        with closing(sqlite3.connect(self.inbox/"specimens.db")) as db:
            db.execute('CREATE TABLE "Screen 1" (subject_id TEXT, value REAL)')
        save(self.inbox/"case.json", {"case_id": 42, "output_contract": {"report": "team.md"}})
        self.cli(ROOT/"infer.py", "inspect", *self.flags)
        columns = read(self.work/"analysis.starter.json")["available_columns"]
        self.assertEqual(columns["specimens.db::Screen 1"], ["subject_id", "value"])
        save(self.plan, {"data": "serum.csv", "id": "patient", "notes": "Wide format", "analyses": [
            {"id": "change", "method": "paired_t", "before": "before_mg_L", "after": "after_mg_L"}]})
        self.cli(ROOT/"infer.py", "--plan", self.plan, *self.flags)
        self.assertEqual(read(self.receipt)["report"], "team.md")
        self.assertTrue((self.out/"team.md").is_file())
        self.cli(ROOT/"recompute_check.py", "verify", *self.flags)


if __name__ == "__main__":
    unittest.main()

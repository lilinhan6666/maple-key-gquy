import sys; sys.dont_write_bytecode = True

"""Keep the source manifest immutable through planning, independent audit and replay."""
import json
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch


PACKAGE = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", list(sys.path)):
    CLINICAL = runpy.run_path(str(PACKAGE / "checks_bio" / "guard_probes.py"))


class ReadOnlyStudy(unittest.TestCase):
    def setUp(self):
        scratch = CLINICAL["Scratch"]()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.inbox, self.work, self.output = (self.base / name for name in ("input", "work", "output"))
        self.work.mkdir()
        plan = CLINICAL["study"](self.base, self.inbox, self.work)
        self.manifest = {key: plan.pop(key) for key in ("case_id", "output_contract")}
        self.manifest["quantities"] = {"CRP": {"assume": plan["quantities"]["CRP"].pop("assume")}}
        CLINICAL["save"](self.inbox / "case.json", self.manifest)
        self.original = CLINICAL["snapshot"](self.inbox)
        for path in (*self.inbox.iterdir(), self.inbox):
            self.addCleanup(path.chmod, path.stat().st_mode)
            path.chmod(0o555 if path.is_dir() else 0o444)
        self.plan = dict(plan, case_id="Incorrect-study", output_contract={"fabricated_finding": "number"})

    def invoke(self, script, *args, work=None, output=None, expected=0):
        cmd = [sys.executable, "-B", script, *args, "--input", self.inbox,
               "--work", work or self.work, "--output", output or self.output]
        result = subprocess.run(cmd, cwd=self.base, timeout=90, capture_output=True)
        self.assertEqual(result.returncode, expected, (cmd, result.stdout, result.stderr))
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(CLINICAL["snapshot"](self.inbox), self.original)

    def test_read_only_planning_and_independent_replay(self):
        producer, auditor = (PACKAGE / CLINICAL[role] for role in ("PRODUCER", "AUDITOR"))
        self.invoke(producer, "inspect")
        self.assertTrue((self.work / "assay.starter.json").is_file())
        self.assertTrue((self.work / "assay_digest.md").is_file())
        named, fallback = self.work / "assay.json", self.work / "plan.json"
        CLINICAL["save"](named, self.plan)
        fallback.write_bytes(b"[]")
        for action in CLINICAL["STEPS"]:
            self.invoke(producer, *action)
        self.invoke(auditor)
        result = json.loads((self.output / "result.json").read_bytes())
        self.assertEqual(result["case_id"], self.manifest["case_id"])
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], [])
        self.assertNotIn("fabricated_finding", result)
        self.assertEqual({entry["path"]: entry["sha256"] for entry in result["sources"]}, self.original)
        self.assertEqual(result["counts"]["records"], 4)
        self.assertIn(b"0.5", (self.output / "accepted.csv").read_bytes())

        named.replace(fallback)
        self.invoke(auditor)
        chosen = self.work / "approved protocol.json"
        fallback.replace(chosen)
        named.write_bytes(b"[]")
        fallback.write_bytes(b"[]")
        self.invoke(auditor, expected=2)
        self.invoke(auditor, "--plan", chosen)
        self.assertEqual(CLINICAL["load"](chosen), self.plan)

        rebuilt = self.base / "rebuilt"
        self.invoke(self.output / "reproduce.py", work=self.base / "fresh work", output=rebuilt)
        self.assertEqual(CLINICAL["snapshot"](rebuilt), CLINICAL["snapshot"](self.output))


if __name__ == "__main__":
    unittest.main()

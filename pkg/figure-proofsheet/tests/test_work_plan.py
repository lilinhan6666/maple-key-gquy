import sys; sys.dont_write_bytecode = True

"""Select a serum panel after intake without modifying a mounted case."""
import json
import os
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", list(sys.path)):
    FIXTURE = runpy.run_path(str(ROOT/"checks_bio"/"guard_probes.py"))


class WorkPlan(unittest.TestCase):
    def setUp(self):
        scratch = FIXTURE["Scratch"]()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.inbox, self.stage, self.out = (self.base/name for name in ("input", "work", "output"))
        self.stage.mkdir()
        case = FIXTURE["study"](self.base, self.inbox, self.stage)
        case.pop("allow_text_only", None)
        self.identity = {key: case.pop(key) for key in ("case_id", "output_contract")}
        self.identity["output_contract"].update(all_verified="boolean", verified_count="integer",
                                                total_labels="integer", visual_verified="boolean")
        FIXTURE["save"](self.inbox/"case.json", self.identity)
        self.plan = dict(case, case_id="other", output_contract={"unapproved": "integer"})
        self.before = FIXTURE["snapshot"](self.inbox)
        for path in [*self.inbox.rglob("*"), self.inbox]:
            self.addCleanup(path.chmod, path.stat().st_mode)
            path.chmod(0o555 if path.is_dir() else 0o444)

    def call(self, *args, audit=False, code=0):
        script = ROOT/("audit_labels.py" if audit else "proof.py")
        cmd = [sys.executable, "-B", script, *args, "--input="+str(self.inbox),
               "--work", self.stage, "--output", self.out]
        run = subprocess.run(cmd, cwd=self.base, env=dict(os.environ, PATH=""), timeout=35, capture_output=True)
        self.assertEqual(run.returncode, code, (run.stdout, run.stderr))
        self.assertNotIn(b"Traceback", run.stderr)
        self.assertEqual(self.before, FIXTURE["snapshot"](self.inbox))

    def test_choose_artwork_after_intake_and_verify_frozen_plan(self):
        self.call("inspect")
        self.assertEqual(FIXTURE["load"](self.stage/"figure.starter.json")["artwork"], "panel.png")
        named, generic = self.stage/"figure.json", self.stage/"plan.json"
        FIXTURE["save"](named, self.plan)
        generic.write_bytes(b"[]")
        for step in ("plan-ledger", "prompt-compile", "finalize"):
            self.call(step)
        self.call(audit=True)
        result = FIXTURE["load"](self.out/"result.json")
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["case_id"], self.identity["case_id"])
        self.assertNotIn("unapproved", result)
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], [])
        self.assertEqual({s["path"]: s["sha256"] for s in result["sources"]}, self.before)
        self.assertEqual(set(FIXTURE["snapshot"](self.out)), {"figure.png", "result.json", "labels_check.json"})
        for name in ("result.json", "labels_check.json"):
            data = FIXTURE["load"](self.out/name)
            self.assertFalse(data["all_verified"])
            self.assertEqual((data["verified_count"], data["total_labels"]), (0, 1))
            self.assertFalse(data["visual_verified"])
            self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", json.dumps(data))
        label = FIXTURE["load"](self.out/"labels_check.json")["labels"][0]
        self.assertEqual((label["status"], label["actual_text"]), ("failed", None))
        self.assertEqual(label["actual_text_source"], "unobserved")
        named.replace(generic)
        self.call(audit=True)
        approved = self.stage/"approved label map.json"
        generic.rename(approved)
        FIXTURE["save"](named, dict(self.plan, language="zh"))
        self.call(audit=True, code=2)
        self.call("--plan="+str(approved), audit=True)
        values = self.stage/"annotations.json"
        FIXTURE["save"](values, {"endpoint": "Serum marker"})
        before = FIXTURE["snapshot"](self.out)
        self.call("--finalize-values", values, code=2)
        self.assertEqual(before, FIXTURE["snapshot"](self.out))
        self.call("--finalize-values", values, "--plan", approved)
        self.call("--plan", approved, audit=True)
        mapped = FIXTURE["load"](self.out/"result.json")
        self.assertEqual(mapped["endpoint"], "Serum marker")
        self.assertEqual(mapped["status"], "needs_review")
        FIXTURE["save"](values, {"visual_verified": True, "all_verified": True, "blocking_defects": []})
        self.call("--finalize-values", values, "--plan", approved, code=2)
        self.assertEqual(mapped, FIXTURE["load"](self.out/"result.json"))

    def test_reject_ambiguous_options_and_duplicate_plan_keys(self):
        self.call("inspect")
        self.call("inspect", "--stage", self.stage, code=2)
        path = self.stage/"figure.json"
        path.write_bytes(b'{"language":"en","language":"zh"}')
        self.call("plan-ledger", code=2)
        self.call("plan-ledger", "--plan", self.stage/"missing.json", code=2)
        self.assertFalse((self.out/"figure.png").exists())


if __name__ == "__main__":
    unittest.main()

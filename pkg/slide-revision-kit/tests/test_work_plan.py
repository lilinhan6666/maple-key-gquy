import sys; sys.dont_write_bytecode = True

"""Replay a serum presentation from a sealed case and a separate work plan."""
import hashlib
import json
import runpy
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STUDY = runpy.run_path(str(ROOT/"checks_bio"/"guard_probes.py"))
STEM = "revision"
CLI = runpy.run_path(str(Path(__file__).with_name("_revision_cli.py")))
LOCAL = CLI["command"]


class ReadOnlyPlan(unittest.TestCase):
    def setUp(self):
        scratch = CLI["Scratch"]()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.source, self.work, self.out = (self.base/name for name in ("input", "work", "output"))
        self.work.mkdir()
        case = STUDY["study"](self.base, self.source, self.work)
        self.sealed = {key: case.pop(key) for key in ("case_id", "output_contract")}
        STUDY["save"](self.source/"case.json", self.sealed)
        self.plan = dict(case, filename="serum-assay.pptx")
        self.inventory = STUDY["snapshot"](self.source)
        for item in [*self.source.rglob("*"), self.source]:
            self.addCleanup(item.chmod, item.stat().st_mode)
            item.chmod(0o555 if item.is_dir() else 0o444)
        self.locations = ["--input", self.source, "--work", self.work, "--output", self.out]

    def cli(self, *arguments, fresh=False):
        if fresh:
            proc = subprocess.run([sys.executable, "-B", *arguments], cwd=self.base, timeout=45,
                                  env=CLI["environment"](self.base), capture_output=True)
        else:
            proc = LOCAL(self.base, arguments)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        self.assertNotIn(b"Traceback", proc.stderr)

    def check_receipt(self, folder):
        record = STUDY["load"](folder/"result.json")
        self.assertEqual(record["case_id"], self.sealed["case_id"])
        self.assertEqual(record["status"], "completed")
        self.assertTrue(record["contract_valid"])
        self.assertEqual(record["deck"], self.plan["filename"])
        self.assertFalse(record["output_contract_check"]["needs_agent_mapping"])
        self.assertNotIn("forged", record)
        evidence = STUDY["load"](folder/"evidence_map.json")
        self.assertEqual(evidence["source_hashes"], self.inventory)
        canonical = json.dumps(self.plan, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        self.assertEqual(evidence["plan_sha256"], hashlib.sha256(canonical.encode()).hexdigest())
        self.assertEqual(evidence["rounds"], self.plan["revisions"])
        self.assertEqual(STUDY["load"](folder/"replay"/"plan.json"), self.plan)
        self.assertIn('--plan "$here/replay/plan.json"', (folder/"reproduce.sh").read_text(encoding="utf-8"))

    def test_staged_plan_is_bound_to_the_original_case_and_survives_replay(self):
        producer = ROOT/STUDY["PRODUCER"]
        auditor = ROOT/STUDY["AUDITOR"]
        self.cli(producer, "inspect", *self.locations)
        self.assertTrue((self.work/(STEM+".starter.json")).is_file())
        self.assertTrue((self.work/(STEM+"_digest.md")).is_file())
        staged, fallback = self.work/(STEM+".json"), self.work/"plan.json"
        STUDY["save"](fallback, {"filename": "unselected.pptx"})
        STUDY["save"](staged, dict(self.plan, case_id="forged", output_contract={"forged": "integer"}))
        self.cli(producer, "build", *self.locations)
        self.cli(producer, "verify", *self.locations)
        self.check_receipt(self.out)
        # The same effective plan must verify under both an explicit path and the generic fallback.
        custom = self.base/"approved.json"
        staged.rename(custom)
        self.cli("-S", auditor, "--plan", custom, *self.locations, fresh=True)
        custom.replace(fallback)
        self.cli(auditor, *self.locations)
        fallback.unlink()
        rebuilt = self.base/"rebuilt"
        # These fresh interpreters share only the reviewed inputs. Each owns a separate
        # workspace and release. The second uses the shell launcher's exact arguments.
        replay, assembled = self.out/"replay", self.base/"assembled"
        with ThreadPoolExecutor(max_workers=2) as pool:
            standalone = pool.submit(self.cli, self.out/"reproduce.py", "--input", self.source,
                                     "--work", self.base/"restaged", "--output", rebuilt, fresh=True)
            shell = pool.submit(self.cli, "-S", replay/"revise.py", "rebuild", "--inbox", self.source,
                                "--stage", self.base/"round-work", "--publish", assembled,
                                "--rounds", replay/"rounds.json", "--plan", replay/"plan.json", fresh=True)
            standalone.result()
            shell.result()
        self.check_receipt(rebuilt)
        self.check_receipt(assembled)
        self.assertEqual(STUDY["snapshot"](self.source), self.inventory)


if __name__ == "__main__":
    unittest.main()

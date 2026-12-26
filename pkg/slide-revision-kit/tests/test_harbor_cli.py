import sys; sys.dont_write_bytecode = True

"""Exercise the published command lines with isolated roots and a restricted release."""
import json
import os
import re
import runpy
import shlex
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
GUARD = runpy.run_path(str(ROOT/"checks_bio"/"guard_probes.py"))
CLI = runpy.run_path(str(Path(__file__).with_name("_revision_cli.py")))
ENTRY = ROOT/GUARD["PRODUCER"]
AUDIT = ROOT/GUARD["AUDITOR"]


class HarborWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = CLI["Scratch"]()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.inbox, self.work, self.out = [self.base/n for n in ("input", "work", "output")]
        self.work.mkdir()
        self.plan = self.work/"revision.json"
        self.values = self.work/"contract_values.json"
        case = GUARD["study"](self.base, self.inbox, self.work)
        self.source = case.pop("source_deck")
        self.identity = case.pop("case_id")
        case.pop("output_contract")
        case.pop("deck_links", None)
        self.options = dict(case, input_deck="/input/"+self.source, notes="Reviewed",
                            comments=["Preserve treatment order"], case_id="ignored")
        self.options["edits"] = self.options.pop("revisions")[0]
        self.options["edits"][0]["description"] = "Approved wording"
        self.roots = ["--input", self.inbox, "--work", self.work, "--output", self.out]
        GUARD["save"](self.values, {"reviewed_endpoint": "Serum measurements checked"})

    def call(self, *argv):
        process = subprocess.run([sys.executable, "-B", *argv], env=CLI["environment"](self.base),
                                 capture_output=True, cwd=self.base, timeout=60)
        self.assertEqual(process.returncode, 0, (argv, process.stdout, process.stderr))

    def test_documented_commands_then_finalization_with_a_closed_file_policy(self):
        target = "z-drop/clinical review.pptx"
        spec = {"type": "object", "required": ["pptx", "slide_total", "reviewed_endpoint"],
                "properties": {"pptx": {"type": "string", "const": target},
                               "slide_total": {"type": "integer"}, "pdf_path": {"type": "path"},
                               "reviewed_endpoint": {"type": "string"}},
                "required_files": [target], "allowed_files": [target, "result.json"]}
        GUARD["save"](self.inbox/"case.json", {"case_id": self.identity, "output_contract": spec})
        before = GUARD["snapshot"](self.inbox)
        lines = re.findall(r"^python3 -B .+$", (ROOT/"SKILL.md").read_text(encoding="utf-8"), re.M)
        self.assertEqual(len(lines), 3)
        for line in lines:
            program, action = shlex.split(line)[2:]
            self.assertEqual(program, "$TOOLBOX/"+ENTRY.name)
            self.call(ROOT/Path(program).name, action, *self.roots)
            if action == "inspect":
                starter = GUARD["load"](self.work/"revision.starter.json")
                self.assertEqual(starter["source_deck"], self.source)
                self.assertIn("Serum", starter["source_slides"][0]["title"])
                GUARD["save"](self.plan, self.options)
            elif action == "build":
                pending = GUARD["load"](self.out/"result.json")
                self.assertEqual(pending["output_contract_check"]["needs_agent_mapping"], ["reviewed_endpoint"])
                self.call(ENTRY, "--finalize-values", self.values, *self.roots)
        result = GUARD["load"](self.out/"result.json")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["pptx"], target)
        self.assertEqual(result["slide_total"], 3)
        self.assertTrue(any("LibreOffice" in w for w in result["warnings"]))
        self.assertEqual(set(GUARD["snapshot"](self.out)), {target, "result.json"})
        self.call(AUDIT, "--plan", self.plan, "verify", "--finalize-values", self.values, *self.roots)
        self.assertEqual(GUARD["snapshot"](self.inbox), before)

    def test_plan_edits_refresh_the_deck_and_its_replay(self):
        GUARD["save"](self.inbox/"case.json", {"case_id": self.identity, "output_contract": {
            "deck": "path", "reviewed_endpoint": {"type": "string", "required": True},
            "approved": {"type": "boolean", "value": True}}})
        self.options["pptx"] = self.options.pop("input_deck")
        GUARD["save"](self.plan, dict(self.options, filename="old.pptx"))
        self.call(ENTRY, "--plan", self.plan, "build", "--finalize-values", self.values, *self.roots)
        self.assertTrue((self.out/"old.pptx").is_file())
        self.options["source"] = self.options.pop("pptx")
        GUARD["save"](self.plan, dict(self.options, filename="new.pptx"))
        self.call(ENTRY, "inspect", *self.roots)
        self.assertEqual(GUARD["load"](self.out/"result.json")["status"], "completed")
        self.call(ENTRY, "--plan", self.plan, *self.roots)
        self.call(ENTRY, "verify", "--finalize-values", self.values, *self.roots)
        self.assertFalse((self.out/"old.pptx").exists())
        self.assertTrue(GUARD["load"](self.out/"result.json")["approved"])
        self.call(self.out/"reproduce.py", "verify", "--plan", self.plan,
                  "--inbox", self.inbox, "--stage", self.work, "--publish", self.out)
        self.assertTrue((self.out/"new.pptx").is_file())

    def test_flat_artifact_contract_and_idempotent_rebuild(self):
        spec = {"final_pptx": "z-report.pptx", "evidence": "review/assay.json",
                "reviewed_endpoint": "string"}
        GUARD["save"](self.inbox/"case.json", {"case_id": self.identity, "output_contract": spec})
        GUARD["save"](self.plan, self.options)
        self.call(ENTRY, "--finalize-values", self.values, "build", *self.roots)
        self.call(ENTRY, "build", *self.roots)
        self.call(AUDIT, *self.roots)
        receipt = GUARD["load"](self.out/"result.json")
        self.assertEqual(receipt["final_pptx"], "z-report.pptx")
        self.assertEqual(receipt["evidence"], "review/assay.json")
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual((self.out/"review/assay.json").read_bytes(), (self.out/"evidence_map.json").read_bytes())
        self.assertTrue((self.out/"z-report.pptx").is_file())

    def test_converter_timeout_is_a_warning_without_required_render(self):
        render = runpy.run_path(str(ROOT/"_record.py"))["render_review"]
        with patch.dict(os.environ, {"SOFFICE_TIMEOUT": "invalid"}), patch("shutil.which", return_value="soffice"), \
                patch("subprocess.run", side_effect=subprocess.TimeoutExpired("soffice", 90)) as convert, \
                patch.dict(sys.modules, {"pymupdf": object()}):
            result = render((self.inbox/self.source).read_bytes(), self.work, 3)
        self.assertEqual(convert.call_args.kwargs["timeout"], 90)
        self.assertEqual(result["mode"], "xml-only")
        self.assertIn("timed out", result["reason"])


if __name__ == "__main__":
    unittest.main()

import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).with_name("_revision_cli.py")))["Scratch"]

import hashlib
import json
import unittest
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]
run_cli = _loader.run_path(str(Path(__file__).with_name("_revision_cli.py")))["command"]


def snapshot(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


class SerumReleaseIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.verified = {}

    def setUp(self):
        temp = Scratch(prefix="CRP release ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inbox, self.stage, self.out = (self.root/name for name in ("evidence", "edits", "delivery"))
        self.inbox.mkdir()
        self.case = {
            "case_id": "CRP-MONTH-032",
            "compose": [{"heading": "Serum CRP by arm", "points": ["Paired plasma and serum samples"]},
                        {"heading": "CRP fell in the active arm", "points": ["Median change was -1.2 mg/L."]}],
            "revisions": [[{"op": "text", "slide": 2, "old": "CRP fell", "new": "CRP declined"}]],
            "output_contract": {"deck": "string", "slide_count": "integer", "render_mode": "string"}
        }
        (self.inbox/"task.md").write_bytes(b"Clarify the serum CRP finding and retain the signed change.\n")

    def command(self, action, *options, ok=True, stdlib=False):
        args = [TOOLS/"revise.py", action, "--stage", self.stage, *options]
        if action == "audit":
            args = [TOOLS/"audit_revisions.py"]
        result = run_cli(self.root, [*args, "--inbox", self.inbox, "--publish", self.out], stdlib=stdlib)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(result.returncode == 0, ok, (action, result.stdout, result.stderr))

    def release(self, *, stdlib=False):
        (self.inbox/"case.json").write_bytes(json.dumps(self.case, allow_nan=False).encode("utf-8"))
        key = (stdlib, (self.inbox/"case.json").read_bytes())
        if key not in self.verified:
            # The combined command executes inspection, all rounds, comparison and packaging.
            # Exercise the whole workflow in a site-free interpreter, then audit in another.
            for action in (("build",) if stdlib else ("inspect", "patch", "pack-repro")):
                self.command(action, stdlib=stdlib)
        else:
            for folder, files in zip((self.stage, self.out), self.verified[key]):
                for rel, data in files.items():
                    target = folder/rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
        self.command("audit", stdlib=stdlib)
        if key not in self.verified:
            self.verified[key] = (snapshot(self.stage), snapshot(self.out))
        result = json.loads((self.out/"result.json").read_bytes())
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["case_id"], self.case["case_id"])
        self.assertEqual(result["slide_count"], 2)
        return result

    def test_xml_review_identifies_the_deck_without_optional_packages(self):
        result = self.release(stdlib=True)
        actual = hashlib.sha256((self.out/result["deck"]).read_bytes()).hexdigest()
        review = json.loads((self.out/"content_map.json").read_bytes())["visual_review"]
        self.assertEqual(review["mode"], "xml-only")
        self.assertEqual(review["deck_sha256"], actual)
        self.assertEqual(result["render_mode"], "xml-only")

    def test_changed_review_digest_fails_even_when_mode_is_not_requested(self):
        del self.case["output_contract"]["render_mode"]
        self.release()
        index = self.out/"content_map.json"
        record = json.loads(index.read_bytes())
        record["visual_review"]["deck_sha256"] = "0"*64
        index.write_bytes(json.dumps(record, allow_nan=False).encode())
        self.command("audit", ok=False)

    def test_replay_source_must_match_even_when_modified_code_compiles(self):
        self.release()
        script = self.out/"replay"/"revise.py"
        modified = script.read_bytes()+b'\nEXTRA_ASSAY = "unapproved"\n'
        compile(modified, script.name, "exec")
        script.write_bytes(modified)
        self.command("audit", ok=False)

    def test_unknown_draft_in_output_is_rejected(self):
        self.release()
        (self.out/"serum-draft.txt").write_bytes(b"Unverified arm comparison\n")
        self.command("audit", ok=False)

    def test_failed_repack_retains_the_previous_verified_delivery_byte_for_byte(self):
        self.release()
        submitted, released = snapshot(self.inbox), snapshot(self.out)
        self.command("pack-repro", "--link", "deck=missing_assay_artifact", ok=False)
        self.assertEqual(snapshot(self.inbox), submitted)
        self.assertEqual(snapshot(self.out), released)
        self.command("audit")


if __name__ == "__main__":
    unittest.main()

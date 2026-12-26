import sys; sys.dont_write_bytecode = True

"""Offline desk review of a synthetic serum study, replay and evidence tampering."""
import hashlib
import json
import runpy
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROBE = runpy.run_path(str(ROOT/"checks_bio"/"guard_probes.py"))
CLI = runpy.run_path(str(Path(__file__).with_name("_revision_cli.py")))
ENTRY = ROOT/"revise.py"


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_bytes(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())


class PresentationEvidence(unittest.TestCase):
    def setUp(self):
        store = CLI["Scratch"]()
        self.addCleanup(store.cleanup)
        self.base = Path(store.name)
        self.inbox, self.stage, self.out = (self.base/name for name in ("input", "work", "report"))
        self.stage.mkdir()
        self.case = PROBE["study"](self.base, self.inbox, self.stage)
        self.case["output_contract"].update(evidence_map="path", reproduce="path",
                                            biomarker_review={"type": "string", "required": True})
        save(self.inbox/"case.json", self.case)
        self.values = self.base/"readings.json"
        save(self.values, {"biomarker_review": "Serum marker values checked against the supplied record"})

    def cli(self, action, *flags, ok=True, replay=False):
        program = self.out/"reproduce.py" if replay else ENTRY
        work, out = (self.base/"restaged", self.base/"rebuilt") if replay else (self.stage, self.out)
        commands = [] if replay else [action]
        args = [program, *commands, *flags, "--inbox", self.inbox, "--stage", work, "--publish", out]
        if replay:
            proc = subprocess.run([sys.executable, "-B", *args], cwd=self.base, timeout=60,
                                  env=CLI["environment"](self.base), capture_output=True)
        else:
            proc = CLI["command"](self.base, args)
        self.assertEqual(proc.returncode, 0 if ok else 2, (proc.stdout, proc.stderr))
        self.assertNotIn(b"Traceback", proc.stderr)

    def release(self):
        self.cli("inspect")
        self.cli("build")
        pending = read(self.out/"result.json")
        self.assertEqual(pending["status"], "partial")
        self.assertEqual(pending["output_contract_check"]["needs_agent_mapping"], ["biomarker_review"])
        self.cli("verify", "--finalize-values", self.values)
        result = read(self.out/"result.json")
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["evidence_map"], "evidence_map.json")
        self.assertEqual(result["reproduce"], "reproduce.py")
        self.assertTrue(result["warnings"])
        return result

    def test_three_steps_rebuild_and_independent_evidence_map(self):
        before = PROBE["snapshot"](self.inbox)
        receipt = self.release()
        mapping = read(self.out/"evidence_map.json")
        self.assertEqual(mapping["source_hashes"], before)
        self.assertEqual(mapping["deck_sha256"], hashlib.sha256((self.out/mapping["deck"]).read_bytes()).hexdigest())
        self.assertEqual([s["slide"] for s in mapping["slides"]], list(range(1, mapping["slide_count"]+1)))
        measured = [r["wcag"]["minimum_ratio"] for r in mapping["slides"] if r["wcag"]["checked"]]
        self.assertTrue(measured and min(measured) >= 4.5)
        self.cli(None, "--finalize-values", self.values, replay=True)
        reproduced = read(self.base/"rebuilt"/"evidence_map.json")
        self.assertEqual(reproduced["source_hashes"], before)
        self.assertEqual(reproduced["slide_count"], mapping["slide_count"])
        self.assertEqual(PROBE["snapshot"](self.inbox), before)
        # Rehash a forged sidecar. Recomputing the inventory alone cannot establish provenance.
        mapping["slides"][0]["slide_sha256"] = "a"*64
        changed = self.out/"evidence_map.json"
        save(changed, mapping)
        attachment = next(i for i in receipt["artifacts"] if i["path"] == changed.name)
        attachment.update(bytes=changed.stat().st_size, sha256=hashlib.sha256(changed.read_bytes()).hexdigest())
        save(self.out/"result.json", receipt)
        self.cli("verify", ok=False)


class ContrastGuard(unittest.TestCase):
    def test_wcag_and_transparent_native_cells(self):
        from xml.etree import ElementTree as ET
        tools = runpy.run_path(str(ROOT/"_contrast.py"))
        ratio, inspect = tools["contrast_ratio"], tools["slide_contrast"]
        self.assertAlmostEqual(ratio("FFFFFF", "000000"), 21)
        self.assertGreaterEqual(ratio("767676", "FFFFFF"), 4.5)
        self.assertLess(ratio("777777", "FFFFFF"), 4.5)
        for ink, valid in (("FFFFFF", True), ("454545", False)):
            xml = ('<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                   'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld>'
                   '<p:bg><p:bgPr><a:solidFill><a:srgbClr val="152638"/></a:solidFill></p:bgPr></p:bg>'
                   '<a:tbl><a:tr><a:tc><a:tcPr><a:noFill/></a:tcPr><a:txBody><a:p><a:r><a:rPr>'
                   f'<a:solidFill><a:srgbClr val="{ink}"/></a:solidFill></a:rPr><a:t>CRP</a:t>'
                   '</a:r></a:p></a:txBody></a:tc></a:tr></a:tbl></p:cSld></p:sld>')
            args = ({}, "trial", ET.fromstring(xml), 2, lambda *a: None, None)
            if valid:
                self.assertGreaterEqual(inspect(*args)["minimum_ratio"], 4.5)
            else:
                with self.assertRaisesRegex(ValueError, "below 4.5"):
                    inspect(*args)



if __name__ == "__main__":
    unittest.main()

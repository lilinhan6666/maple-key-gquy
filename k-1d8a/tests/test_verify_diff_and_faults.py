"""Fault-injection tests for untouched-slide XML SHA-256 lock, tamper detection, content_map, and rollback."""

import sys

sys.dont_write_bytecode = True

import tempfile
import unittest
import zipfile
from pathlib import Path

try:
    import pptx  # type: ignore
    from pptx.util import Inches  # type: ignore
except ImportError:
    pptx = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.chart_and_slides import apply_surgical_edits
from lib.verify_diff_render import build_content_map, compute_slide_diff, verify_deck_invariants


class TestVerifyDiffAndFaults(unittest.TestCase):
    def test_untouched_slide_xml_locked_and_tamper_rejected(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "v0.pptx"
            dst = root / "v1.pptx"
            prs = pptx.Presentation()
            for txt in ("Slide 1 PV-007 PCE 24.6%", "Slide 2 Untouched Voc 1.18 V"):
                sl = prs.slides.add_slide(prs.slide_layouts[-1])
                tb = sl.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1))
                tb.text_frame.text = txt
            prs.save(str(src))

            ed = apply_surgical_edits(src, dst, {"operations": [{"op": "replace_text", "slide": 1, "old": "24.6%", "new": "24.9%"}]})
            ver_ok = verify_deck_invariants(dst, ed["frozen_hashes"], ed["untouched_slide_hashes"], expected_substrings=[(1, "24.9%")])
            self.assertTrue(ver_ok["passed"], ver_ok)

            diff = compute_slide_diff(src, dst)
            self.assertEqual(diff["slides"][0]["status"], "modified")
            self.assertEqual(diff["slides"][1]["status"], "unchanged_xml_locked")

            # Content map flags numeric token 24.9% absent from old source text
            cmap = build_content_map(dst, source_text="PV-007 Voc 1.18 V old PCE 24.6%")
            self.assertTrue(any("24.9" in x["token"] for x in cmap["unmatched_numeric_tokens"]))

            # Tamper untouched slide2.xml -> verify_deck_invariants MUST fail!
            bad = root / "bad.pptx"
            with zipfile.ZipFile(dst, "r") as zin, zipfile.ZipFile(bad, "w") as zout:
                for it in zin.infolist():
                    data = zin.read(it.filename)
                    if it.filename == "ppt/slides/slide2.xml":
                        data = data + b"<!-- illegal edit -->"
                    zout.writestr(it, data)
            ver_bad = verify_deck_invariants(bad, ed["frozen_hashes"], ed["untouched_slide_hashes"])
            self.assertFalse(ver_bad["passed"])
            self.assertTrue(any("untouched_slide_xml_modified:ppt/slides/slide2.xml" in e for e in ver_bad["hard_errors"]))


if __name__ == "__main__":
    unittest.main()

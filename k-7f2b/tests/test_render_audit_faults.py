"""Fault-injection tests for frozen template tamper detection, autofit rejection, and byte-for-byte rollback."""

import sys

sys.dont_write_bytecode = True

import tempfile
import unittest
import zipfile
from pathlib import Path

try:
    import pptx  # type: ignore
except ImportError:
    pptx = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.ingest_and_profile import snapshot_frozen_template_parts
from lib.render_and_audit import audit_pptx_ooxml_invariants, rollback_if_degraded


class TestRenderAuditAndRollbackFaults(unittest.TestCase):
    def test_tampered_master_autofit_injection_and_byte_rollback(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_pptx = root / "deck.pptx"
            prs = pptx.Presentation()
            sl = prs.slides.add_slide(prs.slide_layouts[-1])
            tb = sl.shapes.add_textbox(100000, 100000, 2000000, 500000)
            tb.text_frame.text = "PV-007 clean slide"
            prs.save(str(good_pptx))

            orig_bytes = good_pptx.read_bytes()
            hashes, _, _ = snapshot_frozen_template_parts(good_pptx)

            # Corrupt deck: modify slideMaster1.xml + inject <a:normAutofit/> into slide1.xml
            bad_tmp = root / "bad.pptx"
            with zipfile.ZipFile(good_pptx, "r") as zin, zipfile.ZipFile(bad_tmp, "w") as zout:
                for it in zin.infolist():
                    data = zin.read(it.filename)
                    if it.filename == "ppt/slideMasters/slideMaster1.xml":
                        data = data + b"<!-- tampered -->"
                    elif it.filename == "ppt/slides/slide1.xml":
                        data = data.replace(b"</a:bodyPr>", b"<a:normAutofit/></a:bodyPr>")
                    zout.writestr(it, data)
            bad_tmp.replace(good_pptx)

            aud = audit_pptx_ooxml_invariants(good_pptx, hashes, expected_slide_count=1, case_id="PV-99")
            self.assertFalse(aud["passed"])
            errs = "\n".join(aud["hard_errors"])
            self.assertIn("frozen_template_part_modified", errs)
            self.assertIn("slide_autofit_forbidden", errs)

            # Byte-for-byte rollback restores exact original bytes
            rolled = rollback_if_degraded(good_pptx, orig_bytes, aud["passed"])
            self.assertTrue(rolled)
            self.assertEqual(good_pptx.read_bytes(), orig_bytes)


if __name__ == "__main__":
    unittest.main()

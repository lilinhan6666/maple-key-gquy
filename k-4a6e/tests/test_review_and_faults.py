"""Fault-injection tests for source binding, triple-repeat block, cover case_id, and independent review tamper catch."""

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

from lib.dual_mode_builder import build_mode_b_native_components, verify_scientific_source_binding
from lib.review_and_deliver import independent_review_deck
from lib.template_geometry import profile_target_template


class TestReviewAndFaults(unittest.TestCase):
    def test_source_binding_blocks_untraced_numbers_triple_repeat_and_cover_case_id(self):
        src_texts = {1: "Device PV-007 at 380 K achieved PCE 24.6%."}
        bad_slides = [
            {"component": "cover", "title": "Deck for SECRET-CASE-10"},
            {
                "component": "metric_banner",
                "title": "380 K PCE reaches 24.6% with fabricated 99.9%",
                "bullets": ["380 K PCE reaches 24.6% with fabricated 99.9%"],
                "bottom_bar": "380 K PCE reaches 24.6% with fabricated 99.9%",
                "evidence": [{"source": "p.pdf", "page": 1, "quote": "Device PV-007 at 380 K achieved PCE 24.6%."}],
            },
        ]
        aud = verify_scientific_source_binding(bad_slides, src_texts, case_id="SECRET-CASE-10")
        self.assertFalse(aud["passed"])
        errs = "\n".join(aud["hard_errors"])
        self.assertIn("cover_contains_internal_case_id", errs)
        self.assertIn("triple_repeat_title_card_footer", errs)
        self.assertIn("untraced_scientific_token", errs)

    def test_independent_review_catches_tampered_master_and_autofit(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tmpl = root / "tmpl.pptx"
            prs = pptx.Presentation()
            prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
            prs.save(str(tmpl))
            prof = profile_target_template(tmpl)

            out = root / "adapted.pptx"
            meta = build_mode_b_native_components(tmpl, out, {"slides": [{"component": "cover", "title": "PV Thin-Film"}]}, prof, root / "work")

            # Tamper slideMaster1.xml and inject normAutofit into slide1.xml
            tampered = root / "tampered.pptx"
            with zipfile.ZipFile(out, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
                for it in zin.infolist():
                    d = zin.read(it.filename)
                    if it.filename == "ppt/slideMasters/slideMaster1.xml":
                        d = d + b"<!-- tamper -->"
                    elif it.filename == "ppt/slides/slide1.xml":
                        d = d.replace(b"</a:bodyPr>", b"<a:normAutofit/></a:bodyPr>")
                    zout.writestr(it, d)

            rev = independent_review_deck(tampered, tmpl, root / "work", meta, case_id="CASE-10")
            self.assertFalse(rev["passed"])
            errs = "\n".join(rev["hard_errors"])
            self.assertIn("frozen_template_part_modified", errs)
            self.assertIn("slide_autofit_forbidden", errs)


if __name__ == "__main__":
    unittest.main()

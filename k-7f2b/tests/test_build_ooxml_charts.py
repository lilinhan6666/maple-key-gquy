"""Unit tests for frozen master/layout/theme SHA-256 lock, zero AutoFit, <a:ea>, and negative-safe bar chart XML."""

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

from lib.deck_builder import build_paper_deck_pptx
from lib.ingest_and_profile import profile_template_or_starting_deck
from lib.render_and_audit import audit_pptx_ooxml_invariants


class TestBuildOoxmlAndCharts(unittest.TestCase):
    def test_frozen_hashes_zero_autofit_ea_font_and_negative_safe_chart(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tmpl = root / "template.pptx"
            prs = pptx.Presentation()
            prs.slide_width = Inches(13.333)
            prs.slide_height = Inches(7.5)
            prs.save(str(tmpl))

            prof = profile_template_or_starting_deck(tmpl, None)
            self.assertGreater(len(prof["frozen_hashes"]), 0)

            plan = {
                "title": "PV Chart Test",
                "slides": [
                    {"kind": "cover", "title": "钙钛矿光伏薄膜退火效率分析"},
                    {
                        "kind": "content",
                        "title": "负向衰减柱图与三线表测试",
                        "bullets": ["PV-007 效率 24.6%，老化衰减 -1.4%"],
                        "chart": {"categories": ["380K", "Delta"], "series": [{"name": "PCE", "values": [24.6, -1.4]}]},
                        "speaker_notes": {"opening": "开场白测试", "interpretation": "解读测试"},
                    },
                ],
            }
            out_pptx = root / "out.pptx"
            built = build_paper_deck_pptx(plan, prof, out_pptx, root / "work")
            self.assertEqual(built["status"], "completed")

            aud = audit_pptx_ooxml_invariants(out_pptx, prof["frozen_hashes"], expected_slide_count=2, case_id="CASE-X")
            self.assertTrue(aud["passed"], aud)

            # Inspect raw XML inside built PPTX for <a:ea>, invertIfNegative="0", autoZero, and notesSlide
            with zipfile.ZipFile(out_pptx, "r") as zf:
                s2 = zf.read("ppt/slides/slide2.xml").decode("utf-8")
                self.assertIn("<a:ea ", s2)
                self.assertNotIn("normAutofit", s2)
                self.assertNotIn("spAutoFit", s2)
                chart_names = [n for n in zf.namelist() if n.startswith("ppt/charts/chart") and n.endswith(".xml")]
                self.assertEqual(len(chart_names), 1)
                c_xml = zf.read(chart_names[0]).decode("utf-8")
                self.assertIn('invertIfNegative val="0"', c_xml)
                self.assertIn('crosses val="autoZero"', c_xml)
                notes_names = [n for n in zf.namelist() if n.startswith("ppt/notesSlides/notesSlide") and n.endswith(".xml")]
                self.assertGreaterEqual(len(notes_names), 1)


if __name__ == "__main__":
    unittest.main()

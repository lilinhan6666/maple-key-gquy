"""Unit tests for cross-run replacement preserving rPr/hyperlink/<a:ea>, <a:fld> skip, and 3 crash traps."""

import sys

sys.dont_write_bytecode = True

import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

try:
    import pptx  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.oxml.xmlchemy import OxmlElement  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore
except ImportError:
    pptx = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.chart_and_slides import apply_surgical_edits
from lib.ooxml_scalpel import decode_pct_path


def _tiny_png(path: Path, rgb: bytes = b"\x1b\x4f\x72") -> None:
    raw = b"".join(b"\x00" + rgb * 16 for _ in range(16))
    def ch(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", ihdr) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))


class TestCrossRunAndCrashTraps(unittest.TestCase):
    def test_cross_run_rpr_hyperlink_ea_skip_fld_and_three_traps(self):
        self.assertEqual(decode_pct_path("ppt/media/PV%20%E8%86%9C.png"), "ppt/media/PV 膜.png")
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src.pptx"
            img1 = root / "img1.png"
            img2 = root / "img2.png"
            _tiny_png(img1, b"\x1b\x4f\x72")
            _tiny_png(img2, b"\xe0\x7a\x5f")

            prs = pptx.Presentation()
            blank = next((ly for ly in prs.slide_layouts if "blank" in (ly.name or "").lower()), prs.slide_layouts[-1])
            sl = prs.slides.add_slide(blank)
            # Shape 0: cross-run bold+colored+hyperlink paragraph
            tb = sl.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(8.0), Inches(1.2))
            p = tb.text_frame.paragraphs[0]
            r1 = p.add_run()
            r1.text = "Pervoskite "
            r1.font.bold = True
            r1.font.color.rgb = RGBColor(200, 30, 30)
            r1.hyperlink.address = "https://example.org/pv007"
            r2 = p.add_run()
            r2.text = "PV-007"
            # Paragraph 1: optional `old` expansion test
            p2 = tb.text_frame.add_paragraph()
            p2.text = "Short note"

            # Shape 1: dynamic <a:fld> slide number (must be strictly skipped!)
            tb_fld = sl.shapes.add_textbox(Inches(11.0), Inches(6.8), Inches(1.5), Inches(0.4))
            fld = OxmlElement("a:fld")
            fld.set("id", "{11111111-2222-3333-4444-555555555555}")
            fld.set("type", "slidenum")
            ft = OxmlElement("a:t")
            ft.text = "1"
            fld.append(ft)
            tb_fld.text_frame.paragraphs[0]._p.append(fld)

            # Cropped picture (Trap #1: reset_crop)
            pic = sl.shapes.add_picture(str(img1), Inches(1.0), Inches(2.5), width=Inches(3.0))
            pic.crop_left = 0.25
            pic.crop_right = 0.15
            prs.save(str(src))

            # Trap #3: empty ops -> unchanged_verified
            noop_out = root / "noop.pptx"
            res_noop = apply_surgical_edits(src, noop_out, {"operations": []})
            self.assertEqual(res_noop["status"], "unchanged_verified")
            self.assertEqual(src.read_bytes(), noop_out.read_bytes())

            # Apply cross-run edit + optional-old expansion + reset_crop swap
            edited = root / "edited.pptx"
            ops = {
                "operations": [
                    {"op": "replace_text", "slide": 1, "old": "Pervoskite PV-007", "new": "Perovskite PV-007 薄膜"},
                    {"op": "replace_text", "slide": 1, "shape_index": 0, "paragraph_index": 1, "new": "Expanded paragraph without specifying old"},
                    {"op": "swap_picture", "slide": 1, "picture_index": 0, "image_path": str(img2)},
                ]
            }
            apply_surgical_edits(src, edited, ops)

            # Verify hyperlink, bold, <a:ea>, intact <a:fld>, and reset_crop == 0
            prs2 = pptx.Presentation(str(edited))
            s1_out = prs2.slides[0]
            self.assertIn("Perovskite PV-007 薄膜", s1_out.shapes[0].text_frame.paragraphs[0].text)
            self.assertTrue(s1_out.shapes[0].text_frame.paragraphs[0].runs[0].font.bold)
            self.assertEqual(s1_out.shapes[0].text_frame.paragraphs[1].text, "Expanded paragraph without specifying old")
            new_pics = [sh for sh in s1_out.shapes if sh.shape_type == 13]
            self.assertEqual(len(new_pics), 1)
            self.assertAlmostEqual(float(new_pics[0].crop_left or 0.0), 0.0)

            with zipfile.ZipFile(edited, "r") as zf:
                sxml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
                self.assertIn("<a:ea ", sxml)
                self.assertIn("hlinkClick", sxml)
                self.assertIn('type="slidenum"', sxml)


if __name__ == "__main__":
    unittest.main()

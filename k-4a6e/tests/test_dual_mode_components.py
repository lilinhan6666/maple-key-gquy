"""Unit tests for all 7 Mode B native OOXML components (wide-top + dark white tray) and Mode A media SHA-256."""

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
    from pptx.util import Inches  # type: ignore
except ImportError:
    pptx = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.dual_mode_builder import build_mode_a_migration, build_mode_b_native_components
from lib.template_geometry import profile_target_template, snapshot_media_and_chart_blobs


def _write_png(path: Path, w: int, h: int, rgb: bytes) -> None:
    raw = b"".join(b"\x00" + rgb * w for _ in range(h))
    def ch(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", ihdr) + ch(b"IDAT", zlib.compress(raw, 6)) + ch(b"IEND", b""))


class TestDualModeComponents(unittest.TestCase):
    def test_all_7_mode_b_components_dark_tray_and_zero_autofit(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tmpl = root / "dark_tmpl.pptx"
            prs = pptx.Presentation()
            prs.slide_width = Inches(13.333)
            prs.slide_height = Inches(7.5)
            prs.slide_masters[0].background.fill.solid()
            prs.slide_masters[0].background.fill.fore_color.rgb = RGBColor(15, 23, 42)
            prs.save(str(tmpl))

            wide_light_png = root / "wide_white.png"
            _write_png(wide_light_png, 240, 100, b"\xfc\xfc\xfc")  # AR=2.4 >= 1.6, white bg -> wide-top + white tray!

            prof = profile_target_template(tmpl)
            self.assertTrue(prof["dark_background"])

            plan = {
                "slides": [
                    {"component": "cover", "title": "光伏薄膜表征", "subtitle": "PV-007", "authors": "Optics Group"},
                    {"component": "metric_banner", "title": "关键指标", "metrics": [{"value": "24.6%", "label": "PCE"}, {"value": "1.18 V", "label": "Voc"}]},
                    {"component": "two_column", "title": "双栏对比", "columns": [{"heading": "300 K", "body": "PCE 19.6%"}, {"heading": "380 K", "body": "PCE 24.6%"}]},
                    {"component": "three_column", "title": "三栏条件", "columns": [{"heading": "A", "body": "300 K"}, {"heading": "B", "body": "350 K"}, {"heading": "C", "body": "380 K"}]},
                    {"component": "workflow_steps", "title": "制备流程", "steps": [{"title": "旋涂", "detail": "0.5 μm"}, {"title": "退火", "detail": "380 K"}, {"title": "测试", "detail": "AM 1.5G"}]},
                    {"component": "visual_panel", "title": "宽幅原图", "image_path": str(wide_light_png), "bullets": ["宽图自动置顶且暗底加白托盘"]},
                    {"component": "data_table", "title": "三线表", "table": {"headers": ["Cond", "PCE"], "rows": [["300K", "19.6%"], ["380K", "24.6%"]], "baseline_row": 0, "highlight_row": 1}},
                ]
            }
            out_p = root / "mode_b.pptx"
            meta = build_mode_b_native_components(tmpl, out_p, plan, prof, root / "work")
            self.assertEqual(meta["slide_count"], 7)
            self.assertTrue(all(w["passed"] for w in meta["wcag_checks"]))
            self.assertTrue(meta["ar_checks"][0]["wide_top"])
            self.assertTrue(meta["ar_checks"][0]["passed"])

            with zipfile.ZipFile(out_p, "r") as zf:
                for i in range(1, 8):
                    sxml = zf.read(f"ppt/slides/slide{i}.xml").decode("utf-8")
                    self.assertNotIn("normAutofit", sxml)
                    self.assertNotIn("spAutoFit", sxml)
                # Visual panel slide6 on dark template must have white tray + picture
                s6 = zf.read("ppt/slides/slide6.xml").decode("utf-8")
                self.assertIn('val="FFFFFF"', s6)
                self.assertIn("roundRect", s6)

    def test_mode_a_preserves_media_binary_sha256_and_records_revise_diff(self):
        if pptx is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "pv.png"
            _write_png(img, 60, 45, b"\x00\x72\xb2")
            src = root / "start.pptx"
            tmpl = root / "target.pptx"

            p1 = pptx.Presentation()
            p1.slide_width, p1.slide_height = Inches(10.0), Inches(7.5)
            bl = next((ly for ly in p1.slide_layouts if "blank" in (ly.name or "").lower()), p1.slide_layouts[-1])
            s1 = p1.slides.add_slide(bl)
            s1.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(8), Inches(1)).text_frame.text = "Preserve PV-007"
            s1.shapes.add_picture(str(img), Inches(1), Inches(2), width=Inches(4))
            s2 = p1.slides.add_slide(bl)
            s2.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(8), Inches(1)).text_frame.text = "Old Title"
            p1.save(str(src))

            p2 = pptx.Presentation()
            p2.slide_width, p2.slide_height = Inches(13.333), Inches(7.5)
            p2.save(str(tmpl))

            prof = profile_target_template(tmpl)
            out = root / "migrated.pptx"
            meta = build_mode_a_migration(
                src,
                tmpl,
                out,
                {
                    "slide_modes": [
                        {"slide": 1, "slide_mode": "preserve"},
                        {"slide": 2, "slide_mode": "revise", "replacements": {"Old Title": "Revised 380 K Title"}},
                    ]
                },
                prof,
            )
            out_media = set(snapshot_media_and_chart_blobs(out).values())
            for h in meta["preserved_media_hashes"].values():
                self.assertIn(h, out_media)
            self.assertEqual(meta["page_diff"][1]["after_texts"][0], "Revised 380 K Title")


if __name__ == "__main__":
    unittest.main()

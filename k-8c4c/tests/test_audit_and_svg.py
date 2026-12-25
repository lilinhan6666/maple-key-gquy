"""Unit tests for RGBA/indexed/grayscale PNG loading, 64x64 audit, 5% AR tolerance, 3x strips, grid/crop/composite, patch & SVG."""

import sys

sys.dont_write_bytecode = True

import secrets
import shutil
import tempfile
import unittest
from pathlib import Path

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:
    Image = None
    ImageDraw = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.image_audit import (
    _write_png_stdlib,
    apply_svg_text_edits,
    audit_raster_candidate,
    composite_feathered_crop,
    export_highres_local_crop,
    load_rgb_image,
    render_coordinate_grid_0_1000,
)
from lib.pil_patch import apply_micro_patches


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_label_test_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _draw_pv_canvas(path: Path, mode: str = "RGBA", size=(480, 320), edit_box_color=(240, 240, 245), redraw_all=False):
    w, h = size
    if Image is not None and ImageDraw is not None:
        base = Image.new("RGBA", (w, h), (255, 255, 255, 0 if mode == "RGBA" else 255))
        d = ImageDraw.Draw(base)
        if not redraw_all:
            d.rectangle([40, 60, w - 40, h - 40], outline=(20, 60, 120, 255), width=3)
            d.line([(60, h - 60), (w // 2, 110), (w - 60, 90)], fill=(200, 60, 40, 255), width=4)
            d.rectangle([50, 12, 320, 46], fill=(*edit_box_color, 255))
        else:
            d.rectangle([0, 0, w, h], fill=(20, 25, 40, 255))
            d.ellipse([80, 80, w - 80, h - 80], fill=(240, 180, 30, 255))
        if mode == "L":
            out = base.convert("L")
        elif mode == "P":
            out = base.convert("RGB").quantize(colors=32)
        elif mode == "JPEG":
            base.convert("RGB").save(path, format="JPEG", quality=92)
            return
        else:
            out = base
        out.save(path, format="PNG")
    else:
        px = [(255, 255, 255)] * (w * h)
        if redraw_all:
            px = [(20, 25, 40)] * (w * h)
        else:
            for y in range(60, h - 40):
                px[y * w + 40] = (20, 60, 120)
                px[y * w + (w - 40)] = (20, 60, 120)
            for y in range(12, 46):
                for x in range(50, 320):
                    px[y * w + x] = edit_box_color
        _write_png_stdlib(path, w, h, px)


class TestImageAuditAndSvg(unittest.TestCase):
    def test_rgba_palette_grayscale_loading_and_5pct_drift_warning(self):
        root = _mk_tmp("rgba")
        try:
            orig, cand = root / "orig_rgba.png", root / "cand_drift.png"
            _draw_pv_canvas(orig, mode="RGBA", size=(480, 320), edit_box_color=(220, 225, 235))
            _draw_pv_canvas(cand, mode="RGBA", size=(492, 324), edit_box_color=(250, 250, 252))

            if Image is not None:
                for m, name in (("P", "indexed.png"), ("L", "gray.png"), ("JPEG", "photo.jpg")):
                    fp = root / name
                    _draw_pv_canvas(fp, mode=m)
                    self.assertEqual(load_rgb_image(fp)[:2], (480, 320))

            edits = [{"id": "title", "action": "edit", "bbox": [50, 12, 320, 46], "bbox_unit": "px"}]
            res = audit_raster_candidate(orig, cand, edits, root / "crops")
            self.assertTrue(res["passed"], res)
            self.assertGreaterEqual(res["grid_corr"], 0.88)
            self.assertGreaterEqual(res["color_cos"], 0.95)
            self.assertTrue(any("dimension_drift_within_5pct" in w for w in res["warnings"]))
            self.assertTrue(Path(res["diff_heatmap"]).is_file())
            self.assertEqual(len(res["crops"]), 1)
            self.assertEqual(res["crops"][0]["layout"], "3x_BEFORE_AFTER_DIFF")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_full_redraw_and_aspect_ratio_over_5pct_rejected(self):
        root = _mk_tmp("redraw")
        try:
            orig, bad, stretched = root / "orig.png", root / "bad.png", root / "stretched.png"
            _draw_pv_canvas(orig, size=(480, 320), redraw_all=False)
            _draw_pv_canvas(bad, size=(480, 320), redraw_all=True)
            _draw_pv_canvas(stretched, size=(640, 280), redraw_all=False)

            res_bad = audit_raster_candidate(orig, bad, [{"id": "t", "action": "edit", "bbox": [50, 12, 320, 46], "bbox_unit": "px"}], root / "c1")
            self.assertFalse(res_bad["passed"])
            self.assertTrue(any("structural_drift_grid_corr" in e or "color_shift_color_cos" in e for e in res_bad["hard_errors"]))

            res_st = audit_raster_candidate(orig, stretched, [], root / "c2")
            self.assertFalse(res_st["passed"])
            self.assertTrue(any("aspect_ratio_exceeded" in e for e in res_st["hard_errors"]))
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_grid_crop_composite_and_micro_patch(self):
        root = _mk_tmp("route_b")
        try:
            orig = root / "orig.png"
            _draw_pv_canvas(orig, size=(600, 300), edit_box_color=(210, 60, 60))
            g = render_coordinate_grid_0_1000(orig, root / "grid.png")
            self.assertTrue(Path(g["grid_path"]).is_file())

            crop_meta = export_highres_local_crop(orig, [80, 30, 540, 160], "grid_1000", root / "crop.png", pad_px=12)
            self.assertTrue(Path(crop_meta["crop_path"]).is_file())

            comp = composite_feathered_crop(orig, Path(crop_meta["crop_path"]), crop_meta["crop_box_px"], root / "comp.png", feather_px=6)
            self.assertTrue(Path(comp["composited_path"]).is_file())

            pat = apply_micro_patches(Path(comp["composited_path"]), root / "patched.png", [{"op": "erase_spot", "bbox": [50, 12, 320, 46], "bbox_unit": "px"}])
            self.assertEqual(pat["patches_applied"], 1)
            self.assertTrue(Path(pat["patched_path"]).is_file())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_svg_precision_text_edit_multiline_and_erase(self):
        root = _mk_tmp("svg")
        try:
            orig_svg, out_svg = root / "orig.svg", root / "out.svg"
            orig_svg.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="400">'
                '<text x="300" y="30">Pervoskite PV-007 J-V Curve</text>'
                '<text x="40" y="200">Jsc (mA/cm2)</text>'
                '<text x="480" y="380">OLD-NOTE</text></svg>',
                encoding="utf-8",
            )
            edits = [
                {"id": "title", "action": "edit", "source_text": "Pervoskite PV-007 J-V Curve", "target_text": "Perovskite PV-007\nJ-V Curve", "lines": ["Perovskite PV-007", "J-V Curve"]},
                {"id": "axis", "action": "edit", "source_text": "Jsc (mA/cm2)", "target_text": "Jsc (mA/cm²)", "lines": ["Jsc (mA/cm²)"]},
                {"id": "note", "action": "erase", "source_text": "OLD-NOTE", "target_text": "", "lines": []},
            ]
            res = apply_svg_text_edits(orig_svg, out_svg, edits)
            self.assertTrue(res["passed"])
            txt = out_svg.read_text(encoding="utf-8")
            self.assertIn("tspan", txt)
            self.assertIn("mA/cm²", txt)
            self.assertNotIn("OLD-NOTE", txt)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

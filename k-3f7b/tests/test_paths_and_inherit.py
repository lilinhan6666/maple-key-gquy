"""Unit tests for Path A unification, untagged <g> backtracking, Path B compose, Path C backfill, explicit --spec & inherit."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.svg_engine import (
    backfill_missing_figure_path_c,
    compose_svg_path_b,
    discover_input_assets,
    load_inherited_locks,
    merge_explicit_spec_over_defaults,
    normalize_assets_map,
    normalize_style_config,
    unify_svg_path_a,
)


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_series_t_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _tiny_png(path: Path) -> None:
    raw = b"\x00\x1b\x4f\x72\x1b\x4f\x72"
    def ch(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", ihdr) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))


class TestPathsAndInherit(unittest.TestCase):
    def test_discover_separates_icon_svgs_and_loads_resources_yaml(self):
        root = _mk_tmp("disc")
        try:
            (root / "icons").mkdir()
            (root / "environment").mkdir()
            (root / "environment" / "resources.yaml").write_text("render:\n  svg: true\n", encoding="utf-8")
            (root / "icons" / "solar.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>', encoding="utf-8")
            (root / "fig1.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"/>', encoding="utf-8")
            (root / "assets_map.json").write_text(json.dumps({"solar": "icons/solar.svg"}), encoding="utf-8")
            (root / "case.json").write_text(json.dumps({"case_id": "C1", "output_contract": {"required_files": ["fig1.svg", "fig2_missing.svg", "result.json"]}}), encoding="utf-8")
            info = discover_input_assets(root)
            self.assertEqual(info["icon_svgs"], ["icons/solar.svg"])
            self.assertEqual(len(info["series_svgs"]), 1)
            self.assertEqual(info["missing_svg_targets"], ["fig2_missing.svg"])
            self.assertTrue(info["environment_resources"]["render"]["svg"])

            s_merged, _, t_merged = merge_explicit_spec_over_defaults(
                info["style"], info["assets_registry"], {"PCE": "Auto"}, {"style": {"stroke_width": 4.2}, "terms": {"PCE": "Explicit"}}, root
            )
            self.assertEqual(s_merged["stroke_width"], 4.2)
            self.assertEqual(t_merged["PCE"], "Explicit")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_path_a_untagged_group_backtracking_marker_sync_and_bg_injection(self):
        root = _mk_tmp("patha")
        try:
            icon_p = root / "heater.svg"
            icon_p.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="12" height="24" fill="#1B4F72"/><rect x="12" width="12" height="24" fill="#E07A5F"/></svg>', encoding="utf-8")
            src, dst = root / "raw.svg", root / "unified.svg"
            src.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="240">'
                '<defs><marker id="arr"><path d="M0 0 L6 3 L0 6 z" fill="red"/></marker></defs>'
                '<g><rect x="20" y="40" width="180" height="90" fill="beige" stroke="crimson"/>'
                '<text x="45" y="90">Annealing 380 K</text></g>'
                '<line x1="200" y1="85" x2="320" y2="85" stroke="tomato" marker-end="url(#arr)"/></svg>',
                encoding="utf-8",
            )
            style = normalize_style_config({"palette": ["#1B4F72", "#E07A5F", "#F8FAFC"], "corner_radius": 10, "stroke_width": 2.0})
            assets = normalize_assets_map({"assets": {"heater": {"file": str(icon_p), "keywords": ["Annealing"]}}}, root)
            rec = unify_svg_path_a(src, dst, style, assets, {})
            self.assertEqual(rec["asset_counts"]["heater"], 1)
            self.assertEqual(rec["markers_synced"], 1)
            out_root = ET.parse(dst).getroot()
            self.assertTrue(any(el.get("data-role") == "canvas-bg" for el in out_root.iter()))
            syms = [el for el in out_root.iter() if el.tag.endswith("symbol")]
            self.assertEqual(len(syms), 1)
            self.assertEqual(len(list(syms[0])), 2)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_path_b_compose_row_column_grid_and_path_c_raster_backfill(self):
        root = _mk_tmp("pathbc")
        try:
            style = normalize_style_config({"palette": ["#1B4F72", "#2E86AB", "#E07A5F"]})
            assets = normalize_assets_map({"film": {"keywords": ["Film"]}}, root)
            for layout in ("row", "column", "grid"):
                out_svg = root / f"comp_{layout}.svg"
                rec = compose_svg_path_b(
                    {"title": f"PV {layout}", "layout": layout, "nodes": [{"id": "a", "label": "Coating", "asset": "film"}, {"id": "b", "label": "PCE (%)"}], "edges": [{"source": "a", "target": "b", "label": "380 K"}]},
                    out_svg, style, assets, {},
                )
                self.assertEqual(rec["layout"], layout)
                self.assertTrue(out_svg.is_file())

            img = root / "gen.png"
            _tiny_png(img)
            bf_out = root / "bf.svg"
            bf_rec = backfill_missing_figure_path_c("fig3.svg", {"generated_image": str(img), "title": "PV-007 Backfill"}, bf_out, style, assets, {})
            self.assertEqual(bf_rec["editability_limitation"], "raster_embedded_data_uri")
            self.assertIn("data:image/png;base64,", bf_out.read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_immutable_inherit_rejects_tampered_lock(self):
        d = _mk_tmp("inh")
        try:
            style = normalize_style_config({"palette": ["#1B4F72", "#E07A5F"]})
            assets = normalize_assets_map({}, d)
            (d / "locked_style.json").write_text(json.dumps(style), encoding="utf-8")
            (d / "locked_assets.json").write_text(json.dumps(assets), encoding="utf-8")
            s_ok, _ = load_inherited_locks(d)
            self.assertEqual(s_ok["lock_sha256"], style["lock_sha256"])

            style["stroke_width"] = 9.9
            (d / "locked_style.json").write_text(json.dumps(style), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_inherited_locks(d)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

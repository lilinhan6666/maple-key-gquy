import sys; sys.dont_write_bytecode = True

"""Synthetic clean-plate, symbol fallback and editable SVG evidence."""
import json
import os
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image, ImageDraw, ImageChops
except ImportError:
    Image = None

try:
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTCollection
except ImportError:
    FontBuilder = None

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    import _lettering
    from _scratch import Scratch


def store(path, data):
    path.write_bytes(json.dumps(data, ensure_ascii=False).encode())


def synthetic_collection(path, alphabet="中文CO10"):
    """Construct three original minimal faces; none supplies scientific symbols."""
    collection = TTCollection()
    for name in ("First", "Second", "Simplified"):
        builder = FontBuilder(1000, isTTF=True)
        builder.setupGlyphOrder([".notdef", "literal", "space"])
        builder.setupCharacterMap({32: "space", **{ord(ch): "literal" for ch in alphabet}})
        glyphs = {}
        for glyph in builder.font.getGlyphOrder():
            pen = TTGlyphPen(None)
            if glyph == "literal":
                pen.moveTo((60, 0))
                pen.lineTo((280, 700))
                pen.lineTo((520, 0))
                pen.closePath()
            glyphs[glyph] = pen.glyph()
        builder.setupGlyf(glyphs)
        builder.setupHorizontalMetrics({key: (600, 0) for key in glyphs})
        builder.setupHorizontalHeader(ascent=800, descent=-200)
        builder.setupNameTable(dict(familyName=name, styleName="Regular"))
        builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
        builder.setupPost()
        collection.fonts.append(builder.font)
    if path.suffix == ".ttf":
        collection.fonts[0].save(path)
    else:
        collection.save(path)


class EditableFigure(unittest.TestCase):
    def setUp(self):
        scratch = Scratch()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.source, self.work, self.out = (self.base/x for x in ("input", "work", "output"))
        self.source.mkdir()
        self.work.mkdir()

    def cli(self, *args, code=0):
        command = [sys.executable, "-B", ROOT/"proof.py", "--input", self.source,
                   *args, "--work", self.work, "--output", self.out]
        env = dict(os.environ, TMP=str(self.base), TEMP=str(self.base), TMPDIR=str(self.base))
        result = subprocess.run(command, cwd=self.base, capture_output=True, env=env, timeout=45)
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        self.assertNotIn(b"Traceback", result.stderr)

    def test_svg_target_by_id_and_exact_wording_and_tamper_detection(self):
        panel = self.source/"assay.svg"
        panel.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 160">'
            '<rect width="640" height="160" fill="white"/><path d="M0 99 H600" stroke="blue"/>'
            '<text id="a" x="32" y="45">Serum <tspan id="label" fill="navy">markr</tspan></text>'
            '<text id="b" x="32" y="80">CO2</text><text id="c" x="32" y="121">markr</text>'
            '<text id="d" x="225" y="121">p &lt; 0.05</text></svg>', encoding="utf-8")
        original = panel.read_bytes()
        store(self.source/"case.json", {"case_id": "vector", "language": "en", "artwork": panel.name,
              "labels": [{"svg_id": "label", "original": "markr", "replacement": "marker"},
                         {"original": "CO2", "replacement": "CO₂"},
                         {"original": "p < 0.05", "action": "erase"}],
              "scenario": "formula_fix",
              "output_contract": {"figure": {"type": "path", "value": "assay-proof.svg", "required": True},
                                  "labels_check": {"type": "path", "value": "readings.json", "required": True}}})
        self.cli("inspect")
        self.assertFalse(self.out.exists())
        self.cli("prompt")
        self.cli("build")
        self.cli("verify")
        self.assertEqual(original, panel.read_bytes())
        path = self.out/"assay-proof.svg"
        svg = ET.fromstring(path.read_bytes())
        by_id = {el.get("id"): el for el in svg.iter() if el.get("id")}
        self.assertEqual(by_id["label"].text, "marker")
        self.assertEqual(by_id["label"].get("fill"), "navy")
        self.assertEqual(by_id["c"].text, "markr")
        self.assertIsNone(by_id["d"].text)
        self.assertEqual(by_id["b"].text, "CO₂")
        report = json.loads((self.out/"readings.json").read_bytes())
        self.assertEqual(report["verified_count"], 3)
        self.assertEqual(json.loads((self.out/"result.json").read_bytes())["status"], "completed")
        self.assertEqual(report["blocking_defects"], [])
        self.assertFalse(report["visual_verified"])
        self.assertEqual(report["labels"][1]["actual_text_source"], "svg_xml")
        if not report["warnings"]:
            self.assertEqual(len(list((self.work/"audit_tiles").glob("*.png"))), 4)
            self.assertTrue((self.work/"diff_heatmap.png").is_file())
            self.assertTrue(list((self.work/"audit_strips").glob("*.png")))
        path.write_bytes(path.read_bytes().replace("₂".encode(), b"2"))
        self.cli("verify", code=2)

    def test_bilingual_svg_tspans_and_unmatched_glossary(self):
        (self.source/"sheet.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="100">'
            '<text x="10" y="20">Serum</text><text id="save" x="350" y="20">ELISA</text></svg>',
            encoding="utf-8")
        store(self.source/"case.json", {"case_id": "stack", "artwork": "sheet.svg"})
        store(self.source/"capability_scope.json", {"requested_language_mode": "bilingual",
                                                    "language_order": ["zh", "en"]})
        store(self.source/"terms.json", {"confirmed_translations": {"Serum": "血清", "Missing": "缺失"},
                                         "keep_as_english": ["ELISA"]})
        self.cli("build")
        self.cli("verify")
        tree = ET.parse(self.out/"figure.svg")
        self.assertEqual([s.text for s in tree.findall(".//{*}tspan")], ["血清", "Serum"])
        self.assertEqual(tree.find(".//*[@id='save']").text, "ELISA")
        report = json.loads((self.out/"labels_check.json").read_bytes())
        self.assertTrue(report["checks"][1]["not_in_figure"])
        self.assertEqual(report["protected_terms"], ["ELISA"])

    @unittest.skipUnless(Image and FontBuilder, "The font collection test requires Pillow and fontTools")
    def test_clean_collection_cmap_and_all_channel_lock_with_override(self):
        synthetic_collection(self.source/"NotoSansCJK-Regular.ttc")
        # Supply the fallback face locally so glyph coverage never depends on the host.
        synthetic_collection(self.source/"DejaVuSans.ttf", "₂⁻³μµΔ±≤")
        symbols = "中文 CO₂ 10⁻³ μ µ Δ ± ≤"
        row = {"key": "formula", "original": "中文 CO2 10^-3 μ µ Δ ± ≤", "replacement": symbols,
               "box": [35, 5, 555, 100], "erase": [50, 20, 535, 83]}
        store(self.source/"case.json", {"case_id": "symbols", "artwork": "wide.png", "language": "zh",
                                        "scenario": "formula_fix", "labels": [row]})
        store(self.source/"font_rules.json", {"size_px": 21, "min_px": 14, "font_file": "NotoSansCJK-Regular.ttc"})
        base = Image.new("RGBA", (640, 180), "white")
        ImageDraw.Draw(base).line((10, 137, 624, 123), fill=(20, 50, 170, 220), width=3)
        base.paste((1, 2, 3, 0), (10, 132, 18, 146))
        base.paste("black", (125, 35, 250, 55))
        base.save(self.source/"wide.png")
        clean = Image.new("RGBA", base.size, (63, 42, 21, 150))
        clean.paste("white", tuple(row["erase"]))
        clean.save(self.work/"clean.png")
        mask = Image.new("RGBA", base.size, (255, 255, 255, 0))
        mask.paste((255, 255, 255, 255), (80, 22, 512, 79))
        mask.save(self.work/"allowed.png")
        self.cli("grid", "--step", "50")
        with Image.open(self.work/"grid.png") as picture:
            self.assertEqual(picture.size, base.size)
            self.assertNotEqual(picture.getpixel((50, 120)), picture.getpixel((51, 120)))
        for options, family in (([], "Simplified"), (["--font-index", "1"], "Second")):
            self.cli("build", "--clean", "clean.png", "--mask", "allowed.png", *options)
            self.cli("verify")
            report = json.loads((self.out/"labels_check.json").read_bytes())
            self.assertEqual(report["pixel_audit"]["outside_changed_pixels"], 0)
            self.assertEqual(report["checks"][0]["expected"], [symbols])
            cmap = report["pixel_audit"]["clean_plate"]["glyph_fonts"]["formula"]
            self.assertTrue(cmap["中"].startswith(family), cmap)
            for char in "₂⁻³μµΔ±≤":
                self.assertNotEqual(cmap[char], cmap["中"])
            with Image.open(self.out/"figure.png") as final:
                self.assertEqual(final.size, base.size)
                self.assertEqual(final.mode, base.mode)
                self.assertNotEqual(final.tobytes(), base.tobytes())
                delta = ImageChops.difference(base, final)
                delta.paste((0, 0, 0, 0), (80, 22, 512, 79))
                self.assertTrue(all(channel.getbbox() is None for channel in delta.split()))

    def test_explicit_typesetting_corrections_preserve_values_and_do_not_relax_typo_lock(self):
        row = {"action": "replace", "original": "2 x 10^-3 µM at -5 ℃ under CO2",
               "replacement": "2 × 10⁻³ μM at −5 °C under CO₂"}
        self.assertEqual(_lettering._approved(row, {}, "en", "formula_fix"), row["replacement"])
        with self.assertRaises(ValueError):
            _lettering._approved(row, {}, "en", "targeted_typo")
        with self.assertRaises(ValueError):
            _lettering._approved(dict(row, replacement=row["replacement"].replace("³", "⁴")), {}, "en", "formula_fix")

    def test_semantic_wrap_never_divides_statistical_and_measurement_spans(self):
        title = ("Serum response after 2 × 10⁻³ μM exposure (n = 6) and follow-up "
                 "at 37 °C under CO₂ (p < 0.05)")
        options = list(_lettering._splits(title))
        self.assertTrue(options)
        for pair in options:
            for term in ("2 × 10⁻³ μM", "(n = 6)", "37 °C", "CO₂", "(p < 0.05)"):
                self.assertTrue(any(term in line for line in pair), (term, pair))
        lines, _ = _lettering._layout(title, (0, 0, 640, 90), (18, 12, 2), True)
        self.assertEqual(len(lines), 2)
        self.assertEqual(" ".join(lines), title)


if __name__ == "__main__":
    unittest.main()

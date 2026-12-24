"""Unit tests for 148 CSS named colors, hsl/var() expansion, <style> stripping, opacity, and cross-tspan terms."""

import sys

sys.dont_write_bytecode = True

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.css_and_colors import (
    CSS_NAMED_COLORS,
    compute_effective_opacities,
    expand_and_strip_style_blocks,
    parse_color_to_hex,
    replace_terms_single_pass_across_tspans,
)


class TestCssColorsAndTerms(unittest.TestCase):
    def test_148_css_named_colors_and_hsl_rgb_var(self):
        self.assertEqual(len(CSS_NAMED_COLORS), 148)
        self.assertEqual(parse_color_to_hex("rebeccapurple")[0], "#663399")
        self.assertEqual(parse_color_to_hex("steelblue")[0], "#4682B4")
        self.assertEqual(parse_color_to_hex("hsl(0, 100%, 50%)")[0], "#FF0000")
        self.assertEqual(parse_color_to_hex("rgb(27, 79, 114)")[0], "#1B4F72")
        hx, alpha = parse_color_to_hex("var(--missing, rgba(224, 122, 95, 0.5))", {})
        self.assertEqual(hx, "#E07A5F")
        self.assertAlmostEqual(alpha, 0.5, places=3)

    def test_style_expansion_root_vars_and_full_stripping(self):
        svg = """<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200">
          <style>
            :root { --pv-main: hsl(204, 62%, 28%); --pv-bg: var(--unset, #F8FAFC); }
            rect { fill: var(--pv-bg); stroke: crimson; }
            .card { stroke: var(--pv-main); }
            #hero { fill: steelblue; }
          </style>
          <rect id="hero" class="card" x="10" y="10" width="120" height="80"/>
        </svg>"""
        root = ET.fromstring(svg)
        info = expand_and_strip_style_blocks(root)
        self.assertEqual(info["style_blocks_removed"], 1)
        self.assertEqual([el for el in root.iter() if el.tag.endswith("style")], [])
        rect = next(el for el in root.iter() if el.get("id") == "hero")
        # #hero overrides rect for fill; .card overrides rect for stroke
        self.assertEqual(rect.get("fill"), "steelblue")
        self.assertEqual(rect.get("stroke"), "hsl(204, 62%, 28%)")

    def test_effective_opacity_without_double_multiplication(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><g id="g1" opacity="0.5"><rect id="r1" opacity="0.4" width="10" height="10"/></g></svg>'
        root = ET.fromstring(svg)
        g1 = next(el for el in root.iter() if el.get("id") == "g1")
        r1 = next(el for el in root.iter() if el.get("id") == "r1")
        eff = compute_effective_opacities(root)
        self.assertAlmostEqual(eff[id(g1)], 0.5)
        self.assertAlmostEqual(eff[id(r1)], 0.2)
        # Ensure original element opacity attributes were NOT mutated/double-multiplied
        self.assertEqual(g1.get("opacity"), "0.5")
        self.assertEqual(r1.get("opacity"), "0.4")

    def test_longest_first_single_pass_cross_tspan_replacement(self):
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<text x="10" y="20"><tspan>Perovskite </tspan><tspan>Solar Cell</tspan><tspan> (Perovskite)</tspan></text>'
            "</svg>"
        )
        root = ET.fromstring(svg)
        # Note: target of shorter term contains another substring; single-pass must not re-replace!
        terms = {
            "Perovskite Solar Cell": "PSC-Module",
            "Perovskite": "PVK",
            "PSC": "WRONG_DOUBLE_PASS",
        }
        cnt = replace_terms_single_pass_across_tspans(root, terms)
        self.assertEqual(cnt, 2)
        text_el = next(el for el in root.iter() if el.tag.endswith("text"))
        full = "".join(text_el.itertext())
        self.assertEqual(full, "PSC-Module (PVK)")


if __name__ == "__main__":
    unittest.main()

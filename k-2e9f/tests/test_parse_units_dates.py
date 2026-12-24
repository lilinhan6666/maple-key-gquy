"""Unit tests for text hygiene, Decimal reversible SI units, K/°C ± error width, intervals, and dates."""

import sys

sys.dont_write_bytecode = True

import unittest
from decimal import Decimal
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.profile_and_parse import (
    convert_decimal_unit,
    normalize_date_value,
    parse_five_state_measurement,
    repair_text_hygiene,
)


class TestParseUnitsAndDates(unittest.TestCase):
    def test_text_hygiene_fixes_bom_zw_fullwidth_without_folding_subscripts(self):
        raw = "\ufeffＰＶ-007\u200b CO₂ 1.20×10⁻³ mA/cm²"
        cleaned, fixes = repair_text_hygiene(raw)
        self.assertEqual(cleaned, "PV-007 CO₂ 1.20×10⁻³ mA/cm²")
        self.assertIn("bom_stripped", fixes)
        self.assertIn("zero_width_stripped", fixes)
        self.assertIn("fullwidth_ascii_normalized", fixes)

    def test_case_sensitive_si_power_units_and_typographic_sci_trailing_zero(self):
        # mW != MW
        p_mw = parse_five_state_measurement("1.20×10⁻³ mW", target_unit="W")
        self.assertEqual(p_mw["state"], "valid")
        self.assertEqual(p_mw["value"], "0.00000120")

        p_megaw = parse_five_state_measurement("1.20 MW", target_unit="W")
        self.assertEqual(Decimal(p_megaw["value"]), Decimal("1200000"))

        # Power units: cm⁻² -> m⁻² (10^4) and mA/cm² -> A/m² (10)
        d_inv, fmt_inv, err_inv = convert_decimal_unit(Decimal("2.50"), "cm⁻²", "m⁻²", orig_sig=3)
        self.assertIsNone(err_inv)
        self.assertEqual(d_inv, Decimal("25000"))

        p_jsc = parse_five_state_measurement("25.40 mA/cm²", target_unit="A/m²")
        self.assertEqual(p_jsc["value"], "254.0")

    def test_affine_temperature_does_not_offset_pm_error_and_interval_no_collapse(self):
        # 380.0 ± 2.5 K -> 106.85 ± 2.5 °C (NOT 106.85 ± -270.65 °C!)
        pm = parse_five_state_measurement("380.0 ± 2.5 K", target_unit="°C")
        self.assertEqual(pm["state"], "valid_pm")
        self.assertEqual(pm["value"], "106.85")
        self.assertEqual(pm["err"], "2.5")

        # Interval keeps low & high without collapsing to midpoint
        iv = parse_five_state_measurement("22.5-24.0 %", target_unit="%")
        self.assertEqual(iv["state"], "interval")
        self.assertEqual(iv["value"], "")
        self.assertEqual(iv["low"], "22.5")
        self.assertEqual(iv["high"], "24.0")

    def test_dates_unambiguous_vs_ambiguous_preserved(self):
        d1, s1, w1 = normalize_date_value("14/03/2026")
        self.assertEqual((d1, s1, w1), ("2026-03-14", "valid_date", None))

        d2, s2, w2 = normalize_date_value("04 Mar 2026")
        self.assertEqual((d2, s2, w2), ("2026-03-04", "valid_date", None))

        d3, s3, w3 = normalize_date_value("03/04/2026")
        self.assertEqual(d3, "03/04/2026")
        self.assertEqual(s3, "AMBIGUOUS_DATE")
        self.assertIsNotNone(w3)


if __name__ == "__main__":
    unittest.main()

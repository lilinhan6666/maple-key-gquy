"""Unit tests for five-state separation, true-zero guard, long IDs, and all 4 deduplication strategies."""

import sys

sys.dont_write_bytecode = True

import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.dedup_and_build import clean_rows_and_deduplicate
from lib.profile_and_parse import parse_five_state_measurement


class TestDedupAndFiveState(unittest.TestCase):
    def test_five_states_and_true_zero_guard(self):
        # Even if "0" is accidentally in missing_codes, true zero is protected unless allow_zero_as_missing=True
        v0 = parse_five_state_measurement("0 mW", target_unit="W", sentinel_codes=["-999", "0"])
        self.assertEqual(v0["state"], "valid")
        self.assertEqual(v0["value"], "0")
        self.assertIn("true_zero_protected_against_missing_code", v0["warnings"])

        v0_opt = parse_five_state_measurement("0", sentinel_codes=["0"], allow_zero_as_missing=True)
        self.assertEqual(v0_opt["state"], "invalid_sentinel")

        self.assertEqual(parse_five_state_measurement("")["state"], "blank_missing")
        self.assertEqual(parse_five_state_measurement("-999")["state"], "invalid_sentinel")
        self.assertEqual(parse_five_state_measurement("ND")["state"], "non_detect")

        cens = parse_five_state_measurement("<0.05 mW", target_unit="W")
        self.assertEqual(cens["state"], "censored_lt")
        self.assertEqual(cens["value"], "")
        self.assertEqual(cens["bound"], "0.00005")

    def test_most_complete_dedup_is_100pct_row_order_invariant(self):
        cols = ["device_id", "serial_20d", "pce", "voc", "source_lab"]
        # Equal completeness tie between two conflicting rows for PV-007!
        rows_a = [
            {"device_id": "PV-007", "serial_20d": "12345678901234567890", "pce": "24.5", "voc": "1.18", "source_lab": "lab_b"},
            {"device_id": "PV-007", "serial_20d": "12345678901234567890", "pce": "24.7", "voc": "1.19", "source_lab": "lab_a"},
            {"device_id": "PV-007", "serial_20d": "12345678901234567890", "pce": "", "voc": "1.17", "source_lab": "lab_c"},
        ]
        rows_b = list(reversed(rows_a))
        spec = {
            "key_cols": ["device_id"],
            "id_cols": ["device_id", "serial_20d"],
            "measurements": [{"column": "pce"}, {"column": "voc"}],
            "dedup": {"strategy": "most_complete"},
        }
        res_a = clean_rows_and_deduplicate(rows_a, cols, spec)
        res_b = clean_rows_and_deduplicate(rows_b, cols, spec)
        self.assertEqual(len(res_a["rows"]), 1)
        self.assertEqual(res_a["rows"], res_b["rows"])
        self.assertEqual(res_a["rows"][0]["serial_20d"], "12345678901234567890")

    def test_authority_hold_and_exact_strategies(self):
        cols = ["device_id", "pce", "origin"]
        rows = [
            {"device_id": "000", "pce": "24.0", "origin": "manual"},
            {"device_id": "000", "pce": "24.6", "origin": "calibrated"},
            {"device_id": "0", "pce": "21.0", "origin": "manual"},
            {"device_id": "0", "pce": "21.0", "origin": "manual"},  # exact dup of "0" (distinct from "000"!)
        ]
        # authority chooses calibrated for "000" and collapses exact dup for "0"
        spec_auth = {
            "key_cols": ["device_id"],
            "id_cols": ["device_id"],
            "measurements": [{"column": "pce"}],
            "dedup": {"strategy": "authority", "authority_col": "origin", "authority_order": ["calibrated", "manual"]},
        }
        r_auth = clean_rows_and_deduplicate(rows, cols, spec_auth)
        by_id = {r["device_id"]: r for r in r_auth["rows"]}
        self.assertEqual(set(by_id.keys()), {"000", "0"})
        self.assertEqual(by_id["000"]["pce"], "24.6")

        # hold keeps conflicting rows for "000" unmerged + emits soft warning
        spec_hold = dict(spec_auth, dedup={"strategy": "hold"})
        r_hold = clean_rows_and_deduplicate(rows, cols, spec_hold)
        self.assertEqual(r_hold["summary"]["held_conflict_rows"], 2)
        self.assertTrue(any("held_duplicate_conflict:000" in w for w in r_hold["warnings"]))

        # exact also holds conflicting values unmerged
        spec_exact = dict(spec_auth, dedup={"strategy": "exact"})
        r_exact = clean_rows_and_deduplicate(rows, cols, spec_exact)
        self.assertEqual(r_exact["summary"]["held_conflict_rows"], 2)


if __name__ == "__main__":
    unittest.main()

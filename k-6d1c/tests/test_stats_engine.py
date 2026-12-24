"""Unit tests for all 6 statistical presets, key-based pairing, HC3/Cook's D/RESET-2, sparse stop, and 1.5xIQR."""

import sys

sys.dont_write_bytecode = True

import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.stats_engine import (
    run_all_analyses,
    run_categorical,
    run_correlation,
    run_group_compare,
    run_ols,
    run_paired_compare,
)


class TestStatsEngine(unittest.TestCase):
    def test_paired_compare_pairs_by_key_ignoring_row_order_and_splits_marginal_diff(self):
        # Deliberately scrambled row order in long format + unpaired subjects PV-004 (pre only) & PV-005 (post only)
        rows = [
            {"_row_key": "r1", "device_id": "PV-003", "time": "post", "pce": 25.0},
            {"_row_key": "r2", "device_id": "PV-001", "time": "pre", "pce": 20.0},
            {"_row_key": "r3", "device_id": "PV-002", "time": "post", "pce": 24.0},
            {"_row_key": "r4", "device_id": "PV-004", "time": "pre", "pce": 10.0},  # drags marginal pre mean down!
            {"_row_key": "r5", "device_id": "PV-003", "time": "pre", "pce": 21.0},
            {"_row_key": "r6", "device_id": "PV-001", "time": "post", "pce": 23.0},
            {"_row_key": "r7", "device_id": "PV-002", "time": "pre", "pce": 20.5},
            {"_row_key": "r8", "device_id": "PV-005", "time": "post", "pce": 30.0},  # pushes marginal post mean up!
        ]
        res = run_paired_compare(
            rows,
            {
                "id": "pair_long",
                "method": "paired_t",
                "id_col": "device_id",
                "value_col": "pce",
                "time_col": "time",
                "pre_level": "pre",
                "post_level": "post",
            },
        )
        # Complete pairs: PV-001 (+3.0), PV-002 (+3.5), PV-003 (+4.0) => paired_mean_diff = 3.5
        self.assertEqual(res["n_pairs"], 3)
        self.assertAlmostEqual(res["paired_mean_diff"], 3.5, places=5)
        self.assertEqual(res["unpaired_pre_ids"], ["PV-004"])
        self.assertEqual(res["unpaired_post_ids"], ["PV-005"])
        # Marginal diff must differ substantially from paired diff (post mean 25.5 - pre mean 17.875 = 7.625)
        self.assertAlmostEqual(res["marginal_mean_diff"], 7.625, places=5)
        self.assertNotIn("r4", res["included_keys"])
        self.assertNotIn("r8", res["included_keys"])

        res_w = run_paired_compare(
            rows,
            {"id": "pair_w", "method": "wilcoxon", "id_col": "device_id", "value_col": "pce", "time_col": "time", "pre_level": "pre", "post_level": "post"},
        )
        self.assertEqual(res_w["method"], "wilcoxon")
        self.assertEqual(res_w["n_pairs"], 3)

    def test_group_compare_multi_methods_and_holm_posthoc(self):
        rows = []
        data = {
            "g300K": [19.1, 19.3, 19.5, 19.6, 19.8, 19.4],
            "g350K": [21.5, 21.8, 22.0, 22.1, 21.9, 22.3],
            "g380K": [24.0, 24.3, 24.6, 24.5, 24.8, 24.2],
        }
        idx = 1
        for g, vals in data.items():
            for v in vals:
                rows.append({"_row_key": f"PV-{idx:03d}", "group": g, "pce": v})
                idx += 1
        for method in ("anova", "welch_anova", "kruskal"):
            res = run_group_compare(rows, {"id": f"cmp_{method}", "method": method, "value_col": "pce", "group_col": "group"})
            self.assertLess(res["p_value"], 0.001)
            self.assertEqual(len(res["posthoc_holm"]), 3)
            self.assertTrue(all("p_holm" in pw for pw in res["posthoc_holm"]))

        for method2 in ("welch_t", "student_t", "mann_whitney"):
            res2 = run_group_compare(
                rows,
                {"id": f"cmp_{method2}", "method": method2, "value_col": "pce", "group_col": "group", "groups": ["g380K", "g300K"]},
            )
            self.assertLess(res2["p_value"], 0.01)

    def test_correlation_fisher_z_and_ols_hc3_cooks_d_reset2(self):
        rows = []
        for i in range(1, 16):
            voc = 1.00 + 0.015 * i
            jsc = 23.0 + 0.15 * i + (0.2 if i % 2 else -0.2)
            pce = 12.0 + 9.0 * voc + 0.1 * jsc + (0.05 if i % 3 else -0.05)
            rows.append({"_row_key": f"PV-{i:03d}", "voc": voc, "jsc": jsc, "pce": pce})
        # Inject one extreme influential point to trigger Cook's D > 4/n refit
        rows.append({"_row_key": "PV-016", "voc": 1.25, "jsc": 25.5, "pce": 38.0})

        corr = run_correlation(rows, {"id": "c1", "method": "pearson", "x": "voc", "y": "pce"})
        self.assertIsNotNone(corr["ci_95"])
        self.assertLess(corr["ci_95"][0], corr["r"])
        self.assertGreater(corr["ci_95"][1], corr["r"])

        ols = run_ols(rows, {"id": "o1", "y": "pce", "x": ["voc", "jsc"]})
        self.assertIn("PV-016", ols["influential_keys"])
        self.assertIsNotNone(ols["cooks_d_refit"])
        self.assertGreater(ols["cooks_d_refit"]["r2"], ols["r2"])
        self.assertIn("se_hc3", ols["coefficients"]["voc"])
        self.assertIn("p_value", ols["ramsey_reset2"])

        # Dual-track 1.5xIQR sensitivity removes PV-016
        dual = run_all_analyses(rows, [{"id": "o1", "preset": "ols", "y": "pce", "x": ["voc", "jsc"]}])
        self.assertIn("PV-016", dual["sensitivity_iqr"][0]["iqr_removed_keys"])

    def test_categorical_or_rd_and_sparse_stop_estimation(self):
        rows = (
            [{"_row_key": f"a{i}", "encap": "yes", "ok": "pass"} for i in range(10)]
            + [{"_row_key": f"b{i}", "encap": "yes", "ok": "fail"} for i in range(2)]
            + [{"_row_key": f"c{i}", "encap": "no", "ok": "pass"} for i in range(2)]
            + [{"_row_key": f"d{i}", "encap": "no", "ok": "fail"} for i in range(10)]
        )
        res = run_categorical(rows, {"id": "cat1", "method": "fisher", "row_col": "encap", "col_col": "ok"})
        self.assertFalse(res["estimation_stopped"])
        self.assertIsNotNone(res["odds_ratio"])
        self.assertIsNotNone(res["risk_difference"])
        self.assertLess(res["p_value"], 0.01)

        # Sparse zero-cell table triggers safe stop-estimation without NaN/Inf
        sparse = [
            {"_row_key": "s1", "encap": "yes", "ok": "pass"},
            {"_row_key": "s2", "encap": "yes", "ok": "pass"},
            {"_row_key": "s3", "encap": "no", "ok": "fail"},
            {"_row_key": "s4", "encap": "no", "ok": "fail"},
        ]
        res_s = run_categorical(sparse, {"id": "cat_sparse", "method": "chi_square", "row_col": "encap", "col_col": "ok"})
        self.assertTrue(res_s["estimation_stopped"])
        self.assertIsNone(res_s["odds_ratio"])


if __name__ == "__main__":
    unittest.main()

"""Unit tests for all 12 standard methods + OLS (HC3/Shapiro/Cook's D/RESET-2) and zero-variance/sparse stops."""

import sys

sys.dont_write_bytecode = True

import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.inference_and_svg import run_confirmatory_test


class TestAllMethodsAndOls(unittest.TestCase):
    def test_all_12_methods_plus_ols_diagnostics(self):
        rows = []
        spec_groups = [
            ("G1", [24.1, 24.3, 24.6, 24.5, 24.8, 24.2], "yes", "pass"),
            ("G2", [21.7, 22.0, 22.2, 21.9, 22.4, 22.1], "yes", "pass"),
            ("G3", [19.2, 19.5, 19.7, 19.4, 19.8, 19.3], "no", "fail"),
        ]
        idx = 1
        for g, vals, enc, ok in spec_groups:
            for k, v in enumerate(vals):
                rows.append(
                    {
                        "device_id": f"PV-{idx:03d}",
                        "grp": g,
                        "enc": enc,
                        "ok": ok if k < 5 else ("fail" if ok == "pass" else "pass"),
                        "pre": str(round(v - (3.5 if g == "G1" else (2.0 if g == "G2" else 0.3)), 3)),
                        "post": str(v),
                        "voc": str(round(1.0 + 0.01 * idx + (0.005 if idx % 2 else -0.005), 4)),
                        "jsc": str(round(23.0 + 0.12 * idx + (0.08 if idx % 3 else -0.08), 4)),
                    }
                )
                idx += 1

        # 1-3: 2-group tests
        for m in ("welch_t", "student_t", "mann_whitney"):
            r = run_confirmatory_test(rows, {"id": m, "method": m, "value_col": "post", "group_col": "grp", "groups": ["G1", "G3"]}, [])
            self.assertFalse(r["estimation_stopped"])
            self.assertLess(r["p_value"], 0.01)

        # 4-6: multi-group tests + Holm post-hoc
        for m in ("anova", "welch_anova", "kruskal"):
            r = run_confirmatory_test(rows, {"id": m, "method": m, "value_col": "post", "group_col": "grp"}, [])
            self.assertLess(r["p_value"], 0.001)
            self.assertEqual(len(r["posthoc_holm"]), 3)

        # 7-8: paired tests
        for m in ("paired_t", "wilcoxon"):
            r = run_confirmatory_test(rows, {"id": m, "method": m, "id_col": "device_id", "pre_col": "pre", "post_col": "post"}, [])
            self.assertLess(r["p_value"], 0.001)

        # 9-10: correlations with Fisher-z CI
        for m in ("pearson", "spearman"):
            r = run_confirmatory_test(rows, {"id": m, "method": m, "x": "voc", "y": "post"}, [])
            self.assertIsNotNone(r["ci_95"])

        # 11-12: categorical fisher & chi_square with OR/RD
        for m in ("fisher", "chi_square"):
            r = run_confirmatory_test(rows, {"id": m, "method": m, "row_col": "enc", "col_col": "ok"}, [])
            self.assertIsNotNone(r["odds_ratio"])
            self.assertIsNotNone(r["risk_difference"])

        # 13: OLS with HC3, residual normality, Cook's D refit, Ramsey RESET-2
        rows_ols = list(rows) + [{"device_id": "PV-099", "grp": "G1", "enc": "yes", "ok": "pass", "pre": "20", "post": "42.0", "voc": "1.25", "jsc": "26.0"}]
        ols = run_confirmatory_test(rows_ols, {"id": "ols1", "method": "ols", "id_col": "device_id", "y": "post", "x": ["voc", "jsc"]}, [])
        self.assertIn("PV-099", ols["influential_ids"])
        self.assertIsNotNone(ols["cooks_d_refit"])
        self.assertIn("residual_normality", ols["assumptions"])
        self.assertIn("ramsey_reset2", ols["assumptions"])
        self.assertIsNotNone(ols["ci_95_hc3"])

    def test_zero_variance_and_sparse_table_honest_stop(self):
        const_rows = [{"grp": "A", "y": "20.0"} for _ in range(4)] + [{"grp": "B", "y": "20.0"} for _ in range(4)]
        r_zv = run_confirmatory_test(const_rows, {"id": "zv", "method": "welch_t", "value_col": "y", "group_col": "grp"}, [])
        self.assertTrue(r_zv["estimation_stopped"])
        self.assertIsNone(r_zv["p_value"])

        sparse = [{"a": "1", "b": "x"}, {"a": "1", "b": "x"}, {"a": "2", "b": "y"}, {"a": "2", "b": "y"}]
        r_sp = run_confirmatory_test(sparse, {"id": "sp", "method": "chi_square", "row_col": "a", "col_col": "b"}, [])
        self.assertTrue(r_sp["estimation_stopped"])
        self.assertIsNone(r_sp["odds_ratio"])


if __name__ == "__main__":
    unittest.main()

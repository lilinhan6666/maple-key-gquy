"""Regression tests for pv-stat-audit contract_valid/needs_agent_mapping, low-card int advisory vs explicit block, multi-col auto_exploratory, and paired_t/bin/where/table-fallback."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import secrets
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.inference_and_svg import run_confirmatory_test
from lib.ingest_and_quality import apply_ast_derivations, audit_raw_table_quality
from lib.report_verify_finalize import execute_analysis_core


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_stat_reg_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "stat_audit_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


class TestPvStatAuditSurgicalFixes(unittest.TestCase):
    def test_1_open_contract_without_finalize_values_reports_contract_valid_false_and_needs_agent_mapping(self):
        """(1) Without --finalize-values, open contract must truthfully emit contract_valid=False & needs_agent_mapping (nested + list schemas)."""
        root = _mk_tmp("t1")
        try:
            in_d, work_d, out_d = root / "in", root / "work", root / "out"
            in_d.mkdir()
            (in_d / "pv.csv").write_text(
                "device_id,grp,pce\nPV-1,A,24.1\nPV-2,A,24.5\nPV-3,A,24.8\nPV-4,B,19.2\nPV-5,B,19.6\nPV-6,B,19.9\n",
                encoding="utf-8",
            )
            # Nested path item + nested non-path required field + required_fields
            (in_d / "case.json").write_text(
                json.dumps({
                    "case_id": "PV-CONTRACT-GATE-01",
                    "output_contract": {
                        "report": {"type": "path", "required": True, "value": "report.md"},
                        "primary_effect": {"type": "number", "required": True},
                        "required_fields": ["case_id", "status", "decision_summary"],
                    },
                }),
                encoding="utf-8",
            )

            r_an = _run_cli(["analyze", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d)])
            self.assertEqual(r_an.returncode, 0, r_an.stdout + r_an.stderr)
            res = json.loads((out_d / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["report"], "report.md")
            self.assertFalse(res["contract_valid"])
            self.assertEqual(sorted(res["needs_agent_mapping"]), ["decision_summary", "primary_effect"])
            self.assertTrue(any("needs_agent_mapping:" in w for w in res["warnings"]))
            # Open contract (no allowed_files) keeps all 5 tables in /app/output/
            for fn in ("raw_snapshot.csv", "cleaned.csv", "row_quality.csv", "descriptives.csv", "posthoc.csv"):
                self.assertTrue((out_d / fn).is_file(), f"missing {fn} in open-contract output")

            # After finalize --finalize-values, contract_valid flips to True & needs_agent_mapping clears!
            fv_p = work_d / "fv.json"
            fv_p.write_text(json.dumps({"primary_effect": 4.9, "decision_summary": "A > B"}), encoding="utf-8")
            r_fin = _run_cli(["finalize", "--input-dir", str(in_d), "--output-dir", str(out_d), "--finalize-values", str(fv_p)])
            self.assertEqual(r_fin.returncode, 0, r_fin.stdout + r_fin.stderr)
            res2 = json.loads((out_d / "result.json").read_text(encoding="utf-8"))
            self.assertTrue(res2["contract_valid"])
            self.assertEqual(res2["needs_agent_mapping"], [])
            self.assertEqual(res2["status"], "completed")
            self.assertEqual(res2["primary_effect"], 4.9)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_2_low_card_int_age_advisory_no_crash_and_explicit_class_blocked_isolated(self):
        """(2) 4-level integer numeric age=[7,14,28,56] runs OLS with advisory; explicit column_roles class=categorical is blocked and isolated."""
        root = _mk_tmp("t2")
        try:
            in_d, work_d, out_d = root / "in", root / "work", root / "out"
            in_d.mkdir()
            ages = [7, 14, 28, 56]
            rows = []
            for i in range(24):
                age = ages[i % 4]
                cls = (i % 3) + 1
                strength = 18.0 + 0.35 * age + 1.5 * cls + (0.4 if i % 2 else -0.4)
                rows.append({"id": f"S{i+1:02d}", "age": str(age), "class": str(cls), "strength": f"{strength:.3f}"})
            # Inject an exact duplicate of row 0 AND a row with invalid numeric to verify deduplicated_rows comes from cleaned_rows!
            rows.append(dict(rows[0]))
            rows.append({"id": "S99", "age": "28", "class": "1", "strength": "bad*"})
            with (in_d / "concrete.csv").open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["id", "age", "class", "strength"])
                w.writeheader()
                w.writerows(rows)

            q = audit_raw_table_quality("concrete.csv", ["id", "age", "class", "strength"], rows, explicit_roles={"class": "categorical"})
            # deduplicated_rows must be built from cleaned_rows (bad* -> "")
            s99_dedup = next(r for r in q["deduplicated_rows"] if r["id"] == "S99")
            self.assertEqual(s99_dedup["strength"], "")
            self.assertIn("age", q["advisory_low_card_int_cols"])
            self.assertNotIn("age", q["strict_categorical_cols"])
            self.assertIn("class", q["strict_categorical_cols"])

            # Direct call: age runs OLS with advisory; class raises ValueError
            r_age = run_confirmatory_test(rows, {"id": "ols_age", "method": "ols", "y": "strength", "x": ["age"]}, q["strict_categorical_cols"], column_roles={"class": "categorical"}, advisory_int_cols=q["advisory_low_card_int_cols"])
            self.assertFalse(r_age["estimation_stopped"])
            self.assertIn("low_cardinality_integer_predictor_advisory", r_age["assumptions"])
            self.assertTrue(any("low_cardinality_integer_predictor_advisory" in w for w in r_age["warnings"]))

            with self.assertRaises(ValueError) as ctx:
                run_confirmatory_test(rows, {"id": "ols_cls", "method": "ols", "y": "strength", "x": ["class"]}, q["strict_categorical_cols"], column_roles={"class": "categorical"})
            self.assertIn("low_cardinality_integer_group_used_as_continuous", str(ctx.exception))

            # End-to-end analyze with BOTH tests + a bad missing-column test:
            # ols_age MUST succeed with advisory; ols_cls & bad_col MUST be isolated as estimation_stopped=True WITHOUT crashing analyze or losing 5 CSVs!
            plan_p = root / "plan.json"
            plan_p.write_text(json.dumps({
                "sources": {"conc": {"path": "concrete.csv"}},
                "column_roles": {"class": "categorical"},
                "tests": [
                    {"id": "ols_age", "table": "conc", "method": "ols", "y": "strength", "x": ["age"]},
                    {"id": "ols_cls", "table": "conc", "method": "ols", "y": "strength", "x": ["class"]},
                    {"id": "bad_col", "table": "conc", "method": "welch_t", "value_col": "nonexistent_col", "group_col": "class"},
                ],
            }), encoding="utf-8")
            r_cli = _run_cli(["analyze", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(plan_p)])
            self.assertEqual(r_cli.returncode, 0, r_cli.stdout + r_cli.stderr)
            ev = json.loads((out_d / "analysis_evidence.json").read_text(encoding="utf-8"))
            by_id = {r["id"]: r for r in ev["results"]}
            self.assertFalse(by_id["ols_age"]["estimation_stopped"])
            self.assertIn("low_cardinality_integer_predictor_advisory", by_id["ols_age"]["assumptions"])
            self.assertTrue(by_id["ols_cls"]["estimation_stopped"])
            self.assertIn("low_cardinality_integer_group_used_as_continuous", by_id["ols_cls"]["estimation_stopped_reason"])
            self.assertTrue(by_id["bad_col"]["estimation_stopped"])
            for fn in ("raw_snapshot.csv", "cleaned.csv", "row_quality.csv", "descriptives.csv", "posthoc.csv", "report.md"):
                self.assertTrue((out_d / fn).is_file())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_3_auto_exploratory_screens_all_continuous_columns_with_holm_and_correlations(self):
        """(3) auto_exploratory screens ALL 5 continuous columns against primary group + Holm correction + core pairwise correlations."""
        root = _mk_tmp("t3")
        try:
            in_d = root / "in"
            in_d.mkdir()
            headers = ["sample_id", "cultivar", "f1", "f2", "f3", "f4", "f5"]
            rows = []
            for i in range(30):
                g = (i % 3) + 1
                rows.append([
                    f"W{i+1:03d}", str(g),
                    f"{10.0 + g * 1.5 + 0.1 * (i // 3):.3f}",
                    f"{2.0 + g * 0.6 + 0.05 * (i % 5):.3f}",
                    f"{50.0 - g * 4.0 + 0.3 * (i // 3):.3f}",
                    f"{0.8 + g * 0.25 + 0.02 * (i % 4):.3f}",
                    f"{100.0 + g * 12.0 + 0.7 * (i // 3):.3f}",
                ])
            with (in_d / "wine_like.csv").open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(headers)
                w.writerows(rows)

            res = execute_analysis_core(in_d, plan=None)
            self.assertEqual(res["mode"], "auto_exploratory")
            self.assertEqual(len(res["descriptives"]), 5)
            grp_tests = [r for r in res["results"] if r.get("group_col") == "cultivar"]
            corr_tests = [r for r in res["results"] if r.get("x") and r.get("y")]
            screened_cols = {r["value_col"] for r in grp_tests}
            self.assertEqual(screened_cols, {"f1", "f2", "f3", "f4", "f5"})
            self.assertGreaterEqual(len(corr_tests), 3)
            self.assertTrue(all("p_holm_family" in r for r in grp_tests))
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_4_paired_t_without_id_col_bin_ratio_derive_where_filter_and_table_fallback(self):
        """(4) paired_t/wilcoxon omit id_col (+ zero-diff safety), bin/ratio derive, where filter, embedded case.json plan & table fallback work."""
        root = _mk_tmp("t4")
        try:
            in_d = root / "in"
            in_d.mkdir()
            rows = []
            ages = [7, 14, 28, 56, 90]
            for i in range(20):
                age = ages[i % 5]
                pre = 20.0 + 0.1 * i
                post = pre + (2.5 if age <= 28 else 4.2) + (0.15 if i % 2 else -0.15)
                rows.append({
                    "age": str(age), "pre_pce": f"{pre:.3f}", "post_pce": f"{post:.3f}",
                    "zero_a": "10.0", "zero_b": "10.0", "voc": f"{1.1 + 0.01 * (i % 5):.3f}", "jsc": f"{24.0 + 0.2 * (i % 4):.3f}",
                })
            with (in_d / "study_data.csv").open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)

            # Embedded analysis_plan in case.json (no --plan passed!) + table alias without .csv extension
            (in_d / "case.json").write_text(
                json.dumps({
                    "case_id": "PV-EMBED-PLAN-04",
                    "analysis_plan": {
                        "derive": [
                            {"table": "study_data", "name": "age_bin", "type": "bin", "source": "age", "bins": [0, 28, 9999], "labels": ["early", "mature"]},
                            {"table": "study_data", "name": "age_hi", "type": "bin", "source": "age", "threshold": 28, "labels": ["<=28", ">28"]},
                            {"table": "study_data", "name": "vj_ratio", "type": "ratio", "numerator": "voc", "denominator": "jsc"},
                        ],
                        "tests": [
                            {"id": "pair_no_id", "table": "study_data", "method": "paired_t", "pre_col": "pre_pce", "post_col": "post_pce"},
                            {"id": "wilc_zero", "table": "study_data", "method": "wilcoxon", "pre_col": "zero_a", "post_col": "zero_b"},
                            {"id": "bin_cmp", "table": "study_data", "method": "welch_t", "value_col": "post_pce", "group_col": "age_bin"},
                            {"id": "mature_only", "table": "any_unique_alias", "method": "describe", "value_col": "vj_ratio", "where": {"age": {">": 28}}},
                        ],
                    },
                }),
                encoding="utf-8",
            )

            res = execute_analysis_core(in_d, plan=None)
            self.assertEqual(res["mode"], "confirmatory")
            by_id = {r["id"]: r for r in res["results"]}
            self.assertFalse(by_id["pair_no_id"]["estimation_stopped"])
            self.assertEqual(by_id["pair_no_id"]["n"], 20)
            self.assertLess(by_id["pair_no_id"]["p_value"], 0.001)
            self.assertEqual(by_id["pair_no_id"]["assumptions"]["paired_by"], "row_index")

            self.assertTrue(by_id["wilc_zero"]["estimation_stopped"])
            self.assertFalse(by_id["bin_cmp"]["estimation_stopped"])
            self.assertEqual(sorted(by_id["bin_cmp"]["groups"]), ["early", "mature"])
            self.assertEqual(by_id["mature_only"]["n"], 8)  # ages 56 and 90 -> 2/5 of 20 = 8 rows

            # Quick direct derive check on bin edges
            sample = [{"age": "7"}, {"age": "28"}, {"age": "56"}]
            apply_ast_derivations(sample, [{"name": "age_bin", "type": "bin", "source": "age", "bins": [0, 28, 9999], "labels": ["early", "mature"]}])
            self.assertEqual([r["age_bin"] for r in sample], ["early", "early", "mature"])
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

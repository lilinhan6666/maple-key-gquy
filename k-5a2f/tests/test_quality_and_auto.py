"""Unit tests for 4 raw quality ledgers, cleaned blank-missing preservation, column_roles, SQLite CTE/PRAGMA, and auto_exploratory."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.inference_and_svg import run_confirmatory_test
from lib.ingest_and_quality import (
    apply_ast_derivations,
    audit_raw_table_quality,
    load_table_any,
    query_frozen_sqlite,
)
from lib.report_verify_finalize import execute_analysis_core


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_stat_q_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


class TestQualityAndAutoExploratory(unittest.TestCase):
    def test_four_quality_ledgers_cleaned_blank_missing_and_column_roles(self):
        cols = ["device_id", "recipe_code", "pce"]
        rows = [
            {"device_id": "PV-001", "recipe_code": "1", "pce": "24.1"},
            {"device_id": "PV-001", "recipe_code": "1", "pce": "24.1"},  # exact dup
            {"device_id": "PV-002", "recipe_code": "1", "pce": "24.3"},
            {"device_id": "PV-003", "recipe_code": "2", "pce": "22.0"},
            {"device_id": "PV-004", "recipe_code": "2", "pce": "22.2"},
            {"device_id": "PV-005", "recipe_code": "3", "pce": "19.5"},
            {"device_id": "PV-006", "recipe_code": "3", "pce": "0.0"},   # real zero preserved!
            {"device_id": "PV-007", "recipe_code": "3", "pce": "48.0"},  # extreme outlier
            {"device_id": "PV-008", "recipe_code": "3", "pce": "24.5*"}, # invalid numeric -> blank
            {"device_id": "PV-009", "recipe_code": "3", "pce": ""},      # missing -> blank
        ]
        q = audit_raw_table_quality("pv.csv", cols, rows, explicit_roles={"recipe_code": "categorical"})
        self.assertEqual(len(q["ledgers"]["missing"]), 1)
        self.assertEqual(len(q["ledgers"]["invalid_numeric"]), 1)
        self.assertEqual(q["exact_duplicate_group_count"], 1)
        self.assertGreaterEqual(len(q["ledgers"]["outliers"]), 1)
        self.assertEqual(q["cleaned_rows"][6]["pce"], "0.0")
        self.assertEqual(q["cleaned_rows"][8]["pce"], "")
        self.assertEqual(q["cleaned_rows"][9]["pce"], "")
        self.assertEqual(len(q["row_quality_rows"]), 10)
        low_cols = [x["column"] for x in q["low_cardinality_integer_cols"]]
        self.assertIn("recipe_code", low_cols)

        with self.assertRaises(ValueError) as ctx:
            run_confirmatory_test(rows, {"id": "bad_ols", "method": "ols", "y": "pce", "x": ["recipe_code"]}, low_cols)
        self.assertIn("low_cardinality_integer_group_used_as_continuous", str(ctx.exception))

    def test_json_table_frozen_sqlite_cte_pragma_and_auto_exploratory(self):
        in_dir = _mk_tmp("json_sql")
        try:
            records = [
                {"device_id": f"PV-{i:03d}", "group": "A" if i <= 5 else "B", "pce": 24.0 + 0.1 * i if i <= 5 else 19.5 + 0.1 * i}
                for i in range(1, 11)
            ]
            (in_dir / "records.json").write_text(json.dumps(records), encoding="utf-8")
            db = in_dir / "meta.sqlite"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE t (k TEXT, v REAL);")
            conn.execute("INSERT INTO t VALUES ('a', 1.0), ('b', 2.0);")
            conn.commit()
            conn.close()

            cte = query_frozen_sqlite(db, "WITH q AS (SELECT * FROM t WHERE v > 1.5) SELECT * FROM q;")
            self.assertEqual(len(cte["rows"]), 1)
            pr = query_frozen_sqlite(db, "PRAGMA table_info(t);")
            self.assertEqual(len(pr["rows"]), 2)

            auto = execute_analysis_core(in_dir, plan=None)
            self.assertEqual(auto["mode"], "auto_exploratory")
            self.assertIn("auto_exploratory_mode_no_confirmatory_plan", auto["warnings"])
            self.assertGreaterEqual(len(auto["descriptives"]), 1)
            self.assertGreaterEqual(len(auto["results"]), 1)

            Path(str(db) + "-wal").write_bytes(b"UNMERGED")
            with self.assertRaises(ValueError):
                load_table_any(db)
        finally:
            shutil.rmtree(in_dir, ignore_errors=True)

    def test_ast_derive_security_and_dedup_sensitivity_rerun(self):
        with self.assertRaises(ValueError):
            apply_ast_derivations([{"a": "1"}], [{"name": "x", "expr": "__import__('os').system('id')"}])

        in_dir = _mk_tmp("dedup")
        try:
            (in_dir / "dup.csv").write_text(
                "device_id,grp,pce_pre,pce_post\n"
                "PV-1,A,20.0,24.4\nPV-1,A,20.0,24.4\nPV-2,A,20.1,24.6\nPV-3,A,19.9,24.2\n"
                "PV-4,B,19.5,19.7\nPV-5,B,19.3,19.5\nPV-6,B,19.6,19.8\n",
                encoding="utf-8",
            )
            plan = {
                "sources": {"t": {"path": "dup.csv"}},
                "derive": [{"table": "t", "name": "gain", "expr": "pce_post - pce_pre"}],
                "tests": [{"id": "g1", "table": "t", "method": "welch_t", "value_col": "gain", "group_col": "grp"}],
            }
            res = execute_analysis_core(in_dir, plan)
            self.assertEqual(len(res["dedup_sensitivity"]), 1)
            self.assertEqual(res["dedup_sensitivity"][0]["primary_n"], 7)
            self.assertEqual(res["dedup_sensitivity"][0]["dedup_n"], 6)
        finally:
            shutil.rmtree(in_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

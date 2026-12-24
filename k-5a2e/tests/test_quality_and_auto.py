"""Unit tests for 4 raw quality ledgers, low-cardinality integer group guard, JSON/SQLite loading, and auto_exploratory."""

import sys

sys.dont_write_bytecode = True

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.inference_and_svg import run_confirmatory_test
from lib.ingest_and_quality import audit_raw_table_quality, load_table_any, query_frozen_sqlite
from lib.report_verify_finalize import execute_analysis_core


class TestQualityAndAutoExploratory(unittest.TestCase):
    def test_four_quality_ledgers_and_low_cardinality_integer_guard(self):
        cols = ["device_id", "recipe_code", "pce"]
        rows = [
            {"device_id": "PV-001", "recipe_code": "1", "pce": "24.1"},
            {"device_id": "PV-001", "recipe_code": "1", "pce": "24.1"},  # exact dup
            {"device_id": "PV-002", "recipe_code": "1", "pce": "24.3"},
            {"device_id": "PV-003", "recipe_code": "2", "pce": "22.0"},
            {"device_id": "PV-004", "recipe_code": "2", "pce": "22.2"},
            {"device_id": "PV-005", "recipe_code": "3", "pce": "19.5"},
            {"device_id": "PV-006", "recipe_code": "3", "pce": "19.7"},
            {"device_id": "PV-007", "recipe_code": "3", "pce": "48.0"},  # extreme outlier
            {"device_id": "PV-008", "recipe_code": "3", "pce": "24.5*"},  # invalid numeric string
            {"device_id": "PV-009", "recipe_code": "3", "pce": ""},      # missing
        ]
        q = audit_raw_table_quality("pv.csv", cols, rows)
        self.assertEqual(len(q["ledgers"]["missing"]), 1)
        self.assertEqual(len(q["ledgers"]["invalid_numeric"]), 1)
        self.assertEqual(q["exact_duplicate_group_count"], 1)
        self.assertGreaterEqual(len(q["ledgers"]["outliers"]), 1)
        low_cols = [x["column"] for x in q["low_cardinality_integer_cols"]]
        self.assertIn("recipe_code", low_cols)

        # Attempting OLS with low-cardinality integer group code must be blocked
        with self.assertRaises(ValueError) as ctx:
            run_confirmatory_test(rows, {"id": "bad_ols", "method": "ols", "y": "pce", "x": ["recipe_code"]}, low_cols)
        self.assertIn("low_cardinality_integer_group_used_as_continuous", str(ctx.exception))

    def test_json_table_and_frozen_sqlite_cte_and_auto_exploratory(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = Path(tmp)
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

            auto = execute_analysis_core(in_dir, plan=None)
            self.assertEqual(auto["mode"], "auto_exploratory")
            self.assertIn("auto_exploratory_mode_no_confirmatory_plan", auto["warnings"])
            self.assertGreaterEqual(len(auto["descriptives"]), 1)
            self.assertGreaterEqual(len(auto["results"]), 1)

            # Non-empty WAL rejected
            Path(str(db) + "-wal").write_bytes(b"UNMERGED")
            with self.assertRaises(ValueError):
                load_table_any(db)

    def test_ast_derive_security_and_dedup_sensitivity_rerun(self):
        from lib.ingest_and_quality import apply_ast_derivations

        with self.assertRaises(ValueError):
            apply_ast_derivations([{"a": "1"}], [{"name": "x", "expr": "__import__('os').system('id')"}])

        with tempfile.TemporaryDirectory() as tmp:
            in_dir = Path(tmp)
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


if __name__ == "__main__":
    unittest.main()

"""Unit tests for multi-encoding CSV/TSV, frozen SQLite + WAL/authorizer, mirror check, join guard, and AST derive."""

import sys

sys.dont_write_bytecode = True

import sqlite3
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.ingest_clean import (
    clean_and_prepare_cohort,
    load_delimited_table,
    open_frozen_sqlite,
    query_frozen_sqlite,
    reconcile_mirror_sources,
    safe_join_tables,
    validate_safe_expr,
)


class TestIngestAndClean(unittest.TestCase):
    def test_multi_encoding_csv_tsv_utf16_bom_gb18030(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, enc, delim in (
                ("a_bom.csv", "utf-8-sig", ","),
                ("b_u16.tsv", "utf-16", "\t"),
                ("c_gb.csv", "gb18030", ","),
            ):
                p = root / name
                content = f"device_id{delim}note{delim}pce\n007{delim}钙钛矿退火{delim}24.6\n"
                p.write_bytes(content.encode(enc))
                tbl = load_delimited_table(p)
                self.assertEqual(len(tbl["rows"]), 1)
                self.assertEqual(tbl["rows"][0]["device_id"], "007")
                self.assertEqual(tbl["rows"][0]["note"], "钙钛矿退火")

    def test_frozen_sqlite_readonly_authorizer_cte_and_unmerged_wal_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "pv.sqlite"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE devices (id TEXT, pce REAL);")
            conn.execute("INSERT INTO devices VALUES ('PV-007', 24.6), ('PV-008', 21.2);")
            conn.commit()
            conn.close()

            # Read-only WITH CTE succeeds
            res = query_frozen_sqlite(db, "WITH hi AS (SELECT * FROM devices WHERE pce > 22) SELECT id, pce FROM hi;")
            self.assertEqual(len(res["rows"]), 1)
            self.assertEqual(res["rows"][0]["id"], "PV-007")

            # Write/DDL rejected by authorizer & keyword guard
            ro_conn = open_frozen_sqlite(db)
            try:
                with self.assertRaises(sqlite3.DatabaseError):
                    ro_conn.execute("INSERT INTO devices VALUES ('PV-999', 10.0);")
                with self.assertRaises(sqlite3.DatabaseError):
                    ro_conn.execute("DROP TABLE devices;")
            finally:
                ro_conn.close()

            # Unmerged non-empty -wal file must be rejected
            wal = Path(str(db) + "-wal")
            wal.write_bytes(b"WAL-FRAME-UNMERGED")
            with self.assertRaises(ValueError) as ctx:
                open_frozen_sqlite(db)
            self.assertIn("unmerged_wal_detected", str(ctx.exception))

    def test_mirror_reconciliation_join_inflation_guard_and_zero_preservation(self):
        primary = [
            {"device_id": "007", "pce": "24.6", "leak_ma": "0", "date": "03/04/2026"},
            {"device_id": "008", "pce": "23.1", "leak_ma": "0.0", "date": "2026-03-04"},
        ]
        mirror = [
            {"device_id": "007", "pce": "24.600000", "leak_ma": "0.0", "date": "03/04/2026"},
            {"device_id": "008", "pce": "23.5", "leak_ma": "0.0", "date": "2026-03-04"},
        ]
        rec = reconcile_mirror_sources(primary, mirror, key_col="device_id", numeric_cols=["pce", "leak_ma"])
        self.assertFalse(rec["exact_match"])
        self.assertEqual(rec["cell_diff_count"], 1)
        self.assertEqual(rec["primary_n"], 2)  # Never concatenated to 4!

        # Clean preserves leading-zero "007", true zero 0.0, ambiguous date warning, and exclusion ledger
        cleaned = clean_and_prepare_cohort(
            primary + [{"device_id": "009", "pce": "NA", "leak_ma": "0", "date": "2026-03-05"}],
            {
                "id_col": "device_id",
                "numeric_cols": ["pce", "leak_ma"],
                "date_cols": ["date"],
                "required_cols": ["pce", "leak_ma"],
                "derive": [{"name": "doubled", "kind": "expr", "expr": "pce * 2 + leak_ma"}],
            },
        )
        self.assertEqual(cleaned["cohort_flow"]["analytic_n"], 2)
        self.assertEqual(cleaned["cohort_flow"]["excluded_n"], 1)
        self.assertEqual(cleaned["rows"][0]["device_id"], "007")
        self.assertEqual(cleaned["rows"][0]["leak_ma"], 0.0)
        self.assertAlmostEqual(cleaned["rows"][0]["doubled"], 49.2)
        self.assertIn("ambiguous_date_preserved_verbatim", cleaned["warnings"])

        # Anti-many-to-many join inflation guard
        left = [{"k": "B1", "x": 1}, {"k": "B1", "x": 2}]
        right = [{"k": "B1", "y": 10}, {"k": "B1", "y": 20}]
        with self.assertRaises(ValueError) as ctx:
            safe_join_tables(left, right, ["k"])
        self.assertIn("join_row_inflation", str(ctx.exception))

    def test_ast_derive_blocks_unsafe_code(self):
        for bad_expr in ("__import__('os').system('id')", "(1).__class__", "open('x')", "eval('1+1')"):
            with self.assertRaises(ValueError):
                validate_safe_expr(bad_expr)


if __name__ == "__main__":
    unittest.main()

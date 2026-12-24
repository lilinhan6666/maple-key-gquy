"""Unit tests for data-dictionary precedence, rejection rationales, SQLite read-only, and Okabe-Ito grayscale audit."""

import sys

sys.dont_write_bytecode = True

import sqlite3
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.chart_advisor import (
    OKABE_ITO_PALETTE,
    advise_charts,
    audit_palette_grayscale_separation,
    load_source_table,
)


class TestAdvisorAndPalette(unittest.TestCase):
    def test_dictionary_always_overrides_auto_inference_and_rejects_alternatives(self):
        table = {
            "source": "pv.csv",
            "columns": ["device_id", "batch_num", "anneal_group", "test_date", "pce_pre", "pce_post", "voc"],
            "rows": [
                {"device_id": "PV-001", "batch_num": "101", "anneal_group": "380K", "test_date": "2026-03-01", "pce_pre": "20.1", "pce_post": "24.5", "voc": "1.18"},
                {"device_id": "PV-002", "batch_num": "102", "anneal_group": "300K", "test_date": "2026-03-02", "pce_pre": "19.4", "pce_post": "19.7", "voc": "1.09"},
                {"device_id": "PV-003", "batch_num": "103", "anneal_group": "380K", "test_date": "2026-03-03", "pce_pre": "20.2", "pce_post": "24.7", "voc": "1.19"},
            ],
        }
        # Numeric-looking batch_num forced to nominal via data dictionary
        ddict = {"batch_num": {"type": "nominal", "description": "Fabrication batch code"}}
        adv = advise_charts(table, ddict)
        col_map = {c["column"]: c for c in adv["columns"]}
        self.assertEqual(col_map["batch_num"]["type"], "nominal")
        self.assertEqual(col_map["batch_num"]["classification_source"], "data_dictionary_override")
        self.assertEqual(col_map["test_date"]["type"], "datetime")
        self.assertEqual(col_map["device_id"]["type"], "identifier")

        rejected_charts = {r["rejected_chart"] for r in adv["rejected_alternatives"]}
        self.assertIn("pie", rejected_charts)
        self.assertIn("grouped_bar", rejected_charts)
        self.assertIn("unpaired_bar", rejected_charts)

    def test_okabe_ito_grayscale_luminance_and_sqlite_wal_guard(self):
        pal_audit = audit_palette_grayscale_separation(OKABE_ITO_PALETTE)
        self.assertTrue(pal_audit["passed"])
        self.assertGreaterEqual(pal_audit["min_adjacent_delta_l"], 0.05)

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "pv.sqlite"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE t (id TEXT, pce REAL);")
            conn.execute("INSERT INTO t VALUES ('PV-007', 24.6);")
            conn.commit()
            conn.close()
            tbl = load_source_table(db)
            self.assertEqual(len(tbl["rows"]), 1)

            Path(str(db) + "-wal").write_bytes(b"WAL")
            with self.assertRaises(ValueError):
                load_source_table(db)


if __name__ == "__main__":
    unittest.main()

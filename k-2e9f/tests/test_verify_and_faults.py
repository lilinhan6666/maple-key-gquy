"""Fault-injection tests for pv-cell-clean (frozen SQLite WAL, blind starter rejection, verify tamper catch)."""

import sys

sys.dont_write_bytecode = True

import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.profile_and_parse import load_table_string_first


class TestVerifyAndFaults(unittest.TestCase):
    def test_frozen_sqlite_and_unmerged_wal_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "pv.sqlite"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE cells (device_id TEXT, pce TEXT);")
            conn.execute("INSERT INTO cells VALUES ('007', '24.6%');")
            conn.commit()
            conn.close()

            tbl = load_table_string_first(db)
            self.assertEqual(tbl["rows"][0]["device_id"], "007")

            Path(str(db) + "-wal").write_bytes(b"UNMERGED")
            with self.assertRaises(ValueError) as ctx:
                load_table_string_first(db)
            self.assertIn("unmerged_wal_detected", str(ctx.exception))

    def test_verify_catches_tampered_cleaned_csv_and_blind_starter_rejected(self):
        cli = PKG_ROOT / "scripts" / "cell_clean_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            (in_dir / "raw.csv").write_text("device_id,pce\n007,24.6%\n008,22.1%\n", encoding="utf-8")

            subprocess.run([sys.executable, "-B", str(cli), "init", "--input-dir", str(in_dir), "--work-dir", str(work_dir)], capture_output=True, check=True)
            # Blind build using starter_spec must exit 2
            p_blind = subprocess.run(
                [sys.executable, "-B", str(cli), "build", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(work_dir / "starter_spec.json")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_blind.returncode, 2)

            spec = {"source": {"path": "raw.csv"}, "key_cols": ["device_id"], "id_cols": ["device_id"], "measurements": [{"column": "pce", "source_unit": "%", "target_unit": "%"}], "dedup": {"strategy": "most_complete"}}
            spec_p = work_dir / "spec.json"
            spec_p.write_text(json.dumps(spec), encoding="utf-8")

            p_build = subprocess.run(
                [sys.executable, "-B", str(cli), "build", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)

            # Tamper cleaned.csv -> verify must exit 2
            cleaned_p = out_dir / "cleaned.csv"
            cleaned_p.write_text(cleaned_p.read_text(encoding="utf-8").replace("24.6", "99.9"), encoding="utf-8")
            p_ver = subprocess.run(
                [sys.executable, "-B", str(cli), "verify", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_ver.returncode, 2)
            vobj = json.loads((work_dir / "verify_report.json").read_text(encoding="utf-8"))
            self.assertTrue(any("cleaned_data_mismatch" in e for e in vobj["hard_errors"]))

    def test_multi_encoding_gb18030_utf16_and_allowed_files(self):
        cli = PKG_ROOT / "scripts" / "cell_clean_cli.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
            in_dir.mkdir()
            (in_dir / "gb.csv").write_bytes("device_id,note,pce\n007,钙钛矿,24.6%\n".encode("gb18030"))
            (in_dir / "u16.tsv").write_bytes("device_id\tnote\tpce\n008\t薄膜\t23.4%\n".encode("utf-16"))
            self.assertEqual(load_table_string_first(in_dir / "gb.csv")["rows"][0]["note"], "钙钛矿")
            self.assertEqual(load_table_string_first(in_dir / "u16.tsv")["rows"][0]["note"], "薄膜")

            (in_dir / "case.json").write_text(
                json.dumps({"case_id": "PV-C-WL", "output_contract": {"required_files": ["cleaned.csv", "result.json"], "allowed_files": ["cleaned.csv", "result.json"]}}),
                encoding="utf-8",
            )
            spec_p = work_dir / "spec.json"
            work_dir.mkdir()
            spec_p.write_text(
                json.dumps({"source": {"path": "gb.csv"}, "key_cols": ["device_id"], "id_cols": ["device_id"], "measurements": [{"column": "pce"}], "dedup": {"strategy": "exact"}}),
                encoding="utf-8",
            )
            p = subprocess.run(
                [sys.executable, "-B", str(cli), "build", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(spec_p)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertFalse((out_dir / "report.md").exists())
            self.assertTrue((work_dir / "report.md").is_file())


if __name__ == "__main__":
    unittest.main()

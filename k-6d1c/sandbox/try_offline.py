"""Pure offline end-to-end demo for pv-study-flow (CSV + frozen SQLite mirror, 6 presets, audit, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import sqlite3
import subprocess
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent


def _build_pv_dataset(csv_path: Path, sqlite_path: Path) -> None:
    headers = [
        "device_id", "batch_code", "group", "encapsulated", "pass_t80",
        "pce_pre", "pce_post", "voc", "jsc", "ff", "anneal_k", "leak_ma", "test_date",
    ]
    rows = [
        # annealed_380K (8 devices, including leading-zero batch_code & true zero leak_ma=0 & 1 extreme PCE outlier)
        ["PV-001", "001", "annealed_380K", "yes", "pass", "20.2", "24.4", "1.18", "25.4", "81.4", "380", "0", "03/04/2026"],
        ["PV-002", "001", "annealed_380K", "yes", "pass", "19.8", "24.1", "1.17", "25.2", "81.7", "380", "0.0", "2026-03-04"],
        ["PV-003", "001", "annealed_380K", "yes", "pass", "20.5", "24.8", "1.19", "25.6", "81.4", "380", "0.02", "2026-03-04"],
        ["PV-004", "001", "annealed_380K", "yes", "pass", "20.1", "24.5", "1.18", "25.5", "81.4", "380", "0.01", "2026-03-04"],
        ["PV-005", "002", "annealed_380K", "yes", "pass", "19.6", "23.9", "1.16", "25.1", "82.1", "380", "0.03", "2026-03-05"],
        ["PV-006", "002", "annealed_380K", "yes", "fail", "20.0", "24.2", "1.17", "25.3", "81.8", "380", "0.04", "2026-03-05"],
        ["PV-007", "002", "annealed_380K", "yes", "pass", "20.4", "33.5", "1.22", "26.8", "84.0", "380", "0", "2026-03-05"],  # extreme outlier > soft max 32 & 1.5xIQR
        ["PV-008", "002", "annealed_380K", "yes", "pass", "20.3", "", "1.18", "25.3", "81.0", "380", "0.01", "2026-03-05"],  # unpaired (missing post!)
        # annealed_350K (6 devices)
        ["PV-009", "003", "annealed_350K", "yes", "pass", "19.9", "22.1", "1.14", "24.6", "78.8", "350", "0.02", "2026-03-06"],
        ["PV-010", "003", "annealed_350K", "yes", "pass", "19.5", "21.8", "1.13", "24.5", "78.7", "350", "0.02", "2026-03-06"],
        ["PV-011", "003", "annealed_350K", "no", "fail", "19.7", "22.0", "1.14", "24.4", "79.1", "350", "0.05", "2026-03-06"],
        ["PV-012", "003", "annealed_350K", "yes", "pass", "20.0", "22.3", "1.15", "24.7", "78.5", "350", "0.01", "2026-03-06"],
        ["PV-013", "003", "annealed_350K", "no", "fail", "19.4", "21.6", "1.12", "24.3", "79.4", "350", "0.04", "2026-03-06"],
        ["PV-014", "003", "annealed_350K", "yes", "pass", "19.8", "22.2", "1.14", "24.8", "78.5", "350", "0.0", "2026-03-06"],
        # control_300K (7 devices + 1 missing required voc excluded into exclusions.json)
        ["PV-015", "004", "control_300K", "no", "fail", "19.5", "19.7", "1.09", "23.6", "76.6", "300", "0.08", "2026-03-07"],
        ["PV-016", "004", "control_300K", "no", "fail", "19.2", "19.4", "1.08", "23.4", "76.8", "300", "0.07", "2026-03-07"],
        ["PV-017", "004", "control_300K", "no", "fail", "19.8", "20.1", "1.10", "23.8", "76.8", "300", "0.06", "2026-03-07"],
        ["PV-018", "004", "control_300K", "no", "pass", "19.6", "19.9", "1.10", "23.7", "76.3", "300", "0.05", "2026-03-07"],
        ["PV-019", "004", "control_300K", "no", "fail", "19.1", "19.3", "1.07", "23.3", "77.4", "300", "0.09", "2026-03-07"],
        ["PV-020", "004", "control_300K", "no", "fail", "19.4", "19.6", "1.09", "23.5", "76.5", "300", "0.07", "2026-03-07"],
        ["PV-021", "004", "control_300K", "no", "fail", "", "19.5", "1.08", "23.4", "77.1", "300", "0.06", "2026-03-07"],  # unpaired (missing pre!)
        ["PV-022", "004", "control_300K", "no", "fail", "19.0", "19.1", "", "23.1", "76.0", "300", "0.08", "2026-03-07"],  # excluded: missing required voc
    ]

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(headers)
        w.writerows(rows)

    conn = sqlite3.connect(str(sqlite_path))
    try:
        cols_sql = ", ".join(f'"{h}" TEXT' for h in headers)
        conn.execute(f"CREATE TABLE pv_devices ({cols_sql});")
        placeholders = ", ".join("?" for _ in headers)
        conn.executemany(f"INSERT INTO pv_devices VALUES ({placeholders});", rows)
        conn.commit()
    finally:
        conn.close()


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "study_flow_cli.py"
    return subprocess.run(
        [sys.executable, "-B", str(cli)] + args,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    sample_cfg = PKG_ROOT / "sandbox" / "sample_study.json"
    with tempfile.TemporaryDirectory(prefix="pv_study_demo_") as tmp:
        root = Path(tmp)
        in_dir = root / "input"
        work_dir = root / "work"
        out_dir = root / "output"
        in_dir.mkdir()
        _build_pv_dataset(in_dir / "pv_devices.csv", in_dir / "pv_snapshot.sqlite")
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-STUDY-DEMO-01",
                    "output_contract": {
                        "required_files": ["metrics.json", "exclusions.json", "report.md", "reproduce.py", "result.json"]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        r1 = _run_cli(["scan", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r1.returncode == 0, r1.stdout + r1.stderr

        r2 = _run_cli(
            [
                "run",
                "--input-dir", str(in_dir),
                "--work-dir", str(work_dir),
                "--output-dir", str(out_dir),
                "--config", str(sample_cfg),
            ]
        )
        assert r2.returncode == 0, r2.stdout + r2.stderr
        res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed", res
        assert res["deliverables"]["all_present"] is True

        # Verify paired plot strictly excludes unpaired PV-008 & PV-021
        pm = json.loads((out_dir / "plots_manifest.json").read_text(encoding="utf-8"))
        paired_plot = next(p for p in pm if p["plot_id"] == "plot_paired")
        assert "PV-008" not in paired_plot["plotted_keys"]
        assert "PV-021" not in paired_plot["plotted_keys"]
        assert paired_plot["plotted_n"] == 19

        # Independent audit with --no-hash-check
        r3 = _run_cli(
            [
                "audit",
                "--input-dir", str(in_dir),
                "--work-dir", str(work_dir),
                "--output-dir", str(out_dir),
                "--config", str(sample_cfg),
                "--no-hash-check",
            ]
        )
        assert r3.returncode == 0, r3.stdout + r3.stderr
        aud = json.loads((work_dir / "audit_report.json").read_text(encoding="utf-8"))
        assert aud["passed"] is True

        print(
            json.dumps(
                {
                    "demo": "pv-study-flow",
                    "status": res["status"],
                    "cohort_flow": res["cohort_flow"],
                    "analyses_count": res["analyses_count"],
                    "paired_plot_n": paired_plot["plotted_n"],
                    "audit_passed": aud["passed"],
                    "warnings": res["warnings"],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Pure offline end-to-end demo for pv-stat-audit (auto_exploratory + confirmatory + verify + finalize, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import sqlite3
import subprocess
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "stat_audit_cli.py"
    return subprocess.run(
        [sys.executable, "-B", str(cli)] + args,
        capture_output=True,
        text=True,
        check=False,
    )


def _create_pv_sources(in_dir: Path) -> None:
    headers = ["device_id", "anneal_group", "recipe_code", "encapsulated", "pass_t80", "pce_pre", "pce_post", "voc", "jsc"]
    rows = [
        # recipe_code in {1, 2, 3} -> low-cardinality integer group column!
        ["PV-001", "380K", "1", "yes", "pass", "20.1", "24.5", "1.18", "25.4"],
        ["PV-001", "380K", "1", "yes", "pass", "20.1", "24.5", "1.18", "25.4"],  # exact duplicate -> triggers dedup sensitivity!
        ["PV-002", "380K", "1", "yes", "pass", "19.9", "24.2", "1.17", "25.2"],
        ["PV-003", "380K", "1", "yes", "pass", "20.4", "24.8", "1.19", "25.6"],
        ["PV-004", "380K", "1", "yes", "pass", "20.0", "24.4", "1.18", "25.3"],
        ["PV-005", "380K", "1", "yes", "fail", "19.8", "24.1", "1.16", "25.1"],
        ["PV-006", "380K", "1", "yes", "pass", "20.2", "34.2", "1.23", "26.5"],  # outlier for Tukey/Mod-Z & Cook's D
        ["PV-007", "350K", "2", "yes", "pass", "19.7", "22.1", "1.14", "24.6"],
        ["PV-008", "350K", "2", "yes", "pass", "19.5", "21.8", "1.13", "24.4"],
        ["PV-009", "350K", "2", "no", "fail", "19.8", "22.0", "1.14", "24.5"],
        ["PV-010", "350K", "2", "yes", "pass", "19.6", "22.3", "1.15", "24.7"],
        ["PV-011", "350K", "2", "no", "fail", "19.4", "21.7", "1.13", "24.3"],
        ["PV-012", "300K", "3", "no", "fail", "19.3", "19.6", "1.09", "23.5"],
        ["PV-013", "300K", "3", "no", "fail", "19.1", "19.4", "1.08", "23.4"],
        ["PV-014", "300K", "3", "no", "fail", "19.5", "19.9", "1.10", "23.7"],
        ["PV-015", "300K", "3", "no", "pass", "19.4", "19.7", "1.09", "23.6"],
        ["PV-016", "300K", "3", "no", "fail", "19.2", "bad*", "1.08", "23.3"],  # invalid numeric string in pce_post!
        ["PV-017", "300K", "3", "no", "fail", "19.0", "", "1.07", "23.2"],      # missing value!
    ]
    with (in_dir / "pv_devices.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(headers)
        w.writerows(rows)

    db = in_dir / "pv_meta.sqlite"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE batch_info (recipe_code INTEGER, solvent TEXT);")
    conn.executemany("INSERT INTO batch_info VALUES (?, ?);", [(1, "DMF/DMSO"), (2, "ACN"), (3, "GBL")])
    conn.commit()
    conn.close()


def main() -> int:
    sample_plan = PKG_ROOT / "sandbox" / "sample_plan.json"
    with tempfile.TemporaryDirectory(prefix="pv_stat_demo_") as tmp:
        root = Path(tmp)
        in_dir, work_dir, out_dir = root / "input", root / "work", root / "output"
        in_dir.mkdir()
        _create_pv_sources(in_dir)
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-STAT-DEMO-01",
                    "output_contract": {
                        "required_files": ["metrics.json", "report.md", "descriptives.csv", "posthoc.csv", "assumptions.json", "result.json"],
                        "required_fields": ["case_id", "status", "headline_method"],
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        # 1. Inspect
        r1 = _run_cli(["inspect", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r1.returncode == 0, r1.stdout + r1.stderr

        # 2. Auto-exploratory check into separate out_auto
        out_auto = root / "out_auto"
        r_auto = _run_cli(["analyze", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_auto)])
        assert r_auto.returncode == 0, r_auto.stdout + r_auto.stderr
        auto_res = json.loads((out_auto / "result.json").read_text(encoding="utf-8"))
        assert auto_res["mode"] == "auto_exploratory"

        # 3. Confirmatory plan run
        r2 = _run_cli(["analyze", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(sample_plan)])
        assert r2.returncode == 0, r2.stdout + r2.stderr

        # 4. Independent verify (recomputes stats + SVG fingerprints)
        r3 = _run_cli(["verify", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(sample_plan)])
        assert r3.returncode == 0, r3.stdout + r3.stderr

        # 5. Atomic finalize overlaying custom top-level contract field
        custom_p = work_dir / "custom.json"
        custom_p.write_text(json.dumps({"headline_method": "welch_t+ols_hc3"}), encoding="utf-8")
        r4 = _run_cli(["finalize", "--input-dir", str(in_dir), "--output-dir", str(out_dir), "--custom-fields", str(custom_p)])
        assert r4.returncode == 0, r4.stdout + r4.stderr
        final_res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert final_res["status"] == "completed", final_res
        assert final_res["headline_method"] == "welch_t+ols_hc3"
        assert (out_dir / "diagnostics" / "t_ols.svg").is_file()

        print(
            json.dumps(
                {
                    "demo": "pv-stat-audit",
                    "auto_mode": auto_res["mode"],
                    "confirmatory_status": final_res["status"],
                    "analyses_count": final_res["analyses_count"],
                    "svg_count": len(final_res["svg_diagnostics"]),
                    "warnings": final_res["warnings"],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Pure offline end-to-end demo for pv-cell-clean (init -> spec -> build -> verify, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import subprocess
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "cell_clean_cli.py"
    return subprocess.run(
        [sys.executable, "-B", str(cli)] + args,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    sample_spec = PKG_ROOT / "sandbox" / "sample_spec.json"
    with tempfile.TemporaryDirectory(prefix="pv_clean_demo_") as tmp:
        root = Path(tmp)
        in_dir, work_dir, out_dir = root / "input", root / "work", root / "output"
        in_dir.mkdir()

        headers = [
            "device_id", "batch_zero_id", "wafer_serial_20d", "test_date",
            "optical_power", "anneal_temp", "jsc_density", "pce_pct", "leak_current", "notes",
        ]
        rows = [
            # Full-width ASCII, zero-width space, typographic sci notation, K±err -> °C±err, true zero 0 mA protected!
            ["ＰＶ-007\u200b", "000", "20260304000100078912", "14/03/2026", "1.20×10⁻³ mW", "380.0 ± 2.5 K", "25.4 mA/cm²", "24.6%", "0 mA", "CO₂ annealed"],
            # Less complete duplicate of PV-007 (should lose to complete row under most_complete regardless of row order)
            ["PV-007", "000", "20260304000100078912", "2026-03-14", "", "380.0 ± 2.5 K", "", "24.6%", "", "partial dup"],
            # Ambiguous date 03/04/2026, censored <0.05 mW, interval 22.5-24.0 %, ND leak current
            ["PV-008", "0", "20260304000100078913", "03/04/2026", "<0.05 mW", "350.0 K", "24.8 mA/cm²", "22.5-24.0%", "ND", "censored+interval"],
            # Sentinel -999, MW vs mW case distinction (1.50 MW = 1500000 W), soft out-of-range PCE=34.2%
            ["PV-009", "007", "20260304000100078914", "Mar 4, 2026", "1.50 MW", "-999", "26.0 mA/cm²", "34.2%", "0.00 mA", "high power"],
        ]
        with (in_dir / "pv_raw.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)

        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-CLEAN-DEMO-01",
                    "output_contract": {
                        "required_files": ["cleaned.csv", "row_lineage.csv", "cell_changes.csv", "report.md", "reproduce.py", "result.json"]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        r1 = _run_cli(["init", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r1.returncode == 0, r1.stdout + r1.stderr
        assert (work_dir / "checkpoint.json").is_file()
        # Blindly running starter_spec must fail with exit 2
        r_blind = _run_cli(["spec", "--spec", str(work_dir / "starter_spec.json")])
        assert r_blind.returncode == 2

        r2 = _run_cli(["spec", "--spec", str(sample_spec)])
        assert r2.returncode == 0, r2.stdout + r2.stderr

        r3 = _run_cli(
            ["build", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(sample_spec)]
        )
        assert r3.returncode == 0, r3.stdout + r3.stderr
        res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed", res
        assert res["deliverables"]["all_present"] is True

        r4 = _run_cli(
            ["verify", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(sample_spec)]
        )
        assert r4.returncode == 0, r4.stdout + r4.stderr

        # Spot check PV-007 exact values
        with (out_dir / "cleaned.csv").open("r", encoding="utf-8") as f:
            cleaned_rows = {r["device_id"]: r for r in csv.DictReader(f)}
        pv7 = cleaned_rows["PV-007"]
        assert pv7["batch_zero_id"] == "000"
        assert pv7["wafer_serial_20d"] == "20260304000100078912"
        assert pv7["anneal_temp"] == "106.85"
        assert pv7["anneal_temp_err"] == "2.5"
        assert pv7["leak_current"] == "0"
        assert pv7["notes"] == "CO₂ annealed"  # subscript NOT folded!

        pv8 = cleaned_rows["PV-008"]
        assert pv8["test_date"] == "03/04/2026"
        assert pv8["test_date_date_flag"] == "AMBIGUOUS_DATE"
        assert pv8["optical_power"] == ""
        assert pv8["optical_power_bound"] == "0.00005"
        assert pv8["pce_pct"] == ""
        assert pv8["pce_pct_low"] == "22.5" and pv8["pce_pct_high"] == "24.0"

        print(
            json.dumps(
                {
                    "demo": "pv-cell-clean",
                    "status": res["status"],
                    "summary": res["summary"],
                    "warnings": res["warnings"],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

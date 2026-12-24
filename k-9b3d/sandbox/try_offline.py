"""Pure offline end-to-end demo for pv-pub-figure (advise -> render -> reopen audit, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import subprocess
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "pub_figure_cli.py"
    return subprocess.run(
        [sys.executable, "-B", str(cli)] + args,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    sample_spec = PKG_ROOT / "sandbox" / "sample_figure_spec.json"
    with tempfile.TemporaryDirectory(prefix="pv_pubfig_demo_") as tmp:
        root = Path(tmp)
        in_dir, work_dir, out_dir = root / "input", root / "work", root / "output"
        in_dir.mkdir()

        headers = ["device_id", "anneal_group", "grade_code", "encapsulated", "test_date", "pce_pre", "pce_post", "pce_pct", "voc_v", "jsc_ma_cm2"]
        rows = [
            ["PV-001", "300K", "1", "no",  "2026-03-01", "19.2", "19.5", "19.5", "1.08", "23.4"],
            ["PV-002", "300K", "1", "no",  "2026-03-03", "19.0", "19.3", "19.3", "1.07", "23.2"],
            ["PV-003", "300K", "1", "no",  "2026-03-05", "19.4", "19.7", "19.7", "1.09", "23.6"],
            ["PV-004", "300K", "1", "no",  "2026-03-07", "19.1", "19.4", "19.4", "1.08", "23.3"],
            ["PV-005", "300K", "1", "no",  "2026-03-09", "19.3", "19.6", "19.6", "1.09", "23.5"],
            ["PV-006", "350K", "2", "yes", "2026-03-01", "19.6", "21.8", "21.8", "1.13", "24.4"],
            ["PV-007", "350K", "2", "yes", "2026-03-03", "19.8", "22.1", "22.1", "1.14", "24.6"],
            ["PV-008", "350K", "2", "yes", "2026-03-05", "19.5", "21.9", "21.9", "1.13", "24.5"],
            ["PV-009", "350K", "2", "yes", "2026-03-07", "19.9", "22.3", "22.3", "1.15", "24.7"],
            ["PV-010", "350K", "2", "yes", "2026-03-09", "19.7", "22.0", "22.0", "1.14", "24.6"],
            ["PV-011", "380K", "3", "yes", "2026-03-01", "20.1", "24.5", "24.5", "1.18", "25.4"],
            ["PV-012", "380K", "3", "yes", "2026-03-03", "20.0", "24.3", "24.3", "1.17", "25.2"],
            ["PV-013", "380K", "3", "yes", "2026-03-05", "20.4", "24.8", "24.8", "1.19", "25.6"],
            ["PV-014", "380K", "3", "yes", "2026-03-07", "20.2", "24.6", "24.6", "1.18", "25.5"],
            ["PV-015", "380K", "3", "yes", "2026-03-09", "20.3", "24.9", "24.9", "1.19", "25.7"],
        ]
        with (in_dir / "pv_devices.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)

        # Data dictionary explicitly overrides grade_code as ordinal
        (in_dir / "data_dictionary.json").write_text(
            json.dumps({"grade_code": {"type": "ordinal", "description": "Annealing grade 1/2/3"}}),
            encoding="utf-8",
        )
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-PUBFIG-DEMO-01",
                    "output_contract": {
                        "required_files": [
                            "fig1_pv_characterization.svg",
                            "fig1_pv_characterization.pdf",
                            "fig1_pv_characterization.png",
                            "captions.md",
                            "figure_manifest.json",
                            "reproduce.py",
                            "result.json",
                        ]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        r1 = _run_cli(["advise", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r1.returncode == 0, r1.stdout + r1.stderr
        advice = json.loads((work_dir / "advice.json").read_text(encoding="utf-8"))
        grade_col = next(c for c in advice["columns"] if c["column"] == "grade_code")
        assert grade_col["type"] == "ordinal" and grade_col["classification_source"] == "data_dictionary_override"

        r2 = _run_cli(
            ["render", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(sample_spec)]
        )
        assert r2.returncode == 0, r2.stdout + r2.stderr
        res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed", res
        assert res["deliverables"]["all_present"] is True

        r3 = _run_cli(
            ["audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--spec", str(sample_spec)]
        )
        assert r3.returncode == 0, r3.stdout + r3.stderr
        aud = json.loads((work_dir / "audit_report.json").read_text(encoding="utf-8"))
        assert aud["passed"] is True

        print(
            json.dumps(
                {
                    "demo": "pv-pub-figure",
                    "status": res["status"],
                    "panels": res["panels_count"],
                    "dpi": res["dpi"],
                    "border_clipping_passed": res["border_clipping"]["passed"],
                    "reopen_audit_passed": aud["passed"],
                    "rejected_alternatives": len(advice["rejected_alternatives"]),
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

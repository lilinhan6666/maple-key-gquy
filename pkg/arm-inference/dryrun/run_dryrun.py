import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

"""Offline, temporary serum-response case with an independent raw-data check and replay."""
import argparse
import csv
import json
import subprocess
import tempfile
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]
PRODUCER = "infer.py"
AUDITOR = "recompute_check.py"
ACTIONS = ["inspect-cols","run-tests","make-report"]


def case_files(inbox):
    inbox.mkdir()
    (inbox/"task.md").write_bytes(b"Compare paired serum CRP and correlate change with exposure.\n")
    rows = [(f"P{i:02d}", 1 + (i % 2), 9+i % 5, 6+i % 4 if i != 4 else "", i*.25) for i in range(1, 17)]
    with (inbox/"serum.csv").open("w", encoding="utf-8", newline="") as sheet:
        writer = csv.writer(sheet, lineterminator="\n")
        writer.writerow(["patient", "arm_code", "pre", "post", "dose"])
        writer.writerows(rows)
    case = {
        "case_id": "Serum-Pilot-07", "trial_table": "serum.csv", "subject": "patient",
        "derive": {"change": "post - pre"},
        "analyses": [
            {"analysis_id": "response", "method": "paired_t", "before": "pre", "after": "post"},
            {"analysis_id": "exposure", "method": "spearman", "x": "dose", "y": "change"},
            {"analysis_id": "groups", "method": "welch_t", "outcome": "change", "group": "arm_code"}
        ],
        "output_contract": {"pairs": {"type": "integer", "selector": "tests.response.n"},
                            "rank_p": "tests.exposure.p_value", "report": "string", "warnings": "array"}
    }
    (inbox/"case.json").write_bytes(json.dumps(case, allow_nan=False).encode())
    return case


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    with Scratch(prefix="serum smoke ") as folder:
        base = Path(folder)
        inbox, work, output = (base/name for name in ("input", "work", "output"))
        case_files(inbox)
        paths = ["--inbox", inbox, "--stage", work, "--publish", output]
        for step in ACTIONS:
            subprocess.run([sys.executable, "-B", TOOLS/PRODUCER, step, *paths], cwd=base, check=True)
        subprocess.run([sys.executable, "-B", TOOLS/AUDITOR, *paths], cwd=base, check=True)
        receipt = json.loads((output/"result.json").read_bytes())
        if receipt["pairs"] != 15 or not receipt["all_present"] or not 0 <= receipt["rank_p"] <= 1:
            raise ValueError("Unexpected serum analysis result")
        replica = base/"replica"
        subprocess.run([sys.executable, "-B", output/"reproduce.py", "--inbox", inbox,
                        "--stage", base/"new work", "--publish", replica], cwd=base, check=True)
        def inventory(folder):
            return {f.relative_to(folder): f.read_bytes() for f in folder.rglob("*") if f.is_file()}
        if inventory(output) != inventory(replica):
            raise ValueError("Replay changed the audited evidence")
    print("Offline serum smoke test and independent replay passed.")


if __name__ == "__main__":
    main()
    print("PASS: offline synthetic verification")

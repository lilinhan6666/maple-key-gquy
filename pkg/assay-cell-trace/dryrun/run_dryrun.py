import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import argparse
import csv
import json
import subprocess
import tempfile
from pathlib import Path


def smoke():
    package = Path(__file__).resolve().parents[1]
    text = (package / "SKILL.md").read_text(encoding="utf-8")
    plan = json.loads(text.partition("```json\n")[2].partition("\n```")[0])
    with Scratch(prefix="serum-proof-") as temporary:
        trial = Path(temporary)
        inbox, work, publish = (trial / n for n in ("input", "work", "output"))
        inbox.mkdir()
        case = {"case_id": "SERUM-42", "output_contract": {"kept": "integer", "warnings": "array"}}
        (inbox / "case.json").write_bytes(json.dumps(case, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        (inbox / "task.md").write_bytes(b"Keep censored serum readings separate from measured zeros.\n")
        (inbox / "serum.csv").write_bytes(
            b"patient,batch,CRP,visit\n001,A,0,03/04/2025\n002,A,<LOD,baseline\n"
            b"003,B,500 ng/mL,baseline\n003,B,0.5 mg/L,baseline\n")
        before = {p.name: p.read_bytes() for p in inbox.iterdir()}
        args = ["--inbox", inbox, "--stage", work, "--publish", publish]
        subprocess.run([sys.executable, "-B", "-S", package / "clean_grid.py", "inspect", *args],
                       cwd=trial, check=True)
        (work / "assay.json").write_bytes(json.dumps(plan, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        for command in ("profile", "sanitize", "normalize", "dedup"):
            subprocess.run([sys.executable, "-B", "-S", package / "clean_grid.py", command, *args],
                           cwd=trial, check=True)
        subprocess.run([sys.executable, "-B", "-S", package / "audit_cells.py", *args],
                       cwd=trial, check=True)
        result = json.loads((publish / "result.json").read_bytes())
        with (publish / "accepted.csv").open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        if (result["status"] != "completed" or result["all_present"] is not True or result["kept"] != 3
                or float(rows[0]["CRP"]) != 0 or rows[1]["CRP"] != "" or rows[1]["CRP_bound"] != "0.002"
                or not any(w["code"] == "AMBIGUOUS_DATE" for w in result["warnings"])):
            raise ValueError("Unexpected result in synthetic CRP fixture")
        rebuilt = trial / "replayed"
        subprocess.run([sys.executable, "-B", "-S", publish / "reproduce.py", "--inbox", inbox, "--stage",
                        trial / "repeat-work", "--publish", rebuilt], cwd=trial, check=True)
        if {p.name: p.read_bytes() for p in rebuilt.iterdir()} != {p.name: p.read_bytes() for p in publish.iterdir()}:
            raise ValueError("The replayed bundle differs from the first delivery")
        if before != {p.name: p.read_bytes() for p in inbox.iterdir()}:
            raise ValueError("Source files changed during the dry run")
    print("Offline CRP dry run and independent replay passed.")


if __name__ == "__main__":
    argparse.ArgumentParser(description="Run the guide's assay example entirely in a temporary directory.").parse_args()
    try:
        smoke()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print("Dry run failed: " + str(error), file=sys.stderr)
        sys.exit(2)
    print("PASS: offline synthetic verification")

import sys; sys.dont_write_bytecode = True

"""A short-lived local work area with explicit cleanup on both success and error."""
import argparse
import secrets
import shutil
import tempfile
from pathlib import Path


class Scratch:
    def __init__(self, *, dir=None, prefix=None):
        base = Path(tempfile.gettempdir()) if dir is None else Path(dir)
        path = base / f"bio_{secrets.token_hex(6)}"
        if path.exists() or path.is_symlink():
            raise FileExistsError("Working directory collision")
        path.mkdir(parents=True, exist_ok=False)
        self.name = str(path)

    def __enter__(self):
        return self.name

    def cleanup(self):
        shutil.rmtree(self.name, ignore_errors=True)

    def __exit__(self, kind, error, trace):
        try:
            return False
        finally:
            self.cleanup()



import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path


def run():
    parser = argparse.ArgumentParser(description="Recreate the audited cleaning bundle from unchanged source files.")
    parser.add_argument("action", nargs="?", choices=["inspect", "build", "run", "deliver", "verify", "finalize"])
    parser.add_argument("--inbox", "--input", type=Path, default=Path("/input"))
    parser.add_argument("--stage", "--work", type=Path, default=Path("/app/work"))
    parser.add_argument("--publish", "--output", type=Path, default=Path("/app/output"))
    parser.add_argument("--lineage", type=Path, help="Use a saved recipe with the installed tool sources")
    parser.add_argument("--plan", type=Path, help="Use the reviewed plan instead of the frozen recipe")
    parser.add_argument("--finalize-values", type=Path, help="Apply reviewed result fields and verify")
    args = parser.parse_args()
    if args.action == "finalize" and not args.finalize_values:
        parser.error("finalize requires --finalize-values FILE")
    inbox, stage, out = (p.resolve() for p in (args.inbox, args.stage, args.publish))
    paths = {inbox, stage, out}
    if len(paths) != 3 or any(paths.intersection(p.parents) for p in paths):
        raise ValueError("Use three separate roots")
    general = ["--inbox", args.inbox, "--stage", args.stage, "--publish", args.publish]
    if args.plan:
        general.extend(["--plan", args.plan])
    if args.finalize_values:
        general.extend(["--finalize-values", args.finalize_values])
    action = args.action or ("finalize" if args.finalize_values else "build")
    last = Path(__file__).read_text(encoding="utf-8").split("\n")[-2]
    scripts = {}
    if args.lineage:
        trace = json.loads(args.lineage.read_bytes())
    elif last.startswith("# bundle "):
        trace, scripts = json.loads(last[9:])
        if set(scripts) != {"_scratch.py", "_m3.py", "_quality.py", "_quantities.py", "_receipts.py",
                            "clean_grid.py", "audit_cells.py", "reproduce.py"}:
            raise ValueError("Incomplete source bundle")
    else:
        trace = None
    with Scratch() as folder:
        local = Path(folder)
        for name, content in scripts.items():
            (local / name).write_bytes(content.encode("utf-8"))
        producer = (local if scripts else Path(__file__).resolve().parent) / "clean_grid.py"
        command = [sys.executable, "-B", "-S", producer, action, *general]
        if not trace or args.plan or action in ("inspect", "verify", "finalize"):
            return subprocess.run(command).returncode

        seals = {p.relative_to(inbox).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in inbox.rglob("*") if p.is_file()}
        if seals != trace["input_hashes"]:
            raise ValueError("Original input bytes changed")
        plan = trace["recipe"]
        case = json.loads((inbox / "case.json").read_bytes())
        overlay = trace.get("work_plan", {})
        named, fallback = stage / "assay.json", stage / "plan.json"
        if named.exists() or fallback.exists():
            selected = json.loads((named if named.exists() else fallback).read_bytes())
            reviewed = {k: v for k, v in selected.items() if k not in ("case_id", "output_contract")}
            if reviewed != overlay:
                return subprocess.run(command).returncode
        elif overlay:
            if any(p.is_symlink() for p in (args.stage, *args.stage.parents, named, fallback)):
                raise ValueError("Keep the work plan in a regular local directory")
            stage.mkdir(parents=True, exist_ok=True)
            with named.open("xb") as stream:
                stream.write(json.dumps(overlay, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        known_links = set(case.get("cell_links", {})) | set(overlay.get("cell_links", {}))
        links = {k: v for k, v in trace["links"].items() if k not in known_links}
        for name, content in (("units", plan["quantities"]), ("links", links)):
            (local / name).write_bytes(json.dumps(content, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        command.extend(["--grain", plan["grain"], "--units", local / "units", "--links", local / "links",
                        "--dedup-policy", plan["dedup_policy"]])
        for flag, role in (("--sheet", "sheets"), ("--key", "identity"), ("--batch", "batches")):
            for name in plan[role]:
                command.extend([flag, name])
        return subprocess.run(command).returncode


if __name__ == "__main__":
    try:
        sys.exit(run())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as issue:
        print("Reproduction stopped: " + str(issue), file=sys.stderr)
        sys.exit(2)

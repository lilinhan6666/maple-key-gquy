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
    parser.add_argument("--inbox", type=Path, default=Path("/input"))
    parser.add_argument("--stage", type=Path, default=Path("/app/work"))
    parser.add_argument("--publish", type=Path, default=Path("/app/output"))
    parser.add_argument("--lineage", type=Path, help="Use a saved recipe with the installed tool sources")
    args = parser.parse_args()
    if args.lineage:
        trace = json.loads(args.lineage.read_bytes())
        scripts = {p.name: p.read_text(encoding="utf-8") for p in Path(__file__).parent.glob("*.py")}
    else:
        last = Path(__file__).read_text(encoding="utf-8").split("\n")[-2]
        if not last.startswith("# bundle "):
            raise ValueError("Use the published reproduce.py or provide --lineage")
        trace, scripts = json.loads(last[9:])
    if set(scripts) != {"_scratch.py", "_m3.py", "_quality.py", "_quantities.py", "_receipts.py", "clean_grid.py", "audit_cells.py", "reproduce.py"}:
        raise ValueError("Incomplete source bundle")
    inbox, stage, out = (p.resolve() for p in (args.inbox, args.stage, args.publish))
    paths = {inbox, stage, out}
    if len(paths) != 3 or any(paths.intersection(p.parents) for p in paths):
        raise ValueError("Use three separate roots")
    seals = {p.relative_to(inbox).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in inbox.rglob("*") if p.is_file()}
    if seals != trace["input_hashes"]:
        raise ValueError("Original input bytes changed")
    stage.mkdir(parents=True, exist_ok=True)
    plan = trace["recipe"]
    case = json.loads((inbox / "case.json").read_bytes())
    with Scratch(dir=stage) as folder:
        local = Path(folder)
        for name, content in scripts.items():
            (local / name).write_bytes(content.encode("utf-8"))
        for name, content in (("units", plan["quantities"]),
                              ("links", {k: v for k, v in trace["links"].items()
                                         if k not in case.get("cell_links", {})})):
            (local / name).write_bytes(json.dumps(content, ensure_ascii=False).encode("utf-8"))
        general = ["--inbox", inbox, "--stage", stage, "--publish", out]
        def flags(option, names):
            return [token for name in names for token in (option, name)]
        for action, extra in (
            ("profile", ["--grain", plan["grain"], *flags("--sheet", plan["sheets"])]),
            ("sanitize", []),
            ("normalize", ["--units", local / "units"]),
            ("dedup", [*flags("--key", plan["identity"]), *flags("--batch", plan["batches"]),
                       "--dedup-policy", plan["dedup_policy"], "--links", local / "links"]),
        ):
            subprocess.run([sys.executable, "-B", "-S", local / "clean_grid.py", action, *general, *extra],
                           check=True)


if __name__ == "__main__":
    try:
        run()
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as issue:
        print("Reproduction stopped: " + str(issue), file=sys.stderr)
        sys.exit(2)

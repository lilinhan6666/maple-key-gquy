import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

import argparse
import fnmatch
import csv
import io
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


def schema(spec):
    if isinstance(spec, dict):
        return {k: v for k, v in spec.items() if k not in ("allowed_files", "required_files")}
    return spec


def publication(case, names):
    names = set(names)
    spec = case["output_contract"]
    policy = spec if isinstance(spec, dict) else {}
    for key in ("allowed_files", "required_files"):
        if key in policy:
            paths = policy[key]
            if not isinstance(paths, list) or any(type(p) is not str or not p or "/" in p or "\\" in p
                                                  or ":" in p or p in (".", "..") for p in paths):
                raise ValueError("Use a list of output basenames for " + key)
    allowed = policy.get("allowed_files")
    public = {name for name in names if not allowed or any(fnmatch.fnmatchcase(name, p) for p in allowed)}
    if "result.json" not in public or any(not any(fnmatch.fnmatchcase(name, p) for name in public)
                                          for p in policy.get("required_files", [])):
        raise ValueError("A required artifact is unavailable or excluded by allowed_files")
    return public


def inventory(directory):
    result = set()
    if directory.is_symlink():
        raise ValueError("Redirected evidence directory")
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ValueError("Expected regular, nonempty delivery files")
        result.add(path.name)
    return result


@contextmanager
def view(case, out, stage, names):
    """Give an auditor the exact whole bundle even when public files are restricted."""
    required = set(names)
    public = publication(case, required)
    if inventory(out) != public:
        raise ValueError("Wrong publication inventory")
    if public == required:
        yield out
        return
    extra = stage / "evidence"
    if inventory(extra) != required - public:
        raise ValueError("Missing or unexpected retained evidence. Supply the original --stage.")
    with Scratch(dir=stage) as temp:
        complete = Path(temp)
        for name in required:
            (complete/name).write_bytes(((out if name in public else extra)/name).read_bytes())
        yield complete


def install(source, out, stage, case, write):
    """Commit the receipt last, restoring previous bytes on failed publication."""
    names = inventory(source)
    public = publication(case, names)
    extra = stage / "evidence"
    if names != public:
        if extra.is_symlink():
            raise ValueError("Redirected working evidence")
        extra.mkdir(exist_ok=True)
        if inventory(extra) - (names - public):
            raise ValueError("Use a fresh work directory for a different file policy")
    if inventory(out) - public:
        raise ValueError("Use a dedicated, clean delivery directory")
    changes = []
    try:
        for name in sorted(names, key=lambda n: n == "result.json"):
            target = (out if name in public else extra) / name
            data = (source/name).read_bytes()
            changes.append((target, target.read_bytes() if target.exists() else None))
            write(target, data)
            if target.read_bytes() != data:
                raise ValueError("Publication read-back failed")
    except (ValueError, OSError):
        for target, old in reversed(changes):
            if old is None:
                target.unlink(missing_ok=True)
            else:
                write(target, old)
        raise


def csv_bytes(columns, rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return output.getvalue().encode()


def launcher(script, steps, settings=None, image=None, preserve_order=False):
    """A self-contained copy of the original toolbox plus the exact non-secret run plan."""
    sources = {p.name: p.read_bytes().decode("utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))}
    from _m3 import STEM, work_plan
    if work_plan():
        settings = {**(settings or {}), STEM+".json": work_plan()}
    plan = json.dumps([script, steps, settings or {}, image], ensure_ascii=True, sort_keys=not preserve_order)
    code = """import sys; sys.dont_write_bytecode = True

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

cli = argparse.ArgumentParser(description="Rebuild into empty work and output directories from original inputs.")
cli.add_argument("--inbox", "--input", type=Path, default=Path("/input"))
cli.add_argument("--stage", "--work", type=Path, required=True)
cli.add_argument("--publish", "--output", type=Path, required=True)
args = cli.parse_args()
inbox, stage, publish = (p.resolve() for p in (args.inbox, args.stage, args.publish))
roots = {inbox, stage, publish}
if len(roots) != 3 or any(roots.intersection(p.parents) for p in roots):
    cli.error("Use three disjoint paths")
for folder in (stage, publish):
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        cli.error("Replay needs empty work and publication directories")
"""
    code += Path(__file__).with_name("_scratch.py").read_text(encoding="utf-8").split('if __name__')[0]
    code += "sources = " + ascii(sources) + "\nscript, steps, files, image = json.loads(" + repr(plan) + ")\n"
    code += '''with Scratch(dir=stage) as temp:
    tools = Path(temp)
    for name, content in sources.items():
        (tools/name).write_bytes(content.encode())
    for name, content in files.items():
        (stage/name).write_bytes(json.dumps(content, ensure_ascii=False).encode())
    if image:
        edited = Path(__file__).with_name(image)
        (stage/"revised.png").write_bytes(edited.read_bytes())
    for step in steps:
        args = [str(stage/token[6:]) if token.startswith("@work/") else token for token in step]
        command = [sys.executable, "-B", tools/script, *args, "--inbox", inbox,
                   "--stage", stage, "--publish", publish]
        result = subprocess.run(command, cwd=tools)
        if result.returncode:
            sys.exit(result.returncode)
'''
    return code.encode("utf-8")


def verify_files(directory, expected):
    for name, data in expected.items():
        if (directory/name).read_bytes() != data:
            raise ValueError("Inconsistent delivery evidence in " + name)


if __name__ == "__main__":
    argparse.ArgumentParser(description="File policy and portable evidence helpers.").parse_args()

import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

import argparse
import base64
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


def launcher(script, steps, settings=None, image=None, source_png=None, final_hash=None):
    """A self-contained copy of the original toolbox plus the exact non-secret run plan."""
    sources = {p.name: p.read_bytes().decode("utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))}
    from _m3 import STEM, work_plan
    if work_plan():
        settings = {**(settings or {}), STEM+".json": work_plan()}
    plan = json.dumps([script, steps, settings or {}, image], ensure_ascii=True, sort_keys=True)
    code = """import sys; sys.dont_write_bytecode = True

import argparse
import base64
import hashlib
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
    code += "final_hash = " + repr(final_hash) + "\n"
    code += "return_png = " + repr(base64.b64encode(source_png) if source_png else None) + "\n"
    code += '''with Scratch(dir=stage) as temp:
    tools = Path(temp)
    for name, content in sources.items():
        (tools/name).write_bytes(content.encode())
    for name, content in files.items():
        (stage/name).write_bytes(json.dumps(content, ensure_ascii=False).encode())
    if image:
        edited = Path(__file__).with_name(image)
        released = edited.read_bytes()
        if hashlib.sha256(released).hexdigest() != final_hash:
            cli.error("The delivered image changed after review")
        # A feathered return must be rebuilt from its pre-composite pixels.
        source = base64.b64decode(return_png, validate=True) if return_png else released
        (stage/"revised.png").write_bytes(source)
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



PROOFS = {"report.md", "audit.csv", "reproduce.py"}


def proof_names(case):
    from _figure_config import native, labels_file
    return {labels_file(case)} if native(case) else PROOFS | {labels_file(case)}


def strip_view(row, before, after):
    """Keep large context sheets bounded. audit_strips/ holds the full 3? windows."""
    if row.get("unlocated") and before.width * before.height > 900000:
        factor = (900000 / (before.width * before.height)) ** .5
        size = tuple(max(1, round(edge * factor)) for edge in before.size)
        return before.resize(size), after.resize(size), (0, 0, *size)
    return before, after, tuple(row["box"])


def label_report(case, entries, review, mode, warnings, stats, image_hash, strip_hashes):
    from _pixels import fold
    from _proof_inputs import require
    text_only = review.get("text_only") is True
    require(type(review.get("entries")) is list and len(review["entries"]) == len(entries),
            "Inconsistent normalized observation record")
    issues = list(dict.fromkeys([*warnings, *review.get("notices", [])]))
    stale = review.get("image_sha256") not in (None, image_hash) or review.get("zoom") not in (None, 3)
    if stale:
        issues.append("Stale image digest or zoom. Recheck the current proof.")
    checks = []
    for row, item in zip(entries, review["entries"]):
        key = row["key"]
        require(isinstance(item, dict) and item.get("key") == key, "Corrupt observation index")
        expected = "\n".join(row["lines"])
        absent = bool(row.get("not_in_figure") or item.get("not_in_figure"))
        erase = row["action"] == "erase"
        fresh = (not stale and item.get("strip_sha256") in (None, strip_hashes[key])
                 and item.get("image_sha256") in (None, image_hash))
        if text_only:
            actual = review["ocr"].get(key, expected)
            source = "tesseract_3x" if key in review["ocr"] else "approved_plan"
            if absent:
                source = "declared_absence"
            elif erase and key not in review["ocr"]:
                source = "deletion_plan_and_pixel_check"
            agrees = fold(actual) == fold(expected)
            # A detected problem must never be promoted by copying the plan into a report.
            if any(msg.rstrip(".").endswith((": " + key, "for " + key, "in " + key)) for msg in issues
                   if any(t in msg.lower() for t in ("conflict", "residual", "blank", "no visible", "no measurable", "protected label"))):
                agrees = False
        else:
            actual = item.get("observed_text")
            if absent or erase:
                agrees = item.get("not_in_figure" if absent else "erased") is True
                actual = "" if agrees else None
            elif not isinstance(actual, str):
                agrees = False
            elif row["action"] == "wrap" or "-" in case["language"]:
                agrees = list(map(fold, actual.splitlines())) == list(map(fold, row["lines"]))
            else:
                agrees = fold(actual) == fold(expected)
            source = ("declared_absence" if (absent and agrees and item.get("_declared_absence"))
                      else "reviewer" if actual is not None else "unobserved")
        verified = fresh and agrees
        if not fresh:
            issues.append(key + ": stale review hash or zoom. Recheck the current proof.")
        if not agrees:
            issues.append(key + (": no confirmed observation." if actual is None else
                                 ": observed wording differs from approval." if not text_only else
                                 ": automatic checks require a closer look."))
        clean_item = {k: v for k, v in item.items() if k != "_declared_absence"}
        check = {"key": key, "box": None if row.get("unlocated") else row["box"],
                 "action": row["action"], "expected": row["lines"], "review": clean_item,
                 "strip_sha256": strip_hashes[key], "verified": verified, "actual_text": actual,
                 "actual_text_source": source, "status": "passed" if verified else "failed"}
        if erase:
            check["erased"] = verified
            if text_only:
                check["review"] = dict(item, erased=None)
        if absent:
            check["not_in_figure"] = True
        checks.append(check)
    count = sum(c["verified"] for c in checks)
    complete = count == len(checks) and bool(checks) and (text_only or not review.get("notices"))
    scope = ("Approved wording and pixel changes were checked. Local OCR is identified per label. "
             "No independent visual review was supplied." if text_only else
             "Reviewer observations were compared with the wording and any supplied hashes.")
    if not entries:
        issues.append("No requested label strings were available for individual verification.")
    return {"case_id": case["case_id"], "scenario": case["scenario"], "target_language": case["language"],
            "image_sha256": image_hash, "visual_verified": complete and not text_only,
            "all_verified": complete, "text_only": text_only, "verification_scope": scope,
            "total_labels": len(entries), "verified_count": count, "pixel_audit": stats,
            "protected_terms": case.get("protected_terms", []), "warnings": issues, "labels": checks, "checks": checks}


def proof_evidence(case, entries, review, routes, mode, warnings, payload, stage):
    from _figure_config import native, labels_file
    text_only = review.get("text_only") is True
    report = {labels_file(case): (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode()}
    if native(case):
        return report
    rows = []
    lines = ["# Label review", "", "Observations are shown as supplied. Unconfirmed labels require review.",
             "", "| Label | Action | Observed text |", "| --- | --- | --- |"]
    if text_only:
        lines[2] = payload["verification_scope"]
        lines[4] = "| Label | Action | Checked text and source |"
    for label, attested, check in zip(entries, review["entries"], payload["checks"]):
        if text_only:
            word = check["actual_text"] + " (" + check["actual_text_source"] + ")"
        elif check.get("not_in_figure"):
            word = "Declared absent"
        else:
            word = attested.get("observed_text") or ("Erasure confirmed" if attested.get("erased") else "Unconfirmed")
        cells = [label["key"], label["action"], word, check["strip_sha256"]]
        rows.append(cells)
        shown = word.replace("|", r"\|").replace("\n", "<br>")
        lines.append(f"| {label['key']} | {label['action']} | {shown} |")
    lines.extend(["", "## Review notes", "", *["- "+note for note in warnings or ["No advisory flags."]]])
    extra = {k: v for k, v in routes.items() if k not in case.get("proof_links", {})}
    steps = [["inspect"], ["plan-ledger"], ["prompt-compile", "--edit-mode", mode], ["diff-strip"],
             ["diff-strip", "--review", "@work/attestation.json", "--links", "@work/routes.json"]]
    if text_only:
        steps[-1] = ["finalize", "--text-only", "--links", "@work/routes.json"]
    raw = None
    if mode == "full_frame":
        raw_hash = payload["pixel_audit"]["candidate"]["image_sha256"]
        if raw_hash != payload["image_sha256"]:
            raw = (stage/"native_returns"/(raw_hash+".png")).read_bytes()
    replay = launcher("proof.py", steps, {"attestation.json": review, "routes.json": extra},
                      case["filename"], raw, payload["image_sha256"])
    return {**report, "report.md": ("\n".join(lines)+"\n").encode(),
            "audit.csv": csv_bytes(["label", "action", "observed", "strip_sha256"], rows), "reproduce.py": replay}


if __name__ == "__main__":
    argparse.ArgumentParser(description="File policy and portable evidence helpers.").parse_args()

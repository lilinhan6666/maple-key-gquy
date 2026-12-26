import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

import argparse
import csv
import io
import json
import re
import subprocess
from _m3 import plan_args
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from _quantities import CLASSES, quantify, scrub, quantity_rules
from _receipts import ARTIFACTS, files_for, assign, delivery_keys, read_object, replace_file, sha, snapshots, read_text


PRODUCTS = ARTIFACTS
OUTPUT_FIELDS = ("spread", "unit", "state", "lower", "upper", "direction", "class")
BATCH_NAME = re.compile(r"(batch|lot|run)(?:[ _-]?(?:id|code|no|number))?", re.I)


def same_observations(work, published):
    """Preserve a verified release only for a retry with unchanged normalized records."""
    try:
        current = read_object(work / "progress.json")
        lineage = read_object((published if (published / "lineage.json").is_file() else work / "evidence") / "lineage.json")
        names = {"source_rows.json", "scrubbed_rows.json", "measured_rows.json"}
        return (current["input_hashes"] == lineage["input_hashes"]
                and set(current["seals"]) == names and current["headers"] == lineage["headers"]
                and all(current["recipe"][key] == lineage["recipe"][key] for key in current["recipe"])
                and all(not (work / name).is_symlink() and sha(work / name) == current["seals"][name]
                        for name in names))
    except (OSError, KeyError, TypeError, ValueError):
        return False


def initialize(opts):
    paths = [p.resolve() for p in (opts.inbox, opts.stage, opts.publish)]
    if len(set(paths)) < 3 or any(set(paths) & set(p.parents) for p in paths):
        raise ValueError("Use separate input, stage and publication directories")
    root, work, dest = paths
    from _m3 import assay_case
    case = assay_case(root, read_object)
    if type(case["case_id"]) not in (str, int):
        raise ValueError("case_id must be text or an integer")
    dest.mkdir(exist_ok=True, parents=True)
    receipt = dest / "result.json"
    if receipt.is_symlink():
        raise ValueError("Expected a regular receipt in the publication directory")
    prior = read_object(receipt) if receipt.is_file() else {}
    if not isinstance(prior, dict) or prior.get("case_id", case["case_id"]) != case["case_id"]:
        raise ValueError("Choose a dedicated delivery directory for this case")
    preserve = False
    if prior.get("status") == "completed" and opts.action == "dedup" and same_observations(work, dest):
        audit = Path(__file__).with_name("audit_cells.py")
        command = [sys.executable, "-B", "-S", audit, "--inbox", root, "--publish", dest, "--stage", work, *plan_args()]
        preserve = subprocess.run(command, capture_output=True).returncode == 0
    if not preserve:
        checkpoint = {"case_id": case["case_id"], "status": "partial", "all_present": False,
                      "provenance": "case.json", "uncertainty": "Coordinate replay pending."}
        replace_file(dest / "result.json", checkpoint)
        files_for(case["output_contract"])
        for field in delivery_keys(case["output_contract"]):
            checkpoint.setdefault(field, None)
        replace_file(dest / "result.json", checkpoint)
    work.mkdir(exist_ok=True, parents=True)
    return root, work, dest, case


def choose(case, name, option, default):
    if name in case and option is not None and case[name] != option:
        raise ValueError(f"The supplied {name} disagrees with the case")
    return case.get(name, option if option is not None else default)


def read_sheets(root, names, hashes):
    if (not isinstance(names, list) or not names or len(names) != len(set(names))
            or not all(isinstance(n, str) for n in names)):
        raise ValueError("Select each input sheet once")
    headers, records, first = {}, [], None
    for name in names:
        if name not in hashes or re.search(r"[:\\\x00-\x1f]", name):
            raise ValueError("Use an input-relative sheet name")
        file = root / name
        sep = {".csv": ",", ".tsv": "\t"}.get(file.suffix.lower())
        if not sep:
            raise ValueError("Expected a CSV or TSV")
        raw = file.read_bytes()
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        buf = io.StringIO(raw.decode(encoding), newline="")
        reader = csv.reader(buf, delimiter=sep, strict=True)
        header = next(reader, [])
        cleaned = [scrub(s) for s in header]
        labels = [label for label, changes in cleaned]
        if (not labels or len(labels) != len(set(labels)) or
                any(not h or min(map(ord, h)) < 32 for h in labels)):
            raise ValueError("Source headings must be distinct and readable after sanitation")
        if first is not None and first != labels:
            raise ValueError("All selected sheets must have the same ordered headings")
        first = labels
        headers[name] = {"bom": raw.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")),
                         "encoding": encoding, "original": header, "names": labels,
                         "changes": [changes for label, changes in cleaned]}
        count = 0
        for count, cells in enumerate(reader, 1):
            if len(cells) != len(labels):
                raise ValueError(f"{name} record {count} has a different width from its header")
            records.append({"sheet": name, "record": count, "cells": cells})
        if not count:
            raise ValueError("No data records in " + name)
    return headers, records


def sanitize_rows(records, headers):
    output = []
    for row in records:
        cells = []
        labels = headers[row["sheet"]]["names"]
        for name, raw in zip(labels, row["cells"]):
            text, flags = scrub(raw)
            cells.append({"sheet": row["sheet"], "record": row["record"], "column": name,
                          "raw": raw, "clean": text, "changes": flags})
        output.append(cells)
    return output


def extend_columns(labels, rules):
    if not isinstance(rules, dict) or not rules.keys() <= set(labels):
        raise ValueError("Each measurement needs a known source column")
    extra = []
    for name in labels:
        if name in rules:
            extra.extend(name + "__" + suffix for suffix in OUTPUT_FIELDS)
            extra.append(name + "_bound")
    if set(extra) & set(labels) or len(extra) != len(set(extra)):
        raise ValueError("Generated measurement columns would replace original data")
    return labels + extra


def normalize_rows(rows, rules):
    for cells in rows:
        for cell in cells:
            rule = rules.get(cell["column"])
            if rule:
                cell.update(quantify(cell["clean"], rule["assume"], rule["target"], rule))
                cell["class"] = CLASSES[cell["state"]]
                if cell.get("zero_protected"):
                    cell["warning"] = "ZERO_PROTECTED"
                if "soft_range" in rule and cell["state"] == "observed":
                    low, high = (Decimal(str(x)) for x in rule["soft_range"])
                    if not low <= Decimal(cell["value"]) <= high:
                        cell["warning"] = "SOFT_RANGE"
            else:
                cell.update(state="text", value=cell["clean"], spread=None, origin=None,
                            destination=None, multiplier=None, shift=None)
                date = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](?:\d{2}|\d{4})", cell["clean"])
                if date and 1 <= int(date[1]) <= 12 and 1 <= int(date[2]) <= 12 and int(date[1]) != int(date[2]):
                    cell.update(value=cell["raw"], warning="AMBIGUOUS_DATE")
    return rows


def signature(cells):
    def comparable(cell):
        if cell["state"] == "observed":
            spread = cell["spread"]
            return "observed", Decimal(cell["value"]), None if spread is None else Decimal(spread)
        if cell["state"] == "interval":
            return "interval", Decimal(cell["lower"]), Decimal(cell["upper"])
        return cell["state"], cell["clean"]
    return tuple(comparable(cell) for cell in cells)


def classify(rows, recipe, labels):
    identity, batches = recipe["identity"], recipe["batches"]
    if not isinstance(identity, list) or not identity or not isinstance(batches, list):
        raise ValueError("Provide at least one identity field and a list of batch keys")
    keys = identity + batches
    if len(set(keys)) != len(keys) or not set(keys) <= set(labels) - set(recipe["quantities"]):
        raise ValueError("Choose distinct, non-measurement identifier and batch columns")
    if any(BATCH_NAME.fullmatch(name) and name not in keys for name in labels):
        raise ValueError("Include each batch, lot and run identifier in the key")
    groups = defaultdict(list)
    for cells in rows:
        text = {c["column"]: c["clean"] for c in cells}
        key = tuple(text[k] for k in keys)
        for cell in cells:
            cell.update(disposition="incomplete", representative=None)
        if all(key):
            groups[key].append(cells)
    policy = recipe["dedup_policy"]
    if policy not in ("exact", "most_complete", "hold", "authority"):
        raise ValueError("Unknown deduplication policy")
    authority = recipe.get("authority")
    if policy == "authority":
        if not isinstance(authority, dict) or set(authority) != {"column", "priority"}:
            raise ValueError("Declare authority.column and authority.priority")
        column, order = authority["column"], authority["priority"]
        if ((column != "sheet" and column not in labels) or not isinstance(order, list) or not order
                or not all(isinstance(v, str) and v for v in order) or len(order) != len(set(order))):
            raise ValueError("Choose a known authority column with unique values in preferred order")

    def rank(cells):
        if policy == "most_complete":
            return sum(c.get("class") in ("observed", "not_detected", "censored") or
                       (c["state"] == "text" and c["clean"].upper() not in ("", "NA", "ND", "N/A", "NULL"))
                       for c in cells)
        if policy == "authority":
            value = cells[0]["sheet"] if column == "sheet" else cells[labels.index(column)]["clean"]
            return len(order)-order.index(value) if value in order else 0
        return 1

    for group in groups.values():
        best = max(map(rank, group))
        candidates = [cells for cells in group if rank(cells) == best]
        blocked = len(group) > 1 and (policy == "hold" or len({signature(cells) for cells in candidates}) > 1)
        winner = (min(candidates, key=lambda cells: tuple(c["raw"] for c in cells))
                  if policy in ("most_complete", "authority") else candidates[0])
        leader = winner[0]
        for cells in group:
            if blocked:
                fate = "conflict"
            elif cells is winner:
                fate = "kept"
            elif signature(cells) == signature(winner):
                fate = "duplicate"
            else:
                fate = "superseded"
            for cell in cells:
                cell["disposition"] = fate
                if fate in ("duplicate", "superseded"):
                    cell["representative"] = [leader["sheet"], leader["record"]]
    return rows


def csv_text(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerows(rows)
    return stream.getvalue()


def summary(totals, states, warnings, recipe):
    def label(value):
        return str(value).replace("|", r"\|").replace("\n", " ").replace("\r", " ")
    lines = ["# Assay cleaning report", "", "Record grain is " + recipe["grain"] + ".",
             "Deduplication policy is " + recipe["dedup_policy"] + ".", "",
             "| Disposition or total | Count |", "| --- | ---: |"]
    lines += [f"| {name} | {value} |" for name, value in totals.items()]
    lines += ["", "## Measurement states", "", "| Assay | State | Source cells |", "| --- | --- | ---: |"]
    for name in sorted(states):
        for state in sorted(states[name]):
            lines.append(f"| {label(name)} | {state} | {states[name][state]} |")
    lines += ["", "## Review notes", "", "No missing or censored measurement was imputed.",
              "A spread uses the unit scale alone. Date order requires confirmation from the source.",
              "Source cells include repeated and held records. Counts describe records, not independent subjects."]
    if warnings:
        lines += ["", "| Sheet | Record | Column | Advisory |", "| --- | ---: | --- | --- |"]
        lines += [f"| {label(w['sheet'])} | {w['record']} | {label(w['column'])} | {w['code']} |"
                  for w in warnings]
    else:
        lines.append("No advisory flags were recorded.")
    return "\n".join(lines) + "\n"


def bundle(trace):
    tools = Path(__file__).resolve().parent
    sources = {name: (tools / name).read_bytes().decode("utf-8") for name in
               ("_scratch.py", "_m3.py", "_quality.py", "_quantities.py", "_receipts.py", "audit_cells.py", "clean_grid.py", "reproduce.py")}
    return sources["reproduce.py"] + "# bundle " + json.dumps([trace, sources], separators=(",", ":"), allow_nan=False) + "\n"


def emit_tables(directory, rows, columns, recipe):
    states = {name: Counter() for name in recipe["quantities"]}
    counts = dict(kept=0, conflicts=0, duplicates=0, superseded=0, records=len(rows), coordinates=0)
    warnings = []
    keys = recipe["identity"] + recipe["batches"]
    retained, held = [], []
    lineage = [["sheet", "record", "key", "disposition", "representative_sheet", "representative_record"]]
    with (directory / "coordinates.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for cells in rows:
            extra = []
            for cell in cells:
                if cell["column"] in states:
                    extra.extend([cell["spread"], cell["destination"], cell["state"],
                                  cell.get("lower"), cell.get("upper"), cell.get("direction"),
                                  cell["class"], cell.get("bound")])
                    states[cell["column"]][cell["state"]] += 1
                if cell.get("zero_protected") and cell.get("warning") != "ZERO_PROTECTED":
                    warnings.append({"sheet": cell["sheet"], "record": cell["record"], "column": cell["column"],
                                     "code": "ZERO_PROTECTED"})
                if "warning" in cell:
                    warnings.append({"sheet": cell["sheet"], "record": cell["record"], "column": cell["column"],
                                     "code": cell["warning"]})
                out.write(json.dumps(cell, ensure_ascii=False, allow_nan=False) + "\n")
                counts["coordinates"] += 1
            origin = cells[0]
            facts = {c["column"]: c["clean"] for c in cells}
            fate = origin["disposition"]
            lineage.append([origin["sheet"], origin["record"], json.dumps([facts[k] for k in keys], ensure_ascii=False, allow_nan=False),
                            fate, *(origin["representative"] or ["", ""])])
            if fate in ("duplicate", "superseded"):
                counts["duplicates" if fate == "duplicate" else "superseded"] += 1
                continue
            counts["conflicts" if fate == "conflict" else "kept"] += 1
            (held if fate == "conflict" else retained).append([c["value"] for c in cells] + extra)
    for name, body in (("accepted.csv", retained), ("conflicts.csv", held)):
        if recipe["dedup_policy"] in ("most_complete", "authority"):
            body.sort(key=lambda record: tuple(value or "" for value in record))
        replace_file(directory / name, csv_text([columns, *body]))
    audit = [["column", "class", "state", "count"]]
    for field in sorted(states):
        audit.extend([field, CLASSES[s], s, count] for s, count in sorted(states[field].items()))
    replace_file(directory / "state_audit.csv", csv_text(audit))
    replace_file(directory / "row_audit.csv", csv_text(lineage))
    replace_file(directory / "report.md", summary(counts, states, warnings, recipe))
    from _quality import ledgers
    for name, payload in ledgers(cell for cells in rows for cell in cells).items():
        replace_file(directory/name, payload.decode("utf-8"))
    return counts, {key: dict(value) for key, value in states.items()}, warnings


def commit_publication(source, destination, names):
    """Retain the prior bytes until all files, including the receipt, pass read-back."""
    if any(p.is_symlink() or not p.is_file() or p.name not in names for p in destination.iterdir()):
        raise ValueError("Use a clean delivery directory dedicated to this case")
    with Scratch(dir=source.parent) as directory:
        backup = Path(directory)
        changed = []
        try:
            for name in names:
                target = destination / name
                if target.exists():
                    replace_file(backup / name, target.read_bytes())
                data = (source / name).read_bytes()
                replace_file(target, data)
                changed.append(name)
                if target.read_bytes() != data:
                    raise ValueError("Published file differs from the audited candidate")
        except (OSError, ValueError):
            for name in reversed(changed):
                saved = backup / name
                if saved.exists():
                    replace_file(destination / name, saved.read_bytes())
                else:
                    (destination / name).unlink(missing_ok=True)
            raise


def publish(opts, case, root, work, dest, receipt, rows, labels):
    recipe = receipt["recipe"]
    recipe["identity"] = choose(case, "identity", opts.key, [])
    recipe["batches"] = choose(case, "batches", opts.batch, [])
    recipe["dedup_policy"] = choose(case, "dedup_policy", opts.dedup_policy, "exact")
    if recipe["dedup_policy"] == "authority":
        recipe["authority"] = case["authority"]
    columns = extend_columns(labels, recipe["quantities"])
    rows = classify(rows, recipe, labels)
    link_map = read_object(opts.links) if opts.links else {}
    if not isinstance(link_map, dict):
        raise ValueError("Supply field links as a JSON object")
    for token in opts.link:
        key, sep, selector = token.partition("=")
        if not sep or key in link_map:
            raise ValueError("Expected one link per requested field")
        link_map[key] = selector
    if any(p.name not in PRODUCTS or not p.is_file() or p.is_symlink() for p in dest.iterdir()):
        raise ValueError("Choose a publication directory dedicated to this case")
    with Scratch(dir=work) as folder:
        release = Path(folder) / "completed"
        release.mkdir()
        totals, states, warnings = emit_tables(release, rows, columns, recipe)
        allowed = files_for(case["output_contract"])
        evidence = dict(counts=totals, states=states, grain=recipe["grain"], warnings=warnings)
        for name in PRODUCTS[:-1]:
            location = name if name in allowed else "stage/evidence/" + name
            evidence[name.split(".")[0]] = case.get("_delivery_names", {}).get(name, location)
        result, links = assign(case, link_map, evidence)
        lineage = {"case_id": case["case_id"], "input_hashes": receipt["input_hashes"],
                   "headers": receipt["headers"], "recipe": recipe, "counts": totals, "links": links}
        from _m3 import work_plan
        if work_plan():
            lineage["work_plan"] = work_plan()
        lineage["warnings"] = warnings
        replace_file(release / "lineage.json", lineage)
        replace_file(release / "reproduce.py", bundle(lineage))
        result["all_present"] = (set(delivery_keys(case["output_contract"])) <= result.keys()
                                 and all((release / name).is_file() and (release / name).stat().st_size > 0
                                         for name in PRODUCTS[:-1]))
        replace_file(release / "result.json", result)
        gate = Path(__file__).with_name("audit_cells.py")
        omitted = tuple(name for name in PRODUCTS if name not in allowed)
        check_dir = release
        if omitted:
            check_dir = Path(folder) / "selected"
            check_dir.mkdir()
            remainder = Path(folder) / "diverted" / "evidence"
            remainder.mkdir(parents=True)
            commit_publication(release, check_dir, allowed)
            commit_publication(release, remainder, omitted)
        run = subprocess.run([sys.executable, "-B", "-S", gate, "--inbox", root, "--candidate", "--publish", check_dir,
                              "--stage", Path(folder) / "diverted", *plan_args()], check=False)
        if run.returncode:
            raise ValueError("The independent coordinate audit rejected the candidate")
        if omitted:
            evidence_dir = work / "evidence"
            if evidence_dir.is_symlink() or evidence_dir.resolve().parent != work:
                raise ValueError("Use a local work evidence directory")
            evidence_dir.mkdir(exist_ok=True)
            previous = {p.name: p.read_bytes() for p in evidence_dir.iterdir()
                        if p.is_file() and not p.is_symlink() and p.name in omitted}
            commit_publication(release, evidence_dir, omitted)
        try:
            commit_publication(release, dest, allowed)
        except (OSError, ValueError):
            if omitted:
                for name in omitted:
                    if name in previous:
                        replace_file(evidence_dir / name, previous[name])
                    else:
                        (evidence_dir / name).unlink(missing_ok=True)
            raise
        print(json.dumps(totals, allow_nan=False))


def run(opts):
    if opts.action == "build":
        # Start with a fresh profile even if an older plan left sealed stages.
        for action in ("profile", "sanitize", "normalize", "dedup"):
            run(argparse.Namespace(**{**vars(opts), "action": action}))
        return
    root, work, dest, case = initialize(opts)
    receipt_path = work / "progress.json"
    if opts.action == "profile":
        replace_file(receipt_path, {})
        hashes = snapshots(root)
        if (root / "task.md").exists():
            read_text(root / "task.md")
        resource = root / "environment" / "resources.yaml"
        if resource.exists():
            read_text(resource)
        sheets = choose(case, "sheets", opts.sheet, [])
        grain = choose(case, "grain", opts.grain, "individual")
        if grain not in ("individual", "aggregate"):
            raise ValueError("Specify individual or aggregate grain")
        headers, rows = read_sheets(root, sheets, hashes)
        profile = {"headers": headers, "records": dict(Counter(r["sheet"] for r in rows)),
                   "grain": grain, "input_hashes": hashes}
        replace_file(work / "overview.json", profile)
        log = {"input_hashes": hashes, "headers": headers, "recipe": {"sheets": sheets, "grain": grain}}
        artifact = "source_rows.json"
        print(json.dumps({"sheets": len(sheets), "records": len(rows), "grain": grain}, allow_nan=False))
    else:
        log = read_object(receipt_path)
        if not log or log["input_hashes"] != snapshots(root):
            raise ValueError("Repeat profile after an input revision")
        required = {"sanitize": "source_rows.json", "normalize": "scrubbed_rows.json",
                    "dedup": "measured_rows.json"}[opts.action]
        if required not in log["seals"] or sha(work / required) != log["seals"][required]:
            raise ValueError("Rebuild the missing or changed prerequisite " + required)
        rows = read_object(work / required)
        labels = next(iter(log["headers"].values()))["names"]
        if opts.action == "dedup":
            publish(opts, case, root, work, dest, log, rows, labels)
            return
        order = ["source_rows.json", "scrubbed_rows.json", "measured_rows.json"]
        log["seals"] = {f: log["seals"][f] for f in order[:order.index(required)+1]}
        replace_file(receipt_path, log)
        if opts.action == "sanitize":
            rows = sanitize_rows(rows, log["headers"])
            artifact = "scrubbed_rows.json"
        else:
            rules = choose(case, "quantities", read_object(opts.units) if opts.units else None, {})
            extend_columns(labels, rules)
            rows = normalize_rows(rows, quantity_rules(rules, case))
            log["recipe"]["quantities"] = rules
            artifact = "measured_rows.json"
        print(f"Wrote {len(rows)} records to {artifact}")
    if snapshots(root) != log["input_hashes"]:
        raise ValueError("Inputs changed while processing")
    replace_file(work / artifact, rows)
    log.setdefault("seals", {})[artifact] = sha(work / artifact)
    replace_file(receipt_path, log)


def cli():
    parser = argparse.ArgumentParser(description="Clean an assay table while preserving every source coordinate.")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--inbox", type=Path, default=Path("/input"))
    shared.add_argument("--stage", type=Path, default=Path("/app/work"))
    shared.add_argument("--publish", type=Path, default=Path("/app/output"))
    choices = parser.add_subparsers(dest="action", required=True)
    inventory = argparse.ArgumentParser(add_help=False)
    inventory.add_argument("--sheet", action="append", help="relative CSV or TSV, repeat for matching sheets")
    inventory.add_argument("--grain", choices=["individual", "aggregate"], help="unit of record")
    scale = argparse.ArgumentParser(add_help=False)
    scale.add_argument("--units", type=Path, help="JSON map of measurement columns to assume/target units")
    reconcile = argparse.ArgumentParser(add_help=False)
    reconcile.add_argument("--dedup-policy", choices=["exact", "most_complete", "authority", "hold"],
                           help="select the rule for repeated complete keys")
    reconcile.add_argument("--key", action="append", help="identifier component, repeat for composite keys")
    reconcile.add_argument("--batch", action="append", help="batch column, repeat for multiple dimensions")
    reconcile.add_argument("--link", action="append", default=[], help="result field=selector, repeatable")
    reconcile.add_argument("--links", type=Path, help="JSON file of nested field links")
    choices.add_parser("inspect", parents=[shared], help="inventory actual files and draft a work plan")
    choices.add_parser("build", parents=[shared, inventory, scale, reconcile],
                       help="profile, sanitize, normalize and independently audit a fresh release")
    choices.add_parser("verify", parents=[shared], help="recompute the release from source cells")
    choices.add_parser("profile", parents=[shared, inventory], help="freeze input hashes and inspect headers")
    choices.add_parser("sanitize", parents=[shared], help="remove encoding artifacts and record each repair")
    choices.add_parser("normalize", parents=[shared, scale], help="classify and rescale declared measurements")
    choices.add_parser("dedup", parents=[shared, reconcile], help="partition rows and verify the publication")
    return parser


def _main():
    try:
        run(cli().parse_args())
    except (OSError, ValueError, IndexError, KeyError, TypeError, ArithmeticError, AttributeError,
            RuntimeError, csv.Error) as exc:
        print(f"Cleaning stopped: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(_main))

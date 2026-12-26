import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

import argparse
import csv
import hashlib
import re
import json
import os
import sqlite3
import subprocess
from _m3 import plan_args
import tempfile
from pathlib import Path

import _contrasts as summaries
import collection


FILES = {"members": "analytic.csv", "losses": "exclusions.json", "statistics": "estimates.json",
         "coordinates": "points.csv", "graphic": "comparison.svg", "narrative": "comparison.md",
         "provenance": "trace.json"}
PARAMETERS = ("roster", "readings", "mirror", "roster_copy", "key", "assay_key", "arm", "value",
              "unit", "qc", "accept", "floor", "ceiling")


_KINDS = {
    "string": (str,), "boolean": (bool,), "null": (type(None),),
    "integer": (int,), "number": (int, float), "object": (dict,), "array": (list,),
}
_FIXED = {"case_id", "status", "all_present", "provenance", "uncertainty"}


def _field_name(key):
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Contract field names must be nonempty strings")
    return key


def _required_names(names):
    if not isinstance(names, list):
        raise ValueError("A required declaration must be a list of field names")
    if len({_field_name(key) for key in names}) != len(names):
        raise ValueError("Repeated field in required declaration")
    return names


def requirements(contract):
    from _bundle import schema
    contract = schema(contract)
    """Return each requested spelling and its descriptor, including reserved fields."""
    if isinstance(contract, dict) and len(contract) == 1:
        wrapper, payload = next(iter(contract.items()))
        if wrapper in ("fields", "required_fields") and isinstance(payload, (list, dict)):
            contract = payload
    if isinstance(contract, list):
        declared = {}
        for field in contract:
            if isinstance(field, dict):
                rule = field.copy()
                name = _field_name(rule.pop("name", None))
            else:
                name, rule = _field_name(field), {}
            if name in declared:
                raise ValueError(f"Duplicate contract field {name!r}")
            declared[name] = rule
        return declared
    if not isinstance(contract, dict):
        raise ValueError("Specify output_contract as a field list or an object")
    if isinstance(contract.get("properties"), dict) or isinstance(contract.get("required"), list):
        if contract.get("type", "object") != "object":
            raise ValueError("The result schema must describe an object")
        fields = contract.get("properties", {})
        if not isinstance(fields, dict):
            raise ValueError("Schema properties must be an object")
        declared = fields.copy()
        for name in _required_names(contract.get("required", [])):
            declared.setdefault(name, {})
    else:
        declared = contract.copy()
    for key in declared:
        _field_name(key)
    return declared


def _check_value(value, rule, location):
    if isinstance(rule, str):
        # Free-form field descriptions carry no machine-checkable type.
        rule = {"type": rule} if rule in _KINDS else {}
    if not isinstance(rule, dict):
        raise ValueError(f"Invalid descriptor for {location!r}")
    if "type" in rule:
        kind = rule["type"]
        declared = kind if isinstance(kind, list) else [kind]
        if not all(isinstance(k, str) and k in _KINDS for k in declared):
            raise ValueError(f"Unsupported type for {location!r}")
        if not any(type(value) in _KINDS[k] for k in declared):
            raise ValueError(f"Expected {kind} for {location!r}")
    if "items" in rule:
        if not isinstance(value, list):
            raise ValueError(f"Expected an array for {location!r}")
        for index, item in enumerate(value):
            _check_value(item, rule["items"], f"{location}[{index}]")
    if {"properties", "required", "additionalProperties"}.intersection(rule):
        members = rule.get("properties", {})
        if not isinstance(value, dict) or not isinstance(members, dict):
            raise ValueError(f"Expected object properties for {location!r}")
        for key in _required_names(rule.get("required", [])):
            if key not in value:
                raise ValueError(f"Missing nested field {location}.{key}")
        for key, child in value.items():
            if key in members:
                _check_value(child, members[key], f"{location}.{key}")
            elif rule.get("additionalProperties") is False:
                raise ValueError(f"Unexpected nested field {location}.{key}")


def _lookup(evidence, selector):
    if selector.startswith("/"):
        if re.search(r"~(?![01])", selector):
            raise ValueError(f"Invalid JSON pointer escape in {selector!r}")
        parts = [s.replace("~1", "/").replace("~0", "~") for s in selector[1:].split("/")]
    else:
        parts = selector.split(".")
        if not all(parts):
            raise ValueError(f"Empty step in evidence selector {selector!r}")
    node = evidence
    for part in parts:
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif (isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", part)
              and len(part) <= len(str(len(node))) and int(part) < len(node)):
            node = node[int(part)]
        else:
            raise ValueError(f"No evidence at {selector!r}")
    return node


def _resolve(evidence, mapping):
    if isinstance(mapping, str) and mapping:
        return _lookup(evidence, mapping)
    if isinstance(mapping, list) and mapping:
        return [_resolve(evidence, item) for item in mapping]
    if isinstance(mapping, dict) and mapping:
        return {_field_name(k): _resolve(evidence, v) for k, v in mapping.items()}
    raise ValueError("Each branch of a binding must end in an evidence selector")


def compose(case, evidence, assignments, explicit):
    """Resolve the case, external mapping and CLI bindings without overwriting any."""
    fields = requirements(case["output_contract"])
    result = {"case_id": case["case_id"], "status": "completed", "all_present": False,
              "provenance": "trace.json", "uncertainty": "Descriptive estimates only. The sensitivity analysis omits flagged readings."}
    wiring = {}

    def register(key, selection):
        if key in _FIXED or key not in fields:
            raise ValueError(f"Field cannot be bound by the caller: {key!r}")
        if key in wiring:
            raise ValueError(f"Multiple bindings for {key!r}")
        wiring[key] = selection

    for mapping in (case.get("cohort_bindings", {}), {} if explicit is None else explicit):
        if not isinstance(mapping, dict):
            raise ValueError("Bindings must form an object keyed by requested fields")
        for key, selection in mapping.items():
            register(key, selection)
    for option in assignments or ():
        key, separator, selection = option.partition("=")
        if not separator:
            raise ValueError("Use --bind FIELD=SELECTOR")
        register(key, selection)

    for key, descriptor in fields.items():
        if key not in _FIXED:
            if key not in wiring:
                if key not in evidence:
                    raise ValueError(f"Missing evidence binding for {key!r}")
                wiring[key] = ("/" + key.replace("~", "~0").replace("/", "~1")
                               if "." in key or key.startswith("/") else key)
            result[key] = _resolve(evidence, wiring[key])
        _check_value(result[key], descriptor, key)
    json.dumps(result, allow_nan=False)
    return result, wiring


def _unique(pairs):
    data = {}
    for name, item in pairs:
        if name in data:
            raise ValueError(f"Repeated JSON key {name!r}")
        data[name] = item
    return data


def _invalid(token):
    raise ValueError(f"Invalid JSON constant {token}")


def _read(path):
    return json.loads(path.read_bytes(),
                      object_pairs_hook=_unique, parse_constant=_invalid)


def _replace(path, body):
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    scratch = Path(handle.name)
    try:
        with handle:
            handle.write(body.encode("utf-8") if isinstance(body, str) else body)
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


def _write(path, data):
    _replace(path, json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def _roots(opts):
    paths = [getattr(opts, key).resolve() for key in ("inbox", "stage", "publish")]
    for i, path in enumerate(paths):
        if any(path == other or path in other.parents or other in path.parents for other in paths[:i]):
            raise ValueError("Choose three separate, non-nested directories")
    if not paths[0].is_dir():
        raise ValueError("The input directory is missing")
    for dest in paths[1:]:
        dest.mkdir(exist_ok=True, parents=True)
    return paths


def same_cohort(stage, published):
    """Do not carry a completed receipt across a changed cohort or an invalid checkpoint."""
    try:
        record = _read(stage / "intake_index.json")
        steps = ["scan", "join-clean", "analyze", "plot", "deliver"]
        if record["ready"] != steps[1:] or len(record["chain"]) != len(steps):
            return False
        previous = None
        for step, expected in zip(steps, record["chain"]):
            if not isinstance(expected, str):
                return False
            source = published if step == "deliver" else stage
            previous = _checkpoint(stage, step, record, previous, source, expected)
        return True
    except (OSError, KeyError, TypeError, ValueError):
        return False


def _begin(inbox, publish, retry_stage=None):
    manifest = inbox / "case.json"
    if manifest.is_symlink() or manifest.resolve().parent != inbox:
        raise ValueError("case.json must be a regular input file")
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, _read))
    if not isinstance(case, dict) or type(case.get("case_id")) not in (int, str):
        raise ValueError("Supply a string or integer case_id")
    receipt = publish / "result.json"
    if receipt.is_symlink():
        raise ValueError("Expected a regular receipt in the publication directory")
    prior = _read(receipt) if receipt.is_file() else {}
    if not isinstance(prior, dict) or prior.get("case_id", case["case_id"]) != case["case_id"]:
        raise ValueError("Choose a dedicated delivery directory for this case")
    preserve = False
    if prior.get("status") == "completed" and retry_stage is not None and same_cohort(retry_stage, publish):
        audit = Path(__file__).with_name("audit_delivery.py")
        command = [sys.executable, "-B", "-S", audit, "--inbox", inbox, "--publish", publish, "--stage", retry_stage, *plan_args()]
        preserve = subprocess.run(command, capture_output=True).returncode == 0
    if not preserve:
        partial = {"case_id": case["case_id"], "status": "partial", "all_present": False,
                   "provenance": "case.json", "uncertainty": "Cohort verification pending."}
        result_path = publish / "result.json"
        _write(result_path, partial)
        for field in requirements(case["output_contract"]):
            partial.setdefault(field, None)
        _write(result_path, partial)
    return case


def _selection(opts):
    plan = {field: getattr(opts, field) for field in PARAMETERS}
    if not all(plan[k] for k in ("roster", "readings", "key", "arm", "value", "unit")):
        raise ValueError("Supply roster, readings, key, arm, value and unit for a descriptive join")
    if plan["assay_key"] is None:
        plan["assay_key"] = plan["key"]
    if plan["accept"] is not None and plan["qc"] is None:
        raise ValueError("Specify --qc when setting --accept")
    if plan["accept"] is None:
        plan["accept"] = "PASS"
    for field in ("key", "assay_key", "arm", "value", "unit", "accept", "qc"):
        value = plan[field]
        if value is not None and (not value.strip() or any(ord(c) < 32 for c in value)):
            raise ValueError(f"Invalid {field} label")
    if plan["key"] == plan["arm"] or len({plan["assay_key"], plan["value"], plan["qc"]}) != 3:
        raise ValueError("Use distinct columns for identifiers, arms, readings and QC within a table")
    if plan["accept"] != plan["accept"].strip():
        raise ValueError("Use a trimmed QC token")
    return plan


def _load_members(stage):
    with (stage / FILES["members"]).open("r", newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != list(summaries.MEMBER_FIELDS):
            raise ValueError("Unexpected analytic columns. Repeat join-clean.")
        return list(reader)


def _publish(opts, case, seals, inbox, stage, publish):
    plan = _read(stage / "selection.json")
    estimates = _read(stage / FILES["statistics"])
    losses = _read(stage / FILES["losses"])
    evidence = dict(estimates, excluded=len(losses), omissions=losses, endpoint=plan["value"],
                    units=plan["unit"], documents=FILES, report=FILES["narrative"],
                    plot=FILES["graphic"], png="comparison.png")
    explicit = _read(opts.bindings) if opts.bindings is not None else {}
    final, wiring = compose(case, evidence, opts.bind, explicit)
    provenance = {"input_seals": seals, "selection": plan, "wiring": wiring}

    # Only a full candidate that passes the separate disk reader may replace the checkpoint.
    with Scratch(dir=stage) as directory:
        candidate = Path(directory)
        for key in ("members", "losses", "statistics", "coordinates", "graphic"):
            src = stage / FILES[key]
            if src.is_symlink() or src.resolve().parent != stage:
                raise ValueError("Stage artifacts must be local regular files")
            _replace(candidate / FILES[key], src.read_bytes())
        from _cohort_evidence import hydrate, reconciliation_ledgers, render_png
        report = summaries.narrative(estimates, plan, losses).encode()
        _replace(candidate / FILES["narrative"], hydrate(report, case, {**evidence, **final}, inbox))
        _replace(candidate/"comparison.png", render_png((candidate/"comparison.svg").read_bytes()))
        for name, data in reconciliation_ledgers(losses, estimates).items():
            _replace(candidate/name, data)
        _write(candidate / FILES["provenance"], provenance)
        final["all_present"] = (set(requirements(case["output_contract"])) <= final.keys()
                                and all((candidate / name).is_file() and (candidate / name).stat().st_size > 0
                                        for name in FILES.values()))
        from _study import legacy_replay
        from _bundle import install
        _replace(candidate/"reproduce.py", legacy_replay(case, provenance, False))
        _write(candidate / "result.json", final)
        checker = Path(__file__).with_name("audit_delivery.py")
        check = subprocess.run([sys.executable, "-B", checker, "--inbox", inbox,
                                "--candidate", "--publish", candidate, "--stage", stage, *plan_args()], stdout=subprocess.PIPE, check=False)
        if check.returncode:
            raise ValueError("Candidate failed independent audit. Delivery was withheld.")
        install(candidate, publish, stage, case, _replace)


SNAPSHOTS = {"join-clean": ("selection.json", "analytic.csv", "exclusions.json"),
             "analyze": ("estimates.json",), "plot": ("points.csv", "comparison.svg"),
             "deliver": (*FILES.values(), "result.json")}


def _checkpoint(stage, step, record, previous, directory, expected=None):
    """Keep immutable content-addressed copies, with no clock or host-dependent fields."""
    vault = stage / "checkpoints"
    if vault.is_symlink() or vault.resolve().parent != stage:
        raise ValueError("Checkpoints must stay in the stage directory")
    vault.mkdir(exist_ok=True)
    if step == "scan":
        payload = {k: record[k] for k in ("input_seals", "catalog")}
    else:
        payload = {}
        for name in SNAPSHOTS[step]:
            source = directory / name
            if source.is_symlink() or source.resolve().parent != directory or not source.is_file():
                raise ValueError("Missing or redirected stage evidence")
            payload[name] = source.read_bytes().decode("utf-8")
    data = {"step": step, "previous": previous, "snapshot": payload}
    body = (json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(",", ":")) + "\n").encode("utf-8")
    seal = hashlib.sha256(body).hexdigest()
    path = vault / (seal + ".json")
    if path.is_symlink() or (expected is not None and (expected != seal or not path.is_file())):
        raise ValueError(f"Changed or missing checkpoint for {step}. Repeat that step.")
    if path.exists():
        if path.read_bytes() != body:
            raise ValueError(f"Corrupt checkpoint for {step}. Use a clean stage directory.")
    else:
        with path.open("xb") as stream:
            stream.write(body)
    return seal


def execute(opts):
    inbox, stage, publish = _roots(opts)
    case = _begin(inbox, publish, stage if opts.action == "deliver" else None)
    from _study import active, run
    if active(case):
        return run(opts, inbox, stage, publish, case, False, _replace)
    action = opts.action
    index = stage / "intake_index.json"
    if action == "scan":
        _write(index, {})
    seals = collection.capture(inbox)
    if action == "scan":
        task = inbox / "task.md"
        task.read_text(encoding=collection.encoding(task))
        resources = inbox / "environment" / "resources.yaml"
        if resources.is_file():
            resources.read_text(encoding=collection.encoding(resources))
        catalog = collection.explore(inbox, seals)
        if collection.capture(inbox) != seals:
            raise ValueError("An input changed during scan")
        record = {"input_seals": seals, "catalog": catalog, "ready": []}
        record["chain"] = [_checkpoint(stage, "scan", record, None, stage)]
        _write(index, record)
        print(json.dumps(catalog, ensure_ascii=True))
        return
    record = _read(index)
    if record.get("input_seals") != seals:
        raise ValueError("Input files changed. Repeat scan and the affected steps.")
    # Invalidate downstream evidence before a rerun, including a rerun that fails.
    sequence = ["join-clean", "analyze", "plot", "deliver"]
    required = sequence[:sequence.index(action)]
    if record["ready"][:len(required)] != required:
        raise ValueError("Complete the preceding step first: " + required[-1])
    previous = None
    for pos, step in enumerate(["scan", *required]):
        previous = _checkpoint(stage, step, record, previous, stage, record["chain"][pos])
    record["chain"] = record["chain"][:len(required)+1]
    record["ready"] = required
    if action != "deliver":
        _write(index, record)
    if action == "join-clean":
        plan = _selection(opts)
        kept, losses = collection.reconcile(inbox, plan)
        _replace(stage / FILES["members"], summaries.table_text(summaries.MEMBER_FIELDS, kept))
        _write(stage / FILES["losses"], losses)
        _write(stage / "selection.json", plan)
        print(f"Eligible {len(kept)}, excluded {len(losses)}")
    elif action == "analyze":
        estimates = summaries.compare(_load_members(stage))
        _write(stage / FILES["statistics"], estimates)
        print(f"Primary {estimates['primary']['count']}, sensitivity {estimates['sensitivity']['count']}")
    elif action == "plot":
        estimates = _read(stage / FILES["statistics"])
        plan = _read(stage / "selection.json")
        coordinates = summaries.table_text(summaries.POINT_FIELDS, summaries.series_pairs(estimates))
        _replace(stage / FILES["coordinates"], coordinates)
        _replace(stage / FILES["graphic"], summaries.dotplot(estimates, plan))
        print("Wrote points.csv and comparison.svg")
    elif action == "deliver":
        _publish(opts, case, seals, inbox, stage, publish)
    try:
        source = publish if action == "deliver" else stage
        if action == "deliver" and isinstance(case["output_contract"], dict) and "allowed_files" in case["output_contract"]:
            from _bundle import view
            with view(case, publish, stage, [*FILES.values(), "result.json", "reproduce.py", "comparison.png", "missing.json", "duplicates.json", "mismatches.json", "outliers.json"]) as whole:
                record["chain"].append(_checkpoint(stage, action, record, previous, whole))
            record["ready"].append(action)
            _write(index, record)
            return
        record["chain"].append(_checkpoint(stage, action, record, previous, source))
    except (OSError, ValueError):
        _begin(inbox, publish)
        raise
    record["ready"].append(action)
    _write(index, record)


def interface():
    cli = argparse.ArgumentParser(description="Reconcile two patient tables and compare arm summaries.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--inbox", type=Path, default=Path("/input"), help="read-only case directory")
    common.add_argument("--stage", type=Path, default=Path("/app/work"), help="intermediate directory")
    common.add_argument("--publish", type=Path, default=Path("/app/output"), help="delivery directory")
    actions = cli.add_subparsers(dest="action", required=True)
    actions.add_parser("scan", parents=[common], help="checkpoint the case and inventory tables")
    join = actions.add_parser("join-clean", parents=[common], help="match identifiers and explain exclusions")
    join.add_argument("--roster", help="CSV or database::table containing the arms")
    join.add_argument("--readings", help="CSV or database::table containing measurements")
    join.add_argument("--mirror", action="append", default=[], help="another copy of readings, repeatable")
    join.add_argument("--roster-copy", action="append", default=[], help="another copy of the roster, repeatable")
    join.add_argument("--key", help="roster identifier column")
    join.add_argument("--assay-key", help="measurement identifier column, defaults to --key")
    join.add_argument("--arm", help="roster grouping column")
    join.add_argument("--value", help="numeric endpoint column")
    join.add_argument("--unit", help="measurement unit for display")
    join.add_argument("--qc", help="quality code column in readings")
    join.add_argument("--accept", help="accepted quality code, default PASS")
    join.add_argument("--floor", help="inclusive lower QC bound")
    join.add_argument("--ceiling", help="inclusive upper QC bound")
    actions.add_parser("analyze", parents=[common], help="compute both analysis populations")
    actions.add_parser("plot", parents=[common], help="draw paired means and export plot data")
    deliver = actions.add_parser("deliver", parents=[common], help="bind the contract, verify and publish")
    deliver.add_argument("--bind", action="append", default=[], metavar="NAME=SELECTOR",
                         help="assign one exact result key to an evidence path, repeatable")
    deliver.add_argument("--bindings", type=Path, help="JSON mapping for composite or unusual result fields")
    return cli


def _main():
    try:
        execute(interface().parse_args())
    except (ValueError, OSError, KeyError, TypeError, IndexError, ArithmeticError, AttributeError,
            csv.Error, sqlite3.Error, RecursionError) as problem:
        print(f"Cohort step stopped: {problem}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(_main))

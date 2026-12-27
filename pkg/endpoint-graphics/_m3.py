import sys; sys.dont_write_bytecode = True

"""Clinical study intake, evidence-bound result fields and atomic local publication."""
import argparse
import fnmatch
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

from _scratch import Scratch


ENTRY = "figure"
AUDIT = "audit_figure"
FINISH = {"write-caption", "build", "run"}
FIELDS = set(("svg png pdf index caption kind error n point_count dpi figure figure_png figure_svg figure_pdf "
              "caption_txt caption_md plot_json summary_json report_md reproduce_py reproduce.py N sample_size").split())
SYSTEM = {"case_id", "status", "all_present", "contract_valid", "output_contract_check",
          "sources", "artifacts", "change_record", "uncertainty", "provenance", "warnings"}
TYPES = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,),
         "object": (dict,), "array": (list,), "null": (type(None),), "path": (str,), "file": (str,)}
_LINKED = set()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encoded(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2)+"\n").encode()


def read(path):
    def unique(items):
        obj = dict(items)
        require(len(obj) == len(items), "Repeated JSON field")
        return obj
    require(path.is_file() and not path.is_symlink(), "Missing regular file " + path.name)
    return json.loads(path.read_bytes(), object_pairs_hook=unique,
                      parse_constant=lambda k: require(False, "Nonfinite JSON value"))


def safe_name(name, patterns=False):
    require(type(name) is str and name and not re.search(r"[:\\\x00-\x1f]", name) and
            all(p not in ("", ".", "..") for p in name.split("/")) and
            (patterns or not re.search(r"[*?\[\]]", name)), "Expected a safe relative artifact name")
    return name


def link(path):
    return path.is_symlink() or (path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 1024)


def safe_path(path):
    path = Path(path)
    require(".." not in path.parts and not any(link(p) for p in (path, *path.parents)),
            "Linked paths and parent traversal are not allowed")
    return path.resolve()


def write(path, data):
    safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".bio_" + secrets.token_hex(6))
    try:
        with tmp.open("xb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def files(root):
    result = {}
    require(not link(root) and (not root.exists() or root.is_dir()), "Expected a local directory")
    for path in sorted(root.rglob("*")):
        require(not link(path), "Linked evidence is not supported")
        if path.is_dir():
            continue
        require(path.is_file(), "Only regular evidence files are supported")
        result[safe_name(path.relative_to(root).as_posix())] = path
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(paths):
    return [{"path": name, "sha256": digest(path.read_bytes()), "bytes": path.stat().st_size}
            for name, path in sorted(paths.items())]


def parse(spec):
    """Separate result descriptors from file policies without silently weakening a required field."""
    policy = spec if isinstance(spec, dict) else {}
    for name in ("required_files", "allowed_files"):
        items = policy.get(name, [])
        require(type(items) is list and len(set(items)) == len(items), "Expected unique " + name)
        for item in items:
            safe_name(item, True)
    rules, required = {}, set()

    def collect(items, mandatory=True):
        if isinstance(items, list):
            entries = [(s.get("name", s.get("key")), s) if isinstance(s, dict) else (s, {}) for s in items]
        else:
            require(isinstance(items, dict), "Use named fields or a list of field descriptors")
            entries = list(items.items())
        for key, rule in entries:
            require(type(key) is str and key.strip() and key not in rules, "Invalid or repeated result field")
            if isinstance(rule, dict):
                flag = rule.get("required", mandatory)
                if isinstance(flag, list):
                    flag = mandatory
                require(type(flag) is bool, "A field requirement must be boolean or a list of child names")
            else:
                flag = mandatory
            rules[key] = rule
            if flag:
                required.add(key)
    if isinstance(spec, list):
        collect(spec)
    elif isinstance(spec, dict):
        if "properties" in spec or "required" in spec:
            require(spec.get("type", "object") == "object" and isinstance(spec.get("properties", {}), dict),
                    "Expected an object result schema")
            collect(spec.get("properties", {}), False)
            names = spec.get("required", [])
            require(isinstance(names, list) and len(set(names)) == len(names), "Malformed required list")
            for k in names:
                require(type(k) is str and k.strip(), "Invalid required field")
                required.add(k)
                rules.setdefault(k, {})
        else:
            if "fields" in spec:
                collect(spec["fields"])
            extras = {k: v for k, v in spec.items() if k not in
                      ("required_fields", "fields", "required_files", "allowed_files", "additionalProperties")}
            collect(extras)
        if "required_fields" in policy:
            other = policy["required_fields"]
            if isinstance(other, list) and all(type(k) is str for k in other):
                require(len(set(other)) == len(other) and all(k.strip() for k in other), "Invalid required_fields")
                for k in other:
                    rules.setdefault(k, {})
                    required.add(k)
            else:
                collect(other)
    else:
        raise ValueError("Expected an output contract")
    return rules, required, policy.get("required_files", []), policy.get("allowed_files", [])


def validate(value, rule, name):
    if isinstance(rule, str):
        rule = {"type": rule} if rule in TYPES else {}
    if not isinstance(rule, dict):
        require(rule is None or encoded(value) == encoded(rule), "Result constant changed: " + name)
        return
    kind = rule.get("type")
    if kind:
        kinds = kind if isinstance(kind, list) else [kind]
        require(all(t in TYPES for t in kinds) and any(type(value) in TYPES[t] for t in kinds),
                "Wrong value type for " + name)
        if type(value) is str and ("file" in kinds or "path" in kinds):
            safe_name(value)
    if "const" in rule:
        require(encoded(value) == encoded(rule["const"]), "Wrong constant for " + name)
    if "enum" in rule:
        require(any(encoded(value) == encoded(x) for x in rule["enum"]), "Unexpected value for " + name)
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        require(math.isfinite(value) and rule.get("minimum", -math.inf) <= value <= rule.get("maximum", math.inf),
                "Numeric value out of range for " + name)
    if isinstance(value, str):
        require(len(value) >= rule.get("minLength", 0) and len(value) <= rule.get("maxLength", len(value))
                and (not rule.get("pattern") or re.search(rule["pattern"], value)), "Invalid text for " + name)
    if isinstance(value, list):
        require(rule.get("minItems", 0) <= len(value) <= rule.get("maxItems", len(value)), "Array length: " + name)
        for item in value:
            validate(item, rule.get("items", {}), name)
    if isinstance(value, dict):
        props = rule.get("properties", {})
        children = rule.get("required", [])
        require(not isinstance(children, list) or set(children) <= value.keys(), "Missing child of " + name)
        require(rule.get("additionalProperties", True) or value.keys() <= props.keys(), "Unknown child of " + name)
        for key in value.keys() & props.keys():
            validate(value[key], props[key], name+"."+key)


def native(case):
    """Only let a calculation bind fields it can derive from the evidence."""
    rules, mandatory, _, _ = parse(case.get("output_contract", {}))
    linked = _LINKED | set(case.get("figure_links", {}))
    fields = {}
    for key, rule in rules.items():
        if key == "pdf" and key not in mandatory | linked:
            continue
        if key not in FIELDS | linked | {"case_id", "all_present", "status", "uncertainty", "provenance"}:
            continue
        if isinstance(rule, dict):
            rule = rule.copy()
            if isinstance(rule.get("required"), bool):
                del rule["required"]
        fields[key] = rule
    return dict(case, output_contract=fields)


def intake(inbox, stage):
    import csv
    import sqlite3
    from _data import TEXT, DATABASE, database, inventory_table
    local, warnings = files(inbox), []
    try:
        case = read(inbox/"case.json") if "case.json" in local else {}
        require(isinstance(case, dict), "Expected an object")
    except (ValueError, OSError):
        warnings.append("Review the case file before planning.")
        case = {}
    if "task.md" not in local:
        warnings.append("Advisory: task.md absent. Review the case and dictionary.")
    starter = dict(case)
    starter.setdefault("case_id", "SERUM-01")
    starter.setdefault("output_contract", {})
    lines = ["# Clinical assay intake", "", "| Attachment | Bytes | SHA-256 |", "| --- | ---: | --- |"]

    def row(values):
        return "| " + " | ".join(str(v).replace("|", r"\|").replace("\n", " ").replace("\r", " ")
                                  for v in values) + " |"

    lines.extend(row((item["path"], item["bytes"], item["sha256"])) for item in inventory(local))
    lines += ["", "## Briefs and dictionaries", ""]
    lines += ["- " + name for name in local if Path(name).suffix.lower() in (".md", ".txt", ".json")]
    tables = []
    for name, path in local.items():
        ext = path.suffix.lower()
        try:
            if ext in DATABASE:
                with database(path) as (_, names):
                    tables.extend((name, t) for t in names)
            elif ext in TEXT:
                tables.append((name, None))
        except (sqlite3.Error, ValueError, OSError) as exc:
            warnings.append(f"{name}: {exc}")
    measures = 0
    for name, table in tables:
        lines += ["", "## " + name + (" / "+table if table else ""), "",
                  "| Column | Inferred type | Nonmissing | Missing | Markers | Measured zeros | Distinct | Range or examples |",
                  "| --- | --- | ---: | ---: | --- | ---: | ---: | --- |"]
        try:
            for profile in inventory_table(local[name], table):
                measures += profile[1] == "numeric"
                lines.append(row(profile))
        except (sqlite3.Error, csv.Error, OSError, ValueError, OverflowError) as exc:
            warnings.append(f"{name}: {exc}")
    if not tables:
        warnings.append("No data tables available.")
    if len(tables) > 1 or measures > 1:
        warnings.insert(0, f"AMBIGUOUS: {len(tables)} tables, {measures} numeric columns. "
                        "Verify source, table, columns and units. Do not select the first by default.")
    elif len(tables) == 1 and "source" not in starter:
        starter["source"], table = tables[0]
        if table:
            starter["table"] = table
    lines.extend(["", "## Warnings", "", *["- "+w for w in warnings]])
    write(stage/"figure_digest.md", ("\n".join(lines)+"\n").encode())
    for name in ("figure.starter.json", "starter.json"):
        write(stage/name, encoded(starter))
    print(json.dumps({"sources": len(local), "tables": len(tables), "warnings": warnings[:5],
                      "digest": "figure_digest.md", "plan": "figure.starter.json"}))


def matches(name, policy):
    return not policy or any(fnmatch.fnmatchcase(name, pattern) for pattern in policy)


def envelope(case, original, manual, sources, paths, *, interim=False):
    rules, required, must_have, allowed = parse(case.get("output_contract", {}))
    protected = SYSTEM | set(original)
    require(not protected.intersection(manual), "Computed evidence and control fields are read-only")
    require(all(type(k) is str and k.strip() for k in manual), "Empty field name")
    if isinstance(case.get("output_contract"), dict) and case["output_contract"].get("additionalProperties") is False:
        require(manual.keys() <= rules.keys(), "Unknown field in a closed result schema")
    require(type(case["case_id"]) in (str, int) and case["case_id"] == original["case_id"], "Wrong case identifier")
    record = {**original, **manual}
    for key, rule in rules.items():
        if key not in record and isinstance(rule, dict) and rule.get("value") not in (None, ""):
            record[key] = rule["value"]
    warnings = [] if any(s["path"] == "task.md" for s in sources) else [
        "Advisory: task.md absent. Verify measurement definitions against the case and dictionary."]
    record.update(sources=sources, artifacts=inventory(paths), warnings=warnings)
    record.setdefault("uncertainty", "Review the declared assay conditions and any evidence limitations.")
    record["change_record"] = {"operation": ENTRY, "artifact_count": len(record["artifacts"]),
                               "mapped_fields": sorted(manual), "values_sha256": digest(encoded(manual))}
    check = {"needs_agent_mapping": [], "missing_files": [], "invalid_fields": [],
             "computed_fields": sorted(original), "mapped_fields": sorted(manual)}
    record["output_contract_check"] = check
    record.update(status="completed", contract_valid=True, all_present=True)
    available = set(paths) | {"result.json"}
    require(all(matches(name, allowed) for name in available), "Output outside allowed_files")
    for pattern in must_have:
        if not any(fnmatch.fnmatchcase(name, pattern) for name in available):
            check["missing_files"].append(pattern)
    for key, rule in rules.items():
        kind = rule.get("type") if isinstance(rule, dict) else rule
        types = kind if isinstance(kind, list) else [kind]
        if key not in record or key in required and (
                record[key] is None and "null" not in types or type(record[key]) is str and not record[key].strip()):
            if key in required:
                check["needs_agent_mapping"].append(key)
            continue
        try:
            validate(record[key], rule, key)
            if record[key] is not None and ("file" in types or "path" in types):
                name = safe_name(record[key])
                require(name in available or any(p.startswith(name+"/") for p in available), "Missing path")
        except (ValueError, TypeError, KeyError, ArithmeticError):
            check["invalid_fields"].append(key)
    if interim or any(check[k] for k in ("needs_agent_mapping", "missing_files", "invalid_fields")):
        record.update(status="partial", contract_valid=False, all_present=False)
    return record


def change_option(args, flag, value):
    if flag in args:
        index = args.index(flag)
        args[index+1] = str(value)
    else:
        args.extend([flag, str(value)])


def option(args, flag, default=None):
    return args[args.index(flag)+1] if flag in args else default


def invoke(main, argv):
    before = sys.argv
    try:
        sys.argv = argv
        try:
            return main() or 0
        except SystemExit as status:
            return status.code or 0
    finally:
        sys.argv = before


def split_release(root, stage, case, names):
    _, _, _, allowed = parse(case.get("output_contract", {}))
    delivered = files(root)
    delivered.pop("result.json", None)
    if allowed:
        for name in names:
            if not matches(name, allowed):
                require(stage is not None, "Supply --stage to verify evidence excluded by allowed_files")
                path = stage/"evidence"/safe_name(name)
                require(safe_path(path).is_file() and path.stat().st_size, "Missing retained evidence")
                delivered[name] = path
    return delivered


def audit_view(main, argv, inbox, stage, out, case, record):
    check = record["output_contract_check"]
    require(record.get("contract_valid") is True, "A partial result cannot pass the final audit")
    manual = {k: record[k] for k in check["mapped_fields"]}
    core = {k: record[k] for k in check["computed_fields"]}
    core.update(status="completed", all_present=True)
    _LINKED.update(core.keys()-SYSTEM)
    native_names = check["native_artifacts"]
    require(len(native_names) == len(set(native_names)), "Repeated artifact path")
    disk = split_release(out, stage, case, native_names)
    public = {k: v for k, v in disk.items() if matches(k, parse(case.get("output_contract", {}))[3])}
    expected = envelope(case, core, manual, inventory(files(inbox)), public)
    expected["output_contract_check"]["native_artifacts"] = native_names
    require(encoded(expected) == encoded(record), "Inconsistent result fields, source hashes or artifact inventory")
    with Scratch() as folder:
        raw = Path(folder)
        for name in native_names:
            target = raw/safe_name(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(disk[name], target)
        write(raw/"result.json", encoded(core))
        require(set(disk) == set(native_names), "Unexpected publication inventory")
        change_option(argv, "--publish", raw)
        return invoke(main, argv)


def commit(out, stage, paths, record, diverted):
    """Commit the receipt last. Restore every previous byte on any interrupted installation."""
    old = files(out)
    prior = read(old["result.json"]) if "result.json" in old else {}
    require(prior.get("case_id", record["case_id"]) == record["case_id"], "Output belongs to another case")
    owned = set()
    for item in prior.get("artifacts", []):
        name = safe_name(item["path"])
        require(name != "result.json", "The receipt cannot be its own attachment")
        if name in old and name not in paths:
            require(item["bytes"] == old[name].stat().st_size and item["sha256"] == digest(old[name].read_bytes()),
                    "A previous attachment changed outside the publication workflow")
        owned.add(name)
    unrelated = set(old)-owned-set(paths)-{"result.json"}
    require(not unrelated, "Unexpected files in release. Keep unrelated material outside publication.")
    updates = [(out/k, v.read_bytes()) for k, v in sorted(paths.items())]
    updates += [(stage/"evidence"/k, v.read_bytes()) for k, v in sorted(diverted.items())]
    updates += [(out/k, None) for k in sorted(owned-set(paths)) if k in old]
    updates.append((out/"result.json", encoded(record)))
    rollback = []
    try:
        for path, data in updates:
            safe_path(path)
            rollback.append((path, path.read_bytes() if path.exists() else None))
            if data is None:
                path.unlink()
            else:
                write(path, data)
                if path.suffix == ".sh":
                    path.chmod(0o755)
                require(path.read_bytes() == data, "Release verification failed")
    except BaseException:
        for path, data in reversed(rollback):
            if data is None:
                path.unlink(missing_ok=True)
            else:
                write(path, data)
        raise


def publish(case, inbox, stage, out, folder, additions):
    core = read(folder/"result.json")
    require(core.get("status") == "completed" and core.get("all_present") is True, "Incomplete native evidence")
    paths = files(folder)
    paths.pop("result.json")
    computed = sorted(paths)
    allowed = parse(case.get("output_contract", {}))[3]
    public = {k: v for k, v in paths.items() if matches(k, allowed)}
    diverted = {k: v for k, v in paths.items() if k not in public}
    record = envelope(case, core, additions, inventory(files(inbox)), public)
    record["output_contract_check"]["native_artifacts"] = computed
    if record["contract_valid"]:
        commit(out, stage, public, record, diverted)
        return 0
    pending = stage/"pending"
    for key, old in files(pending).items():
        if key not in public:
            old.unlink()
    for name, source in public.items():
        write(pending/name, source.read_bytes())
    for name, source in diverted.items():
        write(stage/"evidence"/name, source.read_bytes())
    write(pending/"result.json", encoded(record))
    write(out/"result.json", encoded(record))
    print(json.dumps(record["output_contract_check"]), file=sys.stderr)
    return 2


def finalize(case, inbox, stage, out, updates, spec):
    current = read(out/"result.json")
    pending = not current.get("contract_valid")
    source = stage/"pending" if pending else out
    require(encoded(current) == encoded(read(source/"result.json")), "The pending receipt changed")
    check = current["output_contract_check"]
    names = check["native_artifacts"]
    manual = {k: current[k] for k in check["mapped_fields"]}
    manual.update(updates)
    core = {k: current[k] for k in check["computed_fields"]}
    core.update(status="completed", all_present=True)
    paths = {k: v for k, v in files(source).items() if k != "result.json"}
    require(current["sources"] == inventory(files(inbox)) and current["artifacts"] == inventory(paths),
            "Input or evidence changed before finalization")
    record = envelope(case, core, manual, current["sources"], paths)
    record["output_contract_check"]["native_artifacts"] = names
    require(record["contract_valid"], "Invalid or missing required values: " + str(record["output_contract_check"]))
    with Scratch() as tmp:
        candidate = Path(tmp)
        for name, path in paths.items():
            target = candidate/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        write(candidate/"result.json", encoded(record))
        args = [sys.executable, "-B", Path(__file__).with_name(AUDIT+".py"), "--inbox", inbox,
                "--stage", stage, "--publish", candidate]
        if spec is not None:
            args.extend(["--spec", spec])
        require(subprocess.run(args).returncode == 0, "Independent verification rejected the proposed mapping")
    commit(out, stage, paths, record, {})
    print("Verified and committed the requested study fields.")
    return 0


def execute(main, checking):
    _LINKED.clear()
    aliases = {"--input": "--inbox", "--work": "--stage", "--output": "--publish", "--plan": "--spec"}
    argv = []
    flags = {"--publish", "--stage", "--inbox", "--finalize-values", "--spec", "--link"}
    for token in sys.argv:
        key, sep, value = token.partition("=")
        key = aliases.get(key, key)
        argv.extend([key, value] if sep and key in flags else [key if not sep else token])
    if "--help" in argv or "-h" in argv or (len(argv) < 2 and not checking):
        if "--finalize-values" in argv or (len(argv)>1 and argv[1] in ("inspect", "intake")):
            parser = argparse.ArgumentParser(description="Inspect sources or finalize verified result fields.")
            from _record import paths
            paths(parser)
            parser.add_argument("--finalize-values", type=Path)
            parser.print_help()
            return 0
        return invoke(main, argv)
    for flag in flags-{"--link"}:
        require(argv.count(flag) <= 1, "Repeated path option")
    inbox = safe_path(option(argv, "--inbox", "/input"))
    out = safe_path(option(argv, "--publish", "/app/output"))
    stage = None if checking and "--stage" not in argv else safe_path(option(argv, "--stage", "/app/work"))
    roots = [inbox, out] + ([stage] if stage is not None else [])
    candidate = checking and "--candidate" in argv and out.parent == stage and out.name.startswith("bio_")
    require(len(set(roots)) == len(roots) and (not any(set(roots).intersection(p.parents)
             for p in roots) or candidate and inbox not in stage.parents and stage not in inbox.parents),
             "Use separate input, work and output directories")
    action = argv[1] if len(argv) > 1 else ""
    if not checking and action in ("inspect", "intake"):
        if "--spec" in argv:
            read(safe_path(option(argv, "--spec")))
        intake(inbox, stage)
        return 0
    if not (inbox/"case.json").is_file():
        return invoke(main, argv)
    case = read(inbox/"case.json")
    require(type(case) is dict, "Expected a case object")
    if checking:
        if not (out/"result.json").exists():
            return invoke(main, argv)
        record = read(out/"result.json")
        if "--candidate" in argv:
            require("output_contract_check" not in record and any(re.fullmatch(r"bio_[0-9a-f]{12}", p.name)
                    for p in (out, *out.parents)), "Only an isolated producer draft can use candidate verification")
            argv.remove("--candidate")
            _LINKED.update(record.keys()-SYSTEM)
            return invoke(main, argv)
        return audit_view(main, argv, inbox, stage, out, case, record)
    files(out)
    if stage.exists():
        files(stage)
    for pos, arg in enumerate(argv):
        if arg == "--link":
            _LINKED.add(argv[pos+1].split("=", 1)[0])
    values = {}
    if "--finalize-values" in argv:
        pos = argv.index("--finalize-values")
        values = read(safe_path(argv[pos+1]))
        require(type(values) is dict, "Supply a top-level JSON object")
        del argv[pos:pos+2]
        if action not in FINISH:
            return finalize(case, inbox, stage, out, values, option(argv, "--spec"))
    final = action in FINISH
    if not final:
        status = invoke(main, argv)
        receipt = out/"result.json"
        if receipt.exists():
            current = read(receipt)
            if current.get("status") == "partial" and "contract_valid" not in current:
                fields = parse(case.get("output_contract", {}))[0]
                for key in fields.keys()-SYSTEM:
                    current.setdefault(key, None)
                state = envelope(case, current, {}, inventory(files(inbox)), {}, interim=True)
                write(receipt, encoded(state))
        return status
    stage.mkdir(parents=True, exist_ok=True)
    old = read(out/"result.json") if (out/"result.json").is_file() else {}
    require(old.get("case_id", case.get("case_id")) == case.get("case_id"), "Publication belongs to another case")
    with Scratch() as temp:
        candidate = Path(temp)/"release"
        change_option(argv, "--publish", candidate)
        result = invoke(main, argv)
        if result:
            if (candidate/"result.json").is_file() and not old.get("contract_valid"):
                current = read(candidate/"result.json")
                if current.get("status") == "partial":
                    write(out/"result.json", encoded(envelope(case, current, {}, inventory(files(inbox)), {}, interim=True)))
            return result
        return publish(case, inbox, stage, out, candidate, values)


def entry(main, checking=False):
    try:
        return execute(main, checking)
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, AttributeError, IndexError,
            ArithmeticError, RecursionError, re.error) as error:
        print("Evidence check failed: " + str(error), file=sys.stderr)
        return 2
    finally:
        _LINKED.clear()


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()

import sys; sys.dont_write_bytecode = True

"""Clinical study intake, evidence-bound result fields and atomic local publication."""
import argparse
import csv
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


ENTRY = "clean_grid"
AUDIT = "audit_cells"
STEM = "assay"
FINISH = {"dedup", "build"}
FIELDS = set("counts states grain warnings accepted conflicts coordinates row_audit state_audit report lineage reproduce".split())
PRIVATE = ENTRY in {"clean_grid", "infer", "cohort", "series", "proof"}
SYSTEM = {"case_id", "status", "all_present", "contract_valid", "output_contract_check",
          "sources", "artifacts", "change_record", "uncertainty", "provenance", "warnings"}
TYPES = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,),
         "object": (dict,), "array": (list,), "null": (type(None),), "path": (str,), "file": (str,)}
_ACTIVE = False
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


_PLAN_PATH = None
_OVERLAY = {}


def cli_paths(argv):
    """Canonicalize the three root options before dispatch to a domain parser."""
    aliases = {"--input": "--inbox", "--work": "--stage", "--output": "--publish"}
    paths = {"--inbox", "--stage", "--publish", "--plan", "--finalize-values"}
    params, seen, remaining = [], set(), [argv[0]]
    tokens = iter(argv[1:])
    for token in tokens:
        name, sep, value = token.partition("=")
        flag = aliases.get(name, name)
        if flag not in paths:
            remaining.append(token)
            continue
        require(flag not in seen, "Repeated path option " + flag)
        seen.add(flag)
        value = value if sep else next(tokens, "")
        require(value and not value.startswith("--"), "Expected a path for " + flag)
        params.extend([flag, value])
    return remaining + params


def select_plan(argv, stage, out):
    """Choose a single overlay. The input identity and contract are authoritative."""
    global _PLAN_PATH, _OVERLAY
    if "--plan" in argv:
        index = argv.index("--plan")
        path = safe_path(argv[index+1])
        del argv[index:index+2]
    else:
        path = next((p for p in (stage/(STEM+".json"), stage/"plan.json")
                     if p.exists() or link(p)), None)
        if path is None:
            return
        path = safe_path(path)
    require(out not in path.parents, "Keep the study plan outside the publication directory")
    values = read(path)
    require(type(values) is dict, "Expected a JSON object for the study plan")
    _PLAN_PATH = path
    _OVERLAY = {k: v for k, v in values.items() if k not in ("case_id", "output_contract")}
    encoded(_OVERLAY)


def work_plan():
    """Return the portable study options without a path or protected metadata."""
    return _OVERLAY.copy()


def plan_args():
    return ["--plan", str(_PLAN_PATH)] if _PLAN_PATH is not None else []


def assay_options(raw, inbox):
    """Resolve aliases before merging, so a work alias can override a case default."""
    values = dict(raw)
    for key, aliases in {
            "sheets": ("sheet", "table", "data", "file", "files", "trial_table", "input_file"),
            "identity": ("subject", "subject_id", "id", "key", "keys", "id_column"),
            "batches": ("batch", "batch_id", "batch_columns"),
            "quantities": ("measurements", "units")}.items():
        if key not in values:
            for alias in aliases:
                if alias in values and isinstance(values[alias], dict if key == "quantities" else (str, list)):
                    values[key] = values[alias]
                    break
        if key != "quantities" and isinstance(values.get(key), str):
            values[key] = [values[key]]

    def relative(name):
        if not isinstance(name, str):
            return name
        path = Path(name)
        if path.is_absolute():
            for root in (inbox, Path("/input")):
                try:
                    return path.relative_to(root).as_posix()
                except ValueError:
                    pass
        return name.removeprefix("/input/").removeprefix("./")

    if isinstance(values.get("sheets"), list):
        values["sheets"] = [relative(s) for s in values["sheets"]]

    def rule(item, units=False):
        if not isinstance(item, dict):
            return item
        data = {k: v for k, v in item.items() if k not in ("notes", "description", "comments", "case_id")}
        if units:
            for key, aliases in {"assume": ("source_unit", "input_unit", "from", "unit"),
                                 "target": ("target_unit", "output_unit", "to")}.items():
                for alias in aliases:
                    if alias in data:
                        data.setdefault(key, data.pop(alias))
            if "limits" in data:
                data["limits"] = rule(data["limits"])
        return data

    if isinstance(values.get("quantities"), dict):
        values["quantities"] = {field: rule(item, True) for field, item in values["quantities"].items()}
    if "authority" in values:
        values["authority"] = rule(values["authority"])
    return values


def load_case(inbox, reader=read):
    """Apply object overrides recursively, keeping arrays and scalar values atomic."""
    def merge(base, overlay):
        result = dict(base)
        for key, value in overlay.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                value = merge(base[key], value)
            result[key] = value
        return result

    case = reader(inbox/"case.json")
    require(type(case) is dict, "Expected a case object")
    overlay = work_plan()
    if _PLAN_PATH is not None and reader is not read:
        # Independent auditors may require exact decimal parsing for both files.
        raw = reader(_PLAN_PATH)
        overlay = {k: v for k, v in raw.items() if k not in ("case_id", "output_contract")}
    return merge(assay_options(case, inbox), assay_options(overlay, inbox))


def assay_case(inbox, reader):
    """Keep file selectors and provenance aligned with the public delivery policy."""
    case = load_case(inbox, reader)
    if not _ACTIVE:
        case.pop("_delivery_names", None)
        return case
    spec = case.get("output_contract", {})
    allowed = parse(spec)[3]
    names = set(PRODUCTS.values())
    locations = {name: name if matches(name, allowed) else "stage/evidence/" + name for name in names}
    for target, source in artifact_aliases(spec, names).items():
        if matches(target, allowed):
            locations[source] = target
    return dict(native(case), _delivery_names=locations)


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


def artifact_targets(spec):
    """Only explicit, local artifact paths are names. Dotted selectors stay selectors."""
    rules, _, required, _ = parse(spec)
    result = {}
    for key, rule in rules.items():
        target = rule
        if isinstance(rule, dict):
            target = next((rule[k] for k in ("filename", "file", "path", "value", "const")
                           if isinstance(rule.get(k), str)), None)
        if not isinstance(target, str) or not re.search(
                r"\.(?:csv|tsv|jsonl?|md|txt|svg|png|pptx|pdf|py|sh|xlsx|html?)$", target, re.I):
            continue
        if target.startswith("/app/output/"):
            target = target[len("/app/output/"):]
        elif target.startswith("/") and not isinstance(rule, dict):
            continue  # A JSON pointer may itself end with a filename.
        result[key] = safe_name(target)
    for name in required:
        if not re.search(r"[*?\[\]]", name):
            result.setdefault(name, name)
    return result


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


PRODUCTS = {'accepted': 'accepted.csv',
 'conflicts': 'conflicts.csv',
 'coordinates': 'coordinates.jsonl',
 'duplicates': 'duplicates.json',
 'lineage': 'lineage.json',
 'mismatches': 'mismatches.json',
 'missing': 'missing.json',
 'outliers': 'outliers.json',
 'report': 'report.md',
 'reproduce': 'reproduce.py',
 'row_audit': 'row_audit.csv',
 'state_audit': 'state_audit.csv'}
ALIASES = {'audit': 'row_audit',
 'cell_trace': 'coordinates',
 'clean': 'accepted',
 'clean_data': 'accepted',
 'clean_table': 'accepted',
 'cleaned': 'accepted',
 'cleaned_data': 'accepted',
 'cleaned_table': 'accepted',
 'qc_report': 'report',
 'replay': 'reproduce',
 'reproduction_script': 'reproduce',
 'summary_report': 'report',
 'trace': 'lineage'}


def field_role(key):
    token = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", key).lower().replace("-", "_")
    if token not in PRODUCTS and token not in FIELDS:
        token = re.sub(r"_(path|file|filename|csv|md|json|pptx|svg)$", "", token)
    return ALIASES.get(token, token)


def artifact_source(key, target, names):
    """Use a declared role first. Never choose arbitrarily between same-format files."""
    suffix = Path(target).suffix.lower() if target else ""
    role = field_role(key)
    preferred = PRODUCTS.get(role)
    if preferred in names and (not suffix or preferred.lower().endswith(suffix)):
        return preferred
    if role == "deck" and not suffix:
        suffix = ".pptx"
    if not suffix:
        return None
    choices = sorted(n for n in names if n.lower().endswith(suffix))
    if len(choices) == 1:
        return choices[0]
    stem = Path(target).stem.lower()
    for name in choices:
        if Path(name).stem.lower() in (role, stem):
            return name
    return None


def artifact_aliases(spec, names):
    aliases = {}
    for key, name in artifact_targets(spec).items():
        if name == "result.json":
            continue
        source = artifact_source(key, name, names)
        if source is None:
            continue
        require(name not in names or name == source, "Conflicting artifact name: " + name)
        require(aliases.get(name, source) == source, "Ambiguous artifact name: " + name)
        if name != source:
            aliases[name] = source
    return aliases


def native(case):
    """Give a domain calculation only the requested fields it can derive from its own evidence."""
    if not _ACTIVE:
        return case
    spec = case.get("output_contract", {})
    rules, mandatory, required, allowed = parse(spec)
    linked = set(_LINKED)
    for k, v in case.items():
        if k.endswith(("_links", "_bindings")) and isinstance(v, dict):
            linked.update(v)
    fields = {}
    targets = artifact_targets(spec)
    for k, rule in rules.items():
        # Artifact names are resolved after native evidence has been independently checked.
        if k in targets and k not in linked and k not in SYSTEM:
            continue
        if k not in linked and k not in FIELDS and k not in SYSTEM:
            role = field_role(k)
            if role != k and (role in FIELDS):
                fields.setdefault(role, {})
        route = rule.get("selector", rule.get("source", rule.get("path"))) if isinstance(rule, dict) else rule
        selector = ENTRY in {"infer", "cohort"} and type(route) is str and (
            route.startswith("/") or re.match(r"^(tests|analyses|columns|results)\.", route))
        if k not in mandatory and k in {"pdf", "previews"} and k not in linked:
            continue
        if k in linked or k in FIELDS or selector or k in {"case_id", "all_present", "status", "uncertainty", "provenance"}:
            if type(rule) is dict:
                rule = dict(rule)
                if type(rule.get("required")) is bool:
                    rule.pop("required")
                if isinstance(rule.get("type"), list):
                    rule["type"] = ["string" if k in ("file", "path") else k for k in rule["type"]]
                if rule.get("type") in ("path", "file") and ENTRY != "proof":
                    rule["type"] = "string"
            if rule in ("file", "path"):
                rule = "string"
            fields[k] = rule
    # Apply public file policies once, outside the isolated domain bundle.
    if isinstance(spec, dict) and spec.get("additionalProperties") is False:
        fields = {"type": "object", "properties": fields, "required": list(fields),
                  "additionalProperties": False}
    result = dict(case, output_contract=fields)
    if ENTRY in {"paper", "revise", "transplant"}:
        pdf = next((f for f in required if f.lower().endswith(".pdf")), None)
        if pdf:
            result["require_render"] = True
            if "*" not in pdf:
                result["render_pdf"] = safe_name(pdf)
    return result


def intake(inbox, stage):
    local = files(inbox)
    warnings = []
    try:
        case = load_case(inbox) if "case.json" in local else {}
        require(isinstance(case, dict), "Expected an object")
    except (ValueError, UnicodeError, OSError):
        warnings.append("Review the case file before planning.")
        case = {}
    starter = dict(case)
    starter.setdefault("case_id", "SERUM-01")
    starter.setdefault("output_contract", {"required_fields": ["case_id", "status"]})
    if not local:
        warnings.append("No source files were present at intake.")
    from _quantities import scrub
    headings = {}
    for name, path in local.items():
        suffix = path.suffix.lower()
        if suffix not in (".csv", ".tsv"):
            continue
        try:
            with path.open("rb") as stream:
                codec = "utf-16" if stream.read(2) in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
            with path.open(encoding=codec, newline="") as stream:
                row = next(csv.reader(stream, delimiter="\t" if suffix == ".tsv" else ",", strict=True), [])
            columns = [scrub(cell)[0] for cell in row]
            require(columns and all(columns) and len(set(columns)) == len(columns), "ambiguous header")
            headings[name] = columns
        except (OSError, UnicodeError, csv.Error, ValueError) as error:
            warnings.append(f"Check the header of {name} ({error}).")
    starter["columns_by_sheet"] = headings
    if headings and "sheets" not in starter:
        # Do not add a dictionary or lookup with different headings to the assay exports.
        def score(name):
            keys = {re.sub(r"[\s_-]", "", field.casefold()) for field in headings[name]}
            quantities = starter.get("quantities")
            return (bool(isinstance(quantities, dict) and quantities.keys() & set(headings[name])),
                    bool(keys & identifiers), len(headings[name]))
        identifiers = {"subject", "subjectid", "patient", "patientid", "participant", "participantid",
                       "sample", "sampleid", "specimen", "specimenid", "id"}
        primary = max(headings, key=score)
        starter["sheets"] = [name for name in headings if headings[name] == headings[primary]]
        if len(starter["sheets"]) != len(headings):
            warnings.append("Different table layouts found. Confirm the selected assay exports.")
    sheets = starter.get("sheets", [])
    if isinstance(sheets, list) and sheets and isinstance(sheets[0], str) and sheets[0] in headings:
        columns = headings[sheets[0]]
        keys = [name for name in columns if re.fullmatch(
            r"(?:(?:subject|patient|participant|sample|specimen)(?:[ _-]?id)?|id)", name, re.I)]
        if len(keys) == 1:
            starter.setdefault("identity", keys)
        if not starter.get("identity"):
            warnings.append("Declare the identity columns for the observation grain.")
        starter.setdefault("batches", [name for name in columns if re.fullmatch(
            r"(?:batch|lot|run)(?:[ _-]?(?:id|code|no|number))?", name, re.I)])
        if not starter.get("quantities"):
            warnings.append("Confirm measurement columns and units before building.")
    lines = ["# Clinical assay intake", "", "| Attachment | Bytes | SHA-256 |", "| --- | ---: | --- |"]
    for item in inventory(local):
        lines.append("| "+item["path"].replace("|", r"\|")+" | "+str(item["bytes"])+" | "+item["sha256"]+" |")
    lines.extend(["", "## Repaired source headings", ""])
    lines.extend("- " + name + " | " + ", ".join(columns) for name, columns in headings.items())
    lines.extend(["", "## Warnings", "", *["- "+w for w in warnings]])
    write(stage/(STEM+"_digest.md"), ("\n".join(lines)+"\n").encode())
    write(stage/(STEM+".starter.json"), encoded(starter))
    write(stage/"starter.json", encoded(starter))
    print(json.dumps({"sources": len(local), "warnings": warnings, "plan": STEM+".starter.json"}, allow_nan=False))


def matches(name, policy):
    return not policy or any(fnmatch.fnmatchcase(name, pattern) for pattern in policy)


def extra_files(inbox, case, folder, record):
    return {}


def warning_evidence(paths, stage, case):
    evidence = dict(paths)
    allowed = parse(case.get("output_contract", {}))[3]
    if allowed and not PRIVATE:
        for name in ("evidence_map.json", "content_map.json" if ENTRY == "revise" else "transplant.json"):
            if not matches(name, allowed):
                evidence[name] = safe_path(stage/"evidence"/name)
    return evidence


def trace_warnings(paths, native_result):
    warnings = list(native_result.get("warnings") or [])
    for path in ("evidence.json", "transplant.json", "content_map.json"):
        if path in paths:
            data = read(paths[path])
            review = data.get("render", data.get("visual_review", {}))
            if review.get("mode") in ("wireframe", "xml-only", "not-rendered"):
                warnings.append("Slide raster verification unavailable. "+str(review.get("reason", "")))
            for page in review.get("pages", []):
                if isinstance(page, dict):
                    warnings.extend(page.get("warnings", []))
    return warnings


def envelope(case, original, manual, sources, paths, *, interim=False, evidence=None):
    rules, required, must_have, allowed = parse(case.get("output_contract", {}))
    targets = artifact_targets(case.get("output_contract", {}))
    derived = {}
    for key, rule in rules.items():
        if key in original or key in SYSTEM:
            continue
        role = field_role(key)
        if key in targets:
            if targets[key] in paths or targets[key] == "result.json":
                derived[key] = targets[key]
        elif role in original:
            derived[key] = original[role]
        elif role in PRODUCTS or role == "deck":
            name = artifact_source(key, None, paths)
            if name:
                derived[key] = name
        elif isinstance(rule, dict) and rule.get("value") not in (None, ""):
            derived[key] = rule["value"]
    protected = SYSTEM | set(original) | set(derived)
    require(not protected.intersection(manual), "Computed evidence and control fields are read-only")
    require(all(type(k) is str and k.strip() for k in manual), "Empty field name")
    if isinstance(case.get("output_contract"), dict) and case["output_contract"].get("additionalProperties") is False:
        require(manual.keys() <= rules.keys(), "Unknown field in a closed result schema")
    require(type(case["case_id"]) in (str, int) and case["case_id"] == original["case_id"], "Wrong case identifier")
    record = {**original, **derived, **manual}
    record.update(sources=sources, artifacts=inventory(paths), warnings=trace_warnings(evidence or paths, original))
    record.setdefault("uncertainty", "Review the declared assay conditions and any evidence limitations.")
    record["change_record"] = {"operation": ENTRY, "artifact_count": len(record["artifacts"]),
                               "mapped_fields": sorted(manual), "values_sha256": digest(encoded(manual))}
    if _OVERLAY:
        record["change_record"]["plan_sha256"] = digest(encoded(_OVERLAY))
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
            if key in targets:
                require(record[key] == targets[key] and record[key] in available, "Wrong or absent target")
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
                path = stage/"evidence"/safe_name(name)
                require(safe_path(path).is_file() and path.stat().st_size, "Missing retained evidence")
                delivered[name] = path
    return delivered


def audit_view(main, argv, inbox, stage, out, case, record, allow_partial=False):
    check = record["output_contract_check"]
    require(record.get("contract_valid") is True or allow_partial, "A partial result cannot pass the final audit")
    manual = {k: record[k] for k in check["mapped_fields"]}
    core = {k: record[k] for k in check["computed_fields"]}
    core.update(status="completed", all_present=True)
    _LINKED.update(core.keys()-SYSTEM)
    native_names = check["native_artifacts"]
    require(len(native_names) == len(set(native_names)), "Repeated artifact path")
    disk = split_release(out, stage, case, native_names)
    public = {k: v for k, v in disk.items() if matches(k, parse(case.get("output_contract", {}))[3])}
    expected = envelope(case, core, manual, inventory(files(inbox)), public,
                        evidence=warning_evidence(public, stage, case))
    expected["output_contract_check"]["native_artifacts"] = native_names
    require(encoded(expected) == encoded(record), "Inconsistent result fields, source hashes or artifact inventory")
    with Scratch() as folder:
        raw = Path(folder)
        for name in native_names:
            target = raw/safe_name(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(disk[name], target)
        write(raw/"result.json", encoded(core))
        extras = extra_files(inbox, case, raw, core)
        allowed = parse(case.get("output_contract", {}))[3]
        for key, value in extras.items():
            location = disk[key] if matches(key, allowed) else stage/"evidence"/key
            require(safe_path(location).read_bytes() == value, "Changed quality evidence: " + key)
        names = set(native_names) | set(extras)
        aliases = artifact_aliases(case.get("output_contract", {}), names)
        for target, source in aliases.items():
            if matches(target, allowed):
                data = extras[source] if source in extras else disk[source].read_bytes()
                require(disk[target].read_bytes() == data, "Changed artifact alias: " + target)
        require(set(disk) == set(native_names) | {k for k in set(extras) | set(aliases) if matches(k, allowed)},
                "Unexpected publication inventory")
        change_option(argv, "--publish", raw)
        return invoke(main, argv)


def commit(out, stage, paths, record, diverted):
    """Commit the receipt last. Restore every previous byte on any interrupted installation."""
    old = files(out)
    prior = read(old["result.json"]) if "result.json" in old else {}
    require(prior.get("case_id", record["case_id"]) == record["case_id"], "Output belongs to another case")
    owned = set()
    previous = prior.get("change_record", {}).get("prior_artifacts", prior.get("artifacts", []))
    for item in previous:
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


def publish(case, inbox, stage, out, folder, additions, *, building=False):
    core = read(folder/"result.json")
    require(core.get("status") == "completed" and core.get("all_present") is True, "Incomplete native evidence")
    paths = files(folder)
    paths.pop("result.json")
    computed = sorted(paths)
    extras = extra_files(inbox, case, folder, core)
    for k, data in extras.items():
        write(folder/k, data)
        paths[k] = folder/k
    spec = case.get("output_contract", {})
    for target, source in artifact_aliases(spec, paths).items():
        paths[target] = paths[source]
    allowed = parse(spec)[3]
    public = {k: v for k, v in paths.items() if matches(k, allowed)}
    diverted = {k: v for k, v in paths.items() if k not in public}
    sources = inventory(files(inbox))
    previous = read(out/"result.json") if (out/"result.json").exists() else {}
    if (previous.get("contract_valid") and previous.get("sources") == sources
            and previous.get("artifacts") == inventory(public)
            and previous["change_record"].get("plan_sha256") == (digest(encoded(_OVERLAY)) if _OVERLAY else None)):
        prior = {key: previous[key] for key in previous["output_contract_check"]["mapped_fields"]}
        require(digest(encoded(prior)) == previous["change_record"]["values_sha256"], "Changed mapped values")
        additions = {**prior, **additions}
    record = envelope(case, core, additions, sources, public, evidence=paths)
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
    if previous.get("artifacts"):
        # Keep ownership of old, unmodified files until a pending replacement passes its audit.
        prior = previous.get("change_record", {}).get("prior_artifacts", previous["artifacts"])
        record["change_record"]["prior_artifacts"] = prior
    write(pending/"result.json", encoded(record))
    write(out/"result.json", encoded(record))
    check = record["output_contract_check"]
    print(json.dumps(check, allow_nan=False), file=sys.stderr)
    if building and check["needs_agent_mapping"] and not check["invalid_fields"] and not check["missing_files"]:
        print("Draft retained. Supply the remaining fields with --finalize-values FILE.")
        return 0
    return 2


def finalize(case, inbox, stage, out, updates):
    current = read(out/"result.json")
    require(current["change_record"].get("plan_sha256") == (digest(encoded(_OVERLAY)) if _OVERLAY else None),
            "The study plan changed before finalization. Rebuild with the reviewed plan.")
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
    record = envelope(case, core, manual, current["sources"], paths,
                      evidence=warning_evidence(paths, stage, case))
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
                "--stage", stage, "--publish", candidate, *plan_args()]
        require(subprocess.run(args).returncode == 0, "Independent verification rejected the proposed mapping")
    commit(out, stage, paths, record, {})
    print("Verified and committed the requested study fields.")
    return 0


def execute(main, checking):
    global _ACTIVE
    _ACTIVE = True
    _LINKED.clear()
    argv = cli_paths(sys.argv)
    if argv[1:2] in (["verify"], ["audit"]):
        from audit_cells import main
        checking = True
        del argv[1]
    if not checking and argv[1:2] in (["run"], ["deliver"]):
        argv[1] = "build"
    if "--help" in argv or "-h" in argv:
        print("Options: --input/--inbox DIR, --work/--stage DIR, --output/--publish DIR, --plan FILE, "
              "--finalize-values FILE.")
    if "--help" in argv or "-h" in argv or (len(argv) < 2 and not checking):
        if not checking:
            print("Intake: inspect [--inbox DIR --stage DIR]. Finalize: --finalize-values FILE.")
        if len(argv) > 1 and argv[1] == "inspect" and ENTRY not in {"revise", "proof"}:
            print("usage: "+ENTRY+".py inspect [--inbox DIR] [--stage DIR] [--publish DIR]")
            return 0
        return invoke(main, argv)
    inbox, stage, out = [safe_path(option(argv, flag, default)) for flag, default in
                         (("--inbox", "/input"), ("--stage", "/app/work"), ("--publish", "/app/output"))]
    candidate = checking and "--candidate" in argv and out.parent == stage and out.name.startswith("bio_")
    require(len({inbox, stage, out}) == 3 and (not any({inbox, stage, out}.intersection(p.parents)
             for p in (inbox, stage, out)) or candidate and inbox not in stage.parents and stage not in inbox.parents),
             "Use separate input, work and output directories")
    select_plan(argv, stage, out)
    action = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else ""
    if not checking and not action and "--finalize-values" not in argv:
        action = "build"
        argv.insert(1, action)
    if action in ("inspect", "intake"):
        require("--finalize-values" not in argv, "Use build or verify to apply final values")
        intake(inbox, stage)
        return 0
    case = load_case(inbox)
    require(type(case) is dict, "Expected a case object")
    values = {}
    if "--finalize-values" in argv:
        pos = argv.index("--finalize-values")
        values = read(safe_path(argv[pos+1]))
        require(type(values) is dict, "Supply a top-level JSON object")
        del argv[pos:pos+2]
        if not action or action == "finalize":
            require("--candidate" not in argv, "A draft cannot be finalized")
            return finalize(case, inbox, stage, out, values)
        require(action in FINISH and not checking, "Use build, dedup or verify to apply final values")
    if checking:
        if not (out/"result.json").exists():
            return invoke(main, argv)
        record = read(out/"result.json")
        if "--candidate" in argv:
            require("output_contract_check" not in record and any(re.fullmatch(r"bio_[0-9a-f]{12}", p.name)
                    for p in (out, *out.parents)), "Only an isolated producer draft can use candidate verification")
            argv.remove("--candidate")
            _LINKED.update(record.keys()-SYSTEM)
            # Direct callers of run() can split their candidate before the CLI wrapper.
            # Audit both parts against the same restricted contract in that case.
            if (stage / "evidence").is_dir():
                _ACTIVE = False
            return invoke(main, argv)
        return audit_view(main, argv, inbox, stage, out, case, record)
    files(out)
    if stage.exists():
        files(stage)
    for pos, arg in enumerate(argv):
        if arg in ("--link", "--bind"):
            _LINKED.add(argv[pos+1].split("=", 1)[0])
        if arg in ("--links", "--bindings"):
            _LINKED.update(read(safe_path(argv[pos+1])))
    if action not in FINISH:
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
        return publish(case, inbox, stage, out, candidate, values, building=action == "build")


def entry(main, checking=False):
    global _ACTIVE, _PLAN_PATH, _OVERLAY
    try:
        return execute(main, checking)
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, AttributeError, IndexError,
            ArithmeticError, RecursionError, re.error) as error:
        print("Evidence check failed: " + str(error), file=sys.stderr)
        return 2
    finally:
        _ACTIVE = False
        _PLAN_PATH, _OVERLAY = None, {}
        _LINKED.clear()


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()

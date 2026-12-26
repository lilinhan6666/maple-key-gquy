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


ENTRY = "infer"
AUDIT = "recompute_check"
STEM = "analysis"
FINISH = {"build", "make-report"}
FIELDS = set("analyses tests results columns report protocol results_file plot warnings exclusions excluded queries reproduce members_file sensitivity analysis_count raw_snapshot cleaned row_quality descriptives posthoc assumptions analysis_evidence figures column_roles".split())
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
    from _intake import canonical_fields
    return merge(canonical_fields(case), canonical_fields(overlay))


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
    for key in rules:
        source = PRODUCTS.get(field_role(key))
        if key in result or not source or source in required:
            continue
        suffix = Path(source).suffix.lower()
        candidates = [name for name in required if name in result and name.lower().endswith(suffix)
                      and name != "result.json" and name not in PRODUCTS.values()]
        roles = {PRODUCTS.get(field_role(k)) for k in rules if k not in result}
        if len(candidates) == 1 and sum(bool(n and n.lower().endswith(suffix)) for n in roles) == 1:
            result[key] = candidates[0]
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


PRODUCTS = {'analysis_evidence': 'analysis_evidence.json',
 'assumptions': 'assumptions.json',
 'cleaned': 'cleaned.csv',
 'descriptives': 'descriptives.csv',
 'duplicates': 'duplicates.json',
 'members_file': 'members.csv',
 'mismatches': 'mismatches.json',
 'missing': 'missing.json',
 'outliers': 'outliers.json',
 'plot': 'comparison.svg',
 'posthoc': 'posthoc.csv',
 'protocol': 'design.json',
 'raw_snapshot': 'raw_snapshot.csv',
 'report': 'interpretation.md',
 'reproduce': 'reproduce.py',
 'results_file': 'findings.json',
 'row_quality': 'row_quality.csv'}
ALIASES = {'analysis_report': 'report',
 'analysis_results': 'results_file',
 'chart': 'plot',
 'clean_data': 'cleaned',
 'effect': 'estimate',
 'estimates': 'results_file',
 'figure': 'plot',
 'findings': 'results_file',
 'p': 'p_value',
 'pvalue': 'p_value',
 'replay': 'reproduce',
 'reproduction_script': 'reproduce',
 'results_json': 'results_file',
 'sample_size': 'n',
 'statistics': 'results_file',
 'summary_report': 'report'}


def field_role(key):
    token = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", key).lower().replace("-", "_")
    if token not in PRODUCTS and token not in FIELDS and token not in ALIASES:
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
        if name == "result.json" or (key == name and name in aliases):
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
    single = {"estimate", "n", "members", "method", "p_value", "p_holm", "ci95", "ci_half_width",
              "analysis_id", "statistic", "family", "points", "summary", "coefficients", "odds_ratio",
              "risk_difference", "cramers_v"} if len(case.get("analyses") or []) == 1 else set()
    from _study import active
    planned = active(case)
    available = FIELDS if planned else {"tests", "columns", "report", "protocol", "results_file"}
    if single:
        analysis = case["analyses"][0]
        method = analysis.get("method", analysis.get("type"))
        for field, methods in {"summary": {"describe"}, "coefficients": {"ols", "hc3"},
                               "odds_ratio": {"fisher", "chi_square"}, "risk_difference": {"fisher", "chi_square"},
                               "cramers_v": {"chi_square"}}.items():
            if method not in methods:
                single.discard(field)
    for k, rule in rules.items():
        # Artifact names are resolved after native evidence has been independently checked.
        if k in targets and k not in linked and k not in SYSTEM:
            continue
        if k not in linked and k not in FIELDS and k not in SYSTEM:
            role = field_role(k)
            if role != k and (role in available or role in single):
                fields.setdefault(role, {})
        route = rule.get("selector", rule.get("source", rule.get("path"))) if isinstance(rule, dict) else rule
        selector = ENTRY in {"infer", "cohort"} and type(route) is str and (
            route.startswith("/") or re.match(r"^(tests|analyses|columns|column_roles|results)\.", route))
        if k not in mandatory and k not in linked and (k in {"sensitivity", "cardinality"} or
                k in single and k not in {"n", "members", "method", "analysis_id", "family", "points"}):
            # Inference can be undefined for an otherwise usable population.
            # Nullable fields and explicit selectors remain available to the caller.
            kind = rule.get("type") if isinstance(rule, dict) else rule
            if selector or isinstance(kind, list) and "null" in kind:
                pass
            else:
                continue
        if k not in mandatory and k in {"pdf", "previews"} and k not in linked:
            continue
        if k in linked or k in available or k in single or (planned and selector) or k in {"case_id", "all_present", "status", "uncertainty", "provenance"}:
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
    if "case_id" not in starter:
        warnings.append("Check the source manifest for the study identifier.")
    if not local:
        warnings.append("No source files were present at intake.")
    from _intake import suggest_tables
    columns = suggest_tables(local, starter, warnings)
    lines = ["# Clinical assay intake", "", "| Attachment | Bytes | SHA-256 |", "| --- | ---: | --- |"]
    for item in inventory(local):
        lines.append("| "+item["path"].replace("|", r"\|")+" | "+str(item["bytes"])+" | "+item["sha256"]+" |")
    lines.extend(["", "## Available columns", ""])
    for table, labels in columns.items():
        lines.append("- " + table + " — " + ", ".join(labels))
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


def execute(main, checking, prior_fit=None):
    global _ACTIVE
    _ACTIVE = True
    _LINKED.clear()
    argv = cli_paths(sys.argv)
    if not checking and argv[1:2] in (["run"], ["deliver"]):
        argv[1] = "build"
    if argv[1:2] == ["verify"]:
        from recompute_check import main
        checking = True
        del argv[1]
    if "--help" in argv or "-h" in argv:
        print("Paths: --input/--inbox DIR, --work/--stage DIR, --output/--publish DIR, --plan FILE.")
        print("Use --finalize-values FILE alone, with build or with verify to validate reviewed fields.")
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
    if not checking and argv[1].startswith("-") and "--finalize-values" not in argv:
        argv.insert(1, "build")
    select_plan(argv, stage, out)
    action = argv[1] if len(argv) > 1 else ""
    if not checking and action in ("inspect", "intake"):
        intake(inbox, stage)
        if "--finalize-values" not in argv:
            return 0
    require((inbox/"case.json").is_file(), "Missing case.json. Specify the original --input directory.")
    case = load_case(inbox)
    require(type(case) is dict, "Expected a case object")
    values = {}
    if "--finalize-values" in argv:
        pos = argv.index("--finalize-values")
        values = read(safe_path(argv[pos+1]))
        require(type(values) is dict, "Supply a top-level JSON object")
        del argv[pos:pos+2]
        if checking or action not in FINISH:
            require("--candidate" not in argv, "Do not map fields in a producer draft")
            files(stage)
            files(out)
            return finalize(case, inbox, stage, out, values)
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
        if arg in ("--link", "--bind"):
            _LINKED.add(argv[pos+1].split("=", 1)[0])
        if arg in ("--links", "--bindings"):
            _LINKED.update(read(safe_path(argv[pos+1])))
    if action not in FINISH:
        status = invoke(main, argv)
        receipt = out/"result.json"
        if receipt.exists() and action not in {"audit-only", "crop-context", "compose-crops", "touch-up"}:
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
            if (candidate/"result.json").is_file() and (not old.get("contract_valid")
                    or (stage/"analysis_state.json").exists() or (prior_fit and not prior_fit(stage, out))):
                current = read(candidate/"result.json")
                if current.get("status") == "partial":
                    write(out/"result.json", encoded(envelope(case, current, {}, inventory(files(inbox)), {}, interim=True)))
            return result
        return publish(case, inbox, stage, out, candidate, values, building=action == "build")


def entry(main, checking=False, prior_fit=None):
    global _ACTIVE, _PLAN_PATH, _OVERLAY
    try:
        return execute(main, checking, prior_fit)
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

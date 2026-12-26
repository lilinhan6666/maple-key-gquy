import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

import argparse
import csv
import hashlib
import html
import re
import json
import os
import sqlite3
import subprocess
from _m3 import plan_args
import tempfile
from pathlib import Path

from _intake import characterize, encoding, fingerprint, ledgers, read_table, validate_questions
from _models import evaluate


def contract_fields(spec):
    from _bundle import schema
    spec = schema(spec)
    if isinstance(spec, dict) and len(spec) == 1 and set(spec) <= {"fields", "required_fields"}:
        payload = next(iter(spec.values()))
        if isinstance(payload, (list, dict)):
            spec = payload
    if isinstance(spec, list):
        pairs = [(item["name"], item) if isinstance(item, dict) else (item, {}) for item in spec]
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate result field")
        fields = dict(pairs)
    elif isinstance(spec, dict):
        if isinstance(spec.get("properties"), dict) or isinstance(spec.get("required"), list):
            required = spec.get("required", [])
            if (spec.get("type", "object") != "object" or not isinstance(required, list)
                    or len(set(required)) != len(required) or not isinstance(spec.get("properties", {}), dict)):
                raise ValueError("Invalid result schema")
            fields = {**dict.fromkeys(required, {}), **spec.get("properties", {})}
        else:
            fields = spec
    else:
        raise ValueError("Specify a field list, field map or object schema")
    if any(not isinstance(k, str) or not k.strip() for k in fields):
        raise ValueError("Field names cannot be blank")
    return fields


def _type_gate(value, schema):
    kinds = {"object": (dict,), "array": (list,), "number": (int, float), "integer": (int,),
             "null": (type(None),), "string": (str,), "boolean": (bool,)}
    if isinstance(schema, str):
        schema = {"type": schema} if schema in kinds else {}
    if not isinstance(schema, dict):
        raise ValueError("Each descriptor must be a type, description or schema")
    if "type" in schema:
        declared = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not all(k in kinds for k in declared) or not any(type(value) in kinds[k] for k in declared):
            raise ValueError(f"Result must have declared type {schema['type']}")
    if "items" in schema:
        if not isinstance(value, list):
            raise ValueError("Expected a list")
        for item in value:
            _type_gate(item, schema["items"])
    if {"properties", "required", "additionalProperties"} & set(schema):
        children = schema.get("properties", {})
        required = schema.get("required", [])
        if (not isinstance(value, dict) or not isinstance(children, dict) or not isinstance(required, list)
                or not set(required) <= value.keys()):
            raise ValueError("Missing nested result fields")
        if schema.get("additionalProperties") is False and value.keys() - children.keys():
            raise ValueError("Extra nested result fields")
        for key in value.keys() & children.keys():
            _type_gate(value[key], children[key])


def _follow(mapping, evidence):
    if isinstance(mapping, dict) and mapping:
        return {key: _follow(child, evidence) for key, child in mapping.items()}
    if isinstance(mapping, list) and mapping:
        return [_follow(child, evidence) for child in mapping]
    if not isinstance(mapping, str) or not mapping:
        raise ValueError("Use selectors at the leaves of a field mapping")
    if mapping.startswith("/"):
        if re.search(r"~(?![01])", mapping):
            raise ValueError("Malformed JSON pointer")
        parts = [s.replace("~1", "/").replace("~0", "~") for s in mapping[1:].split("/")]
    else:
        parts = mapping.split(".")
    current = evidence
    for token in parts:
        if isinstance(current, list) and re.fullmatch("0|[1-9][0-9]*", token):
            current = current[int(token)]
        elif isinstance(current, dict) and token in current:
            current = current[token]
        else:
            raise ValueError(f"Unknown evidence path {mapping!r}")
    return current


def assemble(case, additional, tests, columns, warnings=None):
    descriptors = contract_fields(case["output_contract"])
    links = case.get("field_links", {}).copy()
    for field, selector in additional.items():
        if field in links:
            raise ValueError(f"Repeated assignment for {field}")
        links[field] = selector
    fixed = {"case_id": case["case_id"], "status": "completed", "all_present": False,
             "provenance": "design.json",
             "uncertainty": "See findings.json for intervals, diagnostic limitations and Holm adjustment."}
    if warnings or "warnings" in descriptors:
        fixed["warnings"] = warnings or []
    if not set(links) <= set(descriptors) - set(fixed):
        raise ValueError("Only declared, non-reserved fields can be linked")
    evidence = {"tests": tests, "columns": columns, "report": "interpretation.md",
                "protocol": "design.json", "results_file": "findings.json"}
    result = fixed.copy()
    for key, rule in descriptors.items():
        if key not in fixed:
            if key not in links and key not in evidence:
                raise ValueError(f"Provide an evidence link for {key!r}")
            result[key] = _follow(links.setdefault(key, key), evidence)
        _type_gate(result[key], rule)
    return result, links


def _label(text):
    return re.sub(r"([\\|*_~\[\]])", r"\\\1", html.escape(text, quote=False)).replace(chr(96), "&#96;")


def _value(value):
    return "unavailable" if value is None else str(value)


def _interval(bounds):
    return "unavailable" if bounds is None else f"[{bounds[0]}, {bounds[1]}]"


def _arms(item, finding):
    lines = ["| Arm | n | Mean | SD | Shapiro W | Shapiro p |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for group in item["levels"]:
        cell = finding["groups"][group]
        norm = finding["shapiro"][group] or {}
        data = [cell["n"], cell["average"], cell["sd"], norm.get("w"), norm.get("p")]
        lines.append("| " + _label(group) + " | " + " | ".join(map(_value, data)) + " |")
    diag = finding["levene"] or {}
    lines += ["", f"Median-centered Levene F = {_value(diag.get('f'))}, p = {_value(diag.get('p'))}.", ""]
    for pair in finding["hedges"]:
        lines.append(f"- {_label(pair['first'])} minus {_label(pair['second'])}, "
                     f"Hedges’ g = {_value(pair['g'])}, approximate 95% CI {_interval(pair['ci95'])}.")
    if item["method"] in ("kruskal", "mwu"):
        lines += ["", "The rank test compares distributions. The standardized differences describe means."]
    elif len(item["levels"]) > 2:
        lines += ["", "The omnibus test assesses equality of the arm means. "
                  "It cannot by itself identify which pairs differ."]
    else:
        first, second = item["levels"]
        difference = finding["groups"][first]["average"] - finding["groups"][second]["average"]
        sense = "above" if difference > 0 else "below" if difference < 0 else "equal to"
        lines += ["", f"The observed mean for {_label(first)} is {sense} the mean for {_label(second)}."]
    return lines


def _binary(item, finding):
    a, b = map(_label, item["levels"])
    (yes_a, no_a), (yes_b, no_b) = finding["cells"]
    return [f"Event = {_label(item['event'])}. The comparison uses {a} relative to {b}.", "",
            "| Arm | Event | Other |", "| --- | ---: | ---: |",
            f"| {a} | {yes_a} | {no_a} |", f"| {b} | {yes_b} | {no_b} |", "",
            f"Risk difference = {finding['risk_difference']}. Odds ratio = {_value(finding['odds_ratio'])}.", "",
            f"Newcombe 95% CI for the risk difference = {_interval(finding['risk_ci95'])}."]


def _regression(item, finding):
    refit = finding["refit"]
    reset = finding["reset2"] or {}
    lines = [f"The primary coefficient is {_label(item['covariates'][0])}.",
             "", "| Term | Coefficient | HC3 SE | 95% CI | Term p | Refit |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for term in ["(intercept)"] + item["covariates"]:
        revised = refit["coefficients"][term] if refit else None
        lines.append(f"| {_label(term)} | {finding['coefficients'][term]} | {finding['hc3_se'][term]} | "
                     f"{_interval(finding['ci95'][term])} | {finding['term_p'][term]} | {_value(revised)} |")
    lines += ["", f"Maximum Cook’s D = {max(finding['cook_d'])}. Records above 4/n = {finding['influential']}.",
              "", f"Ramsey RESET with squared fitted values gives F = {_value(reset.get('f'))}, "
              f"p = {_value(reset.get('p'))}.",
              "", "The refit omits influential records for sensitivity only. HC3 addresses unequal residual variance."]
    if refit:
        key = item["covariates"][0]
        full, alternative = finding["coefficients"][key], refit["coefficients"][key]
        lines += ["", f"The {_label(key)} slope changes from {full} to {alternative} after removing "
                  "the flagged records. Review their measurements before drawing conclusions."]
    if reset and reset["p"] < 0.05:
        lines += ["", "RESET suggests possible model misspecification. Check the functional form and "
                  "omitted variables before relying on a constant slope."]
    elif reset:
        lines += ["", "RESET found limited evidence against the fitted form. This does not establish linearity."]
    return lines


def render(questions, tests, units=None):
    units = units or {}
    lines = ["# Prespecified comparisons", "",
             "Each family uses Holm adjustment across its declared primary tests. "
             "Diagnostics, term-level p values and confidence intervals are unadjusted.",
             "", "Record numbers start at the first data row. Each test uses its own eligible records. "
             "The column screen flags tails without removing them.", ""]
    for item in questions:
        result = tests[item["tag"]]
        lines += [f"## {_label(item['tag'])} — {_label(item['response'])} ({item['method']})", "",
                  f"Included {len(result['used'])} records. Omitted {len(result['omitted'])}. "
                  f"Family = {_label(item['family'])}.", "",
                  f"{_label(result['statistic_name'])} = {_value(result['statistic'])}, "
                  f"df = {result['df'] or 'not applicable'}, raw p = {_value(result['p_raw'])}, "
                  f"Holm p = {_value(result['p_holm'])}.", ""]
        if item["method"] != "fisher":
            measures = [item["response"]] + item.get("covariates", [])
            units_line = ", ".join(_label(k) + " (" + _label(units.get(k, "unit unspecified")) + ")"
                                   for k in measures)
            lines += ["Measurements — " + units_line + ".", ""]
        if result["p_holm"] is None:
            lines += ["No adjusted decision is available. The family size still includes this comparison.", ""]
        elif result["p_holm"] < 0.05:
            lines += ["The adjusted p value falls below the 0.05 reference threshold.", ""]
        else:
            lines += ["The adjusted p value does not fall below 0.05. Equivalence remains untested.", ""]
        section = {"fisher": _binary, "ols": _regression}.get(item["method"], _arms)
        lines.extend(section(item, result))
        for note in result["notes"]:
            lines.extend(["", "Caution — " + _label(note)])
        lines.append("")
    lines += ["## Scope", "", "Check independence, sampling and measurement units against the protocol. "
              "These statistical comparisons alone cannot establish treatment benefit or causation.", ""]
    return "\n".join(lines)


def _mapping(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Repeated JSON key")
    return values


def _reject(name):
    raise ValueError(f"Invalid JSON constant {name}")


def parse(text):
    return json.loads(text, object_pairs_hook=_mapping, parse_constant=_reject)


def fetch(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing ordinary file {path.name}")
    return parse(path.read_bytes())


def store(path, data):
    if not isinstance(data, (str, bytes)):
        data = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if isinstance(data, str):
        data = data.encode("utf-8")
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    swap = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        os.replace(swap, path)
    finally:
        swap.unlink(missing_ok=True)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def same_fit(stage, published):
    """Only retry a report while the declared model and all staged evidence are intact."""
    try:
        log = fetch(stage / "inspection.json")
        design = fetch(published / "design.json")
        if (log["hypotheses"] != design["hypotheses"] or log["trial_table"] != design["trial_table"]
                or log["input_sha256"] != design["input_sha256"]):
            return False
        seals = {"columns.json": log["profile_seal"], "findings.json": log["model_seal"]}
        if set(log["ledger_seals"]) != {"missing.json", "duplicates.json", "outliers.json", "mismatches.json"}:
            return False
        seals.update(log["ledger_seals"])
        return all(not (stage / name).is_symlink() and digest(stage / name) == seal == digest(published / name)
                   for name, seal in seals.items())
    except (OSError, KeyError, TypeError, ValueError):
        return False


def start(args):
    paths = [p.resolve() for p in (args.inbox, args.stage, args.publish)]
    if len(set(paths)) != 3 or any(set(paths).intersection(p.parents) for p in paths):
        raise ValueError("Use disjoint input, working and output directories")
    inbox, stage, publish = paths
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, fetch))
    if not isinstance(case, dict) or type(case.get("case_id")) not in (int, str):
        raise ValueError("A string or integer case_id is required")
    publish.mkdir(parents=True, exist_ok=True)
    receipt = publish / "result.json"
    if receipt.is_symlink():
        raise ValueError("Expected a regular receipt in the publication directory")
    prior = fetch(receipt) if receipt.is_file() else {}
    if not isinstance(prior, dict) or prior.get("case_id", case["case_id"]) != case["case_id"]:
        raise ValueError("Choose a dedicated delivery directory for this case")
    preserve = False
    if prior.get("status") == "completed" and args.action == "make-report" and same_fit(stage, publish):
        audit = Path(__file__).with_name("recompute_check.py")
        command = [sys.executable, "-B", "-S", audit, "--inbox", inbox, "--publish", publish, "--stage", stage, *plan_args()]
        preserve = subprocess.run(command, capture_output=True).returncode == 0
    if not preserve:
        partial = {"case_id": case["case_id"], "status": "partial", "all_present": False,
                   "provenance": "case.json", "uncertainty": "Inference and source replay pending."}
        store(publish / "result.json", partial)
        for key in contract_fields(case["output_contract"]):
            partial.setdefault(key, None)
        store(publish / "result.json", partial)
    stage.mkdir(parents=True, exist_ok=True)
    return inbox, stage, publish, case


def _publish(args, case, inbox, stage, publish, log):
    if not log.get("model_seal") or digest(stage / "findings.json") != log["model_seal"]:
        raise ValueError("Run the declared tests again before reporting")
    tests = fetch(stage / "findings.json")
    profile = fetch(stage / "columns.json")
    additions = fetch(args.links) if args.links else {}
    if not isinstance(additions, dict):
        raise ValueError("Expected an object of field links")
    for line in args.link:
        key, split, route = line.partition("=")
        if not split or key in additions:
            raise ValueError("Each --link must be a unique field=selector assignment")
        additions[key] = route
    from _clinical import predictor_advisories
    records = read_table(inbox, log["trial_table"], log["input_sha256"])
    warnings = predictor_advisories(records, log["hypotheses"], case.get("column_roles"))
    result, links = assemble(case, additions, tests, profile, warnings)
    units = case.get("measurement_units", {}).copy()
    if not isinstance(units, dict):
        raise ValueError("Specify measurement_units as a column-to-unit object")
    for assignment in args.unit:
        name, sep, unit = assignment.partition("=")
        if not sep or name in units:
            raise ValueError("Each --unit needs a unique column=unit declaration")
        units[name] = unit
    for name, unit in units.items():
        if (name not in profile["headings"] or not isinstance(unit, str)
                or not unit.strip() or any(ord(c) < 32 for c in unit)):
            raise ValueError(f"Invalid measurement unit for {name!r}")
    design = {"case_id": case["case_id"], "trial_table": log["trial_table"],
              "input_sha256": log["input_sha256"], "hypotheses": log["hypotheses"],
              "measurement_units": units, "field_links": links}
    with Scratch(dir=stage) as tmp:
        candidate = Path(tmp)
        store(candidate / "columns.json", profile)
        store(candidate / "findings.json", tests)
        store(candidate / "interpretation.md", render(log["hypotheses"], tests, units))
        for name in log["ledger_seals"]:
            store(candidate / name, fetch(stage / name))
        design["file_sha256"] = {p.name: digest(p) for p in sorted(candidate.iterdir())}
        store(candidate / "design.json", design)
        required = ["columns.json", "findings.json", "interpretation.md", "design.json",
                    "missing.json", "duplicates.json", "outliers.json", "mismatches.json"]
        result["all_present"] = (set(contract_fields(case["output_contract"])) <= result.keys()
                                 and all((candidate / name).is_file() and (candidate / name).stat().st_size
                                         for name in required))
        from _m3 import encoded
        store(candidate / "result.json", encoded(result))
        design["file_sha256"]["result.json"] = digest(candidate / "result.json")
        store(candidate / "design.json", design)
        from _study import legacy_replay
        from _bundle import install
        store(candidate/"reproduce.py", legacy_replay(case, design, True))
        from _clinical import legacy_review
        screening = {key.partition(".")[0]: fetch(stage/key) for key in log["ledger_seals"]}
        for name, data in legacy_review(records, profile, design, tests, screening).items():
            (candidate/name).parent.mkdir(exist_ok=True)
            store(candidate/name, data)
        auditor = Path(__file__).with_name("recompute_check.py")
        gate = subprocess.run([sys.executable, "-B", "-S", auditor, "--inbox", inbox,
                               "--candidate", "--publish", candidate, "--stage", stage, *plan_args()], check=False)
        if gate.returncode:
            raise ValueError("Independent source replay rejected the candidate")
        install(candidate, publish, stage, case, store)


def _protocol(case, args):
    if "hypotheses" in case:
        if args.test or args.protocol:
            raise ValueError("The case already specifies the hypotheses")
        return case["hypotheses"]
    if args.protocol:
        return fetch(args.protocol)
    return [parse(item) for item in args.test]


def perform(args):
    if args.action == "build":
        for action in ("inspect-cols", "run-tests", "make-report"):
            perform(argparse.Namespace(**{**vars(args), "action": action, "rebuilding": True}))
        return
    inbox, stage, publish, case = start(args)
    from _study import active, run
    if active(case):
        return run(args, inbox, stage, publish, case, True, store)
    receipt = stage / "inspection.json"
    if args.action == "inspect-cols":
        store(receipt, {})
        seals = fingerprint(inbox)
        task = inbox / "task.md"
        task.read_text(encoding=encoding(task))
        resources = inbox / "environment" / "resources.yaml"
        if resources.is_file():
            resources.read_text(encoding=encoding(resources))
        table = case.get("trial_table", args.table)
        if not table or (args.table is not None and table != args.table):
            raise ValueError("Provide one consistent trial_table in the case or via --table")
        records = read_table(inbox, table, seals)
        profile = characterize(records)
        flags = ledgers(records, profile)
        if seals != fingerprint(inbox):
            raise ValueError("Inputs changed during inspection")
        for name, entries in flags.items():
            store(stage / name, entries)
        store(stage / "columns.json", profile)
        store(receipt, {"trial_table": table, "input_sha256": seals,
                        "ledger_seals": {name: digest(stage / name) for name in flags},
                        "profile_seal": digest(stage / "columns.json")})
        print(json.dumps({name: {"role": item["role"], "flagged": len(item["tails"])}
                          for name, item in profile["headings"].items()}, allow_nan=False))
        return
    log = fetch(receipt)
    if (not log or log["input_sha256"] != fingerprint(inbox)
            or digest(stage / "columns.json") != log["profile_seal"]):
        raise ValueError("Repeat inspect-cols after any input or profile change")
    if (set(log["ledger_seals"]) != {"missing.json", "duplicates.json", "outliers.json", "mismatches.json"}
            or any(digest(stage / name) != seal for name, seal in log["ledger_seals"].items())):
        raise ValueError("Repeat inspect-cols after any change to the four source ledgers")
    if args.action == "run-tests":
        log.pop("model_seal", None)
        log.pop("hypotheses", None)
        store(receipt, log)
        questions = _protocol(case, args)
        records = read_table(inbox, log["trial_table"], log["input_sha256"])
        validate_questions(questions, records[0])
        log["hypotheses"] = questions
        store(receipt, log)
        results = {entry["tag"]: entry for entry in evaluate(records, questions)}
        if fingerprint(inbox) != log["input_sha256"]:
            raise ValueError("Input files changed during modeling")
        store(stage / "findings.json", results)
        log["model_seal"] = digest(stage / "findings.json")
        store(receipt, log)
        print(f"Computed {len(results)} prespecified tests")
        return
    _publish(args, case, inbox, stage, publish, log)
    print("Wrote the audited statistical report and contract fields")


def commands():
    parser = argparse.ArgumentParser(description="Profile, test and interpret predeclared trial comparisons.")
    subs = parser.add_subparsers(dest="action", required=True)
    paths = argparse.ArgumentParser(add_help=False)
    paths.add_argument("--inbox", type=Path, default=Path("/input"), help="case and read-only evidence")
    paths.add_argument("--stage", type=Path, default=Path("/app/work"), help="intermediate files")
    paths.add_argument("--publish", type=Path, default=Path("/app/output"), help="delivery directory")
    subs.add_parser("inspect", parents=[paths], help="write real table and column names to analysis.starter.json")
    subs.add_parser("verify", parents=[paths], help="independently replay the published evidence")
    inspect = argparse.ArgumentParser(add_help=False)
    inspect.add_argument("--table", help="input-relative CSV or database::table if absent from the case")
    run = argparse.ArgumentParser(add_help=False)
    options = run.add_mutually_exclusive_group()
    options.add_argument("--test", action="append", default=[], help="one JSON hypothesis, repeatable")
    options.add_argument("--protocol", type=Path, help="JSON array for a case without hypotheses")
    report = argparse.ArgumentParser(add_help=False)
    report.add_argument("--link", action="append", default=[], metavar="NAME=SELECTOR",
                        help="bind a result field to a finding, repeatable")
    report.add_argument("--links", type=Path, help="JSON map of fields to selectors")
    report.add_argument("--unit", action="append", default=[], metavar="COLUMN=UNIT",
                        help="document a measurement unit from the study dictionary, repeatable")
    subs.add_parser("inspect-cols", parents=[paths, inspect], help="audit raw cells and freeze input hashes")
    subs.add_parser("run-tests", parents=[paths, run], help="fit the declared hypotheses in order")
    subs.add_parser("make-report", parents=[paths, report], help="bind the contract and verify the publication")
    subs.add_parser("build", parents=[paths, inspect, run, report],
                    help="inspect columns, estimate and audit the report from the plan")
    return parser


def _main():
    try:
        perform(commands().parse_args())
    except (OSError, ValueError, KeyError, IndexError, AttributeError, TypeError, ArithmeticError,
            RuntimeError, csv.Error, sqlite3.Error) as issue:
        print(f"Analysis stopped: {issue}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(_main, prior_fit=same_fit))

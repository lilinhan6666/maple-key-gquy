import sys; sys.dont_write_bytecode = True

import argparse
import csv
import hashlib
import html
import io
import json
import re
import sqlite3
import stat
from contextlib import closing
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET


ARTIFACTS = {
    "members": "analytic.csv", "losses": "exclusions.json", "statistics": "estimates.json",
    "coordinates": "points.csv", "graphic": "comparison.svg", "narrative": "comparison.md",
    "provenance": "trace.json",
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def object_once(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "A JSON object has repeated names")
    return result


def bad_number(text):
    raise ValueError(f"Nonfinite JSON number {text}")


def decode(raw):
    return json.loads(raw, object_pairs_hook=object_once, parse_float=Decimal, parse_constant=bad_number)


def equal(actual, expected, where):
    """Check every leaf and reject type substitutions, including true for 1."""
    require(type(actual) is type(expected), f"Type drift at {where}")
    if isinstance(expected, dict):
        require(actual.keys() == expected.keys(), f"Unexpected or missing keys at {where}")
        for key in expected:
            equal(actual[key], expected[key], f"{where}.{key}")
    elif isinstance(expected, list):
        require(len(actual) == len(expected), f"Length drift at {where}")
        for index, item in enumerate(expected):
            equal(actual[index], item, f"{where}[{index}]")
    else:
        require(actual == expected, f"Value drift at {where}")


def regular(path):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 1024,
            f"Unverifiable link {path.name}")
    require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), "Special file in case")


def inventory(root):
    stamps = {}
    stack = [root]
    while stack:
        entry = stack.pop()
        regular(entry)
        if entry.is_dir():
            stack.extend(entry.iterdir())
            continue
        name = entry.relative_to(root).as_posix()
        digest = hashlib.sha256()
        with entry.open("rb") as handle:
            for block in iter(lambda: handle.read(65536), b""):
                digest.update(block)
        stamps[name] = digest.hexdigest()
    for suffix in ("-wal", "-shm", "-journal"):
        require(not any(k.endswith(suffix) and k[:-len(suffix)] in stamps for k in stamps),
                "An active SQLite sidecar prevents replay")
    return stamps


def csv_rows(content):
    return list(csv.reader(io.StringIO(content, newline=""), strict=True))


def source(root, seals, selector, labels):
    name, sep, relation = selector.partition("::")
    require(name in seals and not re.search(r"[:\\\x00-\x1f]", name), "Undeclared input path")
    path = root / name
    if sep:
        require(relation, "Missing relation name")
        uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            from _study import guard
            guard(conn, path)
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                  (relation,)).fetchone()
            require(exists and not relation.lower().startswith("sqlite_"), "Unknown table")
            query = 'SELECT * FROM "' + relation.replace('"', '""') + '"'
            records = conn.execute(query)
            columns = [col[0] for col in records.description]
            data = records.fetchall()
    else:
        require(path.suffix.lower() == ".csv", "Missing SQLite relation")
        with path.open("rb") as stream:
            codec = "utf-16" if stream.read(2) in {b"\xfe\xff", b"\xff\xfe"} else "utf-8-sig"
        with path.open("r", encoding=codec, newline="") as stream:
            rows = csv.reader(stream, strict=True)
            columns = next(rows, [])
            data = list(rows)
    require(all(c.strip() for c in columns) and len(set(columns)) == len(columns),
            f"Ambiguous columns in {selector}")
    require(set(labels) <= set(columns), f"Missing columns in {selector}")
    indexed = {}
    for record in data:
        require(len(record) == len(columns), "Ragged source row")
        row = dict(zip(columns, record))
        require(all(not isinstance(row[col], bytes) for col in labels), "Binary cell in selection")
        patient, *payload = ["" if row[k] is None else str(row[k]).strip() for k in labels]
        require(patient and patient not in indexed and min(map(ord, patient)) >= 32,
                f"Invalid or repeated participant in {selector}")
        indexed[patient] = payload
    return indexed


def measured(text):
    if text is None or len(text) > 100:
        return None
    if not re.fullmatch(r"[+-]?(?:[0-9]+[.]?[0-9]*|[.][0-9]+)(?:[Ee][+-]?[0-9]+)?", text):
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if value.is_finite() and -100 <= value.as_tuple().exponent <= 100:
        return value
    return None


def validated_selection(plan):
    labels = {"roster", "readings", "key", "assay_key", "arm", "value", "unit", "accept"}
    require(set(plan) == labels | {"qc", "mirror", "roster_copy", "floor", "ceiling"},
            "Unexpected source selection keys")
    if plan["qc"] is not None:
        labels.add("qc")
    for name in labels:
        s = plan[name]
        require(type(s) is str and s.strip() and all(ord(ch) >= 32 for ch in s),
                f"Invalid selection {name}")
    require(plan["accept"].strip() == plan["accept"], "Untrimmed QC token")
    for group in ("mirror", "roster_copy"):
        require(isinstance(plan[group], list) and all(type(k) is str for k in plan[group]),
                "Invalid mirror declaration")
    require(plan["key"] != plan["arm"] and len({plan["assay_key"], plan["value"], plan["qc"]}) == 3,
            "Duplicate column roles")
    for key in ("floor", "ceiling"):
        require(plan[key] is None or measured(plan[key]) is not None, f"Invalid {key}")
    lower, upper = measured(plan["floor"]), measured(plan["ceiling"])
    require(lower is None or upper is None or lower <= upper, "Reversed QC limits")
    return lower, upper


def replay(root, seals, plan):
    lower, upper = validated_selection(plan)
    roster_fields = [plan["key"], plan["arm"]]
    lab_fields = [plan["assay_key"], plan["value"]]
    if plan["qc"] is not None:
        lab_fields.append(plan["qc"])
    roster = source(root, seals, plan["roster"], roster_fields)
    readings = source(root, seals, plan["readings"], lab_fields)
    for copy in plan["roster_copy"]:
        require(source(root, seals, copy, roster_fields) == roster, "Roster mirror disagrees")

    def projection(rows):
        normalized = {}
        for pid, values in rows.items():
            value = measured(values[0])
            normalized[pid] = (values[0] if value is None else value, values[1:])
        return normalized

    for copy in plan["mirror"]:
        replica = source(root, seals, copy, lab_fields)
        require(projection(replica) == projection(readings), "Reading mirror disagrees")

    eligible, excluded = [], []
    for pid in sorted(set(roster).union(readings)):
        arm = roster.get(pid, [""])[0]
        require(all(ord(c) >= 32 for c in arm), "Invalid arm label")
        assay = readings.get(pid)
        number = measured(assay[0]) if assay else None
        conditions = (
            (pid not in roster, "no_roster"),
            (assay is None, "no_reading"),
            (not arm, "empty_arm"),
            (assay and len(assay) == 2 and assay[1] != plan["accept"], "qc_rejected"),
            (number is None, "invalid_reading"),
            (number is not None and lower is not None and number < lower, "below_floor"),
            (number is not None and upper is not None and number > upper, "above_ceiling"),
        )
        cause = next((name for condition, name in conditions if condition), None)
        if cause:
            excluded.append({"participant": pid, "why": cause})
        else:
            eligible.append([pid, arm, assay[0]])
    require(eligible, "No eligible measurements")
    return eligible, excluded


def quartile(ordered, numerator):
    offset, part = divmod((len(ordered) - 1) * numerator, 4)
    if not part:
        return ordered[offset]
    return (ordered[offset] * (4 - part) + ordered[offset + 1] * part) / 4


def summarize(series):
    ordered = sorted(series)
    avg = sum(ordered) / len(ordered)
    middle = quartile(ordered, 2)

    def as_json(x):
        return int(x) if x == x.to_integral_value() else float(x)

    return {"count": len(ordered), "mean": as_json(avg), "median": as_json(middle)}


def recalculate(records):
    # Decimal interpolation is independent of the producer's rational quantile routine.
    with localcontext() as ctx:
        ctx.prec = 512
        arms = {}
        for pid, label, raw in records:
            arms.setdefault(label, {})[pid] = Decimal(raw)
        tails = set()
        for group in arms.values():
            ordered = sorted(group.values())
            if len(ordered) >= 4:
                q1, q3 = quartile(ordered, 1), quartile(ordered, 3)
                width = Decimal("1.5") * (q3 - q1)
                tails.update(k for k, v in group.items() if not q1 - width <= v <= q3 + width)
        estimates = {"flagged": sorted(tails)}
        for name in ("primary", "sensitivity"):
            values = {arm: [v for k, v in arm_rows.items() if name == "primary" or k not in tails]
                      for arm, arm_rows in arms.items()}
            view = summarize(v for batch in values.values() for v in batch)
            view["by_arm"] = {arm: summarize(batch) for arm, batch in values.items()}
            estimates[name] = view
        return estimates


def paired_rows(estimates):
    lines = [["scope", "arm_label", "primary_count", "primary_mean", "primary_median",
              "sensitivity_count", "sensitivity_mean", "sensitivity_median"]]
    for group in [""] + sorted(estimates["primary"]["by_arm"]):
        row = ["arm" if group else "pooled", group]
        for cohort in ("primary", "sensitivity"):
            view = estimates[cohort]
            if group:
                view = view["by_arm"][group]
            row.extend(str(view[attr]) for attr in ("count", "mean", "median"))
        lines.append(row)
    return lines


def safe_text(text):
    return "".join(("\\" if c in "\\|*_~[]`" else "") + c
                   for c in html.escape(text, quote=False))


def check_narrative(content, pairs, plan, dropped, flagged):
    expected = [
        "# " + safe_text(plan["value"]) + " by " + safe_text(plan["arm"]),
        "Readings are in " + safe_text(plan["unit"]) + ".",
        "The primary view includes all eligible participants. The sensitivity view removes "
        "only the readings flagged within each arm.",
        "| Population | Primary n | Mean | Median | Sensitivity n | Mean | Median |",
        "|:--|--:|--:|--:|--:|--:|--:|",
    ]
    for _, arm, *cells in pairs[1:]:
        heading = "Arm " + safe_text(arm) if arm else "Pooled"
        expected.append("| " + " | ".join([heading, *cells]) + " |")
    expected.extend([
        f"The [exclusion ledger](exclusions.json) accounts for {dropped} excluded IDs.",
        f"The sensitivity analysis omits {flagged} flagged readings. See [the estimates](estimates.json).",
        "For arms with at least four observations, the fences extend one and a half "
        "interquartile ranges beyond the linearly interpolated quartiles. Values on "
        "a fence stay in both views. Smaller arms keep every eligible observation.",
        "Pooled estimates weight each participant equally. These descriptive summaries "
        "do not establish a treatment effect.",
        "![Paired arm means](comparison.svg)",
    ])
    require([line for line in content.split("\n") if line] == expected,
            "Report text, denominators or statistics differ from replay")


def check_plot(svg, pairs, plan):
    require("<!" not in svg and "<?" not in svg, "Unexpected SVG declaration")
    root = ET.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"
    title = "Mean {} ({})".format(plan["value"], plan["unit"])
    marks = []
    domain = [0]
    for _, arm, count, mean, _, trimmed, alt, _ in pairs[1:]:
        domain.extend(json.loads(s) for s in (mean, alt))
        marks.append(("Arm " + arm if arm else "Pooled", mean, alt,
                      mean + "  (n=" + count + ")", alt + "  (n=" + trimmed + ")"))
    start = max(190, 64 + 17 * max(len(row[0]) for row in marks))
    spacing = max(224, 44 + 14 * max(max(len(r[3]), len(r[4])) for r in marks))
    w = max(start + 456 + 2 * spacing, len(title) * 24 + 64)
    h = 144 + 56 * len(marks)
    bounds = min(domain), max(domain)
    lo, hi = (Fraction(str(x)) for x in bounds)

    def xcoord(s):
        if hi == lo:
            return start + 200
        return start + round((Fraction(s) - lo) * 400 / (hi - lo))

    require(root.tag == ns + "svg" and root.attrib == {
        "width": str(w), "height": str(h), "viewBox": f"0 0 {w} {h}", "font-family": "sans-serif"
    } and not (root.text or "").strip(), "Unexpected SVG canvas")
    nodes = iter(root)

    def element(tag, content=None, **attrs):
        el = next(nodes, None)
        keys = {k.replace("_", "-"): str(v) for k, v in attrs.items()}
        require(el is not None and el.tag == ns + tag and el.attrib == keys and el.text == content
                and not len(el) and not (el.tail or "").strip(), "SVG drift in " + tag)

    def words(s, x, y, size=15, color="#192d40", anchor="start"):
        element("text", s, x=x, y=y, fill=color, font_size=size, text_anchor=anchor)

    blue, orange = "#00669c", "#ae4900"
    element("rect", width=w, height=h, fill="#ffffff")
    words(title, 28, 36, 23)
    words("Population", 28, 80)
    words("Primary · circle", start + 456, 80, 16, blue)
    words("Sensitivity · square", start + 456 + spacing, 80, 16, orange)
    element("line", x1=xcoord("0"), x2=xcoord("0"), y1=96, y2=h-44, stroke="#a5b3c0", stroke_width=1)
    for i, (caption, left, right, first, second) in enumerate(marks):
        y = i * 56 + 122
        x1, x2 = xcoord(left), xcoord(right)
        element("line", x1=start, x2=start+400, y1=y, y2=y, stroke="#e3ebf0", stroke_width=2)
        words(caption, 28, y+5)
        element("line", x1=x1, x2=x2, y1=y-7, y2=y+7, stroke="#8196a8", stroke_width=2)
        element("circle", cx=x1, cy=y-7, r=6, fill=blue)
        element("rect", x=x2-5, y=y+2, width=10, height=10, fill=orange)
        words(first, start+456, y+5, 15, blue)
        words(second, start+456+spacing, y+5, 15, orange)
    if hi == lo:
        words("0", start+200, h-19, 13, anchor="middle")
    else:
        words(str(bounds[0]), start, h-19, 13)
        words(str(bounds[1]), start+400, h-19, 13, anchor="end")
    require(next(nodes, None) is None, "Unverified extra SVG marks")


def names_only(items):
    require(isinstance(items, list) and all(type(k) is str and k.strip() for k in items)
            and len(items) == len(set(items)), "Invalid list of contract keys")
    return items


def declared(spec):
    from _bundle import schema
    spec = schema(spec)
    if isinstance(spec, dict) and set(spec) in ({"fields"}, {"required_fields"}):
        nested = next(iter(spec.values()))
        if isinstance(nested, (list, dict)):
            spec = nested
    if isinstance(spec, list):
        entries = [(f["name"], f) if isinstance(f, dict) else (f, {}) for f in spec]
        names_only([key for key, rule in entries])
        return dict(entries)
    require(isinstance(spec, dict), "Missing field declaration")
    if isinstance(spec.get("required"), list) or isinstance(spec.get("properties"), dict):
        require(spec.get("type", "object") == "object" and isinstance(spec.get("properties", {}), dict),
                "Expected an object schema")
        fields = {k: {} for k in names_only(spec.get("required", []))}
        fields.update(spec.get("properties", {}))
    else:
        fields = spec
    names_only(list(fields))
    return fields


def typecheck(value, rule):
    valid_types = {"integer": [int], "number": [int, Decimal], "object": [dict], "array": [list],
                   "string": [str], "boolean": [bool], "null": [type(None)]}
    if isinstance(rule, str):
        rule = {"type": rule} if rule in valid_types else {}
    require(isinstance(rule, dict), "Invalid field descriptor")
    if "type" in rule:
        options = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        valid_types.update(path=(str,), file=(str,))
        require(all(t in valid_types for t in options) and any(type(value) in valid_types[t] for t in options),
                "Contract type mismatch")
    if "items" in rule:
        require(isinstance(value, list), "Expected an array")
        for v in value:
            typecheck(v, rule["items"])
    if set(rule) & {"required", "properties", "additionalProperties"}:
        members = rule.get("properties", {})
        require(isinstance(value, dict) and isinstance(members, dict), "Expected an object")
        require(set(names_only(rule.get("required", []))) <= value.keys(), "Missing nested field")
        if rule.get("additionalProperties") is False:
            require(value.keys() <= members.keys(), "Unexpected nested field")
        for name in members.keys() & value.keys():
            typecheck(value[name], members[name])


def resolve(selector, facts):
    require(selector, "Empty evidence selector")
    if isinstance(selector, list):
        return [resolve(child, facts) for child in selector]
    if isinstance(selector, dict):
        names_only(list(selector))
        return {k: resolve(child, facts) for k, child in selector.items()}
    require(isinstance(selector, str), "Binding must identify evidence")
    if selector[0] == "/":
        require(not re.search(r"~(?!0|1)", selector), "Bad pointer escape")
        keys = [k.replace("~1", "/").replace("~0", "~") for k in selector.split("/")[1:]]
    else:
        keys = selector.split(".")
        require(all(keys), "Empty path component")
    item = facts
    for step in keys:
        if isinstance(item, list):
            require(re.fullmatch(r"(?:0|[1-9][0-9]*)", step), "Bad sequence index")
            item = item[int(step)]
        else:
            require(isinstance(item, dict) and step in item, "Unknown evidence selector")
            item = item[step]
    return item


def check_contract(case, result, trace, computed, excluded, delivery):
    require(type(case["case_id"]) in (int, str), "Invalid case identifier")
    specs = declared(case["output_contract"])
    wiring = trace["wiring"]
    require(isinstance(wiring, dict) and set(wiring) == set(specs) - {
        "case_id", "status", "all_present", "provenance", "uncertainty"},
            "The binding map does not cover the requested fields exactly")
    locked = case.get("cohort_bindings", {})
    require(isinstance(locked, dict), "Malformed case bindings")
    for field, rule in locked.items():
        equal(wiring[field], rule, field)
    plan = trace["selection"]
    facts = {
        **computed, "excluded": len(excluded), "omissions": excluded, "endpoint": plan["value"],
        "units": plan["unit"], "documents": ARTIFACTS,
        "report": "comparison.md", "plot": "comparison.svg", "png": "comparison.png",
    }
    present = set(specs) <= result.keys() and all(
        (delivery / name).is_file() and (delivery / name).stat().st_size > 0 for name in ARTIFACTS.values())
    require(present, "Missing artifact or field")
    expected = {"case_id": case["case_id"], "status": "completed", "all_present": present,
                "provenance": "trace.json", "uncertainty": "Descriptive estimates only. The sensitivity analysis omits flagged readings."}
    for name, selector in wiring.items():
        expected[name] = resolve(selector, facts)
    equal(result, expected, "result.json")
    for key, descriptor in specs.items():
        typecheck(result[key], descriptor)


def audit(inbox, delivery, stage=Path("/app/work")):
    from _bundle import view, inventory
    from _study import active, audit_plan, read
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, read))
    if active(case):
        return audit_plan(inbox, delivery, stage, False)
    needed = [*ARTIFACTS.values(), "reproduce.py", "result.json", "comparison.png",
              "mismatches.json", "outliers.json", "missing.json", "duplicates.json"]
    if delivery.parent == stage and inventory(delivery) == set(needed):
        return replay_delivery(inbox, delivery)
    with view(case, delivery, stage, needed) as combined:
        return replay_delivery(inbox, combined)


def replay_delivery(inbox, delivery):
    require(inbox != delivery and inbox not in delivery.parents and delivery not in inbox.parents,
            "Input and delivery paths must be separate")
    seals = inventory(inbox)
    require({"task.md", "case.json"} <= seals.keys(), "Missing case files")
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, lambda path: decode(path.read_bytes())))
    disk = {}
    for filename in [*ARTIFACTS.values(), "result.json"]:
        path = delivery / filename
        regular(path)
        raw = path.read_bytes()
        require(not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw,
                "Expected BOM-free UTF-8 with LF in " + filename)
        disk[filename] = raw.decode("utf-8")
    trace = decode(disk["trace.json"])
    require(set(trace) == {"input_seals", "selection", "wiring"}, "Unexpected trace fields")
    equal(trace["input_seals"], seals, "source inventory")
    plan = trace["selection"]
    cohort, dropped = replay(inbox, seals, plan)
    equal(decode(disk["exclusions.json"]), dropped, "exclusions.json")
    members = csv_rows(disk["analytic.csv"])
    equal(members, [["participant", "arm_label", "reading"], *cohort], "analytic.csv")
    # The saved analytic rows are the only input to the numerical recomputation.
    estimates = recalculate(members[1:])
    # JSON decimal parsing preserves tiny edits that would vanish in a binary float.
    canonical = decode(json.dumps(estimates, allow_nan=False))
    equal(decode(disk["estimates.json"]), canonical, "estimates.json")
    points = paired_rows(estimates)
    equal(csv_rows(disk["points.csv"]), points, "points.csv")
    from _cohort_evidence import hydrate, reconciliation_ledgers, render_png
    raw = disk["comparison.md"]
    end = "![Paired arm means](comparison.svg)\n"
    require(end in raw, "Missing primary comparison")
    primary = raw[:raw.index(end)+len(end)]
    check_narrative(primary, points, plan, len(dropped), len(estimates["flagged"]))
    validated = json.loads(disk["result.json"])
    facts = dict(estimates, excluded=len(dropped), omissions=dropped, endpoint=plan["value"],
                 units=plan["unit"], documents=ARTIFACTS, report="comparison.md", plot="comparison.svg")
    require(hydrate(primary.encode(), case, {**facts, **validated}, inbox) == raw.encode(), "Changed report metrics")
    require(render_png(disk["comparison.svg"]) == (delivery/"comparison.png").read_bytes(), "Changed raster")
    for name, data in reconciliation_ledgers(dropped, estimates).items():
        require((delivery/name).read_bytes() == data, "Changed quality ledger " + name)
    check_plot(disk["comparison.svg"], points, plan)
    check_contract(case, decode(disk["result.json"]), trace, canonical, dropped, delivery)
    from _study import legacy_replay, read
    from _bundle import verify_files
    verify_files(delivery, {"reproduce.py": legacy_replay(load_case(inbox, read), read(delivery/"trace.json"), False)})
    equal(inventory(inbox), seals, "inputs after audit")


def main():
    cli = argparse.ArgumentParser(description="Replay cohort evidence using the input and delivery alone.")
    cli.add_argument("--inbox", type=Path, default=Path("/input"), help="original case directory")
    cli.add_argument("--publish", type=Path, default=Path("/app/output"), help="directory to inspect")
    cli.add_argument("--stage", type=Path, default=Path("/app/work"))
    args = cli.parse_args()
    try:
        audit(args.inbox.resolve(), args.publish.resolve(), args.stage.resolve())
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, AttributeError, IndexError,
            csv.Error, sqlite3.Error, ET.ParseError, RecursionError) as issue:
        print(f"Audit failed: {issue}", file=sys.stderr)
        return 2
    print("Audit passed for sources, exclusions, estimates, report, plot and result.")
    return 0


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(main, checking=True))

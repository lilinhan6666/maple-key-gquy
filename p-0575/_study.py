import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

"""Data boundaries and file conventions for protocol-driven clinical analyses."""
import argparse
import ast
import csv
import hashlib
import html
import io
import json
import math
import operator
import re
import sqlite3
import subprocess
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

from _cohort_evidence import hydrate, render_png
from _bundle import csv_bytes, install, launcher, schema, verify_files, view


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    def pairs(values):
        result = dict(values)
        check(len(result) == len(values), "Duplicate input field")
        return result
    check(path.is_file() and not path.is_symlink(), "Missing regular file: " + path.name)
    return json.loads(path.read_bytes(), object_pairs_hook=pairs,
                      parse_constant=lambda token: check(False, "Invalid number"))


def encoded(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, ensure_ascii=False, indent=2)+"\n").encode()


def seal(directory):
    result = {}
    for path in sorted(directory.rglob("*")):
        check(not path.is_symlink() and not getattr(path.lstat(), "st_file_attributes", 0) & 1024,
              "Input links are unsupported")
        if path.is_dir():
            continue
        check(path.is_file(), "Expected regular input")
        if path.name.endswith(("-wal", "-shm", "-journal")):
            check(not path.with_name(path.name.rsplit("-", 1)[0]).exists(), "SQLite sidecar found")
        result[path.relative_to(directory).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    check({"case.json", "task.md"} <= result.keys(), "Missing case or task")
    return result


def guard(db, path):
    with path.open("rb") as handle:
        header = handle.read(20)
    check(header[18:20] == b"\x01\x01", "Use a closed rollback-journal SQLite snapshot, without WAL")
    functions = {"abs", "avg", "cast", "coalesce", "count", "date", "datetime", "group_concat", "ifnull",
                 "instr", "julianday", "length", "like", "lower", "ltrim", "max", "min", "nullif", "printf",
                 "rank", "dense_rank", "row_number", "replace", "round", "rtrim", "strftime", "substr",
                 "substring", "sum", "total", "trim", "typeof", "upper", "lag", "lead", "iif", "glob",
                 "sqrt", "pow", "ln", "log", "exp", "first_value", "last_value", "order", "sign"}

    def authorize(operation, first, second, database, context):
        allowed = (operation in (sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT)
                   or operation == sqlite3.SQLITE_FUNCTION and str(second).lower() in functions)
        return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY

    db.set_authorizer(authorize)
    budget = iter(range(10000))
    db.set_progress_handler(lambda: int(next(budget, None) is None), 10000)


def source_rows(root, inventory, name, sql=None, params=()):
    file, sep, table = name.partition("::")
    check(file in inventory and not re.search(r"[:\\\x00-\x1f]", file), "Unknown source table")
    path = root / file
    if sep or sql:
        check(not any(Path(str(path)+end).exists() for end in ("-wal", "-journal", "-shm")), "Unclean SQLite")
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            guard(conn, path)
            if sql is None:
                check(table and not table.lower().startswith("sqlite_"), "Missing ordinary SQLite table")
                sql = 'SELECT * FROM "' + table.replace('"', '""') + '"'
            check(re.match(r"^\s*(select|with)\b", sql, re.I), "Only read-only SELECT queries are supported")
            cursor = conn.execute(sql, params)
            labels = [item[0] for item in cursor.description]
            data = cursor.fetchall()
    else:
        check(path.suffix.lower() in (".csv", ".tsv"), "Choose a CSV, TSV, query or database::table")
        body = path.read_bytes()
        codec = "utf-16" if body[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        delim = "\t" if path.suffix.lower() == ".tsv" else ","
        reader = csv.reader(io.StringIO(body.decode(codec), newline=""), delimiter=delim, strict=True)
        labels, data = next(reader, []), list(reader)
    check(labels and all(k.strip() for k in labels) and len(set(labels)) == len(labels), "Invalid column labels")
    records = []
    for row in data:
        check(len(row) == len(labels) and not any(isinstance(v, bytes) for v in row), "Malformed source row")
        records.append(dict(zip(labels, ["" if v is None else str(v).strip() for v in row])))
    return records


def queries(case):
    value = case.get("sql_queries", [])
    if isinstance(value, dict):
        value = [dict(v, name=k) if isinstance(v, dict) else {"name": k, "sql": v} for k, v in value.items()]
    if "sql" in case:
        value = [*value, {"name": "main", "sql": case["sql"]}]
    return value


def formula(expression, columns):
    """Translate only finite arithmetic. No attribute access, names from globals or code execution."""
    check(isinstance(expression, str) and len(expression) <= 512, "Use a short numeric expression")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as error:
        raise ValueError("Invalid derivation expression") from error
    check(len(list(ast.walk(tree))) <= 80, "Derivation is too complex")
    binary = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
    functions = {"log": math.log, "log10": math.log10, "sqrt": math.sqrt, "abs": abs, "exp": math.exp}

    def build(node):
        if isinstance(node, ast.Name) and node.id in columns:
            return lambda row: float(row[node.id])
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = float(node.value)
            check(math.isfinite(value), "Nonfinite literal")
            return lambda row: value
        if isinstance(node, ast.BinOp):
            a, b = build(node.left), build(node.right)
            if isinstance(node.op, ast.Pow):
                check(isinstance(node.right, ast.Constant) and abs(node.right.value) <= 8, "Unsafe power")
                return lambda row: math.pow(a(row), b(row))
            op = binary.get(type(node.op))
            check(op is not None, "Unsupported operator")
            return lambda row: op(a(row), b(row))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            arg = build(node.operand)
            return lambda row: -arg(row) if isinstance(node.op, ast.USub) else arg(row)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1 and not node.keywords:
            if node.func.id == "col" and isinstance(node.args[0], ast.Constant):
                name = node.args[0].value
                check(type(name) is str and name in columns, "Unknown selected column")
                return lambda row: float(row[name])
            check(node.func.id in functions, "Unsupported function")
            func, arg = functions[node.func.id], build(node.args[0])
            return lambda row: func(arg(row))
        raise ValueError("Use declared columns and arithmetic only")

    return build(tree.body)


def derive(rows, definitions, warnings):
    if isinstance(definitions, dict):
        definitions = [{"name": name, "expression": value} for name, value in definitions.items()]
    for rule in definitions:
        name = rule.get("name", rule.get("column"))
        check(isinstance(name, str) and name.strip() and name not in rows[0], "Invalid derived column")
        fn = formula(rule.get("expression", rule.get("expr")), rows[0])
        omitted = 0
        for row in rows:
            try:
                result = fn(row)
                if not math.isfinite(result):
                    raise ValueError("undefined")
                row[name] = str(result)
            except (ValueError, ArithmeticError):
                row[name] = ""
                omitted += 1
        if omitted:
            warnings.append(f"{name} was undefined for {omitted} source rows. These values remain missing.")


def profile(rows):
    roles, ledger = {}, {key: [] for key in ("missing", "duplicates", "outliers", "mismatches")}
    seen = {}
    for i, row in enumerate(rows, 1):
        key = tuple(sorted(row.items()))
        if key in seen:
            ledger["duplicates"].append({"record": i, "first_record": seen[key]})
        else:
            seen[key] = i
    for name in rows[0]:
        numbers, unusual, distinct = [], [], set()
        for i, row in enumerate(rows, 1):
            token = row[name]
            item = {"record": i, "column": name}
            if not token:
                ledger["missing"].append(item)
                continue
            distinct.add(token)
            try:
                number = float(token)
                check(math.isfinite(number), "Nonfinite")
                numbers.append((i, number))
            except (ValueError, OverflowError):
                unusual.append(item)
        role = "text" if unusual else "quantitative"
        if numbers and unusual:
            role = "mixed"
            ledger["mismatches"].extend(unusual)
        elif not distinct:
            role = "empty"
        elif numbers and all(v.is_integer() for _, v in numbers) and len(distinct) <= 12 and (
                len(distinct)*2 <= len(numbers) or re.search("group|arm|code|sex", name, re.I)):
            role = "coded_group"
        if len(numbers) >= 4:
            import statistics
            a, _, b = statistics.quantiles([v for _, v in numbers], method="inclusive")
            ledger["outliers"].extend({"record": i, "column": name} for i, v in numbers
                                       if v < a-1.5*(b-a) or v > b+1.5*(b-a))
        roles[name] = {"role": role, "distinct": len(distinct)}
    return {"record_count": len(rows), "headings": roles}, ledger


def freeze(root, case, options):
    hashes = seal(root)
    query_data, notes, omitted = {}, [], []
    source = options.get("table") or case.get("trial_table") or case.get("source")
    for entry in queries(case):
        name = entry.get("name", entry.get("id", entry.get("query_id")))
        check(isinstance(name, str) and name and name not in query_data, "Use distinct named SQL queries")
        db = entry.get("database", entry.get("source", case.get("database", source)))
        check(isinstance(db, str), "Name a database for each query")
        query_data[name] = source_rows(root, hashes, db, entry["sql"], entry.get("params", ()))

    def load(selector):
        if selector in query_data:
            return [dict(row) for row in query_data[selector]]
        check(isinstance(selector, str), "Specify a source table or named query")
        return source_rows(root, hashes, selector)

    join = dict(case.get("join", {}))
    join.update({k: v for k, v in options.items() if k not in ("table",) and v is not None and v != []})
    subject = case.get("subject", case.get("subject_key", join.get("key", case.get("key"))))
    for key, given in options.items():
        if key == "table":
            check(given == case.get("trial_table", case.get("source", given)), "Conflicting table selector")
        else:
            check(key in {"roster", "readings", "key", "mirror", "roster_copy", "arm", "value",
                          "unit", "qc", "accept", "floor", "ceiling", "assay_key"}
                  and case.get("join", {}).get(key, case.get(key, given)) == given, "Conflicting join selector")
    if join.get("roster") or case.get("roster"):
        left = load(join.get("roster", case.get("roster")))
        right = load(join.get("readings", case.get("readings")))
        key2 = join.get("assay_key", subject)
        for base, mirrors in ((left, join.get("roster_copy", [])), (right, join.get("mirror", case.get("mirrors", [])))):
            def counts(data):
                return Counter(tuple(sorted(row.items())) for row in data)
            for mirror in mirrors:
                check(counts(load(mirror)) == counts(base), "Mirror disagreement")

        relation = join.get("cardinality", join.get("validate", case.get("cardinality", "1:1")))
        relation = {"one_to_one": "1:1", "one_to_many": "1:m", "many_to_one": "m:1",
                    "1:n": "1:m", "n:1": "m:1"}.get(str(relation).lower(), str(relation).lower())
        check(relation in ("1:1", "1:m", "m:1"), "Only 1:1, 1:m and m:1 joins are supported")

        def keyed(data, key, unique):
            index = {}
            for row in data:
                value = row[key]
                check(value and (not unique or value not in index),
                      "Blank key or repeated key on the unique side of a "+relation+" join")
                index.setdefault(value, []).append(row)
            return index

        left_key = join.get("key", subject)
        key2 = join.get("assay_key", left_key)
        roster = keyed(left, left_key, relation != "m:1")
        measurements = keyed(right, key2, relation != "1:m")
        rows = []
        for key in sorted(roster.keys() | measurements.keys()):
            if key not in roster or key not in measurements:
                reason = "missing_roster" if key not in roster else "missing_measurement"
                for pos, _ in enumerate(roster.get(key, measurements.get(key)), 1):
                    omitted.append({"analysis_id": "join", "subject": key, "occurrence": pos, "reason": reason})
                continue
            first, second = roster[key], measurements[key]
            check(min(len(first), len(second)) == 1, "Many-to-many joins would inflate the denominator")
            for pos in range(max(len(first), len(second))):
                one, two = first[min(pos, len(first)-1)], second[min(pos, len(second)-1)]
                check(all(one[k] == two[k] for k in one.keys() & two.keys()), "Conflicting joined values")
                entry = {**one, **two}
                reason = None
                if join.get("qc") and entry[join["qc"]] != join.get("accept", "PASS"):
                    reason = "qc_failed"
                elif join.get("floor") is not None or join.get("ceiling") is not None:
                    try:
                        value = float(entry[join["value"]])
                        if not float(join.get("floor", "-inf")) <= value <= float(join.get("ceiling", "inf")):
                            reason = "outside_limits"
                    except ValueError:
                        reason = "invalid_measurement"
                if reason:
                    omitted.append({"analysis_id": "join", "subject": key, "occurrence": pos+1, "reason": reason})
                else:
                    rows.append(entry)
        join["cardinality"] = relation
        if relation != "1:1":
            notes.append("The "+relation+" join preserves repeated records. Verify the observation key for each analysis.")
    else:
        selector = case.get("query", case.get("query_id"))
        if selector is None:
            selector = next(iter(query_data)) if query_data and source not in query_data else source
        rows = load(selector)
        for mirror in case.get("mirrors", []):
            check(Counter(tuple(sorted(r.items())) for r in rows) ==
                  Counter(tuple(sorted(r.items())) for r in load(mirror)), "Mirror disagreement")
    check(rows, "No usable input records")
    columns, ledgers = profile(rows)
    derive(rows, case.get("derive", []), notes)
    if not subject:
        subject = next((k for k in ("subject_id", "patient_id", "id", "pid") if k in rows[0]), None)
    if not subject:
        subject = "__record__"
        check(subject not in rows[0], "Declare an explicit subject key")
        for i, row in enumerate(rows, 1):
            row[subject] = str(i)
    check(subject in rows[0], "Missing subject column")
    observation = join.get("observation_key", case.get("observation_key"))
    units = {}
    repeated = len({r[subject] for r in rows}) != len(rows)
    for i, plan in enumerate(case.get("analyses") or [], 1):
        paired = plan.get("method") in ("paired_t", "wilcoxon")
        unit = plan.get("observation_key", None if paired else observation)
        if unit is None and repeated and join.get("cardinality") in ("1:m", "m:1") and not paired:
            if plan.get("method") == "describe" and not (plan.get("subject") or plan.get("subject_key")):
                field = "__observation_"+str(i)
                check(field not in rows[0], "Reserved observation key collision")
                for index, row in enumerate(rows, 1):
                    row[field] = row[subject]+"#"+str(index)
                units[str(i)] = field
                notes.append("Summary "+str(i)+" uses individual joined records as its descriptive unit.")
            continue
        if unit is None:
            continue
        fields = [unit] if isinstance(unit, str) else unit
        check(isinstance(fields, list) and fields and len(set(fields)) == len(fields)
              and all(k in rows[0] for k in fields), "Invalid observation key")
        if len(fields) > 1:
            field = "__observation_"+str(i)
            check(field not in rows[0], "Reserved observation key collision")
            for row in rows:
                row[field] = json.dumps([row[k] for k in fields], ensure_ascii=False, separators=(",", ":"))
        else:
            field = fields[0]
        check(all(row[k] for row in rows for k in fields), "A declared observation key is incomplete")
        if not paired:
            check(len({row[field] for row in rows}) == len(rows), "Repeated observation key")
        units[str(i)] = field
    check(hashes == seal(root), "An input changed during extraction")
    return {"observation_keys": units, "cardinality": join.get("cardinality"),
            "rows": rows, "columns": columns, "ledger": ledgers, "subject": subject, "warnings": notes,
            "omitted": omitted, "queries": query_data, "sources": hashes}


def protocol(case, frozen, requested=None):
    raw = case.get("analyses", case.get("hypotheses", requested))
    if not raw:
        check(case.get("exploratory") or case.get("mode") in ("auto", "exploratory") or case.get("auto_exploratory"),
              "Specify analyses or explicitly opt in to exploratory summaries")
        raw = [{"analysis_id": "summary_"+str(i), "method": "describe", "outcome": name}
               for i, (name, info) in enumerate(sorted(frozen["columns"]["headings"].items()), 1)
               if info["role"] == "quantitative" and name != frozen["subject"]]
        if not raw:
            raw = [{"analysis_id": "row_count", "method": "describe", "outcome": "__present__"}]
            for row in frozen["rows"]:
                row["__present__"] = "1"
    specs = []
    for i, entry in enumerate(raw, 1):
        plan = dict(entry)
        if str(i) in frozen["observation_keys"]:
            plan["subject"] = frozen["observation_keys"][str(i)]
        for short, long in (("tag", "analysis_id"), ("arm", "group"), ("response", "outcome"),
                            ("covariates", "predictors"), ("id", "analysis_id")):
            if short in plan:
                plan.setdefault(long, plan.pop(short))
        if plan.get("method") in ("paired_t", "wilcoxon") and frozen["subject"] == "__record__" and not (
                plan.get("subject") or plan.get("subject_key")):
            raise ValueError("Pairing needs an explicit subject key")
        specs.append(plan)
    return specs


def prepare(frozen, plans, arm):
    rows, key = frozen["rows"], frozen["subject"]
    duplicates = {item["record"] for item in frozen["ledger"]["duplicates"]} if arm else set()
    primary = [r for i, r in enumerate(rows, 1) if i not in duplicates]
    sensitive = []
    if duplicates:
        seen = {r[key] for r in rows}
        for i, row in enumerate(rows, 1):
            trial = row.copy()
            if i in duplicates and row[key]:
                tag = row[key] + "#row" + str(i)
                check(tag not in seen, "Duplicate sensitivity key collision")
                trial[key] = tag
            sensitive.append(trial)
    return primary, sensitive


def fit(frozen, plans, arm):
    from _analysis import analyze
    primary, sensitive = prepare(frozen, plans, arm)
    answer = analyze(primary, plans, frozen["subject"])
    if sensitive:
        # Retained duplicates measure record weighting. Never manufacture a matched pair.
        other = [p for p in plans if p.get("method") not in ("paired_t", "wilcoxon")]
        if other:
            answer["retained_duplicates"] = analyze(sensitive, other, frozen["subject"])
    return answer


def notes(frozen, result, case):
    flags = [*frozen["warnings"], *result["warnings"]]
    if "retained_duplicates" in result:
        flags.append("Duplicate records were retained only in a separate record-weighted sensitivity analysis.")
        flags.extend(result["retained_duplicates"]["warnings"])
    if case.get("mode") in ("auto", "exploratory") or case.get("exploratory") or case.get("auto_exploratory"):
        flags.append("Exploratory summaries only. Confirm categorical candidates against the protocol.")
    return flags


def omissions(frozen, answer, arm):
    excluded = list(frozen["omitted"])
    if arm:
        for row in frozen["ledger"]["duplicates"]:
            excluded.append({"analysis_id": "screen", "subject": frozen["rows"][row["record"]-1][frozen["subject"]],
                             "reason": "exact_duplicate", **row})
    duplicates = {row["record"] for row in frozen["ledger"]["duplicates"]} if arm else set()
    indexes = [i for i in range(1, len(frozen["rows"])+1) if i not in duplicates]
    for record in answer["exclusions"]:
        fields = dict(record)
        if arm:
            fields["rows"] = [indexes[i-1] for i in record["rows"]]
        excluded.append(fields)
    return excluded


def chart(answer):
    data = [("analysis_id", "subject", "x", "y", "group")]
    height = 260*len(answer["analyses"])
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 {height}">',
           '<rect width="100%" height="100%" fill="white"/>']
    for i, entry in enumerate(answer["analyses"]):
        y0, identifier, values = 260*i, entry["analysis_id"], entry["points"]
        check([p["subject"] for p in values] == entry["members"] and len(values) == entry["n"],
              "Incorrect plot membership")
        title = html.escape(identifier + " | " + entry["method"] + " | n = " + str(entry["n"]))
        svg.append(f'<g data-analysis-id="{html.escape(identifier)}" font-family="sans-serif" fill="#123551">')
        svg.append(f'<text x="25" y="{y0+28}" font-weight="bold">{title}</text>')
        if values:
            left, right = min(p["x"] for p in values), max(p["x"] for p in values)
            low, high = min(p["y"] for p in values), max(p["y"] for p in values)
            svg.append(f'<path d="M95 {y0+50}V{y0+210}H810" fill="none" stroke="#666"/>')
            groups = list(dict.fromkeys(p["group"] for p in values))
            for point in values:
                who, x, y, group = (point[k] for k in ("subject", "x", "y", "group"))
                data.append((identifier, who, x, y, group))
                px = 110 + 680*((x-left)/(right-left) if right != left else 0.5)
                py = y0+201 - 140*((y-low)/(high-low) if high != low else 0.5)
                color = ["#0072B2", "#D55E00", "#009E73", "#CC79A7"][groups.index(group)%4]
                svg.append(f'<circle data-subject="{html.escape(who)}" cx="{px:.5f}" cy="{py:.5f}" '
                           f'r="3.2" fill="{color}"><title>{html.escape(group)} ({x}, {y})</title></circle>')
            for v, y in ((low, 202), (high, 63)):
                svg.append(f'<text x="87" y="{y0+y}" text-anchor="end" font-size="11">{v:.5g}</text>')
            label = "Predictor" if entry["type"] in ("correlation", "ols") else "Included subject order"
            svg.append(f'<text x="100" y="{y0+235}" font-size="12">{label} ({left:.5g} to {right:.5g})</text>')
        svg.append("</g>")
    svg.append("</svg>")
    original = ("\n".join(svg)+"\n").encode()
    return {"points.csv": csv_bytes(data[0], data[1:]), "comparison.svg": original,
            "comparison.png": render_png(original)}


def report(answer, frozen, alerts):
    def show(item):
        if item is None:
            return "unavailable"
        if isinstance(item, (tuple, list)):
            return " to ".join(show(x) for x in item)
        return html.escape(str(item)).replace("|", r"\|").replace("\n", " ")
    text = ["# Clinical endpoint analysis", "", "## Analysis populations", "",
            "| Analysis | Method | n | Estimate | 95% interval | p | Holm p |",
            "| --- | --- | ---: | ---: | --- | ---: | ---: |"]
    for entry in answer["analyses"]:
        cells = [entry[k] for k in ("analysis_id", "method", "n", "estimate", "ci95", "p_value", "p_holm")]
        text.append("| "+" | ".join(map(show, cells))+" |")
    text.extend(["", "## Interpretation", "",
                 "Paired effects use after minus before for complete pairs. Reference means can use different denominators.",
                 "Group differences follow the declared level order. A correlation is an association, without causal attribution.",
                 "OLS intervals use HC3 standard errors. The primary slope is the first listed predictor.",
                 "The graphic shows each included outcome, paired difference or binary event against order or the first predictor.",
                 "Confidence limits and adjusted probabilities belong to the declared family and analysis population."])
    for entry in answer["analyses"]:
        text.extend(["", "### "+show(entry["analysis_id"]), "", "| Quantity | Value |", "| --- | ---: |"])
        def expand(prefix, value):
            if isinstance(value, dict):
                for k in sorted(value):
                    expand(prefix+" / "+k, value[k])
            elif isinstance(value, list) and any(isinstance(v, dict) for v in value):
                for i, v in enumerate(value, 1):
                    expand(prefix+" / "+str(i), v)
            else:
                text.append(f"| {show(prefix)} | {show(value)} |")
        for key in sorted(entry.keys()-{"members", "points", "cooks_d", "analysis_id", "type", "method"}):
            expand(key, entry[key])
    if "retained_duplicates" in answer:
        text.extend(["", "## Duplicate-retention sensitivity", "", "| Analysis | Retained n | Estimate | p |",
                     "| --- | ---: | ---: | ---: |"])
        for item in answer["retained_duplicates"]["analyses"]:
            text.append("| "+" | ".join(show(item[k]) for k in ("analysis_id", "n", "estimate", "p_value"))+" |")
    text.extend(["", "## Raw column review", "", "| Column | Role | Distinct values |", "| --- | --- | ---: |"])
    for name, info in sorted(frozen["columns"]["headings"].items()):
        text.append(f"| {show(name)} | {info['role']} | {info['distinct']} |")
    text.extend(["", "## Warnings", "", *["- " + show(v) for v in alerts or ["No advisory flags."]]])
    return ("\n".join(text)+"\n").encode()


def files(arm):
    return {"result.json", "reproduce.py", "exclusions.json", "members.csv", "columns.json",
            "queries.json", "analytic.csv", "missing.json", "duplicates.json", "mismatches.json", "outliers.json",
            "points.csv", "comparison.svg", "comparison.png", *names(arm)}


def names(arm):
    return ("findings.json", "design.json", "interpretation.md") if arm else ("estimates.json", "trace.json", "comparison.md")


def resolve(route, facts):
    if isinstance(route, list) and route:
        return [resolve(r, facts) for r in route]
    if isinstance(route, dict) and route:
        return {k: resolve(v, facts) for k, v in route.items()}
    check(isinstance(route, str) and route, "An evidence selector is required")
    keys = [p.replace("~1", "/").replace("~0", "~") for p in route[1:].split("/")] if route.startswith("/") else route.split(".")
    for k in keys:
        if isinstance(facts, list) and k.isdecimal():
            facts = facts[int(k)]
        else:
            check(isinstance(facts, dict) and k in facts, "Unknown evidence selector: "+route)
            facts = facts[k]
    return facts


def contract(case):
    spec = schema(case["output_contract"])
    if isinstance(spec, dict):
        for name in ("fields", "required_fields"):
            if set(spec) == {name}:
                spec = spec[name]
                break
    if isinstance(spec, list):
        names = [(s["name"], s) if isinstance(s, dict) else (s, {}) for s in spec]
        check(len(dict(names)) == len(names), "Repeated contract field")
        spec = dict(names)
    check(type(spec) is dict, "Malformed output contract")
    if "properties" in spec or "required" in spec:
        check(spec.get("type", "object") == "object", "Expected an object schema")
        spec = {**dict.fromkeys(spec.get("required", []), {}), **spec.get("properties", {})}
    return spec


def validate(value, spec):
    types = {"string": (str,), "number": (int, float), "integer": (int,), "object": (dict,),
             "array": (list,), "boolean": (bool,), "null": (type(None),)}
    if isinstance(spec, str):
        spec = {"type": spec} if spec in types else {}
    check(isinstance(spec, dict), "Invalid result descriptor")
    if "type" in spec:
        kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        check(all(k in types for k in kinds) and any(type(value) in types[k] for k in kinds), "Invalid result type")
        if value is None and "null" in kinds:
            check(spec.get("const") is None and None in spec.get("enum", [None]), "Unexpected null")
            return
    if "const" in spec:
        check(encoded(value) == encoded(spec["const"]), "Changed contract constant")
    if "enum" in spec:
        check(any(encoded(value) == encoded(v) for v in spec["enum"]), "Value outside enumeration")
    for key, compare in (("minimum", operator.ge), ("maximum", operator.le)):
        if key in spec:
            check(compare(value, spec[key]), "Result outside bounds")
    if "items" in spec:
        check(type(value) is list, "Array expected")
        for v in value:
            validate(v, spec["items"])
    if "properties" in spec or "required" in spec:
        check(type(value) is dict and set(spec.get("required", [])) <= value.keys(), "Missing nested field")
        props = spec.get("properties", {})
        if spec.get("additionalProperties") is False:
            check(value.keys() <= props.keys(), "Unknown nested field")
        for k in props.keys() & value.keys():
            validate(value[k], props[k])


def bindings(case, supplied, arm):
    result = dict(case.get("field_links" if arm else "cohort_bindings", {}))
    for name, route in supplied.items():
        check(name not in result, "Duplicate field mapping")
        result[name] = route
    for key, spec in contract(case).items():
        route = spec.get("selector", spec.get("path", spec.get("source"))) if isinstance(spec, dict) else spec
        if isinstance(route, str) and (route.startswith("/") or re.match(r"^(?:tests|analyses|results|columns)\.", route)):
            check(result.get(key, route) == route, "Conflicting selector")
            result[key] = route
    return result


def active(case):
    extra = {"analyses", "derive", "sql", "sql_queries", "exploratory", "auto_exploratory", "join",
             "duplicate_sensitivity", "source"}
    methods = {"paired_t", "wilcoxon", "pearson", "spearman", "welch_t", "student_t", "welch_anova",
               "chi_square", "mann_whitney", "hc3", "describe"}
    return bool(extra & case.keys() or case.get("mode") in ("auto", "exploratory") or any(
        isinstance(q, dict) and (q.get("method") in methods or "analysis_id" in q)
        for q in (case.get("hypotheses") or [])))


def arguments(options):
    result = []
    for key in sorted(options):
        value = options[key]
        for item in (value if isinstance(value, list) else [value]):
            if item is not None:
                result.extend(["--"+key.replace("_", "-"), str(item)])
    return result


def legacy_replay(case, record, arm):
    if arm:
        config = {}
        steps = [["inspect-cols", "--table", record["trial_table"]], ["run-tests"], ["make-report"]]
        if "hypotheses" not in case:
            config["protocol.json"] = record["hypotheses"]
            steps[1].extend(["--protocol", "@work/protocol.json"])
        for name, unit in sorted(record["measurement_units"].items()):
            if name not in case.get("measurement_units", {}):
                steps[-1].extend(["--unit", name+"="+unit])
        routes = {k: v for k, v in record["field_links"].items() if k not in case.get("field_links", {})}
        config["assignments.json"] = routes
        steps[-1].extend(["--links", "@work/assignments.json"])
        return launcher("infer.py", steps, config)
    options = dict(record["selection"])
    if not options.get("qc"):
        options.pop("accept", None)
    routes = {k: v for k, v in record["wiring"].items() if k not in case.get("cohort_bindings", {})}
    steps = [["scan"], ["join-clean", *arguments(options)], ["analyze"], ["plot"],
             ["deliver", "--bindings", "@work/assignments.json"]]
    return launcher("cohort.py", steps, {"assignments.json": routes}, preserve_order=True)


def artifacts(case, frozen, plans, bundle, options, links, arm, inbox):
    results, design, markdown = names(arm)
    alerts = notes(frozen, bundle, case)
    losses = omissions(frozen, bundle, arm)
    routes = bindings(case, links, arm)
    answers = {entry["analysis_id"]: entry for entry in bundle["analyses"]}
    facts = {"analyses": bundle["analyses"], "tests": answers, "results": answers, "columns": frozen["columns"],
             "report": markdown, "protocol": design, "results_file": results, "plot": "comparison.svg",
             "warnings": alerts, "exclusions": losses, "excluded": len(losses), "queries": frozen["queries"],
             "reproduce": "reproduce.py", "members_file": "members.csv", "png": "comparison.png",
             "cardinality": frozen["cardinality"], "joined_n": len(frozen["rows"]),
             "sensitivity": bundle.get("retained_duplicates"), "analysis_count": len(answers)}
    if len(answers) == 1:
        facts.update(next(iter(answers.values())))
    receipt = {"case_id": case["case_id"], "status": "completed",
               "provenance": design, "warnings": alerts, "all_present": False,
               "uncertainty": "See method-specific intervals and warnings. Eligibility is endpoint specific."}
    spec = contract(case)
    check(routes.keys() <= spec.keys()-receipt.keys(), "Unrequested or reserved result mapping")
    for key in spec:
        if key not in receipt:
            receipt[key] = resolve(routes.get(key, key), facts)
    history = {"case_id": case["case_id"], "source_hashes": frozen["sources"], "analyses": plans,
               "cardinality": frozen["cardinality"], "observation_keys": frozen["observation_keys"],
               "options": options, "links": links, "subject": frozen["subject"], "warnings": alerts}
    rows = frozen["rows"]
    columns = sorted(rows[0])
    output = {"analytic.csv": csv_bytes(columns, ([r[c] for c in columns] for r in rows)),
              "columns.json": encoded(frozen["columns"]), "queries.json": encoded(frozen["queries"]),
              "members.csv": csv_bytes(["analysis_id", "subject"],
                                       ((key, who) for key, item in answers.items() for who in item["members"])),
              "exclusions.json": encoded(losses), results: encoded(bundle), design: encoded(history),
              markdown: hydrate(report(bundle, frozen, alerts), case, {**facts, **receipt}, inbox), **chart(bundle)}
    output.update({name+".json": encoded(values) for name, values in frozen["ledger"].items()})
    settings = {"assignments.json": links}
    if arm:
        steps = [["inspect-cols", *arguments(options)], ["run-tests"], ["make-report", "--links", "@work/assignments.json"]]
        script = "infer.py"
    else:
        steps = [["scan"], ["join-clean", *arguments(options)], ["analyze"], ["plot"],
                 ["deliver", "--bindings", "@work/assignments.json"]]
        script = "cohort.py"
    output["reproduce.py"] = launcher(script, steps, settings)
    check(output.keys() == files(arm)-{"result.json"}, "Incomplete evidence bundle")
    return output, receipt


def finish_receipt(case, directory, expected, receipt):
    required = contract(case)
    receipt["all_present"] = required.keys() <= receipt.keys() and all(
        (directory/f).is_file() and (directory/f).stat().st_size > 0 for f in expected)
    check(receipt["all_present"], "Missing files or fields")
    for name, rule in required.items():
        validate(receipt[name], rule)
    return encoded(receipt)


def audit_plan(root, out, stage, arm, candidate=False):
    from _verify_analysis import verify
    from contextlib import nullcontext
    from _m3 import load_case, native as project_case
    case = project_case(load_case(root, read))
    check(out != root and root not in out.parents and out not in root.parents, "Disjoint audit paths required")
    check(root != stage and root not in stage.parents and stage not in root.parents, "Choose an independent work area")
    with nullcontext(out) if candidate else view(case, out, stage, files(arm)) as disk:
        result_name, protocol_name, _ = names(arm)
        protocol_record = read(disk/protocol_name)
        options, links = protocol_record["options"], protocol_record["links"]
        frozen = freeze(root, case, options)
        plans = protocol(case, frozen)
        complete = read(disk/result_name)
        primary, sensitivity = prepare(frozen, plans, arm)
        main = {k: v for k, v in complete.items() if k != "retained_duplicates"}
        verify(primary, plans, frozen["subject"], main)
        others = [p for p in plans if p.get("method") not in ("paired_t", "wilcoxon")]
        if sensitivity and others:
            verify(sensitivity, others, frozen["subject"], complete["retained_duplicates"])
        else:
            check("retained_duplicates" not in complete, "Unexpected sensitivity result")
        expected, receipt = artifacts(case, frozen, plans, complete, options, links, arm, root)
        verify_files(disk, expected)
        verify_files(disk, {"result.json": finish_receipt(case, disk, expected, receipt)})
        check(frozen["sources"] == seal(root), "Source changed during independent verification")


def run(opts, root, stage, out, case, arm, write):
    check(not (stage/"checkpoints").is_symlink(), "Refuse redirected checkpoints")
    order = ["inspect-cols", "run-tests", "make-report"] if arm else ["scan", "join-clean", "analyze", "plot", "deliver"]
    step = order.index(opts.action)
    state = stage/"analysis_state.json"
    if step == 0:
        state.unlink(missing_ok=True)
        info = {"sources": seal(root), "chain": [], "options": {}}
        if arm and opts.table:
            check(case.get("trial_table", opts.table) == opts.table, "Conflicting source selector")
            info["options"]["table"] = opts.table
    else:
        info = read(state)
        check(info["sources"] == seal(root) and len(info["chain"]) >= step, "Repeat the required stages")
        info["chain"] = info["chain"][:step]
        previous = None
        for action, stamp in zip(order, info["chain"]):
            check(re.fullmatch("[0-9a-f]{64}", stamp), "Bad snapshot identifier")
            path = stage/"checkpoints"/(stamp+".json")
            record = read(path)
            check(hashlib.sha256(path.read_bytes()).hexdigest() == stamp and record["step"] == action
                  and record["previous"] == previous, "Damaged analysis checkpoint")
            for file, digest in record["files"].items():
                check(Path(file).name == file and hashlib.sha256((stage/file).read_bytes()).hexdigest() == digest,
                      "Staged evidence changed. Repeat the affected stage.")
            previous = stamp
        write(state, encoded(info))
    outputs = {}
    if not arm and step == 0:
        outputs["intake_index.json"] = encoded({"sources": info["sources"]})
    elif opts.action in ("join-clean", "inspect-cols"):
        if not arm:
            options = {k: v for k, v in vars(opts).items()
                       if k not in ("inbox", "stage", "publish", "action") and v not in (None, [])}
            for key, value in options.items():
                check(case.get("join", {}).get(key, case.get(key, value)) == value, "Conflicting join option")
            info["options"] = options
        frozen = freeze(root, case, info["options"])
        outputs["source_rows.json"] = encoded(frozen)
        outputs["columns.json"] = encoded(frozen["columns"])
        outputs["queries.json"] = encoded(frozen["queries"])
        for k, v in frozen["ledger"].items():
            outputs[k+".json"] = encoded(v)
    else:
        frozen = read(stage/"source_rows.json")
        plans = protocol(case, frozen)
        result_name = names(arm)[0]
        if opts.action in ("run-tests", "analyze"):
            if arm:
                check(not opts.test and not opts.protocol, "Keep analyses in the selected study plan")
            bundle = fit(frozen, plans, arm)
            outputs[result_name] = encoded(bundle)
            outputs["exclusions.json"] = encoded(omissions(frozen, bundle, arm))
        elif opts.action == "plot":
            outputs = chart(read(stage/result_name))
        else:
            link_path = opts.links if arm else opts.bindings
            links = read(link_path) if link_path else {}
            check(isinstance(links, dict), "Expected a mapping")
            for token in (opts.link if arm else opts.bind) or []:
                key, equal, value = token.partition("=")
                check(equal and key not in links, "Repeated field assignment")
                links[key] = value
            expected, receipt = artifacts(case, frozen, plans, read(stage/result_name), info["options"], links, arm, root)
            with Scratch(dir=stage) as tmp:
                candidate = Path(tmp)
                for name, data in expected.items():
                    write(candidate/name, data)
                write(candidate/"result.json", finish_receipt(case, candidate, expected, receipt))
                audit_plan(root, candidate, stage, arm, True)
                install(candidate, out, stage, case, write)
            outputs = {"delivery_record.json": encoded(receipt)}
    for file, data in outputs.items():
        write(stage/file, data)
    snapshot = {"step": opts.action, "previous": info["chain"][-1] if info["chain"] else None,
                "files": {f: hashlib.sha256(b).hexdigest() for f, b in outputs.items()}, "sources": info["sources"]}
    data = encoded(snapshot)
    digest = hashlib.sha256(data).hexdigest()
    vault = stage/"checkpoints"
    check(not vault.is_symlink(), "Invalid checkpoint directory")
    vault.mkdir(exist_ok=True)
    path = vault/(digest+".json")
    check(not path.is_symlink(), "Invalid checkpoint file")
    if not path.exists():
        with path.open("xb") as handle:
            handle.write(data)
    check(path.read_bytes() == data, "Corrupt immutable snapshot")
    info["chain"].append(digest)
    write(state, encoded(info))
    print(opts.action + " verified")


if __name__ == "__main__":
    argparse.ArgumentParser(description="Evidence preparation for prespecified clinical studies.").print_help()

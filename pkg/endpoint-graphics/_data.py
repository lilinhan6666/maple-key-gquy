import sys; sys.dont_write_bytecode = True

"""Source inventory and production statistics. The auditor has a separate reader."""
import contextlib, csv, io, math, re, sqlite3, statistics
from itertools import chain
from datetime import datetime, timezone

from _record import ensure, t975

MISSING = ("", "NA", "N/A", "NAN", "NULL", "ND", "<LOD", "-999")
TEXT = (".csv", ".tsv")
DATABASE = (".sqlite", ".sqlite3", ".db")


def label(value, size, where):
    ensure(type(value) is str and value == value.strip() and 0 < len(value) <= size
           and value.isprintable(), f"Use a single clear {where} of at most {size} characters")
    return value


@contextlib.contextmanager
def database(path):
    for suffix in ("-wal", "-journal"):
        side = path.with_name(path.name + suffix)
        ensure(not side.exists() or not side.stat().st_size, "Use a checkpointed SQLite snapshot")
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        ensure(db.execute("PRAGMA query_only").fetchone() == (1,), "Read-only database mode unavailable")
        tables = [name for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name")
                  if not name.lower().startswith("sqlite_") and sql and re.match(r"^\s*CREATE\s+TABLE\b", sql, re.I)]
        yield db, tables


def records(path, table=None):
    """Yield the header followed by (source record number, values)."""
    if path.suffix.lower() in TEXT:
        ensure(table is None, "Delimited files do not take a table name")
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
        stream = io.StringIO(text, newline="")
        skipped = 0
        first = stream.readline()
        while first.lstrip().startswith("#"):
            skipped += 1
            first = stream.readline()
        choices = "\t,;" if path.suffix.lower() == ".tsv" else ",;\t"
        delimiter = max(choices, key=lambda d: len(next(csv.reader([first], delimiter=d))))
        reader = csv.reader(chain([first], stream), delimiter=delimiter, strict=True)
        header = next(reader, [])
        ensure(header and len(set(header)) == len(header) and all(c.strip() for c in header),
               "Ambiguous column names")
        yield header
        for row in reader:
            number = reader.line_num + skipped
            ensure(len(row) == len(header), f"Unexpected row width at line {number}")
            yield number, row
    else:
        ensure(path.suffix.lower() in DATABASE, "Use CSV, TSV or SQLite")
        with database(path) as (db, tables):
            ensure(table in tables, "Specify an ordinary source table")
            cursor = db.execute('SELECT * FROM "' + table.replace('"', '""') + '"')
            yield [item[0] for item in cursor.description]
            yield from enumerate(cursor, 1)


def date_value(value):
    match = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})([ T].+)?", str(value).strip())
    ensure(match, "Use numeric or date x, or provide an explicit x_order for a line")
    year, month, day, time = match.groups()
    stamp = datetime.fromisoformat(f"{year}-{int(month):02}-{int(day):02}" + (time or "").replace("Z", "+00:00"))
    if stamp.tzinfo:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    name = stamp.isoformat(sep=" ") if stamp.time() != datetime.min.time() else stamp.date().isoformat()
    return name, (stamp-datetime(1970, 1, 1)).total_seconds()/86400


def numeric(value, name):
    ensure(type(value) in (str, float, int), f"Missing or invalid {name} measurement")
    number = float(value)
    ensure(math.isfinite(number), f"Nonfinite {name} measurement")
    return number


def category(value):
    ensure(type(value) in (str, int, float) and (type(value) is not float or math.isfinite(value)),
           "Missing or invalid category")
    return label(str(value).strip(), 40, "category or series")


def token(value):
    return "NULL" if value is None else str(value)


def as_number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def missing_test(codes):
    ensure(isinstance(codes, (list, tuple)) and all(type(s) in (int, float, str) for s in codes),
           "Supply an array of missing codes")
    numbers = {as_number(s) for s in codes} - {None}
    ensure(0 not in numbers, "Zero is an observation, never a missing code")
    names = {str(s).strip().upper() for s in codes}
    return lambda value: token(value).strip().upper() in names or as_number(value) in numbers


def inventory_table(path, table):
    missing = missing_test(MISSING)
    with contextlib.closing(records(path, table)) as rows:
        header = next(rows)
        columns = [{} for _ in header]
        for _, row in rows:
            for freqs, value in zip(columns, row):
                key = token(value)
                freqs[key] = freqs.get(key, 0) + 1
    for name, freqs in zip(header, columns):
        codes = [k for k in freqs if missing(k)]
        valid = [k for k in freqs if not missing(k)]
        n = sum(freqs[k] for k in valid)
        zeros = sum(freqs[k] for k in valid if as_number(k) == 0)
        kind, examples = "categorical", ", ".join(k[:48] for k in valid[:3])
        if any(re.fullmatch(r"0\d+", k.strip()) for k in valid):
            kind = "leading_zero_code"
        elif valid and all(as_number(k) is not None and math.isfinite(float(k)) for k in valid):
            kind, examples = "numeric", f"{min(map(float, valid)):.8g} … {max(map(float, valid)):.8g}"
        elif valid:
            try:
                dates = [date_value(k) for k in valid]
            except ValueError:
                pass
            else:
                kind, examples = "date", min(dates)[0] + " … " + max(dates)[0]
        yield name, kind, n, sum(freqs[k] for k in codes), ", ".join(repr(k) for k in codes), zeros, len(valid), examples


def design(case):
    kind, error = case["kind"], case["error"]
    ensure(kind in ("bar", "line", "scatter", "box", "strip", "hist", "heatmap"), "Unsupported chart kind")
    ensure(error in ("none", "sd", "sem", "ci95", "ci95_t"), "Unsupported interval definition")
    ensure(kind in ("bar", "line") or error == "none", "Summary intervals require a bar or line")
    ensure("y_err" not in case or kind in ("bar", "line", "scatter") and error == "none",
           "Use y_err alone for supplied bar, line or scatter intervals")
    for key, width in (("title", 160), ("x_label", 96), ("y_label", 96)):
        label(case[key], width, key)
    ensure(case.get("missing_policy", "strict") in ("strict", "exclude"), "Invalid missing_policy")
    ensure(case.get("gap_policy", "connect") in ("connect", "break_missing", "break_shared_x"), "Invalid gap_policy")
    ensure(all(case.get(k, "linear") in ("linear", "log") for k in ("xscale", "yscale")), "Invalid scale")
    ensure("filter" not in case or "where" not in case, "Use filter or where once")
    where = case.get("filter", case.get("where", {}))
    ensure(type(where) is dict, "Use a filter object")
    ensure(all(not isinstance(r, dict) or set(r) in ({"eq"}, {"ne"}) for r in where.values()),
           "Filter supports eq and ne")
    wide = "y_cols" in case
    ys = case["y_cols"] if wide else [case["y"]]
    ensure(type(ys) is list and ys and (not wide or not {"group", "y_err"} & case.keys()),
           "Use y_cols as the group dimension without group or y_err")
    ensure(kind != "hist" or not wide and "group" not in case, "A histogram takes one measurement column")
    ensure(kind != "heatmap" or wide or "group" in case, "Set group to the heatmap row dimension")
    wanted = ([] if kind == "hist" else [case["x"]]) + ys + [case[k] for k in ("group", "y_err") if k in case]
    ensure(all(type(k) is str and k.strip() for k in wanted) and len(set(wanted)) == len(wanted),
           "Choose distinct named columns")
    return ys, where, set(wanted) | set(where)


def agrees(value, rule):
    op, target = next(iter(rule.items())) if isinstance(rule, dict) else ("eq", rule)
    same = value is target if value is None or target is None else str(value) == str(target)
    return same if op == "eq" else not same


def ordered(values, order):
    if order is None:
        return list(values)
    ensure(type(order) is list, "Use an array of ordered labels")
    result = [category(v) for v in order]
    ensure(len(result) == len(values) and set(result) == set(values), "Order must list each observed label once")
    return result


def estimate(case, group, x, rows):
    values = [row[0] for row in rows]
    n, method = len(rows), case["error"]
    point = dict(group=group, x=x, n=n, error=0.0, y=statistics.fmean(values))
    if case["kind"] == "box":
        values.sort()
        q1, mid, q3 = statistics.quantiles(values, n=4, method="inclusive") if n > 1 else values*3
        fence = 1.5*(q3-q1)
        inside = [v for v in values if q1-fence <= v <= q3+fence]
        point.update(y=mid, q1=q1, q3=q3, low=inside[0], high=inside[-1], values=values,
                     outliers=[v for v in values if v < inside[0] or v > inside[-1]])
    if "y_err" in case:
        ensure(n == 1, "Precomputed error columns require a single estimate per cell")
        point["error"] = rows[0][1]
    elif method != "none":
        ensure(n >= 2, f'Each requested interval needs at least two observations (group={group!r}, x={x!r}, '
               'n=1). Use error="none" or kind="strip" with no error bars.')
        spread = statistics.stdev(values) / (1 if method == "sd" else math.sqrt(n))
        factor = t975(n-1) if method == "ci95_t" else (1.96 if method == "ci95" else 1)
        point["error"] = spread * factor
    ensure(all(math.isfinite(point["y"]+sign*point["error"]) for sign in (-1, 1)), "Unrepresentable interval")
    ensure(case.get("yscale") != "log" or point["y"] > point["error"], "Log y requires positive interval bounds")
    return point


def histogram(values, bins):
    ensure(type(bins) is int and 1 <= bins <= 200, "Choose 1 to 200 equal bins")
    lo, hi = min(values), max(values)
    if lo == hi:
        lo, hi = lo-0.5, hi+0.5
    step = (hi-lo)/bins
    ensure(math.isfinite(step) and step > 0, "Rescale histogram measurements")
    counts = [0]*bins
    for v in values:
        counts[min(int((v-lo)/step), bins-1)] += 1
    points = []
    for i, count in enumerate(counts):
        left, right = lo+i*step, lo+(i+1)*step if i+1 < bins else hi
        points.append(dict(group="", x=str((left+right)/2), y=float(count), n=count, error=0.0, left=left, right=right))
    return points


def summarize(path, case):
    ys, where, wanted = design(case)
    kind, wide = case["kind"], "y_cols" in case
    exclude = case.get("missing_policy") == "exclude"
    missing = missing_test(case.get("missing_tokens", MISSING))
    policy = case.get("gap_policy", "break_missing" if exclude else "connect")
    roles = [k for k in ("x", "group", "y_err") if k in case] if exclude and kind != "hist" else ()
    x_type = "category" if kind in ("bar", "strip", "box", "heatmap") or "x_order" in case else None
    data, xv, included, excluded = {}, {}, [], []
    raw = kept = zeros = 0
    with contextlib.closing(records(path, case.get("table"))) as rows:
        header = next(rows)
        ensure(wanted <= set(header), "Missing source columns: " + ", ".join(sorted(wanted-set(header))))
        for number, row in rows:
            raw += 1
            record = dict(zip(header, row))
            if not all(agrees(record[key], rule) for key, rule in where.items()):
                continue
            kept += 1
            if bad := next((k for k in roles if missing(record[case[k]])), None):
                excluded.append(dict(row=number, column=case[bad], token=token(record[case[bad]]),
                                     reason="missing_error" if bad == "y_err" else "missing_axis_or_group"))
                continue
            if kind == "hist":
                x, x_type = "", "numeric"
            else:
                value = record[case["x"]]
                if x_type == "category":
                    x = category(value)
                    xv.setdefault(x, float(len(xv)))
                elif x_type == "date" or x_type is None and as_number(value) is None:
                    x, xv_day = date_value(value)
                    x_type, xv[x] = "date", xv_day
                else:
                    v = numeric(value, "x")
                    ensure(case.get("xscale") != "log" or v > 0, "Log x requires positive measurements")
                    x_type, x = "numeric", str(v or 0.0)
                    xv[x] = v
            for col in ys:
                group = category(col) if wide else category(record[case["group"]]) if "group" in case else ""
                cell = data.setdefault(group, {}).setdefault(x, [])
                value = record[col]
                if exclude and missing(value):
                    excluded.append(dict(row=number, column=col, group=group, x=x, token=token(value),
                                         reason="sampled_missing"))
                    continue
                y = numeric(value, col)
                ensure(case.get("yscale") != "log" or y > 0, "Log y requires positive measurements")
                err = numeric(record[case["y_err"]], "y_err") if "y_err" in case else 0.0
                ensure(err >= 0, "Negative y_err")
                cell.append((y, err))
                zeros += int(y == 0)
                included.append(dict(row=number, column=col) if wide else number)
    ensure(included, "No valid observations after filtering and missing-value checks")
    groups = ordered(data, case.get("group_order"))
    ensure(len(groups) <= 12, "At most 12 groups")
    if x_type == "category":
        xs = ordered(xv, case.get("x_order"))
        ensure(len(xs) <= 12, "At most 12 categories")
        xv = {x: float(i) for i, x in enumerate(xs)}
    else:
        xs = sorted(xv, key=xv.get)
    points, gaps, absent, sampled = [], [], [], []
    if kind == "hist":
        points = histogram([y for y, _ in data[""][""]], case.get("bins", math.ceil(math.sqrt(len(included)))))
        xs = [p["x"] for p in points]
        xv = {x: float(x) for x in xs}
    else:
        for group in groups:
            cells = data[group]
            for x in xs:
                if not cells.get(x):
                    mark = dict(group=group, x=x)
                    (sampled if x in cells else absent).append(mark)
                    if kind == "line" and (policy == "break_shared_x" or policy == "break_missing" and x in cells):
                        gaps.append(mark)
                elif kind in ("scatter", "strip"):
                    points.extend(dict(group=group, x=x, n=1, y=y, error=e) for y, e in cells[x])
                else:
                    points.append(estimate(case, group, x, cells[x]))
            ensure(kind != "line" or sum(map(bool, cells.values())) >= 2, "Each line needs at least two observed x positions")
    return dict(kind=kind, error=case["error"], n=len(included), points=points, groups=groups, xs=xs,
                x_type=x_type, x_values=xv, gaps=gaps, absent=absent, sampled_missing=sampled, raw_rows=raw,
                filtered_rows=kept, filtered_out=raw-kept, filter=where, measured_zero_count=zeros,
                included_rows=included, excluded=excluded)

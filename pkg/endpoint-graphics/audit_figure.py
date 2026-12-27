import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import csv
import hashlib
import io
from collections import Counter
from datetime import datetime, timezone
from itertools import chain
import json
import math
import re
import sqlite3
import stat
import statistics
import struct
import zlib
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET


SVG = "{http://www.w3.org/2000/svg}"


def read_text_input(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def identical(actual, expected, where):
    require(type(actual) is type(expected), f"Wrong value type at {where}")
    if type(expected) is dict:
        require(actual.keys() == expected.keys(), f"Missing or extra field at {where}")
        for key in expected:
            identical(actual[key], expected[key], f"{where}.{key}")
    elif type(expected) is list:
        require(len(actual) == len(expected), f"Length mismatch at {where}")
        for i, item in enumerate(expected):
            identical(actual[i], item, f"{where}[{i}]")
    else:
        require(actual == expected, f"Value mismatch at {where}")


def object_fields(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "Duplicate JSON field")
    return fields


def nonfinite(value):
    raise ValueError("Invalid JSON constant")


def read_json(file):
    return json.loads(read_text_input(file), object_pairs_hook=object_fields,
                      parse_constant=nonfinite, parse_float=Decimal)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_inventory(root):
    pending, hashes = [root], {}
    while pending:
        path = pending.pop()
        info = path.lstat()
        require(not (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024),
                "Links are forbidden in the audit tree")
        if stat.S_ISDIR(info.st_mode):
            pending.extend(path.iterdir())
            continue
        require(stat.S_ISREG(info.st_mode), "Unsupported special file")
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(524288), b""):
                hasher.update(block)
        hashes[path.relative_to(root).as_posix()] = hasher.hexdigest()
    return hashes


def result_fields(spec):
    from _m3 import FILE_KEYS, RESULT_KEYS

    def fields(section):
        if isinstance(section, dict):
            return section
        require(isinstance(section, list), "Invalid field descriptor")
        return object_fields([(s.get("name", s.get("key")), s) if isinstance(s, dict) else (s, {}) for s in section])

    if isinstance(spec, list):
        items = fields(spec)
    else:
        require(isinstance(spec, dict), "Invalid field descriptor")
        rest = spec.copy()
        children = [rest.pop(k) for k in RESULT_KEYS if k in rest]
        for key in (*FILE_KEYS, "allowed_files", "additionalProperties"):
            rest.pop(key, None)
        extra = fields(rest.pop("required_fields", {}))
        names = rest.get("required", [])
        if "properties" in rest or "required" in rest:
            items = rest.get("properties", {})
            require(rest.get("type", "object") == "object" and isinstance(items, dict) and
                    isinstance(names, list) and len(set(names)) == len(names), "Malformed result schema")
        else:
            named = fields(rest.pop("fields", {}))
            items = object_fields([*named.items(), *rest.items()])
        for child in children:
            items = object_fields([*items.items(), *result_fields(child).items()])
        items = {**dict.fromkeys(names, {}), **extra, **items}
    require(all(type(name) is str and name.strip() for name in items), "Blank contract field")
    return items


def validate_value(data, spec):
    types = {"string": (str,), "number": (int, Decimal), "integer": (int,), "array": (list,),
             "object": (dict,), "boolean": (bool,), "null": (type(None),)}
    if isinstance(spec, str):
        spec = {"type": spec} if spec in types else {}
    require(isinstance(spec, dict), "Malformed output descriptor")
    if "type" in spec:
        options = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        types.update(path=(str,), file=(str,))
        require(all(t in types for t in options) and any(type(data) in types[t] for t in options),
                "Result type mismatch")
    if "const" in spec:
        identical(data, spec["const"], "constant result field")
    if "enum" in spec:
        require(any(type(v) is type(data) and v == data for v in spec["enum"]), "Value outside enumeration")
    if type(data) in (int, Decimal):
        require(spec.get("minimum", data) <= data <= spec.get("maximum", data), "Result outside requested limits")
    if isinstance(data, str) and "pattern" in spec:
        require(re.search(spec["pattern"], data), "String does not match result pattern")
    if "items" in spec:
        require(isinstance(data, list), "Expected array data")
        for child in data:
            validate_value(child, spec["items"])
    if set(spec) & {"properties", "required", "additionalProperties"}:
        members = spec.get("properties", {})
        required = spec.get("required", [])
        require(isinstance(members, dict) and isinstance(required, list) and
                isinstance(data, dict) and set(required) <= set(data), "Invalid nested output")
        if spec.get("additionalProperties") is False:
            require(set(data) <= set(members), "Unexpected nested output")
        for name in members.keys() & data.keys():
            validate_value(data[name], members[name])


def dereference(mapping, facts):
    require(mapping, "Empty binding")
    if isinstance(mapping, list):
        return [dereference(item, facts) for item in mapping]
    if isinstance(mapping, dict):
        return {name: dereference(item, facts) for name, item in mapping.items()}
    require(isinstance(mapping, str), "Binding must refer to a named evidence field")
    if mapping.startswith("/"):
        require(not re.search(r"~(?![01])", mapping), "Malformed pointer escape")
        pieces = [s.replace("~1", "/").replace("~0", "~") for s in mapping[1:].split("/")]
    else:
        pieces = mapping.split(".")
    for key in pieces:
        if type(facts) is list:
            require(re.fullmatch(r"0|[1-9][0-9]*", key), "Expected an evidence index")
            facts = facts[int(key)]
        else:
            require(isinstance(facts, dict) and key in facts, "Unknown evidence reference")
            facts = facts[key]
    return facts


def verify_result(case, facts, links, result):
    schema = result_fields(case.get("_contract", case.get("output_contract", {})))
    if "_contract" in case:
        schema = {k: schema[k] for k in case["output_contract"]}
    constant = {"case_id": case["case_id"], "status": "completed"}
    constant.update(all_present=all(key in result and result[key] is not None for key in schema),
                 provenance=facts["index"],
                  uncertainty='N counts observations. Interval estimates assume independent rows within each plotted group.')
    require(constant["all_present"], "Incomplete result binding")
    require(type(links) is dict and set(links) == set(schema)-set(constant), "Incomplete field bindings")
    for field, rule in case.get("figure_links", {}).items():
        identical(links[field], rule, "case field binding")
    expected = {name: dereference(rule, facts) for name, rule in links.items()}
    identical(result, {**constant, **expected}, "result.json")
    for field, definition in schema.items():
        if isinstance(definition, dict) and isinstance(definition.get("required"), bool):
            definition = {k: v for k, v in definition.items() if k != "required"}
        validate_value(result[field], definition)


def line(value, limit, field):
    require(isinstance(value, str) and value.strip() == value and 0 < len(value) <= limit
            and all(c.isprintable() for c in value), f"Invalid {field}")
    return value


def quoted(identifier):
    require(type(identifier) is str and identifier and "\0" not in identifier, "Invalid SQL identifier")
    return '"' + identifier.replace('"', '""') + '"'


def measurements(case, file, names):
    """Read only the declared source. Yield physical CSV line or SQLite row ordinal."""
    if file.suffix.lower() in (".csv", ".tsv"):
        require("table" not in case, "Delimited input does not take a table name")
        try:
            text = read_text_input(file)
        except UnicodeDecodeError:
            text = file.read_bytes().decode("gb18030")
        stream = io.StringIO(text, newline="")
        comments = 0
        header = stream.readline()
        while header.lstrip().startswith("#"):
            comments += 1
            header = stream.readline()
        choices = "\t,;" if file.suffix.lower() == ".tsv" else ",;\t"
        delimiter = max(choices, key=lambda sep: len(next(csv.reader([header], delimiter=sep))))
        reader = csv.reader(chain([header], stream), delimiter=delimiter, strict=True)
        fields = next(reader, [])
        require(all(key.strip() for key in fields) and len(fields) == len(set(fields))
                and set(names) <= set(fields), "Missing or duplicated delimited fields")
        for row in reader:
            require(len(row) == len(fields), "Malformed measurement row")
            yield comments + reader.line_num, dict(zip(fields, row))
        return
    require(file.suffix.lower() in (".sqlite", ".sqlite3", ".db"), "Unsupported input format")
    table = case["table"]
    for suffix in ("-journal", "-wal"):
        sidecar = Path(str(file)+suffix)
        require(not sidecar.exists() or sidecar.stat().st_size == 0, "Database needs a checkpointed snapshot")
    with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        require(db.execute("PRAGMA query_only").fetchone() == (1,), "Could not enforce read-only SQL")
        db.execute("PRAGMA trusted_schema=OFF")
        require(not table.lower().startswith("sqlite_"), "System table unavailable")
        entry = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        require(entry and re.match(r"^\s*CREATE\s+TABLE\b", entry[0], re.I), "Select an ordinary SQLite table")
        rows = db.execute("SELECT * FROM " + quoted(table))
        columns = [field[0] for field in rows.description]
        require(set(names) <= set(columns), "Unknown SQLite field")
        for number, row in enumerate(rows, 1):
            yield number, dict(zip(columns, row))


def observed(value):
    require(type(value) in (str, int, float, Decimal), "Expected an observed numerical value")
    number = float(value)
    require(math.isfinite(number), "Invalid source measurement")
    return number


def category(value):
    require(type(value) in (str, int, float, Decimal), "Missing category or group")
    require(type(value) is not float or math.isfinite(value), "Nonfinite category")
    return line(str(value).strip(), 40, "category or series label")


def abscissa(value, categorical=False):
    if categorical:
        return category(value), "category", None
    match = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})([ T].*)?", str(value).strip())
    if not match:
        x = observed(value)
        return str(x or 0.0), "numeric", x
    year, month, day, clock = match.groups()
    date = datetime(int(year), int(month), int(day)).date()
    stamp = datetime.fromisoformat(str(date)+(clock or "").replace("Z", "+00:00"))
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    name = stamp.isoformat(sep=" ") if stamp.time() != datetime.min.time() else str(stamp.date())
    return name, "date", (stamp-datetime(1970, 1, 1)).total_seconds()/86400


def matches(row, conditions):
    for name, rule in conditions.items():
        rule = rule if isinstance(rule, dict) else {"eq": rule}
        require(set(rule) in ({"eq"}, {"ne"}), "Expected one eq/ne condition")
        op, target = next(iter(rule.items()))
        value = row[name]
        same = value is target if value is None or target is None else str(value) == str(target)
        if same != (op == "eq"):
            return False
    return True


def numeric_code(token):
    try:
        result = float(token)
        return result if math.isfinite(result) else None
    except ValueError:
        return None


def t_critical(df):
    # Independently verify the quantile with the integral of cos(theta) ** (df-1).
    from _record import t975
    critical = t975(df)
    angle = math.atan(critical/math.sqrt(df))
    sine, cosine = math.sin(angle), math.cos(angle)
    part, whole = (angle, math.pi/2) if df % 2 else (sine, 1.0)
    for power in range(2 if df % 2 else 3, df, 2):
        part = (sine * cosine**(power-1) + (power-1)*part)/power
        whole *= (power-1)/power
    require(abs(part/whole - 0.95) < 1e-8, "Invalid Student-t critical value")
    return critical


def cell_points(case, group, x, pairs):
    values = [pair[0] for pair in pairs]
    n, method, kind = len(values), case["error"], case["kind"]
    base = dict(x=x, group=group, n=n, error=0.0)
    if kind in ("scatter", "strip"):
        return [dict(base, y=value, n=1, error=err) for value, err in pairs]
    if kind == "box":
        ordered = sorted(values)
        q1, median, q3 = statistics.quantiles(ordered, n=4, method="inclusive") if n > 1 else ordered*3
        span = 1.5*(q3-q1)
        inliers = [y for y in ordered if q1-span <= y <= q3+span]
        return [dict(base, y=median, q1=q1, q3=q3, low=inliers[0], high=inliers[-1], values=ordered,
                     outliers=[y for y in ordered if y < inliers[0] or y > inliers[-1]])]
    if case.get("y_err"):
        require(n == 1 and pairs[0][1] >= 0, "Expected one nonnegative precomputed interval per cell")
        base["error"] = pairs[0][1]
    elif method != "none":
        require(n > 1, f'An error estimate requires repeated observations (group={group!r}, x={x!r}, '
                'n=1). Use error="none" or kind="strip" with no error bars.')
        half = statistics.stdev(values)
        if method != "sd":
            half /= math.sqrt(n)
        if method in ("ci95", "ci95_t"):
            half *= 1.96 if method == "ci95" else t_critical(n-1)
        base["error"] = half
    return [dict(base, y=statistics.fmean(values))]


def histogram(values, count):
    require(type(count) is int and 1 <= count <= 200, "Invalid bin count")
    low, high = min(values), max(values)
    if low == high:
        low, high = low-0.5, high+0.5
    step = (high-low)/count
    require(step > 0 and math.isfinite(step), "Invalid bin width")
    counts = Counter(min(int((v-low)/step), count-1) for v in values)
    for i in range(count):
        a, b = low+i*step, low+(i+1)*step if i+1 < count else high
        yield dict(x=str((a+b)/2), group="", n=counts[i], y=float(counts[i]), error=0.0, left=a, right=b)


def reconstruct(case, file):
    kind, method = case["kind"], case["error"]
    require(kind in ("line", "bar", "scatter", "strip", "box", "hist", "heatmap")
            and method in ("none", "sd", "sem", "ci95", "ci95_t"), "Unsupported chart or uncertainty")
    wide, hist = "y_cols" in case, kind == "hist"
    columns = case["y_cols"] if wide else [case["y"]]
    require(isinstance(columns, list) and columns and not (wide and ("group" in case or "y_err" in case)),
            "Invalid wide measurement selection")
    require(not hist or not (wide or "group" in case), "Histograms require one response column")
    require((kind in ("line", "bar") and not case.get("y_err")) or method == "none",
            "Incompatible uncertainty and chart")
    require(kind != "heatmap" or wide or "group" in case, "Heatmaps need a row dimension")
    require("y_err" not in case or kind in ("bar", "line", "scatter"), "Invalid supplied error column")
    require("where" not in case or "filter" not in case, "Conflicting filter rules")
    require(all(case.get(axis+"scale", "linear") in ("linear", "log") for axis in "xy"), "Invalid scale")
    metadata = ([] if hist else [case["x"]]) + [case[k] for k in ("group", "y_err") if k in case]
    names = columns + metadata
    require(len(set(names)) == len(names) and all(type(k) is str and k.strip() for k in names),
            "Expected distinct source columns")
    conditions = case.get("filter", case.get("where", {}))
    require(type(conditions) is dict, "Invalid row filter")
    policy = case.get("missing_policy", "strict")
    gaps = case.get("gap_policy", "break_missing" if policy == "exclude" else "connect")
    require(policy in ("exclude", "strict") and gaps in ("break_missing", "break_shared_x", "connect"),
            "Invalid missing-value policy")
    codes = case.get("missing_tokens", ["", "NA", "N/A", "NAN", "NULL", "ND", "<LOD", "-999"])
    require(isinstance(codes, list) and all(type(v) in (str, int, float, Decimal) for v in codes),
            "Expected a list of missing codes")
    tokens = {str(code).strip().upper() for code in codes}
    numbers = {numeric_code(token) for token in tokens} - {None}
    require(0 not in numbers, "Measured zero cannot be declared missing")

    def marker(value):
        text = "NULL" if value is None else str(value)
        if policy == "exclude" and (text.strip().upper() in tokens or numeric_code(text) in numbers):
            return text

    data, axes, groups, x_type = {}, {}, {}, None
    raw = kept = zeros = 0
    included, excluded = [], []
    ordered = "x_order" in case or kind not in ("scatter", "line")
    for row_number, row in measurements(case, file, names + list(conditions)):
        raw += 1
        if not matches(row, conditions):
            continue
        kept += 1
        if bad := next((col for col in metadata if marker(row[col]) is not None), None):
            excluded.append(dict(row=row_number, column=bad, token=marker(row[bad]),
                                 reason="missing_error" if bad == case.get("y_err") else "missing_axis_or_group"))
            continue
        x, xtype, value = ("", "numeric", None) if hist else abscissa(row[case["x"]], ordered)
        require(not x_type or x_type == xtype, "Mixed numeric and date values")
        x_type, axes[x] = xtype, value
        for name in columns:
            group = category(name) if wide else category(row[case["group"]]) if "group" in case else ""
            groups[group] = None
            cell = data.setdefault((group, x), [])
            if (token := marker(row[name])) is not None:
                excluded.append(dict(row=row_number, column=name, group=group, x=x, token=token,
                                     reason="sampled_missing"))
                continue
            y = observed(row[name])
            error = observed(row[case["y_err"]]) if "y_err" in case else 0.0
            require(error >= 0, "Negative supplied interval")
            require(case.get("yscale") != "log" or y > 0, "A logarithmic y axis requires positive observations")
            cell.append((y, error))
            zeros += y == 0
            included.append(dict(row=row_number, column=name) if wide else row_number)
    require(included and len(groups) <= 12, "No usable groups or too many series")
    ordered_groups = [category(g) for g in case["group_order"]] if "group_order" in case else list(groups)
    require(Counter(ordered_groups) == Counter(list(groups)), "Inconsistent group order")
    if x_type == "category":
        xs = [category(x) for x in case.get("x_order", axes)]
        require(Counter(xs) == Counter(list(axes)) and len(xs) <= 12, "Inconsistent category order")
        axes = {x: float(i) for i, x in enumerate(xs)}
    else:
        xs = sorted(axes, key=axes.get)
    missing, absent, breaks, points = [], [], [], []
    if hist:
        values = [y for y, _ in data["", ""]]
        points = list(histogram(values, case.get("bins", math.ceil(math.sqrt(len(values))))))
        xs = [p["x"] for p in points]
        axes = {x: float(x) for x in xs}
    else:
        for group in ordered_groups:
            start = len(points)
            for x in xs:
                key = (group, x)
                if data.get(key):
                    points.extend(cell_points(case, group, x, data[key]))
                    continue
                slot = dict(group=group, x=x)
                (missing if key in data else absent).append(slot)
                if kind == "line" and (gaps == "break_shared_x" or gaps == "break_missing" and key in data):
                    breaks.append(slot)
            require(kind != "line" or len(points)-start >= 2, "A trend needs multiple valid x levels")
    return dict(kind=kind, error=method, n=len(included), points=points, groups=ordered_groups,
                xs=xs, x_type=x_type, x_values=axes, gaps=breaks, absent=absent, sampled_missing=missing,
                raw_rows=raw, filtered_rows=kept, filtered_out=raw-kept, filter=conditions,
                measured_zero_count=zeros, included_rows=included, excluded=excluded)


def caption(case, summary):
    from _record import caption_text
    return caption_text(case, summary).encode("utf-8")


def png_pixels(blob, width, height, dpi):
    density = []
    require(blob[:8] == b"\x89PNG\r\n\x1a\n", "Expected PNG preview")
    data = bytearray()
    position, channels, ended = 8, 0, False
    while position < len(blob):
        count, tag = struct.unpack_from(">I4s", blob, position)
        end = position+8+count
        require(zlib.crc32(blob[position+4:end]) == struct.unpack_from(">I", blob, end)[0],
                "PNG checksum mismatch")
        payload = blob[position+8:end]
        if tag == b"IHDR":
            w, h, depth, model, method, mode, interlace = struct.unpack(">IIBBBBB", payload)
            require(position == 8 and (w, h) == (width, height) and depth == 8 and model in (2, 6)
                    and method == mode == interlace == 0, "PNG size or encoding mismatch")
            channels = 4 if model == 6 else 3
        elif tag == b"pHYs":
            require(not data, "Resolution must precede pixel data")
            density.append(struct.unpack(">IIB", payload))
        elif tag == b"IDAT":
            require(channels, "Missing PNG header")
            data.extend(payload)
        elif tag == b"IEND":
            require(not payload and end+4 == len(blob), "Bad PNG trailer")
            ended = True
            break
        else:
            require(tag[:1].islower() and tag not in (b"acTL", b"tRNS"), "Unsupported PNG chunk")
        position = end+4
    require(data and ended, "Incomplete PNG file")
    if dpi is not None:
        ppm = math.ceil(dpi/0.0254)
        require(density == [(ppm, ppm, 1)], "PNG has the wrong physical resolution")
    row_length = 1+width*channels
    limit = height*row_length
    reader = zlib.decompressobj()
    raw = reader.decompress(data, limit+1)
    require(len(raw) == limit and reader.eof and not reader.unused_data, "Broken PNG pixel stream")
    # A flat image has a predictable residual sequence under all five PNG filters.
    # Compare each row with that sequence without allocating a second full raster.
    value = raw[1:1+channels]
    zero = bytes(channels)
    mixed, visible = False, channels == 3
    for y in range(height):
        offset = y*row_length
        method = raw[offset]
        row = raw[offset+1:offset+row_length]
        require(method <= 4, "Invalid PNG filter")
        if not visible:
            visible = bool(row[3::4].strip(b"\x00"))
        if not mixed:
            up = value if y else zero
            if method == 0:
                first = later = value
            elif method == 1:
                first, later = value, zero
            elif method == 2:
                first = later = zero if y else value
            elif method == 3:
                first = bytes(a-b//2 for a, b in zip(value, up))
                later = bytes(a-(a+b)//2 for a, b in zip(value, up))
            else:
                first, later = (zero if y else value), zero
            mixed = row != first+later*(width-1)
    require(mixed and visible, "PNG contains no visible variation")
    return digest(data)


def pdf_api():
    with contextlib.redirect_stdout(sys.stderr):
        for name in ("pymupdf", "fitz"):
            with contextlib.suppress(ImportError):
                return __import__(name)


def check_border(image):
    w, h = image.width, image.height
    require(image.n == 3 and not image.is_unicolor, "Empty print rendering")
    raw = image.samples
    stride = w*3
    require(all(v >= 248 for v in raw[:stride]+raw[-stride:]) and
            all(min(raw[i:i+3]+raw[i+stride-3:i+stride]) >= 248 for i in range(0, len(raw), stride)),
            "Ink touches the print boundary")


def check_pdf(blob, svg):
    require(blob.startswith(b"%PDF-") and blob.rstrip().endswith(b"%%EOF") and
            b"/Type/Page" in blob and b"/Subtype/Image" not in blob, "Invalid vector PDF structure")
    cjk = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uac00-\ud7af]")
    if cjk.search(svg.decode("utf-8")):
        print("Advisory: verify CJK glyphs at print size. Font fallback varies by renderer and host.",
              file=sys.stderr)
    pdf = pdf_api()
    if pdf is None:
        return
    with pdf.open(stream=blob, filetype="pdf") as document, pdf.open(stream=svg, filetype="svg") as source:
        require(len(document) == 1 and not document.needs_pass, "Expected a single unlocked PDF page")
        page = document[0]
        require(page.rect == source[0].rect and bool(page.get_drawings()) and not page.get_images(),
                "The PDF lacks the original vector drawing")
        proof = page.get_pixmap(alpha=False)
        check_border(proof)
        with pdf.open(stream=source.convert_to_pdf(), filetype="pdf") as reference:
            require(reference[0].get_pixmap(alpha=False).samples == proof.samples,
                    "The PDF does not render the audited vector data")
        visible = "".join(page.get_text().split())
        missing_glyphs = False
        for text in ET.fromstring(svg).iter(SVG+"text"):
            if "".join(text.text.split()) not in visible:
                require(cjk.search(text.text), "The print rendering lost a text label")
                missing_glyphs = True
        if missing_glyphs:
            print("Warning: CJK extraction incomplete. Check installed fonts and exported labels.", file=sys.stderr)
        boxes = []
        for block in page.get_text("dict")["blocks"]:
            for line_info in block.get("lines", []):
                rect = pdf.Rect(line_info["bbox"])
                require(page.rect.contains(rect), "A text line crosses the page boundary")
                # Font boxes include leading. Allow extra slack only for well-separated parallel baselines.
                axis = int(abs(line_info["dir"][0]) > .5)
                origin = line_info["spans"][0]["origin"][axis]
                size = max(span["size"] for span in line_info["spans"])
                for prev, other, at, em in boxes:
                    leading = axis == other and abs(origin-at) >= 1.1*max(size, em)
                    require((rect & prev).get_area() <= (.32 if leading else .2)*min(rect.get_area(), prev.get_area()),
                            "Rendered scientific labels overlap")
                boxes.append((rect, axis, origin, size))


def check_raster(png, svg, dpi, renderer):
    width, height = dpi*8, math.ceil(dpi*16/3)
    pixels = png_pixels(png, width, height, dpi)
    pdf = pdf_api()
    if pdf is not None:
        pixels_out = pdf.Pixmap(png)
        check_border(pdf.Pixmap(pixels_out, 0) if pixels_out.alpha else pixels_out)
    if renderer == "pymupdf":
        if pdf is None:
            return False
        with pdf.open(stream=svg, filetype="svg") as page:
            comparison = page[0].get_pixmap(matrix=pdf.Matrix(width/1200, height/800), alpha=False)
            require(comparison.samples == pixels_out.samples, "Incorrect fallback raster")
        return True
    require(renderer == "resvg", "Unrecognized rasterization engine")
    try:
        import resvg_py
    except ImportError:
        return False
    comparison = resvg_py.svg_to_bytes(svg_string=svg.decode("utf-8"), width=width, height=height)
    require(png_pixels(comparison, width, height, None) == pixels, "PNG differs from the SVG rasterization")
    return True


def extent(low, high, padding, bar=False):
    if bar:
        low, high = min(0.0, low), max(0.0, high)
    if low == high:
        return (0.0, 1.0) if bar else (low-1.0, high+1.0)
    allowance = padding * (high-low)
    return (low if bar and low == 0 else low-allowance,
            high if bar and high == 0 else high+allowance)


def coordinate(node, **targets):
    for key, value in targets.items():
        require(math.isclose(float(node.attrib[key]), value, rel_tol=0, abs_tol=0.000006),
                f"Plotted coordinate {key} does not match the measurements")


def segment(node, x1, y1, x2, y2):
    require(node.tag == SVG+"line" and 1 <= float(node.attrib["stroke-width"]) <= 4, "Expected visible line")
    coordinate(node, x1=x1, y1=y1, x2=x2, y2=y2)


def vertex(x, y, target):
    require(all(abs(float(value)-expected) < 0.000006 for value, expected in zip((x, y), target)),
            "Point plotted at the wrong position")


def marker(node, x, y):
    transform = re.fullmatch(r"translate\((\S+) (\S+)\)(?: scale\(\S+\))?", node.attrib["transform"])
    require(node.tag == SVG+"path" and transform, "Missing point or invalid transform")
    vertex(*transform.groups(), (x, y))


def expectations(case, summary):
    """Apply a task contract to the reconstruction, never to self-reported manifest totals."""
    rules = case.get("expectations", {})
    supported = {"expected_source", "expected_table", "expected_columns", "expected_groups", "expected_error",
                 "min_valid_n", "exact_valid_n", "preserve_measured_zero", "require_gap_breaks", "require_zero_baseline"}
    require(type(rules) is dict and set(rules) <= supported, "Unknown or malformed expectations")
    for name, value in rules.items():
        if name in ("min_valid_n", "exact_valid_n"):
            require(type(value) is int and value >= 0 and
                    (summary["n"] == value if name == "exact_valid_n" else summary["n"] >= value),
                    f"Expectation failed: {name}")
            continue
        if name.startswith(("preserve_", "require_")):
            require(type(value) is bool or name == "require_gap_breaks" and type(value) is list,
                    f"Expected a boolean for {name} or a list of gap coordinates for require_gap_breaks")
        if "panels" in summary:
            for panel, result in zip(case["panels"], summary["panels"]):
                expectations(dict(panel, expectations={name: value}), result)
            continue
        if name == "expected_source":
            target = value if isinstance(value, dict) else {"source": value}
            require("source" in target and target.keys() <= {"source", "table"} and
                    all(case.get(k) == v for k, v in target.items()), "Unexpected source or source table")
        elif name == "expected_table":
            require(case.get("table") == value, "Unexpected source table")
        elif name == "expected_columns":
            keys = ["group", "y_err", "y_cols" if "y_cols" in case else "y"]
            roles = {k: case[k] for k in (keys if summary["kind"] == "hist" else keys+["x"]) if k in case}
            if isinstance(value, dict):
                require(value and all(k in roles and roles[k] == v for k, v in value.items()), "Unexpected column roles")
            else:
                names = list(roles.pop("y_cols", [])) + list(roles.values())
                require(isinstance(value, list) and Counter(names) == Counter(value), "Unexpected source columns")
        elif name == "expected_groups":
            groups = summary["groups"]
            if groups == [""] and summary["kind"] in ("bar", "strip", "box"):
                groups = summary["xs"]
            require(isinstance(value, list) and Counter(map(str, value)) == Counter(groups), "Unexpected groups")
        elif name == "expected_error":
            require(value == ("y_err" if case.get("y_err") else summary["error"]), "Unexpected error definition")
        elif name == "preserve_measured_zero" and value:
            require(not any(numeric_code(entry["token"]) == 0 for entry in summary["excluded"])
                    and summary["n"] >= summary["measured_zero_count"], "A measured zero was discarded")
        elif name == "require_gap_breaks" and value:
            require(summary["kind"] == "line", "Only a line can have gap breaks")
            if value is True:
                required = summary["sampled_missing"] or summary["absent"]
                require(all(slot in summary["gaps"] for slot in required), "A gap must break its line")
                continue
            # Only internal gaps cause a pen lift. verify_series checks each lift against the SVG.
            axis = summary["x_values"]
            spans = {g: [axis[p["x"]] for p in summary["points"] if p["group"] == g] for g in summary["groups"]}
            breaks = {(s["group"], s["x"]) for s in summary["gaps"]}
            for item in value:
                slot = item if isinstance(item, dict) else {"x": item}
                require("x" in slot and slot.keys() <= {"group", "x"}, "Invalid gap coordinate")
                x = abscissa(slot["x"], summary["x_type"] == "category")[0]
                require(any((g, x) in breaks and str(slot.get("group", g)) == g and xs[0] < axis[x] < xs[-1]
                            for g, xs in spans.items()), f"No line break at {item!r}")
        elif name == "require_zero_baseline" and value:
            require(case.get("yscale") != "log" and summary["kind"] != "heatmap", "Zero baseline unavailable")


def verify_series(element, locations, gaps):
    """Require an explicit pen command for every vertex, rejecting even a resealed bridge."""
    if gaps:
        require(element.tag == SVG+"path", "Expected a segmented trend path")
        token = r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?)"
        instruction = r"([ML])\s*"+token+r"[\s,]+"+token
        path = element.attrib["d"].strip()
        require(re.fullmatch("(?:"+instruction+r"\s*)+", path), "Malformed trend geometry")
        vertices = re.findall(instruction, path)
    else:
        require(element.tag == SVG+"polyline", "Expected an uninterrupted polyline")
        vertices = [(("L" if i else "M"), *pair.split(",")) for i, pair in enumerate(element.attrib["points"].split())]
    require(len(vertices) == len(locations), "Unexpected plotted path size")
    previous = None
    for (op, x, y), (position, px, py) in zip(vertices, locations):
        lift = previous is None or any(previous < index < position for index in gaps)
        require(op == ("M" if lift else "L"), "Trend path bridges a gap or drops a segment")
        vertex(x, y, (px, py))
        previous = position


def spread_point(node, x, y, band, rank, copies):
    step = min(21, .64*band/max(1, copies-1))
    marker(node, x+(rank-(copies-1)/2)*step, y)


def verify_box(item, p, x, sy, width, band, show):
    box, = item.findall(SVG+"rect[@class='box']")
    coordinate(box, x=x-width/2, width=width, y=sy(p["q3"]), height=sy(p["q1"])-sy(p["q3"]))
    median, = item.findall(SVG+"line[@class='median']")
    segment(median, x-width/2, sy(p["y"]), x+width/2, sy(p["y"]))
    lower, upper = item.findall(SVG+"line[@class='whisker']")
    segment(lower, x, sy(p["low"]), x, sy(p["q1"]))
    segment(upper, x, sy(p["q3"]), x, sy(p["high"]))
    bottom, top = item.findall(SVG+"line[@class='whisker-cap']")
    for cap, end in ((bottom, p["low"]), (top, p["high"])):
        segment(cap, x-width/4, sy(end), x+width/4, sy(end))
    samples = p["values" if show else "outliers"]
    marks = item.findall(SVG+"path")
    require(len(marks) == len(samples), "Wrong number of box-plot observations")
    total, seen = Counter(samples), Counter()
    for node, value in zip(marks, samples):
        outside = value < p["low"] or value > p["high"]
        require(node.get("class") == ("outlier" if outside else "observation"), "Misclassified outlier")
        spread_point(node, x, sy(value), band, seen[value], total[value])
        seen[value] += 1


def inspect_panel(root, case, summary, prefix=""):
    expectations(case, summary)
    kind, points = summary["kind"], summary["points"]
    groups, xs, values = summary["groups"], summary["xs"], summary["x_values"]
    ordinal = kind in ("bar", "box", "strip", "heatmap")
    log_x, log_y = (case.get(axis+"scale") == "log" for axis in "xy")
    tx = math.log10 if log_x else float
    ty = math.log10 if log_y else float
    hlines = [float(r["value"]) for r in case.get("hlines", [])]
    vlines = []
    for rule in case.get("vlines", []):
        value = rule["value"]
        if summary["x_type"] == "category":
            value = values[str(value)] + (.5 if ordinal else 0)
        elif summary["x_type"] == "date":
            _, xtype, value = abscissa(value)
            require(xtype == "date", "Date reference line requires a date")
        vlines.append(float(value))
    if ordinal:
        xmin, xmax = 0., float(len(xs))
    elif kind == "hist":
        xmin, xmax = min([points[0]["left"]]+vlines), max([points[-1]["right"]]+vlines)
    else:
        axis = list(map(tx, list(values.values()) + vlines))
        xmin, xmax = extent(min(axis), max(axis), .05)
    if kind == "heatmap":
        ymin, ymax = 0., float(len(groups))
        lo, hi = min(p["y"] for p in points), max(p["y"] for p in points)
    else:
        levels = [value for p in points for value in
                  (p["values"] if kind == "box" else [p["y"]-p["error"], p["y"]+p["error"]])]
        ymin, ymax = extent(ty(min(levels+hlines)), ty(max(levels+hlines)), .1, kind in ("bar", "hist"))
    for key, value in zip(("xmin", "xmax", "ymin", "ymax"), (xmin, xmax, ymin, ymax)):
        require(float(root.attrib["data-"+key]) == value, "Altered plot bounds")
    left, right, top, bottom = (float(root.attrib["data-"+name]) for name in ("left", "right", "top", "bottom"))
    require(0 < left < right < 1200 and 0 < top < bottom < 800, "Plot frame outside panel")
    require(root.get("data-kind") == kind and root.get("data-error") == summary["error"]
            and root.get("data-n") == str(summary["n"]), "Incorrect sample size, error method or chart type")
    ids = {node.get("id"): node for node in root.iter() if "id" in node.attrib}

    def sx(x):
        return left + (right-left)*((tx(x)-xmin)/(xmax-xmin))

    def sy(y):
        return bottom - (bottom-top)*((ty(y)-ymin)/(ymax-ymin))

    if not log_y and kind != "heatmap" and ymin <= 0 <= ymax:
        segment(ids[prefix+"zero"], left, sy(0), right, sy(0))
    else:
        require(prefix+"zero" not in ids and not case.get("expectations", {}).get("require_zero_baseline"),
                "Invalid zero baseline")
    for i, y in enumerate(hlines, 1):
        segment(ids[f"{prefix}hline-{i}"], left, sy(y), right, sy(y))
    for i, x in enumerate(vlines, 1):
        segment(ids[f"{prefix}vline-{i}"], sx(x), top, sx(x), bottom)
    series = {group: [] for group in groups}
    order = {x: i for i, x in enumerate(xs)}
    band = (right-left)/len(xs)/len(groups)
    width = min(126, .56*band)
    counts = Counter((p["x"], p["group"], p["y"]) for p in points) if kind == "strip" else {}
    seen = Counter()
    marks = [node for node in root.findall(SVG+"g") if node.get("id", "").startswith(prefix+"datum-")]
    require(len(marks) == len(points), "Dropped or added measurement")
    for i, (item, p) in enumerate(zip(marks, points), 1):
        require(item.get("id") == f"{prefix}datum-{i}" and all(item.get("data-"+k) == str(p[k])
                for k in ("x", "y", "n", "group", "error")), f"Measurement metadata mismatch at point {i}")
        j, k = groups.index(p["group"]), order[p["x"]]
        if kind == "heatmap":
            rect, = item.findall(SVG+"rect[@class='cell']")
            coordinate(rect, x=sx(k), y=sy(len(groups)-j), width=(right-left)/len(xs), height=(bottom-top)/len(groups))
            shade = round(245-202*((p["y"]-lo)/(hi-lo) if lo < hi else .5))
            require(rect.get("fill") == "#" + f"{shade:02X}"*3 and ids[f"{prefix}value-{i}"].text == f"{p['y']:.5g}",
                    "Inconsistent heatmap value or shade")
            continue
        y = sy(p["y"])
        if kind == "hist":
            rect, = item.findall(SVG+"rect[@class='bin']")
            coordinate(rect, x=sx(p["left"]), y=y, width=sx(p["right"])-sx(p["left"]), height=sy(0)-y)
            continue
        x = sx(values[p["x"]] + (.5 if ordinal else 0))
        if ordinal:
            x += .8*band*(j+.5-len(groups)/2)
        if kind == "box":
            verify_box(item, p, x, sy, width, band, case.get("show_points"))
            continue
        shape, = item.findall(SVG+"path[@class='symbol']")
        if kind == "strip":
            key = p["x"], p["group"], p["y"]
            spread_point(shape, x, y, band, seen[key], counts[key])
            seen[key] += 1
            continue
        marker(shape, x, bottom+27 if kind == "bar" else y)
        if kind == "bar":
            rect, = item.findall(SVG+"rect[@class='bar']")
            coordinate(rect, x=x-width/2, y=min(y, sy(0)), width=width, height=abs(y-sy(0)))
        elif kind == "line":
            series[p["group"]].append((k, x, y))
        if summary["error"] != "none" or case.get("y_err"):
            error, = item.findall(SVG+"line[@class='error']")
            high, low = sy(p["y"]+p["error"]), sy(p["y"]-p["error"])
            segment(error, x, high, x, low)
            caps = item.findall(SVG+"line[@class='cap']")
            require(len(caps) == 2, "Expected two error limit caps")
            length = min(8, width/2) if kind == "bar" else 8
            for cap, level in zip(caps, (high, low)):
                segment(cap, x-length, level, x+length, level)
    if kind == "line":
        for i, group in enumerate(groups, 1):
            gaps = {order[g["x"]] for g in summary["gaps"] if g["group"] == group}
            verify_series(ids[f"{prefix}series-{i}"], series[group], gaps)


def inspect_svg(svg, case, summary):
    require(not re.search(br"<!\s*(?:DOCTYPE|ENTITY)|<\?xml-stylesheet", svg, re.I), "Unexpected XML reference")
    root = ET.fromstring(svg)
    require(root.tag == SVG+"svg" and root.get("viewBox") == "0 0 1200 800", "Unexpected plot canvas")
    coordinate(root, width=1200, height=800)
    if "panels" in summary:
        expectations(case, summary)
        count = len(summary["panels"])
        panels = root.findall(SVG+"g")
        require(2 <= count <= 4 and len(panels) == len(case["panels"]) == count, "Incorrect panel count")
        for i, (panel, spec, result) in enumerate(zip(panels, case["panels"], summary["panels"])):
            letter = "ABCD"[i]
            x, y = (i % 2)*600, 200 if count == 2 else i//2*400
            require(panel.get("id") == "panel-"+letter and panel.get("transform") == f"translate({x} {y}) scale(0.5)",
                    "Invalid panel position")
            label, = panel.findall(SVG+"text[@class='panel-label']")
            require(label.text == letter and label.get("font-weight") == "700", "Incorrect panel label")
            if case.get("expectations", {}).get("require_zero_baseline"):
                require(panel.find(f".//*[@id='{letter}-zero']") is not None, "Panel lacks a zero baseline")
            inspect_panel(panel, spec, result, letter+"-")
    else:
        inspect_panel(root, case, summary)
    # After independently checking geometry, compare every remaining label, style and drawing
    # primitive with the native layout for the independently reconstructed observations.
    from _chart import draw
    expected = ET.fromstring(draw(case, summary))
    actual_nodes, expected_nodes = list(root.iter()), list(expected.iter())
    require(len(actual_nodes) == len(expected_nodes), "Unexpected number of SVG objects")
    for node, template in zip(actual_nodes, expected_nodes):
        require(node.tag == template.tag and node.attrib == template.attrib and len(node) == len(template)
                and (node.text or "").strip() == (template.text or "").strip() and not (node.tail or "").strip(),
                "Unexpected SVG content at " + str(template.get("id", template.tag)))


def audit(inbox, out, spec=None, stage=None):
    from _delivery import delivery, facts, supplements
    from _m3 import safe_name
    from _record import load_case, read, spec_hash
    require(inbox != out and inbox not in out.parents and out not in inbox.parents, "Overlapping case directories")
    original, files = file_inventory(inbox), file_inventory(out)
    require("case.json" in original, "Missing case file")
    if "task.md" not in original:
        print("Advisory: task.md absent. Verify definitions against the case and dictionary.", file=sys.stderr)
    result = read_json(out/"result.json")
    index = safe_name(result["provenance"])
    require(index in files, "Missing plot manifest")
    manifest = read(out/index)
    case = load_case(inbox, stage, spec, manifest["spec"])
    names = delivery(case["_contract"], manifest["links"])
    require(index == names["index"] and set(files) == set(names.values()) | {"result.json"},
            "Unexpected or missing output file")
    dpi = case.get("dpi", 300)
    require(type(dpi) is int and 300 <= dpi <= 600, "Expected 300 to 600 dpi")

    def analyze(part):
        source = part["source"]
        require(source in original and not re.search(r"[:\\\x00-\x1f]", source), "Unknown observation file")
        for name, size in (("title", 160), ("x_label", 96), ("y_label", 96)):
            line(part[name], size, name)
        return reconstruct(part, inbox/source)

    if "panels" in case:
        panels = [analyze(part) for part in case["panels"]]
        summary = dict(kind="panels", error="none", n=sum(part["n"] for part in panels), panels=panels)
    else:
        summary = analyze(case)
    expected = dict(source_hashes=original, links=manifest["links"], dpi=dpi, summary=summary,
                    spec=case["_spec"], spec_sha256=spec_hash(case["_spec"]), renderer=manifest["renderer"],
                    pdf_sha256=files[names["pdf"]], svg_sha256=files[names["svg"]], png_sha256=files[names["png"]])
    identical(read_json(out/index), json.loads(json.dumps(expected, allow_nan=False), parse_float=Decimal), "plot.json")
    require((out/names["caption"]).read_bytes() == caption(case, summary), "Caption differs from the source analysis")
    svg = (out/names["svg"]).read_bytes()
    inspect_svg(svg, case, summary)
    check_pdf((out/names["pdf"]).read_bytes(), svg)
    rerendered = check_raster((out/names["png"]).read_bytes(), svg, dpi, manifest["renderer"])
    for path, data in supplements(names, case, summary, original, manifest["links"]).items():
        require((out/path).read_bytes() == data, "Unexpected content in " + path)
    verify_result(case, facts(names, summary, dpi, case["_contract"]), manifest["links"], result)
    identical(file_inventory(inbox), original, "inputs after verification")
    return summary["n"], rerendered


def main():
    from _record import paths
    cli = argparse.ArgumentParser(description="Audit chart geometry, source values, print artifacts and caption.")
    paths(cli)
    args = cli.parse_args()
    try:
        count, compared = audit(args.inbox.resolve(), args.publish.resolve(), args.spec, args.stage)
    except (ArithmeticError, AttributeError, IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError,
            ET.ParseError, csv.Error, re.error, sqlite3.Error, struct.error, zlib.error, StopIteration) as exc:
        print(f"Figure audit failed: {exc}", file=sys.stderr)
        return 2
    inspection = "independent raster comparison" if compared else "PNG resolution and pixel variation"
    print(f"Verified {count} observations with {inspection}.")
    return 0


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(main, checking=True))

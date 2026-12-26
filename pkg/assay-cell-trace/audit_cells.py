import sys; sys.dont_write_bytecode = True

import argparse
import codecs
import csv
import hashlib
import io
import json
import re
import stat
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path


def demand(test, reason):
    if not test:
        raise ValueError(reason)


def compare(left, right, at):
    """Compare JSON trees with strict types, so true cannot stand in for a count of one."""
    demand(type(left) is type(right), f"Type mismatch at {at}")
    if isinstance(right, dict):
        demand(left.keys() == right.keys(), f"Field mismatch at {at}")
        for key in right:
            compare(left[key], right[key], f"{at}.{key}")
    elif isinstance(right, list):
        demand(len(left) == len(right), f"Length mismatch at {at}")
        for index, value in enumerate(right):
            compare(left[index], value, f"{at}[{index}]")
    else:
        demand(left == right, f"Source disagreement at {at}")


def unique_entries(pairs):
    record = dict(pairs)
    demand(len(record) == len(pairs), "Duplicate JSON field")
    return record


def not_json(raw):
    raise ValueError(f"Invalid JSON number {raw}")


def decode(text):
    return json.loads(text, object_pairs_hook=unique_entries, parse_constant=not_json, parse_float=Decimal)


def file_kind(path):
    info = path.lstat()
    demand(not getattr(info, "st_file_attributes", 0) & 1024 and not stat.S_ISLNK(info.st_mode),
           "Path links are unsupported")
    demand(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "Expected files or directories")
    return stat.S_ISREG(info.st_mode)


def snapshot(root):
    hashes, stack = {}, [root]
    while stack:
        entry = stack.pop()
        if file_kind(entry):
            seal = hashlib.sha256()
            with entry.open("rb") as handle:
                for chunk in iter(lambda: handle.read(131072), b""):
                    seal.update(chunk)
            hashes[entry.relative_to(root).as_posix()] = seal.hexdigest()
        else:
            stack.extend(entry.iterdir())
    return hashes


def restore_encoding(text):
    if re.search(r"[ÂÃÎÏâïäåæçèéð\x80-\x9f]", text):
        for encoding in ("latin-1", "cp1252"):
            try:
                return text.encode(encoding).decode("utf-8")
            except UnicodeError:
                continue
    for wrong, correct in (("Âµ", "µ"), ("Î¼", "μ"), ("Â±", "±"), ("Â°", "°"),
                           ("âˆ’", "−"), ("â€‹", "\u200b"), ("ï»¿", "\ufeff")):
        text = text.replace(wrong, correct)
    return text


def review_text(raw):
    current, events = raw, []
    for event, transform in (
        ("mojibake", restore_encoding),
        ("bom", lambda s: s.replace("\ufeff", "")),
        ("zero_width", lambda s: re.sub("[\u200b-\u200d\u2060]", "", s)),
        ("fullwidth", lambda s: re.sub(r"[０-９＋－．，／％＜＞]", lambda m: chr(ord(m[0])-65248), s)),
        ("trimmed", str.strip),
    ):
        new = transform(current)
        if new != current:
            events.append(event)
        current = new
    return current, events


def dimension(label):
    """Derive a base dimension and power of ten for the explicitly supported SI subset."""
    name = label.strip().replace("µ", "u").replace("μ", "u")
    if name in ("", "1", "%"):
        return "scalar", (-2 if name == "%" else 0)
    if name in ("°C", "K"):
        return "temperature", 0
    if re.fullmatch("[mMku]?W", name):
        return "power", {"m": -3, "M": 6, "k": 3, "u": -6, "": 0}[name[:-1]]
    powered = re.fullmatch(r"([mcun]?)m(²|³|⁻²|⁻³|\^-?[23])", name)
    if powered:
        prefix, exponent = powered.groups()
        degree = int(exponent.replace("^", "").replace("⁻", "-").replace("²", "2").replace("³", "3"))
        return ("m", degree), degree * {"": 0, "m": -3, "c": -2, "u": -6, "n": -9}[prefix]
    if name.endswith("M"):
        name = name[:-1] + "mol/L"
    pieces = re.fullmatch(r"([kmunpf]?)(g|mol|L)(?:/(dL|mL|uL|L))?", name)
    if not pieces:
        return None
    prefix, unit, per = pieces.groups()
    scale = {"": 0, "k": 3, "m": -3, "u": -6, "n": -9, "p": -12, "f": -15}[prefix]
    if per:
        if unit == "L":
            return None
        scale += {"dL": 1, "mL": 3, "uL": 6, "L": 0}[per]
        unit += "/L"
    return unit, scale


def rescale(value, exponent):
    """Shift a Decimal's base-10 exponent exactly, without the active arithmetic context."""
    sign, digits, power = value.as_tuple()
    result = Decimal((sign if value else 0, digits, power + exponent))
    return format(result, "f")


def numeric_token(s):
    if len(s) > 512:
        return None
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return value if value.is_finite() and abs(value.as_tuple().exponent) <= 1000 else None


def reassess(text, units):
    result = {"state": "invalid", "origin": units["assume"].strip(), "destination": units["target"].strip(),
              "multiplier": None, "shift": None, "value": None, "spread": None}
    text = re.sub(r"(?<=[0-9])\s*[×·]\s*10(\^[+-]?[0-9]+|[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)",
                  lambda hit: "e" + hit[1].lstrip("^").translate(str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")),
                  text.strip().replace("−", "-"))
    word = text.upper()
    for state, alternatives in (
        ("blank", ("",)),
        ("not_detected", ("ND", "N.D.", "NOT DETECTED", "未检出")),
        ("below_lod", ("<LOD", "BDL")),
        ("below_loq", ("<LOQ", "<LLOQ", "BQL")),
        ("above_uloq", (">ULOQ",)),
        ("missing", ("NA", "N/A", "NULL", "NAN", "未测")),
    ):
        if word in alternatives:
            result["state"] = state
            field = {"below_lod": "lod", "below_loq": "loq", "above_uloq": "uloq"}.get(state)
            if field:
                result["direction"] = ">" if field == "uloq" else "<"
                reference = units.get(field, units.get("limits", {}).get(field))
                if reference is not None:
                    limit = reassess(str(reference), {"assume": units["assume"], "target": units["target"]})
                    demand(limit["state"] == "observed" and limit["spread"] is None, "Invalid assay limit")
                    result.update(bound=limit["value"], origin=limit["origin"], multiplier=limit["multiplier"],
                                  shift=limit["shift"])
            return result

    decimal = r"[+-]?(?:[0-9]+[.]?[0-9]*|[.][0-9]+)(?:[eE][-+]?[0-9]+)?"
    unit = r"[a-zA-Zμµ%°][a-zA-Zμµ%°/0-9⁻²³^-]*"
    parsed = re.fullmatch(rf"([<>≤≥]?)\s*({decimal})(?:\s*±\s*({decimal}))?\s*({unit})?",
                          text.replace("−", "-"))
    codes = [str(item).strip().casefold() for item in units.get("missing_codes", [])]
    missing = text.casefold() in codes
    if parsed and not parsed[1]:
        reading = numeric_token(parsed[2])
        if reading is not None:
            if not parsed[3]:
                missing = missing or any(numeric_token(item) == reading for item in codes if re.fullmatch(decimal, item))
            if not reading and not units.get("allow_zero_missing", False):
                if missing:
                    result["zero_protected"] = True
                missing = False
    if missing:
        result["state"] = "missing"
        return result
    upper = None
    if parsed:
        direction, main, margin, suffix = parsed.groups()
    else:
        interval = re.fullmatch(
            rf"(?:\[\s*({decimal})\s*,\s*({decimal})\s*\]|({decimal})\s*(?:-|–|—|~|至|to|\.\.)\s*({decimal}))\s*({unit})?",
            text.replace("−", "-"))
        if interval is None:
            return result
        a, b, c, d, suffix = interval.groups()
        direction, main, margin = "", a or c, None
        upper, low = numeric_token(b or d), numeric_token(main)
        if low is None or upper is None or low > upper or -999 in (low, upper):
            return result
    if suffix:
        result["origin"] = suffix
    amount = numeric_token(main)
    error = numeric_token(margin) if margin else None
    if amount is None or (margin and (error is None or error < 0 or direction)):
        return result
    if amount == -999:
        result["state"] = "sentinel"
    else:
        source, target = dimension(result["origin"]), dimension(result["destination"])
        if not source or not target or source[0] != target[0]:
            result["state"] = "unit_error"
        else:
            power = source[1] - target[1]
            shift = Decimal("273.15") * (int(result["origin"] == "°C") - int(result["destination"] == "°C"))
            result.update(multiplier=rescale(Decimal(1), power), shift=str(shift) if shift else "0")

            def convert(value):
                raw = rescale(value, power)
                with localcontext() as ctx:
                    ctx.prec = 2048
                    return format(Decimal(raw) + shift, "f") if shift else raw

            if direction:
                result.update(state="censored", direction=direction, bound=convert(amount))
            elif upper is not None:
                result.update(state="interval", lower=convert(amount), upper=convert(upper))
            else:
                result.update(state="observed", value=convert(amount),
                              spread=None if error is None else rescale(error, power))
    return result


def check_recipe(plan, case, hashes):
    members = {"sheets", "identity", "batches", "quantities", "grain", "dedup_policy"}
    policy = plan["dedup_policy"]
    demand(policy in ("exact", "hold", "authority", "most_complete"), "Unknown duplicate policy")
    if policy == "authority":
        members.add("authority")
        declaration = plan["authority"]
        demand(type(declaration) is dict and set(declaration) == {"column", "priority"}, "Invalid authority rule")
        order = declaration["priority"]
        demand(type(order) is list and len(set(order)) == len(order) > 0 and all(
            type(v) is str and v for v in order), "Invalid authority order")
        compare(declaration, case["authority"], "authority")
    demand(set(plan) == members, "Invalid recipe")
    for section in set(case) & set(plan):
        compare(plan[section], case[section], section)
    demand(plan["grain"] in ("individual", "aggregate"), "Unsupported observation grain")
    for field in ("sheets", "identity", "batches"):
        members = plan[field]
        demand(type(members) is list and all(type(m) is str and m.strip() for m in members)
               and len(set(members)) == len(members), f"Invalid recipe list {field}")
    demand(plan["identity"] and plan["sheets"], "Missing identity or sheet")
    for filename in plan["sheets"]:
        demand(filename in hashes and not re.search(r"[\\:\x00-\x1f]", filename)
               and Path(filename).suffix.lower() in (".csv", ".tsv"), "Unknown or unsafe sheet")
    keys = plan["identity"] + plan["batches"]
    demand(len(keys) == len(set(keys)), "Overlapping key roles")
    quantities = plan["quantities"]
    demand(isinstance(quantities, dict) and not set(keys).intersection(quantities), "Invalid measurement roles")
    for pair in quantities.values():
        allowed = {"assume", "target", "soft_range", "missing_codes", "allow_zero_missing",
                   "lod", "loq", "uloq", "limits"}
        demand({"assume", "target"} <= set(pair) <= allowed, "Invalid unit declarations")
        before, after = dimension(pair["assume"]), dimension(pair["target"])
        demand(before and after and before[0] == after[0], "Incompatible unit declaration")
        demand(type(pair.get("limits", {})) is dict and set(pair.get("limits", {})) <= {"lod", "loq", "uloq"},
               "Unknown assay limits")
        for key in ("loq", "lod", "uloq"):
            if key in pair or key in pair.get("limits", {}):
                reassess(">ULOQ" if key == "uloq" else "<" + key.upper(), pair)
        if "soft_range" in pair:
            bounds = pair["soft_range"]
            demand(type(bounds) is list and len(bounds) == 2 and Decimal(str(bounds[0])) <= Decimal(str(bounds[1])),
                   "Invalid review range")
    return keys


def source_grid(path):
    blob = path.read_bytes()
    codec = "utf-16" if blob.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    content = io.StringIO(blob.decode(codec), newline="")
    reader = csv.reader(content, delimiter="\t" if path.suffix.lower() == ".tsv" else ",", strict=True)
    original = next(reader, [])
    reviewed = [review_text(cell) for cell in original]
    names = [name for name, _ in reviewed]
    demand(names and len(set(names)) == len(names) and all(
        name and all(ord(c) >= 32 for c in name) for name in names
    ), "Ambiguous or empty header")
    info = {"original": original, "bom": codec == "utf-16" or blob.startswith(codecs.BOM_UTF8),
            "encoding": codec, "names": names,
            "changes": [events for _, events in reviewed]}
    rows = list(reader)
    demand(rows and all(len(row) == len(names) for row in rows), "Empty or ragged source")
    return info, rows


def category(state):
    if state in ("observed", "not_detected"):
        return state
    if state in ("blank", "missing", "sentinel"):
        return "missing"
    if state in ("unit_error", "invalid"):
        return "invalid"
    return "censored"


def data_cell(sheet, row, name, raw, quantities):
    clean, fixes = review_text(raw)
    cell = {"sheet": sheet, "record": row, "column": name, "raw": raw, "clean": clean, "changes": fixes}
    if name in quantities:
        rule = quantities[name]
        cell.update(reassess(clean, rule))
        cell["class"] = category(cell["state"])
        if cell.get("zero_protected"):
            cell["warning"] = "ZERO_PROTECTED"
        if "soft_range" in rule and cell["state"] == "observed":
            low, high = map(lambda v: Decimal(str(v)), rule["soft_range"])
            if Decimal(cell["value"]) < low or Decimal(cell["value"]) > high:
                cell["warning"] = "SOFT_RANGE"
    else:
        cell.update(state="text", value=clean, spread=None, origin=None, destination=None,
                    multiplier=None, shift=None)
        match = re.fullmatch(r"([0-9]{1,2})[./-]([0-9]{1,2})[./-](?:[0-9]{2}|[0-9]{4})", clean)
        if match and {int(match[1]), int(match[2])} <= set(range(1, 13)) and int(match[1]) != int(match[2]):
            cell.update(value=raw, warning="AMBIGUOUS_DATE")
    return cell


def comparison_values(cells):
    for cell in cells.values():
        if cell["state"] == "observed":
            yield ("observed", Decimal(cell["value"]),
                   None if cell["spread"] is None else Decimal(cell["spread"]))
        elif cell["state"] == "interval":
            yield ("interval", Decimal(cell["lower"]), Decimal(cell["upper"]))
        else:
            yield (cell["state"], cell["clean"])


def rebuild(root, plan, key_columns, headers, case):
    records, groups, markers = {}, defaultdict(list), {}
    columns = None
    measures = {}
    for name, rule in plan["quantities"].items():
        missing = case.get("missing_codes", [])
        if isinstance(missing, dict):
            missing = missing.get(name, [])
        options = dict(missing_codes=missing, allow_zero_missing=case.get("allow_zero_missing", False))
        options.update(rule)
        demand(type(options["allow_zero_missing"]) is bool and type(options["missing_codes"]) is list
               and all(type(v) in (str, int, Decimal) for v in options["missing_codes"]), "Invalid missing codes")
        measures[name] = options
    seen = {name: Counter() for name in measures}
    demand(set(headers) == set(plan["sheets"]), "Sheet/header mismatch")
    for filename in plan["sheets"]:
        meta, rows = source_grid(root / filename)
        compare(headers[filename], meta, f"header {filename}")
        names = meta["names"]
        if columns is None:
            columns = names
            demand(set(key_columns + list(measures)) <= set(columns), "Unknown column in recipe")
            for name in columns:
                if re.fullmatch(r"(?:batch|lot|run)(?:[ _-]?(?:id|code|no|number))?", name, re.I):
                    demand(name in key_columns, f"Missing batch key {name}")
        compare(names, columns, "sheet column order")
        for ordinal, row in enumerate(rows, 1):
            pos = (filename, ordinal)
            cells = {name: data_cell(filename, ordinal, name, text, measures)
                     for name, text in zip(names, row)}
            records[pos] = cells
            for label in measures:
                seen[label][cells[label]["state"]] += 1
            key = tuple(cells[name]["clean"] for name in key_columns)
            if all(key):
                groups[key].append(pos)
            else:
                markers[pos] = ("incomplete", None)
    policy = plan["dedup_policy"]
    if policy == "authority":
        preferred = plan["authority"]["priority"]
        field = plan["authority"]["column"]
        demand(field == "sheet" or field in columns, "Unknown authority field")

    def score(address):
        if policy == "authority":
            label = address[0] if field == "sheet" else records[address][field]["clean"]
            return preferred.index(label) if label in preferred else len(preferred)
        if policy == "most_complete":
            blanks = 0
            for cell in records[address].values():
                if cell["state"] == "text":
                    blanks += cell["clean"].upper() in {"", "N/A", "NA", "ND", "NULL"}
                else:
                    blanks += cell["class"] in {"missing", "invalid"}
            return blanks
        return 0

    for positions in groups.values():
        minimum = min(map(score, positions))
        finalists = [address for address in positions if score(address) == minimum]
        variants = {tuple(comparison_values(records[entry])) for entry in finalists}
        if len(variants) != 1 or (policy == "hold" and len(positions) > 1):
            for address in positions:
                markers[address] = ("conflict", None)
            continue
        if policy in {"authority", "most_complete"}:
            finalists.sort(key=lambda entry: [v["raw"] for v in records[entry].values()])
        leader = finalists[0]
        winner = tuple(comparison_values(records[leader]))
        for address in positions:
            if address == leader:
                markers[address] = ("kept", None)
            else:
                same = tuple(comparison_values(records[address])) == winner
                markers[address] = ("duplicate" if same else "superseded", list(leader))
    extra = [name for name in columns if name in measures]
    suffixes = ("__spread", "__unit", "__state", "__lower", "__upper", "__direction", "__class", "_bound")
    output_header = columns + [name + suffix for name in extra for suffix in suffixes]
    demand(len(set(output_header)) == len(output_header), "Generated column collision")
    accepted, conflicts = [output_header], [output_header]
    for pos, cells in records.items():
        action, alias = markers[pos]
        for cell in cells.values():
            cell.update(disposition=action, representative=alias)
        if action not in ("duplicate", "superseded"):
            projected = [cells[name]["value"] or "" for name in columns]
            for name in extra:
                measure = cells[name]
                projected.extend([measure["spread"] or "", measure["destination"], measure["state"],
                                  measure.get("lower", ""), measure.get("upper", ""), measure.get("direction", ""),
                                  measure["class"], measure.get("bound", "")])
            (conflicts if action == "conflict" else accepted).append(projected)
    if policy in ("authority", "most_complete"):
        accepted[1:] = sorted(accepted[1:])
        conflicts[1:] = sorted(conflicts[1:])
    totals = {"kept": len(accepted)-1, "conflicts": len(conflicts)-1,
              "duplicates": sum(status == "duplicate" for status, _ in markers.values()),
              "superseded": sum(status == "superseded" for status, _ in markers.values()),
              "records": len(records), "coordinates": len(records)*len(columns)}
    return records, accepted, conflicts, totals, {k: dict(v) for k, v in seen.items()}


def fields_for(declaration):
    if type(declaration) is dict:
        declaration = {key: rule for key, rule in declaration.items() if key != "allowed_files"}
    if type(declaration) is dict and set(declaration) in ({"required_fields"}, {"fields"}):
        payload = next(iter(declaration.values()))
        if isinstance(payload, (dict, list)):
            declaration = payload
    if type(declaration) is list:
        fields = {}
        for entry in declaration:
            key = entry["name"] if isinstance(entry, dict) else entry
            demand(key not in fields, "Duplicate requested field")
            fields[key] = entry if isinstance(entry, dict) else {}
    else:
        demand(type(declaration) is dict, "Expected an output field map or array")
        if isinstance(declaration.get("properties"), dict) or isinstance(declaration.get("required"), list):
            names = declaration.get("required", [])
            demand(declaration.get("type", "object") == "object" and isinstance(names, list)
                   and len(names) == len(set(names)) and type(declaration.get("properties", {})) is dict,
                   "Invalid top-level contract")
            fields = declaration.get("properties", {}).copy()
            for key in names:
                fields.setdefault(key, {})
        else:
            fields = declaration
    demand(all(type(key) is str and key.strip() for key in fields), "Blank requested field")
    return fields


def enforce_kind(rule, value, where):
    kinds = {"integer": (int,), "number": (int, Decimal), "string": (str,), "boolean": (bool,),
             "array": (list,), "object": (dict,), "null": (type(None),)}
    if type(rule) is str:
        rule = {"type": rule} if rule in kinds else {}
    demand(type(rule) is dict, f"Invalid descriptor at {where}")
    if "type" in rule:
        options = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        kinds.update(path=(str,), file=(str,))
        demand(all(t in kinds for t in options) and any(type(value) in kinds[t] for t in options),
                f"Contract type mismatch at {where}")
    if "const" in rule:
        compare(value, rule["const"], where + " fixed value")
    if "enum" in rule:
        demand(any(type(item) is type(value) and item == value for item in rule["enum"]), "Result outside enum")
    if type(value) in (int, Decimal):
        demand(rule.get("minimum", value) <= value <= rule.get("maximum", value), "Result outside limits")
    if type(value) is str and "pattern" in rule:
        demand(re.search(rule["pattern"], value), "Result text does not match contract")
    if "items" in rule:
        demand(type(value) is list, f"Expected array at {where}")
        for j, child in enumerate(value):
            enforce_kind(rule["items"], child, f"{where}[{j}]")
    if {"properties", "required", "additionalProperties"}.intersection(rule):
        names = rule.get("required", [])
        members = rule.get("properties", {})
        demand(type(value) is dict and type(members) is dict and type(names) is list
               and set(names) <= value.keys(), f"Missing object member at {where}")
        for key, child in value.items():
            if key in members:
                enforce_kind(members[key], child, f"{where}.{key}")
            else:
                demand(rule.get("additionalProperties") is not False, f"Unexpected field {where}.{key}")


def read_link(selector, evidence):
    demand(selector, "Every binding must end in an evidence selector")
    if type(selector) is list:
        return [read_link(step, evidence) for step in selector]
    if type(selector) is dict:
        return {key: read_link(step, evidence) for key, step in selector.items()}
    demand(type(selector) is str, "Literal data in evidence selector")
    pointer = selector.startswith("/")
    if pointer:
        demand(not re.search(r"~(?![01])", selector), "Invalid pointer escape")
    route = selector[1:].split("/") if pointer else selector.split(".")
    for fragment in route:
        if pointer:
            fragment = fragment.replace("~1", "/").replace("~0", "~")
        demand(type(evidence) is dict and fragment in evidence, "Unknown field in result binding")
        evidence = evidence[fragment]
    return evidence


def check_result(case, trace, stats, totals, result, files, selected, warnings):
    descriptors = fields_for(case["output_contract"])
    fixed = {"case_id": case["case_id"], "status": "completed",
             "provenance": "lineage.json" if "lineage.json" in selected else "stage/evidence/lineage.json",
             "all_present": descriptors.keys() <= result.keys() and all(f.stat().st_size for f in files.values()),
             "uncertainty": "Reported spreads and intervals retain their source meaning. No imputation."}
    fixed["provenance"] = case.get("_delivery_names", {}).get("lineage.json", fixed["provenance"])
    closed = isinstance(case["output_contract"], dict) and case["output_contract"].get("additionalProperties") is False
    if warnings and "warnings" not in descriptors and not closed:
        fixed["warnings"] = warnings
    if "warnings" in descriptors:
        compare(result["warnings"], warnings, "warnings")
    demand(fixed["all_present"], "Missing required evidence")
    routes = trace["links"]
    demand(type(routes) is dict and routes.keys() == descriptors.keys()-fixed.keys(),
           "Field bindings do not match the requested output")
    for field, declared in case.get("cell_links", {}).items():
        compare(routes[field], declared, f"selector {field}")
    facts = {"counts": totals, "states": stats, "grain": trace["recipe"]["grain"], "warnings": warnings}
    for name in files:
        if name != "result.json":
            location = name if name in selected else "stage/evidence/" + name
            facts[name.partition(".")[0]] = case.get("_delivery_names", {}).get(name, location)
    expected = {key: read_link(route, facts) for key, route in routes.items()}
    compare(result, {**fixed, **expected}, "result.json")
    for name, descriptor in descriptors.items():
        enforce_kind(descriptor, result[name], name)


def review_bundle(files, trace, records, totals, states, key_columns):
    warnings = []
    rows = [["sheet", "record", "key", "disposition", "representative_sheet", "representative_record"]]
    for (sheet, row), data in records.items():
        first = next(iter(data.values()))
        keys = json.dumps([data[key]["clean"] for key in key_columns], ensure_ascii=False, allow_nan=False)
        rows.append([sheet, str(row), keys, first["disposition"],
                     *[str(v) for v in (first["representative"] or ["", ""])]])
        for column, cell in data.items():
            if cell.get("zero_protected") and cell.get("warning") != "ZERO_PROTECTED":
                warnings.append(dict(sheet=sheet, record=row, column=column, code="ZERO_PROTECTED"))
            if "warning" in cell:
                warnings.append(dict(sheet=sheet, record=row, column=column, code=cell["warning"]))
    compare(trace["warnings"], warnings, "advisory replay")
    by_state = [["column", "class", "state", "count"]]
    for column in sorted(states):
        for name, count in sorted(states[column].items()):
            by_state.append([column, category(name), name, str(count)])
    for name, expected in (("state_audit.csv", by_state), ("row_audit.csv", rows)):
        with files[name].open(encoding="utf-8", newline="") as handle:
            compare(list(csv.reader(handle, strict=True)), expected, name)

    def field(value):
        return str(value).replace("|", r"\|").replace("\n", " ").replace("\r", " ")

    report = ["# Assay cleaning report", "", "Record grain is " + trace["recipe"]["grain"] + ".",
              "Deduplication policy is " + trace["recipe"]["dedup_policy"] + ".", "",
              "| Disposition or total | Count |", "| --- | ---: |"]
    report.extend(f"| {key} | {totals[key]} |" for key in
                  ("kept", "conflicts", "duplicates", "superseded", "records", "coordinates"))
    report.extend(["", "## Measurement states", "", "| Assay | State | Source cells |", "| --- | --- | ---: |"])
    report.extend(f"| {field(col)} | {state} | {count} |" for col, group, state, count in by_state[1:])
    report.extend(["", "## Review notes", "", "No missing or censored measurement was imputed.",
                   "A spread uses the unit scale alone. Date order requires confirmation from the source.",
                   "Source cells include repeated and held records. Counts describe records, not independent subjects."])
    if warnings:
        report.extend(["", "| Sheet | Record | Column | Advisory |", "| --- | ---: | --- | --- |"])
        for flag in warnings:
            report.append("| {} | {} | {} | {} |".format(*(field(flag[k]) for k in ("sheet", "record", "column", "code"))))
    else:
        report.append("No advisory flags were recorded.")
    demand(files["report.md"].read_bytes() == ("\n".join(report) + "\n").encode("utf-8"), "Report disagreement")
    runner = files["reproduce.py"].read_bytes()
    canonical = Path(__file__).with_name("reproduce.py").read_bytes()
    demand(runner.startswith(canonical + b"# bundle ") and runner.endswith(b"\n"), "Modified replay runner")
    payload = runner[len(canonical)+9:-1]
    demand(b"\n" not in payload and b"\r" not in payload, "Unexpected additional Python statements")
    manifest, scripts = decode(payload.decode("ascii"))
    compare(manifest, trace, "reproduction manifest")
    names = {"_scratch.py", "_m3.py", "_quality.py", "_quantities.py", "_receipts.py", "audit_cells.py", "clean_grid.py", "reproduce.py"}
    demand(set(scripts) == names, "Missing reproduction sources")
    for name in names:
        demand(scripts[name].encode("utf-8") == Path(__file__).with_name(name).read_bytes(),
               "Reproduction source differs from installed version")
    return warnings


def replay(inbox, publish, stage):
    demand(inbox != publish and publish not in inbox.parents and inbox not in publish.parents,
           "The input and release must be separate directories")
    before = snapshot(inbox)
    demand("case.json" in before, "Missing source case")
    from _m3 import assay_case
    case = assay_case(inbox, lambda path: decode(path.read_bytes()))
    demand(type(case.get("case_id")) in (int, str), "Missing or invalid case_id")
    inventory = {"lineage.json", "result.json", "coordinates.jsonl", "accepted.csv", "conflicts.csv",
                 "report.md", "row_audit.csv", "state_audit.csv", "reproduce.py",
                 "missing.json", "duplicates.json", "mismatches.json", "outliers.json"}
    contract = case["output_contract"]
    selected = inventory
    if type(contract) is dict and "allowed_files" in contract:
        listing = contract["allowed_files"]
        demand(type(listing) is list and "result.json" in listing and len(listing) == len(set(listing))
               and set(listing) <= inventory, "Invalid file restrictions")
        selected = set(listing)
    demand({p.name for p in publish.iterdir()} == selected, "Missing or unexpected published artifact")
    if inventory - selected:
        demand(all(stage != p and p not in stage.parents and stage not in p.parents for p in (publish, inbox)),
               "Use a disjoint stage for restricted evidence")
        remaining = stage / "evidence"
        demand(not file_kind(remaining) and {p.name for p in remaining.iterdir()} == inventory - selected,
               "Missing or unexpected diverted evidence")
    files = {name: (publish if name in selected else stage / "evidence") / name for name in inventory}
    for name, artifact in files.items():
        demand(file_kind(artifact), f"Expected a regular file for {name}")
        with artifact.open("rb") as stream:
            demand(stream.read(3) != codecs.BOM_UTF8, f"Unexpected output BOM in {name}")
    trace = decode(files["lineage.json"].read_text(encoding="utf-8"))
    from _m3 import work_plan
    fields = {"case_id", "input_hashes", "recipe", "headers", "counts", "links", "warnings"}
    if work_plan():
        fields.add("work_plan")
        compare(trace["work_plan"], decode(json.dumps(work_plan(), allow_nan=False)), "frozen work plan")
    demand(set(trace) == fields, "Unrecognized lineage record")
    compare(trace["case_id"], case["case_id"], "lineage case")
    compare(trace["input_hashes"], before, "original input checksums")
    plan = trace["recipe"]
    keys = check_recipe(plan, case, before)
    records, accepted, conflicts, totals, stats = rebuild(inbox, plan, keys, trace["headers"], case)
    compare(trace["counts"], totals, "partition counts")
    with files["coordinates.jsonl"].open(encoding="utf-8", newline="") as ledger:
        for (sheet, ordinal), cells in records.items():
            for name, expected in cells.items():
                raw = ledger.readline()
                demand(raw, f"Missing coordinate {sheet} record {ordinal} column {name}")
                compare(decode(raw), expected, f"{sheet} record {ordinal} column {name}")
        demand(ledger.readline() == "", "Unexpected extra coordinate")
    for filename, expected in (("accepted.csv", accepted), ("conflicts.csv", conflicts)):
        with files[filename].open(encoding="utf-8", newline="") as stream:
            actual = list(csv.reader(stream, strict=True))
        compare(actual, expected, filename)
    from _quality import ledgers
    for name, payload in ledgers(cell for row in records.values() for cell in row.values()).items():
        demand(files[name].read_bytes() == payload, "Quality ledger changed: " + name)
    warnings = review_bundle(files, trace, records, totals, stats, keys)
    check_result(case, trace, stats, totals, decode(files["result.json"].read_bytes()), files, selected, warnings)
    compare(snapshot(inbox), before, "input checksums after replay")
    return totals


def main():
    parser = argparse.ArgumentParser(description="Recompute every cell and row disposition from source tables.")
    parser.add_argument("--inbox", type=Path, default=Path("/input"), help="original read-only case directory")
    parser.add_argument("--publish", type=Path, default=Path("/app/output"), help="release to inspect")
    parser.add_argument("--stage", type=Path, default=Path("/app/work"), help="diverted evidence when restricted")
    args = parser.parse_args()
    try:
        counts = replay(args.inbox.resolve(), args.publish.resolve(), args.stage.resolve())
    except (ArithmeticError, AttributeError, IndexError, KeyError, OSError, RuntimeError,
            TypeError, ValueError, re.error, csv.Error) as problem:
        print(f"Cell audit failed: {problem}", file=sys.stderr)
        return 2
    print(f"Verified {counts['coordinates']} cells across {counts['records']} source records.")
    return 0


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(main, checking=True))

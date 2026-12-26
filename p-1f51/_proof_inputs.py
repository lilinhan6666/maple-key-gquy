import sys; sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path


def read_text_input(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def distinct(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate JSON name")
    return obj


def invalid_token(token):
    raise ValueError("Invalid JSON constant")


def unpack(path):
    require(path.is_file() and not path.is_symlink(), "Missing regular file " + path.name)
    return json.loads(read_text_input(path), object_pairs_hook=distinct,
                      parse_constant=invalid_token)


def commit(path, content):
    if not isinstance(content, (str, bytes)):
        content = json.dumps(content, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(f.name)
    try:
        with f:
            f.write(content.encode("utf-8") if isinstance(content, str) else content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def checksum(path):
    require(path.is_file() and not path.is_symlink(), "Expected a regular file")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(524288), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest(root):
    stack, hashes = [root], {}
    while stack:
        item = stack.pop()
        info = item.lstat()
        require(not (item.is_symlink() or getattr(info, "st_file_attributes", 0) & 1024),
                "Links are not supported in the input directory")
        if stat.S_ISDIR(info.st_mode):
            stack.extend(item.iterdir())
        else:
            require(stat.S_ISREG(info.st_mode), "Unexpected special input file")
            hashes[item.relative_to(root).as_posix()] = checksum(item)
    return dict(sorted(hashes.items()))


def same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def fields(contract):
    from _bundle import schema
    contract = schema(contract)
    if isinstance(contract, dict) and set(contract) in ({"fields"}, {"required_fields"}):
        members = next(iter(contract.values()))
        if isinstance(members, (dict, list)):
            contract = members
    if isinstance(contract, list):
        names = [k["name"] if isinstance(k, dict) else k for k in contract]
    elif isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict) or isinstance(contract.get("required"), list):
            required, properties = contract.get("required", []), contract.get("properties", {})
            require(isinstance(properties, dict) and isinstance(required, list)
                    and len(set(required)) == len(required) and contract.get("type", "object") == "object",
                    "Invalid result schema")
            names = list(properties) + [name for name in required if name not in properties]
        else:
            names = list(contract)
    else:
        raise ValueError("Expected output field names or a schema")
    require(all(isinstance(key, str) and key.strip() for key in names) and len(set(names)) == len(names),
            "Invalid or repeated output fields")
    return names


def resolve(links, facts):
    if isinstance(links, list) and links:
        return [resolve(value, facts) for value in links]
    if isinstance(links, dict) and links:
        return {name: resolve(value, facts) for name, value in links.items()}
    require(isinstance(links, str) and links, "Use evidence selectors at the leaves of each link")
    if links.startswith("/"):
        require(not re.search(r"~(?![01])", links), "Malformed JSON pointer")
        links = links[1:].replace("~1", "/").replace("~0", "~")
    require(links in facts, "No verified evidence for a requested field")
    return facts[links]


def confirm_delivery(folder, names, case, record):
    """Read every required candidate from disk before committing the result last."""
    required = set(fields(case["output_contract"]))
    present = bool(names) and all((folder/name).is_file() and not (folder/name).is_symlink()
                                  and (folder/name).stat().st_size > 0 for name in names)
    bound = required <= record.keys() and all(record[k] is not None for k in required)
    record["all_present"] = present and bound
    require(record["all_present"], "Incomplete contract or missing delivery artifact")


def linked_result(case, facts, opts):
    names = fields(case["output_contract"])
    result = {"case_id": case["case_id"], "status": "completed"}
    result.update(all_present=False, provenance=case["artwork"],
                  uncertainty='Visual readings come from the reviewer. The pixel audit cannot infer the wording.')
    links = {}
    for data in (case.get("proof_links", {}), unpack(opts.links) if opts.links else {}):
        require(isinstance(data, dict) and not links.keys() & data.keys(), "Invalid or repeated field links")
        links.update(data)
    for entry in opts.link:
        label, equals, route = entry.partition("=")
        require(equals and label not in links, "Assign each requested field just once")
        links[label] = route
    require(links.keys() <= set(names)-result.keys(), "Field links may only address requested evidence")
    for name in names:
        if name not in result:
            result[name] = resolve(links.setdefault(name, name), facts)
    return result, links


def resource_document(file):
    """Decode the resource table without echoing YAML parser diagnostics."""
    if not file.exists():
        return None
    content = read_text_input(file)
    if not content.strip():
        return None
    try:
        parsed = json.loads(content, object_pairs_hook=distinct)
    except json.JSONDecodeError:
        try:
            import yaml
        except ImportError as exc:
            raise ValueError("Install PyYAML to read non-JSON environment resources") from exc
        try:
            parsed = yaml.safe_load(content)
        except yaml.YAMLError:
            raise ValueError("The resources file is not valid YAML") from None
    require(parsed is None or isinstance(parsed, (dict, list)), "Expected a resource table")
    return parsed


def read_resources(file):
    parsed = resource_document(file)
    options = parsed.get("figure_proof", {}) if isinstance(parsed, dict) else {}
    require(isinstance(options, dict) and
            set(options) <= {"languages", "actions", "fonts", "max_pixels", "max_area_fraction"},
            "Unsupported figure_proof constraint")
    return options


def read_specs(root, case, hashes, dimensions):
    task = read_text_input(root / "task.md") if "task.md" in hashes else ""
    for line in task.splitlines():
        match = re.fullmatch(r"\s*(?:language|目标语言)\s*[:=：]\s*(en|zh|en-zh|zh-en)\s*", line, re.I)
        require(not match or match.group(1).lower() == case["language"], "Language conflicts with the task")
    from _figure_config import glossary, limits as active_limits
    scope, font = [unpack(root / file) if file in hashes else {}
                   for file in ("capability_scope.json", "font_rules.json")]
    terms = glossary(root, hashes, case["language"])
    require(all(isinstance(obj, dict) for obj in [scope, font, terms]), "Expected object-valued specifications")
    limits = active_limits(root)
    for name in ("languages", "actions", "fonts"):
        if name in limits:
            require(isinstance(limits[name], list) and all(isinstance(x, str) for x in limits[name]),
                    "Resource constraints require arrays of names")
    if "languages" in limits:
        require(case["language"] in limits["languages"], "Resource language lock")
    if "actions" in limits:
        require(all(label.get("action", "replace") in limits["actions"] for label in case["labels"]
                    if not label.get("not_in_figure")),
                "An edit falls outside the resource scope")
    if "fonts" in limits:
        require(font.get("family", "sans-serif") in limits["fonts"], "The requested font is unavailable")
    if "max_pixels" in limits:
        require(type(limits["max_pixels"]) is int and dimensions[0]*dimensions[1] <= limits["max_pixels"],
                "Figure exceeds the configured pixel limit")
    if "max_area_fraction" in limits:
        limit = limits["max_area_fraction"]
        require(type(limit) in (int, float) and 0 < limit < 1, "Invalid resource area limit")
        scope["max_area_fraction"] = min(scope.get("max_area_fraction", 1.0), limit)
    return scope, font, terms


def instructions(language, font, entries, scenario="targeted_typo", protected_terms=(), canvas=None):
    family = font.get("family", "sans-serif")
    if language == "en" and re.search(r"[\u3400-\u9fff]", family):
        family = "match the source lettering"
    stacking = {"zh-en": "Stack Chinese above English.", "en-zh": "Stack English above Chinese.",
                "en": "Keep all lettering in English.", "zh": "Use Simplified Chinese for approved translations."}
    rows = [
        "# Full-canvas native image edit",
        "Edit the supplied original in place. Freeze axes, curves, markers, connectors, arrows, legends, "
        "colors, panel geometry and all unrelated pixels. Match the typeface, weight, baseline, ink and anti-aliasing.",
        "Scenario " + scenario + ". Use exactly the approved target language, independent of the brief.",
        f"Language: {language}. Font: {family}.",
        "Lock the aspect ratio and all four edges. Return one full-resolution candidate.png"
        + (f" at {canvas[0]} × {canvas[1]} px" if canvas else "")
        + ". Keep wide banners wide. No padding, cropping, stretching or square canvas.",
        ("Use only the approved translations. " if scenario == "glossary_translate" or language != "en"
         else "Never translate. ") + stacking[language],
        "Preserve these English terms verbatim, including in translated labels. keep_as_english: "
        + json.dumps(list(protected_terms), ensure_ascii=False),
        "Copy target glyphs literally. Examples only: CO₂, 10⁻³, μ (U+03BC), µ (U+00B5), −, ±, ≤, °C, Δ, ×. "
        "Do not add examples or absent glossary items. Skip a source label if it is not in the figure.",
        "For wrap, balance exactly two lines at the supplied semantic break. Never split a value and unit, "
        "(n = 6), p < 0.05 or a chemical formula. Erase only the authorized threshold or label. "
        "Restore the underlying fill without ghost ink, seams or white boxes.",
        "Coordinates are left, top, right, bottom in pixels. A null region means locate the source text visually. "
        "Do not print instructions, coordinates or review marks.",
        "", "## Approved edits",
    ]
    from _pixels import prompt_line
    for number, entry in enumerate((r for r in entries if not r.get("not_in_figure")), 1):
        rows.append(f"{number}. " + prompt_line(entry))
        fields = {"region": None if entry.get("unlocated") else entry["box"], "action": entry["action"],
                  "lines": entry["lines"], "size_px": entry["size_px"]}
        if language != "en" or not re.search(r"[\u3400-\u9fff]", entry["original"]):
            fields["original"] = entry["original"]
        rows.append(json.dumps(fields, ensure_ascii=False, separators=(",", ":")))
    compiled = "\n".join(rows) + "\n"
    if language == "en":
        require(not re.search(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]", compiled),
                "Non-English prompt content in an English job")
    return compiled


if __name__ == "__main__":
    argparse.ArgumentParser(description="Input validation and field binding for proof.py.").print_help()

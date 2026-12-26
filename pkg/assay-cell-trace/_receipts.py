import sys; sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path


def unique_fields(pairs):
    mapping = dict(pairs)
    if len(mapping) != len(pairs):
        raise ValueError("A JSON key occurs twice")
    return mapping


def bad_constant(symbol):
    raise ValueError("Unsupported JSON number " + symbol)


def read_text(file):
    raw = file.read_bytes()
    return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")


def read_object(file):
    if file.is_symlink() or not file.is_file():
        raise ValueError("Expected a regular file for " + file.name)
    return json.loads(read_text(file), object_pairs_hook=unique_fields,
                      parse_constant=bad_constant)


def replace_file(file, body):
    if not isinstance(body, (bytes, str)):
        body = json.dumps(body, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    handle = tempfile.NamedTemporaryFile(dir=file.parent, delete=False)
    scratch = Path(handle.name)
    try:
        with handle:
            handle.write(body.encode("utf-8") if isinstance(body, str) else body)
        os.replace(scratch, file)
    finally:
        scratch.unlink(missing_ok=True)


def sha(file):
    if not file.is_file() or file.is_symlink():
        raise ValueError(f"Missing or linked file {file.name}")
    digest = hashlib.sha256()
    with file.open("rb") as handle:
        for block in iter(lambda: handle.read(262144), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshots(folder):
    hashes = {}
    queue = [folder]
    while queue:
        node = queue.pop()
        attrs = node.lstat()
        if node.is_symlink() or getattr(attrs, "st_file_attributes", 0) & 1024:
            raise ValueError("Linked input content is unsupported")
        if stat.S_ISDIR(attrs.st_mode):
            queue.extend(node.iterdir())
        elif stat.S_ISREG(attrs.st_mode):
            hashes[node.relative_to(folder).as_posix()] = sha(node)
        else:
            raise ValueError("Unexpected device in input tree")
    return dict(sorted(hashes.items()))


ARTIFACTS = ("accepted.csv", "conflicts.csv", "coordinates.jsonl", "row_audit.csv", "state_audit.csv",
             "missing.json", "duplicates.json", "mismatches.json", "outliers.json",
             "report.md", "lineage.json", "reproduce.py", "result.json")


def files_for(contract):
    if not isinstance(contract, dict) or "allowed_files" not in contract:
        return ARTIFACTS
    selected = contract["allowed_files"]
    if (not isinstance(selected, list) or "result.json" not in selected
            or any(name not in ARTIFACTS for name in selected) or len(set(selected)) != len(selected)):
        raise ValueError("allowed_files must list known artifact names including result.json")
    return tuple(name for name in ARTIFACTS if name in selected)


def delivery_keys(declaration):
    if isinstance(declaration, dict):
        declaration = {key: value for key, value in declaration.items() if key != "allowed_files"}
    if isinstance(declaration, dict) and set(declaration) in ({"required_fields"}, {"fields"}):
        child = next(iter(declaration.values()))
        if isinstance(child, (list, dict)):
            declaration = child
    if isinstance(declaration, list):
        ordered = [(k["name"], k) if isinstance(k, dict) else (k, {}) for k in declaration]
        if len(dict(ordered)) != len(ordered):
            raise ValueError("Repeated contract field")
        fields = dict(ordered)
    elif isinstance(declaration, dict):
        if isinstance(declaration.get("properties"), dict) or isinstance(declaration.get("required"), list):
            names = declaration.get("required", [])
            specs = declaration.get("properties", {})
            if (declaration.get("type", "object") != "object" or not isinstance(names, list)
                    or len(names) != len(set(names)) or not isinstance(specs, dict)):
                raise ValueError("Malformed result schema")
            fields = {**dict.fromkeys(names, {}), **specs}
        else:
            fields = declaration
    else:
        raise ValueError("Expected a list, field map or result schema")
    if not all(isinstance(key, str) and key.strip() for key in fields):
        raise ValueError("Result names cannot be empty")
    return fields


def route(mapping, data):
    if isinstance(mapping, dict) and mapping:
        return {k: route(v, data) for k, v in mapping.items()}
    if isinstance(mapping, list) and mapping:
        return [route(item, data) for item in mapping]
    if not isinstance(mapping, str) or not mapping:
        raise ValueError("Supply an evidence selector for each result")
    if mapping.startswith("/"):
        if re.search(r"~(?![01])", mapping):
            raise ValueError("Invalid JSON pointer")
        steps = [s.replace("~1", "/").replace("~0", "~") for s in mapping[1:].split("/")]
    else:
        steps = mapping.split(".")
    for step in steps:
        if not isinstance(data, dict) or step not in data:
            raise ValueError("No verified cleaning evidence for " + mapping)
        data = data[step]
    return data


def assign(case, additions, evidence):
    names = delivery_keys(case["output_contract"])
    final = {"case_id": case["case_id"], "status": "completed", "all_present": False,
             "provenance": "lineage.json",
             "uncertainty": "Reported spreads and intervals retain their source meaning. No imputation."}
    closed = isinstance(case["output_contract"], dict) and case["output_contract"].get("additionalProperties") is False
    if evidence["warnings"] and "warnings" not in names and not closed:
        final["warnings"] = evidence["warnings"]
    if "lineage.json" not in files_for(case["output_contract"]):
        final["provenance"] = "stage/evidence/lineage.json"
    final["provenance"] = case.get("_delivery_names", {}).get("lineage.json", final["provenance"])
    links = dict(case.get("cell_links", {}))
    for name, path in additions.items():
        if name in links:
            raise ValueError("Duplicate field link " + name)
        links[name] = path
    if not links.keys() <= names.keys() - final.keys():
        raise ValueError("Link only requested fields other than status and case_id")
    for key in names:
        if key not in final:
            if key not in links and key not in evidence:
                raise ValueError(f"Missing link for {key!r}")
            final[key] = route(links.setdefault(key, key), evidence)
    # The independent candidate gate validates descriptor types and nested requirements.
    return final, links


if __name__ == "__main__":
    argparse.ArgumentParser(description="File integrity and output fields for clean_grid.py.").print_help()

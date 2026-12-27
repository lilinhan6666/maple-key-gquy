import sys; sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import re
import stat
import zlib
from pathlib import Path

try:
    from PIL import Image, ImageChops
except ImportError:
    Image = ImageChops = None


def read_text_input(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def must(condition, message):
    if not condition:
        raise ValueError(message)


def equal(observed, required, location):
    must(type(observed) is type(required), f"Wrong type at {location}")
    if isinstance(required, dict):
        must(observed.keys() == required.keys(), f"Unexpected or absent field at {location}")
        for key, value in required.items():
            equal(observed[key], value, f"{location}.{key}")
    elif isinstance(required, list):
        must(len(observed) == len(required), f"Incorrect length at {location}")
        for i, item in enumerate(required):
            equal(observed[i], item, f"{location}[{i}]")
    else:
        must(observed == required, f"Disagreement at {location}")


def duplicates(pairs):
    mapping = dict(pairs)
    must(len(mapping) == len(pairs), "Duplicate field in JSON")
    return mapping


def reject_number(token):
    raise ValueError("Nonfinite number in JSON")


def verify_path(path, directory=False):
    traits = path.lstat()
    must(not (getattr(traits, "st_file_attributes", 0) & 1024 or stat.S_ISLNK(traits.st_mode)),
         "Linked files are unsupported")
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    must(expected(traits.st_mode), "Incomplete or nonregular proof artifact")


def read(path):
    verify_path(path)
    return json.loads(read_text_input(path), object_pairs_hook=duplicates,
                      parse_constant=reject_number)


def sha256(path):
    verify_path(path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def inventory(root):
    directories, seals = [root], {}
    while directories:
        directory = directories.pop()
        verify_path(directory, True)
        for file in directory.iterdir():
            if file.is_dir():
                directories.append(file)
            else:
                seals[file.relative_to(root).as_posix()] = sha256(file)
    return seals


def unpack_contract(contract):
    from _bundle import schema
    contract = schema(contract)
    if isinstance(contract, dict) and set(contract) in ({"fields"}, {"required_fields"}):
        payload = next(iter(contract.values()))
        if isinstance(payload, (list, dict)):
            contract = payload
    if isinstance(contract, list):
        fields = {}
        for item in contract:
            name = item["name"] if isinstance(item, dict) else item
            must(name not in fields, "Ambiguous output name")
            fields[name] = item if isinstance(item, dict) else {}
    else:
        must(type(contract) is dict, "Unrecognized output contract")
        if type(contract.get("properties")) is dict or type(contract.get("required")) is list:
            names = contract.get("required", [])
            fields = contract.get("properties", {}).copy()
            must(contract.get("type", "object") == "object" and type(fields) is dict
                 and type(names) is list and len(set(names)) == len(names), "Invalid result schema")
            for name in names:
                fields.setdefault(name, {})
        else:
            fields = contract
    must(all(type(name) is str and name.strip() for name in fields), "Blank output field")
    return fields


def match_type(item, rule):
    kinds = {"integer": (int,), "number": (float, int), "string": (str,), "object": (dict,),
             "array": (list,), "null": (type(None),), "boolean": (bool,)}
    if isinstance(rule, str):
        rule = {"type": rule} if rule in kinds else {}
    must(isinstance(rule, dict), "Invalid field descriptor")
    if "type" in rule:
        options = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        kinds.update(path=(str,), file=(str,))
        must(all(t in kinds for t in options) and any(type(item) in kinds[t] for t in options),
                "Mismatch with result type declaration")
    if "const" in rule:
        equal(item, rule["const"], "contract constant")
    if "enum" in rule:
        must(isinstance(rule["enum"], list)
             and any(type(item) is type(option) and item == option for option in rule["enum"]),
             "Result is outside the allowed values")
    if type(item) in (float, int):
        must(item >= rule.get("minimum", item) and item <= rule.get("maximum", item), "Numeric bound failed")
        if "exclusiveMinimum" in rule:
            must(item > rule["exclusiveMinimum"], "Exclusive lower bound failed")
        if "exclusiveMaximum" in rule:
            must(item < rule["exclusiveMaximum"], "Exclusive upper bound failed")
    if isinstance(item, (list, str)):
        suffix = "Items" if type(item) is list else "Length"
        must(rule.get("min" + suffix, 0) <= len(item) <= rule.get("max" + suffix, len(item)),
             "Invalid string or array length")
    if isinstance(item, str) and "pattern" in rule:
        must(re.search(rule["pattern"], item), "Output does not match the requested pattern")
    if "items" in rule:
        must(type(item) is list, "Expected array of proof fields")
        for value in item:
            match_type(value, rule["items"])
    if {"properties", "additionalProperties"} & set(rule) or type(rule.get("required")) is list:
        members = rule.get("properties", {})
        names = rule.get("required", [])
        must(type(item) is dict and type(names) is list and type(members) is dict
             and set(names) <= set(item), "Inconsistent nested output")
        if rule.get("additionalProperties") is False:
            must(set(item) <= set(members), "Extra nested result attributes")
        for key in set(item) & set(members):
            match_type(item[key], members[key])


def follow(route, evidence):
    must(route, "Empty reference to proof data")
    if isinstance(route, list):
        return [follow(v, evidence) for v in route]
    if isinstance(route, dict):
        return {k: follow(v, evidence) for k, v in route.items()}
    must(isinstance(route, str), "Expected a selector for each proof field")
    if route.startswith("/"):
        must(not re.search(r"~(?![01])", route), "Invalid JSON pointer")
        fragments = [s.replace("~1", "/").replace("~0", "~") for s in route.split("/")[1:]]
    else:
        fragments = route.split(".")
    for part in fragments:
        must(isinstance(evidence, dict) and part in evidence, "Unknown proof field")
        evidence = evidence[part]
    return evidence


def result_gate(result, case, routes, picture_hash, changed_pixels, mode, warnings, text_only=False, verified=True,
                payload=None):
    from _figure_config import as_field, labels_file, native
    spec = unpack_contract(case["output_contract"])
    declared = case.get("proof_links", {})
    from _proof_inputs import delivery_state
    must(isinstance(payload, dict), "Missing label verification evidence")
    status, uncertainty = delivery_state(payload)
    reserved = {"case_id": case["case_id"], "status": status, "provenance": case["artwork"],
                "uncertainty": uncertainty,
                "all_present": all(key in result and result[key] is not None for key in spec)}
    if text_only or native(case):
        for key in ("visual_verified", "all_verified"):
            if key not in spec:
                reserved[key] = payload[key]
    if text_only and "text_only" not in spec:
        reserved["text_only"] = True
    contract = case["output_contract"]
    closed = isinstance(contract, dict) and contract.get("additionalProperties") is False
    if warnings and (not closed or status == "needs_review") and "warnings" not in spec:
        reserved["warnings"] = warnings
    must(reserved["all_present"], "Incomplete result binding")
    must(type(routes) is dict and type(declared) is dict and
         routes.keys() == spec.keys() - reserved.keys(), "Bindings must cover the exact contract")
    for key, route in declared.items():
        equal(routes[key], route, "proof_links")
    facts = {"figure": case["filename"], "reviewed": len(case["labels"]),
             "erased": sum(x["action"] == "erase" for x in case["labels"]),
             "language": case["language"], "changed_pixels": changed_pixels, "sha256": picture_hash,
             "edit_mode": mode, "warnings": warnings}
    facts["visual_verified"] = verified
    facts["text_only"] = text_only
    if payload is not None:
        facts.update({key: payload[key] for key in ("all_verified", "verified_count", "total_labels", "blocking_defects")})
    if text_only:
        facts.update(reviewed=payload["verified_count"], erased=sum(c.get("erased", False) for c in payload["checks"]))
    if native(case):
        facts["figure"] = as_field(case, "figure", case["filename"])
        facts["labels_check"] = as_field(case, "labels_check", labels_file(case))
    if "warnings" in spec and mode == "full_frame":
        equal(result["warnings"], warnings, "pixel warnings")
    values = {key: follow(path, facts) for key, path in routes.items()}
    equal(result, {**reserved, **values}, "result.json")
    for key, descriptor in spec.items():
        match_type(result[key], descriptor)


def clean_png(path, delivery):
    remaining = path.stat().st_size - 8
    with path.open("rb") as stream:
        must(stream.read(8) == bytes.fromhex("89504e470d0a1a0a"), "Invalid PNG signature")
        while remaining >= 12:
            size = int.from_bytes(stream.read(4), "big")
            kind = stream.read(4)
            must(size <= remaining-12, "PNG chunk truncated")
            payload = stream.read(size)
            checksum = stream.read(4)
            must(zlib.crc32(payload, zlib.crc32(kind)).to_bytes(4, "big") == checksum,
                 "Incorrect PNG chunk checksum")
            remaining -= size+12
            if delivery:
                must(kind in b"IHDR IDAT IEND PLTE pHYs gAMA cHRM sRGB iCCP sBIT".split(),
                     "Unsafe ancillary PNG metadata")
            if kind == b"IHDR":
                must(size == 13 and payload[8:10] in (b"\x08\x02", b"\x08\x06"), "Expected 8-bit PNG")
            if kind == b"IEND":
                must(size == remaining == 0, "PNG has a trailing payload")
                return
    raise ValueError("Missing PNG end marker")


def open_png(path, modes, dimensions=None):
    verify_path(path)
    clean_png(path, dimensions is not None)
    try:
        opened = Image.open(path, formats=["PNG"])
    except Image.DecompressionBombError as issue:
        raise ValueError("PNG exceeds the safe decoder size") from issue
    with opened as src:
        must(src.format == "PNG" and src.mode in modes and getattr(src, "n_frames", 1) == 1,
             "Expected a single RGB or RGBA PNG image")
        must("transparency" not in src.info, "Use explicit RGBA for transparency")
        must(src.getexif().get(274, 1) == 1, "Non-identity orientation")
        if dimensions is not None:
            must(src.size == dimensions, "The proof image has incorrect dimensions")
        src.load()
        return src.copy()


def visible(image):
    white = Image.new("RGBA", image.size, (255, 255, 255, 255))
    return Image.alpha_composite(white, image.convert("RGBA")).convert("RGB")


def check_strip(file, before, after, region):
    """Cross-check all three panels against the two files from disk, including every zoom pixel."""
    left, top, right, bottom = region
    column, height = 3*(right-left), 3*(bottom-top)
    strip = open_png(file, {"RGB"}, (3*column, height))
    a, b = before.crop(region), after.crop(region)
    difference = ImageChops.difference(a, b)
    nearest = getattr(Image, "Resampling", Image).NEAREST
    for index, original in enumerate((a, b, difference)):
        zoomed = original.resize((column, height), nearest)
        supplied = strip.crop((column*index, 0, column*(index+1), height))
        must(not ImageChops.difference(zoomed, supplied).getbbox(),
             "Incorrect before, after or difference panel at 3x")
    return max(high for low, high in difference.getextrema())


def count_changes(original, final, labels, edit_mode="full_frame", report=None, scenario="targeted_typo",
                  *, strict_exterior=False):
    from _pixels import native_review
    must(edit_mode in ("local_patch", "full_frame"), "Unknown pixel review mode")
    total, stats = native_review(original, final, labels, scenario,
                                 strict_exterior=edit_mode == "local_patch" or strict_exterior)
    if report is not None:
        report.update(stats)
    if edit_mode == "full_frame":
        return total
    bands = ImageChops.difference(original.convert("RGBA"), final.convert("RGBA")).split()
    mask = bands[0]
    for channel in bands[1:]:
        mask = ImageChops.lighter(mask, channel)
    total = sum(mask.histogram()[1:])
    for entry in labels:
        if entry["action"] != "keep":
            mask.paste(0, tuple(entry["box"]))
    must(not mask.getbbox(), "Pixel change outside the editable boxes")
    return total


def readback(stage, before, after, labels, image_hash, mode, text_only=False, language="en"):
    """Verify the printed proof pixels independently. Readings may be incomplete or stale."""
    from _pixels import normalized
    from _bundle import strip_view
    folder = stage / "strips"
    verify_path(folder, True)
    must({f.name for f in folder.iterdir()} == {e["key"] + ".png" for e in labels},
         "Incomplete or unexpected strip inventory")
    left = visible(before)
    right = normalized(before, after) if mode == "full_frame" else visible(after)
    checked = {}
    for item in labels:
        strip = folder / (item["key"] + ".png")
        region = tuple(item["box"])
        if region in checked:
            equal(sha256(strip), checked[region], "shared proof panel")
            continue
        peak = check_strip(strip, *strip_view(item, left, right))
        checked[region] = sha256(strip)
        if mode == "local_patch" and not item.get("not_in_figure"):
            must((peak > 1) == (item["action"] != "keep"), "Invalid exact patch")
    if text_only:
        # OCR may be unavailable on a second machine. Bind the recorded readings to
        # these strips and preserve their provenance instead of rerunning another OCR.
        review = read(stage/"review.json")
        equal(review["image_sha256"], image_hash, "text-only figure")
        equal(review["zoom"], 3, "proof zoom")
        keys = {item["key"] for item in labels}
        must(isinstance(review["ocr"], dict) and review["ocr"].keys() <= keys
             and all(isinstance(v, str) for v in review["ocr"].values()), "Invalid recorded OCR")
        for entry in review["entries"]:
            equal(entry["strip_sha256"], sha256(folder/(entry["key"]+".png")), "text-only proof")
            must(entry.get("observed_text") is None and not entry.get("erased"),
                 "Unobserved text cannot be signed off")


def fold(text):
    from _pixels import fold as visible_text
    return visible_text(text)


def wording(request, glossary, language, scenario=None, protected_terms=()):
    from _lettering import _approved
    return _approved(request, glossary, language, scenario, protected_terms)


def validate_ledger(case, entries, scope, font, glossary, size):
    """Recompute line breaks and constraints from the original case, never from the ledger."""
    from _lettering import plan
    equal(entries, plan(case, scope, font, glossary, *size), "approved lettering plan")


def verify_instruction_file(stage, entries, case, font, expected_hash, canvas):
    from _proof_inputs import instructions
    prompt = instructions(case["language"], font, entries, case["scenario"], case["protected_terms"], canvas)
    for name in ("instructions.txt", "edit_prompt.md"):
        equal(sha256(stage/name), expected_hash, name + " hash")
        equal((stage/name).read_bytes(), prompt.encode("utf-8"), name)


def audit(inbox, stage, publish):
    from _bundle import proof_names, view, publication
    from _figure_config import defaults
    from _m3 import load_case, native as project_case
    case = project_case(defaults(load_case(inbox, read), inbox))
    if case["artwork"].lower().endswith(".svg"):
        from _vector import verify_svg
        return verify_svg(inbox, stage, publish, case)
    names = proof_names(case) | {"result.json", case["filename"]}
    must(case["filename"] in publication(case, names), "Missing authorized PNG")
    if set(p.name for p in publish.iterdir()) == names:
        return inspect_bundle(inbox, stage, publish)
    with view(case, publish, stage, names) as evidence:
        return inspect_bundle(inbox, stage, evidence)


def inspect_bundle(inbox, stage, publish):
    from _bundle import label_report, proof_names, proof_evidence, verify_files
    from _figure_config import defaults, located
    from _proof_inputs import read_specs
    from _pixels import load_art
    must(Image is not None, "Install Pillow to verify figure pixels")
    for folder in (stage, publish):
        must(inbox != folder and inbox not in folder.parents and folder not in inbox.parents,
             "Keep the input tree separate from generated material")
        verify_path(folder, True)
    must(publish != stage and publish not in stage.parents, "Use separate proof and publication directories")
    seals = inventory(inbox)
    must("case.json" in seals, "Missing case")
    from _m3 import load_case, native as project_case
    case = project_case(defaults(load_case(inbox, read), inbox))
    must(type(case["case_id"]) in (int, str), "Unrecognized case identifier")
    art, filename = case["artwork"], case["filename"]
    must(art in seals and art.lower().endswith((".png", ".jpg", ".jpeg")) and not re.search(r"[\\:\x00-\x1f]", art),
         "Unknown input artwork")
    must(type(filename) is str and filename.lower().endswith(".png") and not filename.startswith(".")
         and not re.search(r'[:\\/*?"<>|\x00-\x1f]', filename) and filename.strip() == filename
         and not re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", filename, re.I),
         "Expected one safe PNG output name")
    must({p.name for p in publish.iterdir()} == proof_names(case) | {filename, "result.json"},
         "Unexpected figure inventory")
    source = load_art(inbox / art)
    scope, font, glossary = read_specs(inbox, case, seals, source.size)
    case = located(case, source.size, glossary)
    final_hash = sha256(publish / filename)
    request = read(stage / "edit_request.json")
    if case.get("edit_mode", request.get("edit_mode", "full_frame")) == "full_frame":
        clean_png(publish / filename, True)
        final = load_art(publish / filename)
    else:
        final = open_png(publish / filename, {source.mode}, source.size)
        must(all(source.info.get(k) == final.info.get(k) for k in ("icc_profile", "gamma", "chromaticity", "srgb")),
             "Color profile mismatch")
    base = {"case_id": case["case_id"], "language": case["language"], "filename": filename,
            "artwork": art, "input_hashes": seals, "canvas": list(source.size)}
    equal(read(stage / "inspection.json"), base, "inspection")
    ledger = read(stage / "ledger.json")
    entries = ledger["labels"]
    equal({key: val for key, val in ledger.items() if key != "labels"}, base, "ledger")
    validate_ledger(case, entries, scope, font, glossary, source.size)
    dispatch = read(stage / "dispatch.json")
    must(set(dispatch) == {"instruction_sha256", "links"}, "Incomplete dispatch record")
    verify_instruction_file(stage, entries, case, font, dispatch["instruction_sha256"], source.size)
    expected_request = {
        "mode": "native_image_edit", "source": art, "source_sha256": seals[art],
        "language": case["language"], "instructions": "edit_prompt.md", "protected_terms": case["protected_terms"],
        "instructions_sha256": dispatch["instruction_sha256"], "return_file": "candidate.png",
        "regions": [row["box"] for row in entries if row["action"] != "keep" and not row.get("unlocated")],
    }
    request = read(stage / "edit_request.json")
    mode = case.get("edit_mode", request.get("edit_mode", "full_frame"))
    must(mode in ("local_patch", "full_frame"), "Unknown edit mode")
    expected_request["edit_mode"] = mode
    equal(request, expected_request, "native edit request")
    stats = {}
    from _rescue import clean_record, check_lock
    rescue = clean_record(stage, final_hash)
    if mode == "full_frame":
        from _pixels import composite_requested, reviewed_return
        raw_hash = read(stage/"pixel_review.json")["candidate"]["image_sha256"]
        must(isinstance(raw_hash, str) and re.fullmatch("[0-9a-f]{64}", raw_hash), "Invalid model return digest")
        archive = stage/"native_returns"
        verify_path(archive, True)
        path = archive/(raw_hash+".png")
        equal(sha256(path), raw_hash, "archived model return")
        clean_png(path, True)
        model = load_art(path)
        expected, details, raw = reviewed_return(
            source, model, entries, case["scenario"], exact=bool(rescue),
            allow_composite=composite_requested(case, scope))
        must(expected.size == final.size and expected.mode == final.mode and
             expected.tobytes() == final.tobytes(), "Publication differs from the reconstructed model edit")
        if not details["applied"] and not details["resized"]:
            equal(final_hash, raw_hash, "unaltered full-canvas return")
    strict = bool(rescue) or (mode == "full_frame" and details["applied"] is True)
    total = count_changes(source, final, entries, mode, stats, case["scenario"], strict_exterior=strict)
    if mode == "full_frame":
        stats.update(candidate=dict(raw, image_sha256=raw_hash), composite=details)
        stats["warnings"] = list(dict.fromkeys(raw["warnings"] + stats["warnings"]))
    if rescue:
        check_lock(stage, inbox, source, final, entries, rescue, stats)
    if any(entry["size_px"] == font.get("min_px", 12) for entry in entries):
        stats.setdefault("warnings", []).append("Inspect labels at the minimum approved font size.")
    review = read(stage/"review.json")
    text_only = review.get("text_only") is True
    equal(read(stage / "pixel_review.json"), dict(stats, image_sha256=final_hash, edit_mode=mode),
          "background review")
    strip_hashes = {e["key"]: sha256(stage/"strips"/(e["key"]+".png")) for e in entries}
    payload = label_report(case, entries, review, mode, stats.get("warnings", []), stats, final_hash, strip_hashes)
    warnings = payload["warnings"]
    verify_files(publish, proof_evidence(case, entries, review, dispatch["links"], mode, warnings, payload, stage))
    readback(stage, source, final, entries, final_hash, mode, text_only, case["language"])
    result_gate(read(publish / "result.json"), case, dispatch["links"], final_hash, total,
                mode, warnings, text_only, payload["visual_verified"], payload)
    equal(sha256(publish / filename), final_hash, "final PNG after verification")
    equal(inventory(inbox), seals, "original input fingerprints")
    return len(entries), total


def main():
    cli = argparse.ArgumentParser(description="Independently verify exact wording, 3x review strips and figure pixels.")
    cli.add_argument("--inbox", type=Path, default=Path("/input"))
    cli.add_argument("--stage", type=Path, default=Path("/app/work"))
    cli.add_argument("--publish", type=Path, default=Path("/app/output"))
    args = cli.parse_args()
    try:
        labels, changed = audit(args.inbox.resolve(), args.stage.resolve(), args.publish.resolve())
    except (ArithmeticError, AttributeError, KeyError, IndexError, OSError, RuntimeError, TypeError, re.error,
            ValueError, SyntaxError) as issue:
        # Untrusted parser diagnostics can contain input values and credentials.
        message = str(issue) if type(issue) is ValueError else "Unreadable or inconsistent figure evidence"
        print("Figure verification failed: " + message, file=sys.stderr)
        return 2
    print(f"Verified label records ({labels}) and edited pixel count ({changed}).")
    return 0


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(main, checking=True))

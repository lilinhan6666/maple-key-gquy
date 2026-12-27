import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

from pathlib import Path
import argparse
import io
import re
import subprocess
from _m3 import plan_args
import zlib

from _proof_inputs import confirm_delivery
from _lettering import plan
from _observations import collect
from _rescue import check_lock, clean_record, grid, typeset, under_work
from _pixels import canonical_png, load_art, native_review, normalized, reviewed_return
from _bundle import label_report, proof_names, install, proof_evidence, publication, strip_view
from _figure_config import as_field, defaults, discover, labels_file, located, native
from _adaptive import composite, context, diagnostics, png, proof_strip, route, touch_up
from _proof_inputs import (checksum, commit, fields, instructions, linked_result,
                           manifest, read_specs, require, same, unpack)


def library():
    try:
        from PIL import Image, ImageChops
    except ImportError as exc:
        raise ValueError("Install Pillow to inspect PNGs and produce review strips") from exc
    return Image, ImageChops


def check_container(path, revision):
    # The decoder can hide 16-bit changes and ignore metadata after the last image chunk.
    allowed = {b"IHDR", b"IDAT", b"IEND", b"PLTE", b"pHYs", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT"}
    with path.open("rb") as stream:
        require(stream.read(8) == b"\x89PNG\r\n\x1a\n", "Invalid PNG signature")
        while True:
            header = stream.read(8)
            require(len(header) == 8, "Missing PNG chunk")
            length, kind = int.from_bytes(header[:4], "big"), header[4:]
            require(not revision or kind in allowed, "Remove private, text or orientation metadata from the revision")
            require(length <= path.stat().st_size - stream.tell() - 4, "Truncated PNG")
            data = stream.read(length)
            crc = int.from_bytes(stream.read(4), "big")
            require(crc == zlib.crc32(data, zlib.crc32(kind)), "PNG checksum failed")
            if kind == b"IHDR":
                require(length == 13 and data[8] == 8 and data[9] in (2, 6), "Use 8-bit RGB or RGBA PNG")
            if kind == b"IEND":
                require(not length and not stream.read(1), "Unexpected data after the PNG")
                break


def open_panel(path, revision=False):
    Image, _ = library()
    require(path.is_file() and not path.is_symlink(), "Missing regular PNG image")
    check_container(path, revision)
    try:
        with Image.open(path, formats=["PNG"]) as panel:
            require(panel.mode in ("RGB", "RGBA") and getattr(panel, "n_frames", 1) == 1,
                    "Supply a single-frame RGB or RGBA PNG")
            require("transparency" not in panel.info, "Convert indexed transparency to an explicit alpha channel")
            require(panel.getexif().get(274, 1) == 1, "Normalize the source PNG orientation first")
            panel.load()
            return panel.copy()
    except Image.DecompressionBombError as exc:
        raise ValueError("Image exceeds the safe decoder size") from exc


def flatten(image):
    Image, _ = library()
    base = Image.new("RGBA", image.size, "white")
    return Image.alpha_composite(base, image.convert("RGBA")).convert("RGB")


def compare_panels(original, revised, labels, mode="full_frame", report=None, scenario="targeted_typo",
                   *, strict_exterior=False):
    Image, ImageChops = library()
    if mode == "local_patch":
        require((original.mode, original.size) == (revised.mode, revised.size),
            "The revision changed the pixel format or canvas")
    for attribute in (("icc_profile", "gamma", "srgb", "chromaticity") if mode == "local_patch" else ()):
        require(original.info.get(attribute) == revised.info.get(attribute), "The PNG color profile changed")
    require(mode == "full_frame" or any(item["action"] != "keep" for item in labels), "Local correction needs a box")
    require(mode in ("local_patch", "full_frame"), "Choose local_patch or full_frame for edit_mode")
    changed, stats = native_review(original, revised, labels, scenario,
                                   strict_exterior=mode == "local_patch" or strict_exterior)
    if report is not None:
        report.update(stats)
    if mode == "local_patch":
        channels = ImageChops.difference(original.convert("RGBA"), revised.convert("RGBA")).split()
        largest = channels[0]
        for channel in channels[1:]:
            largest = ImageChops.lighter(largest, channel)
        changed = largest.width*largest.height - largest.histogram()[0]
    require(mode == "full_frame" or changed > 0, "The revision contains no pixel changes")
    before = flatten(original)
    after = normalized(original, revised) if mode == "full_frame" else flatten(revised)
    for row in labels:
        if row["action"] == "keep":
            continue
        box = tuple(row["box"])
        difference = ImageChops.difference(before.crop(box), after.crop(box))
        threshold = 12 if mode == "full_frame" else 1
        require(mode == "full_frame" or any(high > threshold for _, high in difference.getextrema()),
                "An editable region has no visible change beyond the noise threshold")
        if mode == "local_patch":
            largest.paste(0, box)
    if mode == "local_patch":
        require(largest.getbbox() is None, "A pixel outside the approved edits has changed")
    return changed, before, after


def restore_fringe(original, revised, labels, approval, digest, mode):
    """Restore only named stray pixels outside approved edits. Preserve the native draft."""
    require(type(approval) is dict and set(approval) == {"image_sha256", "pixels"}
            and approval["image_sha256"] == digest, "Identify the exact reviewed PNG")
    coords = approval["pixels"]
    require(isinstance(coords, list) and 1 <= len(coords) <= 256, "Specify up to 256 individual pixels")
    require(original.mode == revised.mode and original.size == revised.size, "Candidate dimensions changed")
    output = revised.copy()
    for pair in coords:
        require(type(pair) is list and len(pair) == 2 and all(type(v) is int for v in pair),
                "Use integer x and y coordinates")
        x, y = pair
        require(0 <= x < output.width and 0 <= y < output.height, "Pixel outside the image")
        for row in labels:
            a, b, c, d = row["box"]
            require(not (a <= x < c and b <= y < d), "Never repair a label inside its review box")
        old = original.getpixel((x, y))
        require(old != output.getpixel((x, y)), "Pixel is unchanged or repeated")
        output.putpixel((x, y), old)
    compare_panels(original, output, labels, mode)
    stream = io.BytesIO()
    output.save(stream, "PNG")
    return stream.getvalue()


def worksheet(stage, labels, before, after, image_hash):
    directory = stage / "strips"
    require(not directory.is_symlink() and directory.resolve().parent == stage, "Use a local strips folder")
    directory.mkdir(exist_ok=True)
    allowed = {row["key"] + ".png" for row in labels}
    require(all(p.name in allowed and p.is_file() and not p.is_symlink() for p in directory.iterdir()),
            "Use a separate work directory for each figure")
    entries, full_panel = [], None
    for row in labels:
        destination = directory / (row["key"] + ".png")
        if row.get("unlocated") and full_panel is not None:
            data = full_panel
        else:
            data = png(proof_strip(*strip_view(row, before, after)))
            if row.get("unlocated"):
                full_panel = data
        commit(destination, data)
        entry = {"key": row["key"], "strip_sha256": checksum(destination)}
        if row.get("not_in_figure"):
            entry["not_in_figure"] = True
        elif row["action"] == "erase":
            entry["erased"] = False
        else:
            entry["observed_text"] = None
        entries.append(entry)
    return {"zoom": 3, "image_sha256": image_hash, "entries": entries}


def readback_template(blank, labels):
    """Bind a blank worksheet to the exact release strips without exposing target wording."""
    entries = []
    for entry, label in zip(blank["entries"], labels):
        row = dict(entry, action=label["action"])
        if "erased" in row:
            row["erased"] = None
        entries.append(row)
    return dict(blank, entries=entries)


def roots(opts):
    paths = [p.resolve() for p in (opts.inbox, opts.stage, opts.publish)]
    require(len(set(paths)) == 3 and not any(set(paths).intersection(p.parents) for p in paths),
            "Choose three separate, non-nested directories")
    inbox, work, output = paths
    from _m3 import load_case, native as project_case
    case = project_case(defaults(load_case(inbox, unpack), inbox))
    require(type(case.get("case_id")) in (str, int), "Specify an exact string or integer case_id")
    if opts.command in ("inspect", "grid"):
        work.mkdir(parents=True, exist_ok=True)
        return inbox, work, output, case
    if opts.command == "prompt-compile" and opts.edit_mode is not None:
        require(case.get("edit_mode", opts.edit_mode) == opts.edit_mode,
                "The specified edit mode conflicts with case.json")
    if opts.command in ("audit-only", "crop-context", "compose-crops", "touch-up"):
        work.mkdir(parents=True, exist_ok=True)
        return inbox, work, output, case
    output.mkdir(parents=True, exist_ok=True)
    if (output / "result.json").exists():
        previous = unpack(output / "result.json")
        require(same(previous.get("case_id"), case["case_id"]),
                "Use a dedicated publication directory for the new case")
    require({p.name for p in output.iterdir()} <= proof_names(case) | {"result.json", case.get("filename")},
            "The publication directory contains unrelated files")
    checkpoint = {"case_id": case["case_id"], "status": "partial", "all_present": False,
               "provenance": "case.json", "uncertainty": "Evidence verification pending."}
    for key in fields(case["output_contract"]):
        checkpoint.setdefault(key, None)
    # A planning rerun can retain completion only while the full proof still verifies.
    preserve = False
    advisory = opts.command in ("inspect", "plan-ledger", "prompt-compile")
    if advisory and (output/"result.json").exists() and previous.get("status") in ("completed", "needs_review"):
        check = [sys.executable, "-B", Path(__file__).with_name("audit_labels.py"),
                 "--inbox", inbox, "--stage", work, "--publish", output, *plan_args()]
        preserve = subprocess.run(check, capture_output=True).returncode == 0
        if preserve and opts.command == "prompt-compile":
            current = unpack(work / "edit_request.json").get("edit_mode", "full_frame")
            selected = opts.edit_mode or case.get("edit_mode", current)
            preserve = selected == current
            opts.edit_mode = selected
    if not preserve:
        commit(output / "result.json", checkpoint)
    work.mkdir(parents=True, exist_ok=True)
    return inbox, work, output, case


def inspect_source(root, case):
    seals = manifest(root)
    source, name = case["artwork"], case["filename"]
    require(source in seals and not re.search(r"[:\\\x00-\x1f]", source) and source.lower().endswith((".png", ".jpg", ".jpeg")),
            "Select an input-relative PNG or JPEG")
    require(isinstance(name, str) and name == name.strip() and not name.startswith(".")
            and not re.search(r"[\\/:*?\"<>|\x00-\x1f]", name) and name.lower().endswith(".png")
            and not re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", name, re.I),
            "The requested output must be a safe PNG basename")
    require(case["language"] in ("en", "zh", "en-zh", "zh-en"), "Unknown language lock")
    require(case.get("edit_mode", "full_frame") in ("local_patch", "full_frame"), "Unknown edit_mode")
    original = load_art(root / source)
    case.setdefault("labels", [])
    options = read_specs(root, case, seals, original.size)
    summary = {k: case[k] for k in ("case_id", "language", "artwork", "filename")}
    summary.update(canvas=list(original.size), input_hashes=seals)
    return original, summary, options


def prepare_return(original, revision, raw_file, work, labels, scenario, exact=False, allow_composite=True):
    """Register the return before scoring structure. Preserve the raw evidence separately."""
    candidate_hash = checksum(raw_file)
    candidate, details, raw = reviewed_return(original, revision, labels, scenario, exact=exact,
                                              allow_composite=allow_composite)
    # Keep an immutable, metadata-clean evidence file even when a later pass
    # replaces revised.png. The archive name never comes from the case.
    store = work/"native_returns"
    require(not store.is_symlink() and store.resolve().parent == work, "Use a private return directory")
    store.mkdir(exist_ok=True)
    archived = store/(candidate_hash+".png")
    if archived.exists():
        require(checksum(archived) == candidate_hash, "The archived model return changed")
    else:
        commit(archived, raw_file.read_bytes())
    require(checksum(archived) == candidate_hash == checksum(raw_file), "The model return changed")
    if details["applied"] or details["resized"]:
        target = work/"clustered.png"
        # Preserve original PNG bytes when compositing made no visible or hidden change.
        identical = (candidate.mode == revision.mode and candidate.size == revision.size
                     and candidate.tobytes() == revision.tobytes())
        if identical:
            data = archived.read_bytes()
        else:
            candidate.info.clear()
            data = png(candidate)
        commit(target, data)
    else:
        target = archived
    return candidate, target, dict(raw, image_sha256=candidate_hash), details


def final_checks(opts, root, work, output, case, approved, review, revised, digest, count, mode, stats):
    text_only = review.get("text_only") is True
    images = {r["key"]: checksum(work/"strips"/(r["key"]+".png")) for r in approved}
    report = label_report(case, approved, review, mode, stats.get("warnings", []), stats, digest, images)
    warnings = report["warnings"]
    require(set(p.name for p in output.iterdir()) <= proof_names(case) | {"result.json", case["filename"]},
            "Unexpected files in the publication directory. Use a clean destination.")
    facts = {"figure": case["filename"], "reviewed": len(approved),
             "erased": sum(label["action"] == "erase" for label in approved),
             "changed_pixels": count, "language": case["language"], "sha256": digest,
             "warnings": warnings, "edit_mode": mode}
    if native(case):
        facts["figure"] = as_field(case, "figure", case["filename"])
        facts["labels_check"] = as_field(case, "labels_check", labels_file(case))
    facts["visual_verified"] = report["visual_verified"]
    facts["text_only"] = text_only
    facts.update({key: report[key] for key in ("all_verified", "verified_count", "total_labels", "blocking_defects")})
    if text_only:
        facts.update(reviewed=report["verified_count"], erased=sum(c.get("erased", False) for c in report["checks"]))
    final, routes = linked_result(case, facts, opts)
    if native(case) or text_only:
        final["visual_verified"] = report["visual_verified"]
        final["all_verified"] = report["all_verified"]
    if text_only:
        final["text_only"] = True
    contract = case["output_contract"]
    closed = isinstance(contract, dict) and contract.get("additionalProperties") is False
    if warnings and (not closed or final["status"] == "needs_review"):
        final.setdefault("warnings", warnings)
    commit(work / "review.json", review)
    commit(work / "dispatch.json", {"links": routes, "instruction_sha256": checksum(work / "instructions.txt")})
    with Scratch() as folder:
        candidate = Path(folder)
        commit(candidate / case["filename"], revised.read_bytes())
        extras = proof_evidence(case, approved, review, routes, mode, warnings, report, work)
        for name, body in extras.items():
            commit(candidate/name, body)
        public = publication(case, {*extras, case["filename"], "result.json"})
        require(case["filename"] in public, "The contract must allow the requested figure")
        confirm_delivery(candidate, [case["filename"], *extras], case, final)
        commit(candidate / "result.json", final)
        command = [sys.executable, "-B", Path(__file__).with_name("audit_labels.py"),
                   "--inbox", root, "--stage", work, "--candidate", "--publish", candidate, *plan_args()]
        require(subprocess.run(command, check=False).returncode == 0, "Candidate failed independent verification")
        install(candidate, output, work, case, commit)
    print(f"Published label evidence for {len(approved)} approved entries. "
          f"Verified readings: {report['verified_count']}.")


def operate(opts):
    if opts.command == "inspect":
        if not discover(opts.inbox.resolve(), opts.stage.resolve(), opts.publish.resolve()):
            print("Figure intake written. Review the proposed source and any approved labels.")
            return
    root, work, output, case = roots(opts)
    if case.get("artwork", "").lower().endswith(".svg"):
        from _vector import operate_svg
        return operate_svg(opts, root, work, output, case)
    original, summary, options = inspect_source(root, case)
    if opts.command in ("inspect", "grid", "prompt-compile", "finalize", "audit-only", "touch-up"):
        commit(work/"original.png", canonical_png(root/case["artwork"], original))
    if opts.command == "grid":
        commit(work/"grid.png", png(grid(original, opts.step)))
        print(f"Saved grid.png, one line every {opts.step} source pixels.")
        return
    case = located(case, original.size, options[2])
    inspection, ledger = work / "inspection.json", work / "ledger.json"
    textfile = work / "instructions.txt"
    if opts.command == "inspect":
        require(manifest(root) == summary["input_hashes"], "The source changed during inspection")
        commit(inspection, summary)
        print(f"Inspected {original.width} by {original.height} pixels under the {case['language']} language lock")
        return
    if opts.command in ("plan-ledger", "prompt-compile", "finalize", "audit-only", "touch-up") and (plan_args() or not inspection.exists()):
        if not (work/"figure_sources.json").exists():
            discover(root, work, output)
        commit(work/"original.png", canonical_png(root/case["artwork"], original))
        # Intake can precede selection of the source artwork in a read-only case.
        require(same(unpack(work/"figure_sources.json"), summary["input_hashes"]),
                "The source files changed after inspection. Repeat inspect.")
        commit(inspection, summary)
    require(same(unpack(inspection), summary), "The case or artwork changed. Repeat inspect.")
    scope, font, terms = options
    labels = plan(case, scope, font, terms, *original.size)
    require(case.get("edit_mode", "full_frame") == "full_frame" or labels, "Local correction needs boxes")
    expected_ledger = dict(summary, labels=labels)
    # Public commands share one preparation path. A changed plan regenerates
    # its ledger and prompt together, while source changes require new intake.
    prepare = opts.command in ("plan-ledger", "prompt-compile", "finalize", "audit-only", "touch-up")
    if prepare:
        commit(ledger, expected_ledger)
        floor = font.get("min_px", 12)
        # Font-size advisories invite closer visual review but never override a valid reading.
        tight = [item["key"] for item in labels if item["lines"] and item["size_px"] == floor]
        commit(work/"advisories.json", {"at_minimum_font": tight})
        if tight:
            print("Inspect minimum-size lettering closely on the enlarged strips.")
        if opts.command == "plan-ledger":
            print(f"Planned {len(labels)} source regions")
            return
    require(same(unpack(ledger), expected_ledger), "Rebuild the label ledger from the current inputs")
    prompt = instructions(case["language"], font, labels, case["scenario"], case["protected_terms"], original.size)
    request_path = work / "edit_request.json"
    if prepare:
        prior_mode = unpack(request_path).get("edit_mode") if request_path.is_file() else None
        mode = getattr(opts, "edit_mode", None) or case.get("edit_mode") or prior_mode or "full_frame"
        commit(textfile, prompt)
        commit(work/"edit_prompt.md", prompt)
        request = {"mode": "native_image_edit", "source": case["artwork"],
               "source_sha256": summary["input_hashes"][case["artwork"]], "language": case["language"],
               "instructions": "edit_prompt.md", "instructions_sha256": checksum(textfile),
               "return_file": "candidate.png", "protected_terms": case["protected_terms"], "regions": [x["box"] for x in labels if x["action"] != "keep" and not x.get("unlocated")]}
        request["edit_mode"] = mode
        routing = dict(route(labels, terms), scenario=case["scenario"])
        commit(work/"route.json", routing)
        commit(request_path, request)
        if opts.command == "prompt-compile":
            print("Compiled edit_prompt.md. Edit original.png and save the full canvas as candidate.png.")
            return
    require(not textfile.is_symlink() and textfile.read_bytes() == prompt.encode("utf-8"),
            "Recompile the approved prompt")
    mode = unpack(request_path).get("edit_mode", "full_frame")
    require(mode in ("local_patch", "full_frame") and case.get("edit_mode", mode) == mode,
            "Unexpected pixel policy. Repeat prompt-compile for the approved editor.")
    if opts.command in ("crop-context", "compose-crops"):
        require(opts.revision and (work/"observations.json").is_file(),
                "Prepare diff-strip first and identify the edited draft for localized rescue")
        require(all(not r.get("unlocated") for r in labels), "Supply precise rescue boxes")
        base, source_hash = original, summary["input_hashes"][case["artwork"]]
        if opts.revision:
            require(opts.revision.resolve().parent == work and not opts.revision.is_symlink(), "Use a local draft")
            base = load_art(opts.revision)
            source_hash = checksum(opts.revision)
            if base.size != original.size:
                base = normalized(original, base)
        elif opts.round > 1:
            raise ValueError("A repair round must identify its edited draft with --revision")
        if opts.command == "crop-context":
            context(work, base, labels, opts.key, opts.round, case["language"], source_hash)
        else:
            destination = work/f"composite-{opts.round}.png"
            require(not opts.revision or destination != opts.revision.resolve(), "Choose a new repair round")
            result = composite(work, base, labels, opts.round, source_hash)
            commit(destination, png(result))
        return
    revised = under_work(opts.revision, work) if opts.revision else work/"candidate.png"
    if not opts.revision and not revised.exists():
        revised = work/"revised.png"
    if getattr(opts, "clean", None) is not None:
        require(opts.clean is True or opts.revision is None, "Choose one clean plate")
        revised = typeset(opts, root, work, original, labels, font)
        if opts.command == "touch-up":
            return
    require(not revised.is_symlink() and revised.resolve().parent == work and
            revised.suffix.lower() in ((".png", ".jpg", ".jpeg") if mode == "full_frame" else (".png",)),
            "Place the revised PNG directly in the work directory")
    if opts.command == "touch-up":
        require(revised.resolve() != work/"touched.png", "Keep the original edited PNG")
        bitmap = load_art(revised)
        require(bitmap.size == original.size and checksum(revised) != summary["input_hashes"][case["artwork"]],
                "Use an existing edited PNG on the original canvas")
        require(not opts.key and opts.font is None, "Use --key and --font with --clean")
        corrected = touch_up(bitmap, checksum(revised), unpack(opts.repairs), labels)
        commit(work/"touched.png", png(corrected))
        return
    if mode == "full_frame":
        require(revised.resolve() != work/"clustered.png", "Use the original editor return to avoid feathering twice")
        revision = load_art(revised)
        data = canonical_png(revised, revision)
        if data != revised.read_bytes():
            normalized_path = work / "model_output.png"
            require(normalized_path != revised.resolve(), "Keep the native draft in a separate file")
            commit(normalized_path, data)
            revised = normalized_path
    else:
        revision = open_panel(revised, revision=True)
    digest = checksum(revised)
    if opts.command == "repair-fringe":
        require((work/"observations.json").exists(), "Review the diff strips before localized repair")
        fixed = restore_fringe(original, revision, labels, unpack(opts.pixels), digest, mode)
        require(manifest(root) == summary["input_hashes"] and digest == checksum(revised),
                "Source or candidate changed during repair")
        require(revised.resolve() != work/"repaired.png", "Retain the pre-repair PNG as a separate file")
        commit(work/"repaired.png", fixed)
        print("Restored reviewed fringe pixels. Generate new strips with --revision for repaired.png.")
        return
    stats = {}
    rescue = clean_record(work, digest)
    if mode == "full_frame":
        from _pixels import composite_requested
        revision, revised, raw, details = prepare_return(
            original, revision, revised, work, labels, case["scenario"],
            exact=bool(rescue), allow_composite=composite_requested(case, scope))
        digest = checksum(revised)
    if opts.command in ("audit-only", "finalize", "diff-strip"):
        before = flatten(original)
        after = normalized(original, revision) if mode == "full_frame" else flatten(revision)
        require(after.size == before.size, "Incorrect patch dimensions")
        inspection = diagnostics(work, before, after, labels, digest, opts.round)
        blank = worksheet(work, labels, before, after, digest)
        if opts.command in ("audit-only", "diff-strip"):
            commit(work/"readback_template.json", readback_template(blank, labels))
        if opts.command == "audit-only" and not (work/"observations.json").exists():
            commit(work/"observations.json", blank)
    strict = bool(rescue) or (mode == "full_frame" and details["applied"] is True)
    changed, _, _ = compare_panels(original, revision, labels, mode, stats, case["scenario"],
                                   strict_exterior=strict)
    if mode == "full_frame":
        stats.update(candidate=raw, composite=details)
        stats["warnings"] = list(dict.fromkeys(raw["warnings"] + stats["warnings"]))
    if rescue:
        check_lock(work, root, original, revision, labels, rescue, stats)
    if any(item["size_px"] == font.get("min_px", 12) for item in labels):
        stats.setdefault("warnings", []).append("Inspect labels at the minimum approved font size.")
    commit(work / "pixel_review.json", dict(stats, image_sha256=digest, edit_mode=mode))
    for warning in stats["warnings"]:
        print("Warning: " + warning, file=sys.stderr)
    require(digest == checksum(revised) and summary["input_hashes"] == manifest(root),
            "A source or revision changed during review")
    if opts.command == "audit-only":
        eval_data = dict(inspection, edit_mode=mode, changed_pixels=changed, **stats)
        commit(work/"audit_only.json", eval_data)
        print("Compared the draft without modifying the release. Review all four tiles and strips.")
        return
    if opts.command == "diff-strip" and opts.review is None:
        require(not opts.links and not opts.link, "Supply publication links with --review")
        commit(work/"observations.json", blank)
        print("Inspect the 3× strips. Save observations in readback.json before finalize.")
        return
    require(not (getattr(opts, "text_only", False) and opts.review), "Choose a visual reading or text-only disclosure")
    review = collect(opts, case, work, labels, blank)
    final_checks(opts, root, work, output, case, labels, review, revised, digest, changed, mode, stats)


def clean_options(command, *, repair=False):
    method = command
    if repair:
        method = command.add_mutually_exclusive_group(required=True)
        method.add_argument("--repairs", type=Path)
    method.add_argument("--clean", nargs="?", const=True, type=Path, metavar="PNG",
                        help="typeset within authorized pixels on a model-erased plate, default clean.png")
    command.add_argument("--mask", type=Path, help="optional additional full-resolution white-on-black PNG mask")
    command.add_argument("--font", type=Path, help="approved scalable font for clean-plate lettering")
    command.add_argument("--font-index", type=int, help="explicit face in the font collection")
    command.add_argument("--key", action="append", default=[], help="located label to typeset, repeatable")


def command_line():
    cli = argparse.ArgumentParser(
        description="Prepare and verify scientific figure corrections. Start with inspect, prompt, then deliver.",
        epilog="Short commands: prompt = prompt-compile, audit = audit-only, deliver / build = finalize. "
               "Use verify to reopen a release. --plan FILE selects an overlay. --finalize-values FILE "
               "binds contract fields with build, deliver or a standalone update.")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--inbox", type=Path, default=Path("/input"), help="read-only case and figure")
    shared.add_argument("--stage", type=Path, default=Path("/app/work"), help="work and review files")
    shared.add_argument("--publish", type=Path, default=Path("/app/output"), help="dedicated delivery folder")
    verbs = cli.add_subparsers(dest="command", required=True)
    verbs.add_parser("inspect", parents=[shared], help="read inputs and write an inventory in work only")
    guide = verbs.add_parser("grid", parents=[shared], help="overlay pixel coordinates on the source image")
    guide.add_argument("--step", type=int, default=50)
    verbs.add_parser("plan-ledger", parents=[shared], help="validate target wording, regions and line budgets")
    prompt = verbs.add_parser("prompt-compile", parents=[shared], help="write language-locked editor instructions")
    prompt.add_argument("--edit-mode", choices=("local_patch", "full_frame"),
                        help="review native whole-image output with full_frame, default full_frame")
    repair = verbs.add_parser("repair-fringe", parents=[shared], help="restore explicitly reviewed stray pixels")
    repair.add_argument("--pixels", required=True, type=Path, help="revision hash and exact pixel coordinates")
    repair.add_argument("--revision", type=Path, help="native edit in the working directory")
    check = verbs.add_parser("diff-strip", parents=[shared], help="generate 3x proofs or verify a completed review")
    clean_options(check)
    check.add_argument("--round", type=int, choices=(1, 2, 3), default=1)
    check.add_argument("--revision", type=Path, help="edited PNG in the work directory, default candidate.png")
    check.add_argument("--review", type=Path, help="completed read-back worksheet, supplied only after visual review")
    check.add_argument("--link", action="append", default=[], help="field=selector binding, repeatable")
    check.add_argument("--links", type=Path, help="file containing extra evidence selectors")
    for name, description in (
            ("crop-context", "Prepare square high-resolution context for chosen label repairs"),
            ("compose-crops", "Composite returned square crops inside their approved boxes"),
            ("touch-up", "Repair an edited PNG or typeset approved labels on a clean plate"),
            ("audit-only", "Measure the draft and save four tiles, a heatmap and enlarged proof strips"),
            ("finalize", "Audit and publish. Disclose missing or stale visual readings.")):
        command = verbs.add_parser(name, parents=[shared], help=description)
        command.add_argument("--revision", type=Path, help="existing edited image directly under the work folder")
        command.add_argument("--round", type=int, choices=(1, 2, 3), default=1)
        if name == "crop-context":
            command.add_argument("--key", action="append", default=[], help="repeat for up to two failed boxes")
        if name in ("touch-up", "audit-only", "finalize"):
            clean_options(command, repair=name == "touch-up")
        if name == "finalize":
            command.add_argument("--text-only", action="store_true", help="explicitly disclose absent visual readings")
            command.add_argument("--review", type=Path)
            command.add_argument("--link", action="append", default=[])
            command.add_argument("--links", type=Path)
    return cli


def _main():
    try:
        operate(command_line().parse_args())
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, AttributeError,
            RuntimeError, SyntaxError) as issue:
        print(f"Proof step stopped: {issue}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(_main))

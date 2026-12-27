import sys; sys.dont_write_bytecode = True

"""Correct existing editable SVG lettering and verify the serialized XML."""
import argparse
import hashlib
import io
import re
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError

from _figure_config import as_field, basename, labels_file, located
from _lettering import plan
from _proof_inputs import commit, manifest, read_specs, read_text_input, require, same, unpack

_SVG = "http://www.w3.org/2000/svg"


def _parse(xml):
    require(not re.search(r"<!ENTITY\b", xml, re.I), "Unsupported SVG entity declaration")
    try:
        doc = minidom.parseString(xml)
    except (ExpatError, ValueError) as error:
        raise ValueError("Corrupt SVG artwork") from error
    root = doc.documentElement
    require(root.localName == "svg" and root.namespaceURI in (None, _SVG), "Expected SVG artwork")
    return doc


def _size(root):
    view = re.split(r"[\s,]+", root.getAttribute("viewBox").strip())
    scales = {"": 1, "px": 1, "pt": 96/72, "mm": 96/25.4, "cm": 96/2.54, "in": 96}
    size = []
    for axis, key in enumerate(("width", "height")):
        length = re.fullmatch(r"(\d+(?:\.\d+)?)(px|pt|mm|cm|in)?", root.getAttribute(key).strip())
        value = (float(length[1])*scales[length[2] or ""] if length else
                 float(view[axis+2]) if len(view) == 4 else (300, 150)[axis])
        require(0 < value <= 1_000_000, "Invalid SVG dimensions")
        size.append(max(1, round(value)))
    return tuple(size)


def _slots(node):
    for child in node.childNodes:
        if child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
            yield child
        elif child.nodeType == Node.ELEMENT_NODE and child.localName not in ("title", "desc", "metadata"):
            yield from _slots(child)


def _text(node):
    return "".join(slot.data for slot in _slots(node))


def _rewrite(node, lines):
    if len(lines) > 1:
        # Explicit tspan baselines are portable across SVG viewers and editors.
        anchor = node
        while anchor.localName in ("text", "tspan") and not anchor.hasAttribute("x"):
            anchor = anchor.parentNode
        x = anchor.getAttribute("x") or "0"
        for child in list(node.childNodes):
            if child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE) or child.localName == "tspan":
                node.removeChild(child)
        for index, line in enumerate(lines):
            name = node.prefix + ":tspan" if node.prefix else "tspan"
            span = node.ownerDocument.createElementNS(node.namespaceURI, name)
            span.setAttribute("x", x)
            span.setAttribute("dy", "1.2em" if index else "0")
            span.appendChild(node.ownerDocument.createTextNode(line))
            node.appendChild(span)
        return
    # Replace only the changed substring, keeping adjacent styled fragments and metadata.
    old, new = _text(node), "".join(lines)
    if old == new:
        return
    start, end = 0, 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    while end < min(len(old), len(new))-start and old[-end-1] == new[-end-1]:
        end += 1
    fragment = new[start:len(new)-end]
    offset = 0
    for slot in _slots(node):
        stop = offset + len(slot.data)
        if stop > start and offset < len(old)-end or (start == len(old)-end and offset <= start <= stop):
            slot.data = slot.data[:max(0, start-offset)] + fragment + slot.data[max(0, len(old)-end-offset):]
            fragment = ""
        offset = stop


def _prepare(inbox, case, *, inspect=False):
    seals = manifest(inbox)
    require(case["artwork"] in seals, "Missing input SVG")
    xml = read_text_input(inbox/case["artwork"])
    doc = _parse(xml)
    size = _size(doc.documentElement)
    scope, font, terms = read_specs(inbox, case, seals, size)
    if inspect:
        return xml, doc, size, [], [], seals
    job = located(case, size, terms)
    nodes = [n for n in doc.getElementsByTagName("*")
             if n.localName in ("text", "tspan") and n.namespaceURI in (_SVG, None)]
    jobs, claimed = [], set()
    for row in job["labels"]:
        if row.get("not_in_figure"):
            jobs.append([])
            continue
        ident = next((row[k] for k in ("svg_id", "element_id", "node_id") if row.get(k)), None)
        if ident is None:
            ident = next((row.get(k) for k in ("id", "key") if row.get(k)
                          and any(n.getAttribute("id") == row[k] for n in nodes)), None)
        possible = [n for n in nodes if ident is None or n.getAttribute("id") == ident]
        if ident and len(possible) == 1 and not row.get("original"):
            row["original"] = _text(possible[0])
        source = row["original"]
        candidates = [n for n in possible if _text(n) == source]
        # Prefer a lone, styled tspan over its containing text element.
        found = [n for n in candidates if not any(c in candidates for c in n.getElementsByTagName("*"))]
        if not found and source in terms and not ident and not any(source in _text(n) for n in nodes):
            row.update(not_in_figure=True, action="keep", unlocated=True, box=[0, 0, *size])
        else:
            require(found and (len(found) == 1 or not ident and source in terms),
                    "Select the precise SVG text or tspan by svg_id and original wording: " + row["key"])
        for node in found:
            relatives = set(node.getElementsByTagName("*")) | {node}
            parent = node.parentNode
            while parent is not None:
                relatives.add(parent)
                parent = parent.parentNode
            require(not claimed.intersection(relatives), "Overlapping SVG text targets")
            claimed.add(node)
        jobs.append(found)
    labels = plan(job, scope, font, terms, *size)
    return xml, doc, size, labels, jobs, seals


def _correct(doc, labels, jobs):
    for row, targets in zip(labels, jobs):
        if row["action"] != "keep":
            for node in targets:
                _rewrite(node, row["lines"])
    order = {node: i for i, node in enumerate(doc.getElementsByTagName("*"))}
    data = doc.toxml(encoding="utf-8")
    reread = _parse(data.decode("utf-8")).getElementsByTagName("*")
    checks = []
    for row, targets in zip(labels, jobs):
        lines = row["lines"]
        actual = ""
        for node in targets:
            sample = reread[order[node]]
            actual = _text(sample)
            if len(lines) > 1 and row["action"] != "keep":
                spans = [n for n in sample.childNodes if n.localName == "tspan"]
                require([_text(n) for n in spans] == lines and actual == "".join(lines), "SVG line mismatch")
                actual = "\n".join(_text(n) for n in spans)
            require(actual == "\n".join(lines), "SVG Unicode mismatch after XML serialization")
        checks.append({"key": row["key"], "original": row["original"], "action": row["action"],
                       "svg_ids": [n.getAttribute("id") or None for n in targets], "expected": lines,
                       "actual_text": actual, "actual_text_source": "svg_xml", "verified": True,
                       "status": "passed", "erased": row["action"] == "erase",
                       "not_in_figure": bool(row.get("not_in_figure"))})
    return data, checks


def _render(xml, size):
    # Preview only standalone artwork. Do not fetch linked images or stylesheets.
    require(size[0]*size[1] <= 40_000_000, "SVG preview exceeds the local raster budget")
    require(not re.search(r"""(?ix)\b(?:href|src)\s*=\s*["'](?!\#)|@import|url\s*\(\s*["']?(?![\#'"])""", xml),
            "External resources are not loaded for SVG previews")
    from _pixels import white
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError("Pillow is unavailable") from error
    try:
        from resvg_py import svg_to_bytes
    except ImportError:
        try:
            from cairosvg import svg2png
        except ImportError as error:
            raise ValueError("No local SVG renderer") from error
        data = svg2png(bytestring=xml.encode(), output_width=size[0], output_height=size[1])
    else:
        data = svg_to_bytes(svg_string=xml, width=size[0], height=size[1])
    with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
        return white(image)


def _names(case):
    return basename(case, "figure", case["filename"], "svg"), labels_file(case)


def _evidence(case, data, checks, warnings):
    digest = hashlib.sha256(data).hexdigest()
    image, report = _names(case)
    counts = dict(all_verified=bool(checks), total_labels=len(checks), verified_count=len(checks),
                  visual_verified=False, warnings=warnings)
    proof = dict(counts, case_id=case["case_id"], scenario=case["scenario"], target_language=case["language"],
                 protected_terms=case["protected_terms"], image_sha256=digest, checks=checks, labels=checks,
                 blocking_defects=[], defects=[],
                 verification_scope="Exact XML text was checked. No visual inspection is claimed.")
    result = dict(counts, case_id=case["case_id"], status="completed", all_present=True, sha256=digest,
                  figure=as_field(case, "figure", image), labels_check=as_field(case, "labels_check", report),
                  edit_mode="editable_svg", language=case["language"], reviewed=len(checks),
                  erased=sum(c["erased"] for c in checks), provenance=case["artwork"],
                  uncertainty=proof["verification_scope"])
    return proof, result


def verify_svg(inbox, stage, publish, case):
    """Reapply the source-authorized changes and compare the complete serialized document."""
    _, doc, _, labels, jobs, _ = _prepare(inbox, case)
    data, checks = _correct(doc, labels, jobs)
    image, report = _names(case)
    require((publish/image).read_bytes() == data, "Unexpected edits to the SVG document")
    receipt = unpack(publish/"result.json")
    proof, expected = _evidence(case, data, checks, receipt["warnings"])
    require(same(receipt, expected) and same(unpack(publish/report), proof), "Inconsistent SVG evidence")
    return len(checks), sum(len(c["svg_ids"]) for c in checks if c["action"] != "keep")


def operate_svg(opts, root, work, output, case):
    from _adaptive import diagnostics, png
    from _rescue import grid
    xml, doc, size, labels, jobs, seals = _prepare(root, case, inspect=opts.command in ("inspect", "grid"))
    summary = dict(canvas=list(size), input_hashes=seals, artwork=case["artwork"],
                   case_id=case["case_id"], language=case["language"], filename=case["filename"])
    commit(work/"inspection.json", summary)
    commit(work/"original.svg", (root/case["artwork"]).read_bytes())
    if opts.command == "inspect":
        nodes = [{"svg_id": n.getAttribute("id") or None, "node": n.localName, "text": _text(n)}
                 for n in doc.getElementsByTagName("*")
                 if n.localName in ("text", "tspan") and n.namespaceURI in (None, _SVG)]
        commit(work/"svg_nodes.json", nodes)
        print("Inspected editable SVG. Text nodes are matched by original wording and optional svg_id.")
        return
    if opts.command == "grid":
        commit(work/"grid.png", png(grid(_render(xml, size), opts.step)))
        return
    commit(work/"ledger.json", dict(summary, labels=labels))
    if opts.command == "plan-ledger":
        return
    commands = ["# Editable SVG", "Change only the listed text nodes. Preserve geometry and all other glyphs.",
                "keep_as_english — " + ", ".join(case.get("protected_terms", []))]
    commands.extend(f"{i}. {r['action']} {r['original']} → " + " / ".join(r["lines"])
                    for i, r in enumerate((r for r in labels if not r.get("not_in_figure")), 1))
    commit(work/"edit_prompt.md", "\n".join(commands)+"\n")
    if opts.command == "prompt-compile":
        return
    require(opts.command in ("audit-only", "diff-strip", "finalize"), "Use build for editable SVG")
    data, checks = _correct(doc, labels, jobs)
    commit(work/"candidate.svg", data)
    warnings = [] if checks else ["No individual SVG replacements were requested."]
    try:
        before = _render(xml, size)
        after = _render(data.decode(), size)
        commit(work/"original.png", png(before))
        commit(work/"preview.png", png(after))
        diagnostics(work, before, after, labels, hashlib.sha256(data).hexdigest(), opts.round)
    except (ImportError, ValueError, OSError, RuntimeError, TypeError):
        warnings.append("SVG preview unavailable. Open candidate.svg in a vector viewer for visual review.")
    proof, receipt = _evidence(case, data, checks, warnings)
    commit(work/"svg_review.json", proof)
    if opts.command == "audit-only" or (opts.command == "diff-strip" and not opts.review):
        return
    image, report = _names(case)
    commit(output/image, data)
    commit(output/report, proof)
    commit(output/"result.json", receipt)
    verify_svg(root, work, output, case)
    print(f"Verified {len(checks)} SVG entries against the serialized text.")


if __name__ == "__main__":
    argparse.ArgumentParser(description="Editable SVG correction through proof.py").parse_args()

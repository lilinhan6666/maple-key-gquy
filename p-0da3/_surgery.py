import sys; sys.dont_write_bytecode = True

import argparse
import io
import posixpath
import re
import zipfile
from decimal import Decimal, InvalidOperation
from _notes import prepare_notes
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NUMBERS = re.compile(r"[+−-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+−-]?[0-9]+)?[%‰]?")
_CELL = r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})"
_REFERENCE = re.compile(rf"(?:'((?:[^']|'')+)'|([^'!:\[\]]+))!{_CELL}(?::{_CELL})?")


def part_name(raw):
    """Decode UTF-8 escapes in an internal OPC part reference without resolving external URIs."""
    if not raw or re.search(r"%(?![0-9a-fA-F]{2})|%(?:2f|5c)", raw, re.I):
        raise ValueError("Malformed internal Office part reference")
    value = re.sub(r"(?:%[0-9A-Fa-f]{2})+",
                   lambda m: bytes.fromhex(m[0].replace("%", "")).decode("utf-8"), raw)
    if value.startswith("//") or re.search(r"[:?#\\\x00-\x1f\x7f]", value):
        raise ValueError("Expected an internal Office part reference")
    return value


def _need(condition, detail):
    if not condition:
        raise ValueError(detail)


def _document(parts, path):
    _need(path in parts, "Missing OOXML part " + path)
    payload = parts[path]
    _need(b"<!DOCTYPE" not in payload.upper(), "Unsupported XML document type")
    try:
        return minidom.parseString(payload)
    except ExpatError as exc:
        raise ValueError("Malformed XML in " + path) from exc


def _elements(element, ns, local):
    return [node for node in element.childNodes
            if node.nodeType == Node.ELEMENT_NODE and node.namespaceURI == ns and node.localName == local]


def _one(items, what):
    _need(len(items) == 1, f"Expected exactly one {what}")
    return items[0]


def _child(element, ns, name):
    return _one(_elements(element, ns, name), name)


def _value(node):
    return "".join(x.data for x in node.childNodes if x.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))


def _set(node, value):
    _need(all(n.nodeType in (Node.CDATA_SECTION_NODE, Node.TEXT_NODE) for n in node.childNodes),
          "Refusing to replace nested markup")
    while node.firstChild:
        node.removeChild(node.firstChild)
    if value:
        node.appendChild(node.ownerDocument.createTextNode(value))


def _target(parts, owner, reference, kind):
    folder, leaf = posixpath.split(owner)
    rels = _document(parts, posixpath.join(folder, "_rels", leaf + ".rels"))
    candidates = [node for node in rels.getElementsByTagNameNS(PKG, "Relationship")
                  if node.getAttribute("Id") == reference]
    relation = _one(candidates, "relationship " + reference)
    _need(reference and relation.getAttribute("Type").endswith("/" + kind)
          and relation.getAttribute("TargetMode") in ("", "Internal"), "Unexpected relationship type")
    path = part_name(relation.getAttribute("Target"))
    _need("\\" not in path, "Use a package-relative part name")
    resolved = posixpath.normpath(path[1:] if path.startswith("/") else posixpath.join(folder, path))
    _need(resolved in parts and not resolved.startswith(("../", "/")), "Invalid package relationship")
    return resolved


def slide_parts(parts):
    """Follow the order of p:sldIdLst rather than sorting the ZIP filenames."""
    package = "ppt/presentation.xml"
    presentation = _document(parts, package).documentElement
    sequence = _child(presentation, P, "sldIdLst")
    ordered = [_target(parts, package, entry.getAttributeNS(R, "id"), "slide")
               for entry in _elements(sequence, P, "sldId")]
    _need(ordered and len(ordered) == len(set(ordered)), "Missing or repeated slide part")
    return ordered


def _index(value, label):
    _need(type(value) is int and value > 0, f"{label} must be a positive integer")
    return value - 1


def _at(items, address, label):
    index = _index(address, label)
    _need(index < len(items), f"{label} is out of range")
    return items[index]


def _shape(slide, shape, element):
    _index(shape, "shape")
    matches = [prop.parentNode.parentNode for prop in slide.getElementsByTagNameNS(P, "cNvPr")
               if prop.getAttribute("id") == str(shape)]
    owner = _one(matches, f"shape with id {shape}")
    _need(owner.namespaceURI == P and owner.localName == element, "The selected shape has the wrong kind")
    return owner


def _chunks(paragraph):
    # Field runs and soft line breaks are hard boundaries for editable spans.
    run = []
    for item in paragraph.childNodes:
        if item.nodeType != Node.ELEMENT_NODE:
            continue
        if item.namespaceURI == A and item.localName == "r":
            run.append(_child(item, A, "t"))
        elif run:
            yield run
            run = []
    if run:
        yield run


def _text(container):
    return "".join(_value(t) for t in container.getElementsByTagNameNS(A, "t"))


def numeric_tokens(text):
    return _NUMBERS.findall(text)


def _replace_text(container, old, new, cell=False):
    if cell:
        _need(_text(container) == old, "The selected cell does not match its previous value")
    matches = []
    for paragraph in container.getElementsByTagNameNS(A, "p"):
        for run in _chunks(paragraph):
            combined = "".join(_value(token) for token in run)
            offset = combined.find(old)
            while offset >= 0:
                matches.append((paragraph, run, offset))
                offset = combined.find(old, offset + 1)
    paragraph, run, start = _one(matches, "regular-run text match")
    before = _text(paragraph)
    # Shared ends often belong to other styled runs, such as a highlighted endpoint.
    # Only allocate the new characters across the actual span that changed.
    left, right = 0, 0
    shortest = min(len(old), len(new))
    while left < shortest and new[left] == old[left]:
        left += 1
    while left + right < shortest and new[-1-right] == old[-1-right]:
        right += 1
    stop = start + len(old) - right
    start += left
    position, remaining = 0, new[left:len(new)-right]
    for node in run:
        original = _value(node)
        edge = position + len(original)
        if start == stop and original and position <= start <= edge:
            pivot = start - position
            _set(node, original[:pivot] + remaining + original[pivot:])
            break
        first, last = max(start, position), min(stop, edge)
        if first < last:
            length = len(remaining) if last == stop else last-first
            revised = original[:first-position] + remaining[:length] + original[last-position:]
            if revised != original:
                _set(node, revised)
            remaining = remaining[length:]
        position = edge
    if not cell:
        _need(numeric_tokens(before) == numeric_tokens(_text(paragraph)),
              "A text replacement would alter source numbers")


def _real(token):
    _need(type(token) is str and len(token) <= 512 and
          re.fullmatch(r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[Ee][+-]?[0-9]+)?", token),
          "Chart and worksheet values must be decimal numbers")
    try:
        number = Decimal(token)
    except InvalidOperation as exc:
        raise ValueError("Invalid numeric chart value") from exc
    _need(number.is_finite(), "Nonfinite chart value")
    return number


def _column(code):
    index = 0
    for glyph in code.upper():
        index = 26*index + ord(glyph)-64
    _need(1 <= index <= 16384, "Column outside worksheet limits")
    return index


def _address(formula, offset, size):
    match = _REFERENCE.fullmatch(formula.strip())
    _need(match, "A series must use a direct one-dimensional worksheet reference")
    quoted, plain, left, top, right, bottom = match.groups()
    name = quoted.replace("''", "'") if quoted else plain
    _need(not any(c in name for c in "[]:"), "External or multiple worksheets are unsupported")
    c1, c2 = _column(left), _column(right or left)
    r1, r2 = int(top), int(bottom or top)
    _need(c1 <= c2 and r1 <= r2 <= 1048576 and (c1 == c2 or r1 == r2), "Invalid series range")
    _need(c2-c1 + r2-r1 + 1 == size, "Formula range and numeric cache length differ")
    row = r1 + (offset if c1 == c2 else 0)
    column = c1 + (offset if r1 == r2 else 0)
    letters = ""
    while column:
        column, rem = divmod(column-1, 26)
        letters = chr(65+rem) + letters
    return name, letters + str(row)


def _workbook(payload, sheet, address, expected, replacement):
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            entries = archive.infolist()
            _need(len(entries) == len(set(i.filename for i in entries)), "Repeated workbook ZIP part")
            book = {entry.filename: archive.read(entry) for entry in entries}
            comment = archive.comment
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid embedded XLSX") from exc
    owner = "xl/workbook.xml"
    manifest = _document(book, owner)
    tab = _one([entry for entry in manifest.getElementsByTagNameNS(X, "sheet")
                if entry.getAttribute("name") == sheet], "worksheet named " + sheet)
    path = _target(book, owner, tab.getAttributeNS(R, "id"), "worksheet")
    grid = _document(book, path)
    cell = _one([node for node in grid.getElementsByTagNameNS(X, "c")
                 if node.getAttribute("r").upper() == address], "worksheet cell " + address)
    _need(not _elements(cell, X, "f") and cell.getAttribute("t") in ("", "n"),
          "The referenced cell must hold a direct numeric value")
    value = _child(cell, X, "v")
    _need(_real(_value(value)) == expected, "Workbook and source point disagree")
    _set(value, replacement)
    book[path] = grid.toxml(encoding="utf-8")
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w") as target:
        target.comment = comment
        for entry in entries:
            target.writestr(entry, book[entry.filename])
    return sink.getvalue()


def _update_chart(parts, slide_path, frame, op):
    reference = _one(frame.getElementsByTagNameNS(C, "chart"), "chart reference")
    path = _target(parts, slide_path, reference.getAttributeNS(R, "id"), "chart")
    xml = _document(parts, path)
    series = _at(xml.getElementsByTagNameNS(C, "ser"), op["series"], "series")
    values = _one(_elements(series, C, "val") + _elements(series, C, "yVal"), "numeric data series")
    source = _child(values, C, "numRef")
    cache = _child(source, C, "numCache")
    count = int(_child(cache, C, "ptCount").getAttribute("val"))
    point = _index(op["point"], "point")
    _need(0 <= point < count, "Point is outside the series")
    points = _elements(cache, C, "pt")
    indices = [int(node.getAttribute("idx")) for node in points]
    _need(len(indices) == len(set(indices)) and all(0 <= n < count for n in indices),
          "Invalid chart cache indices")
    _need(point in indices, "The selected chart point is missing")
    target = _child(points[indices.index(point)], C, "v")
    expected = _real(op["old"])
    _real(op["new"])
    _need(_real(_value(target)) == expected, "Unexpected prior chart value")
    sheet, address = _address(_value(_child(source, C, "f")), point, count)
    data = _one(xml.getElementsByTagNameNS(C, "externalData"), "embedded data source")
    book_path = _target(parts, path, data.getAttributeNS(R, "id"), "package")
    _need(book_path.lower().endswith(".xlsx"), "Expected a native embedded XLSX")
    parts[book_path] = _workbook(parts[book_path], sheet, address, expected, op["new"])
    _set(target, op["new"])
    parts[path] = xml.toxml(encoding="utf-8")
    return path


def _final_points(parts, path):
    """Compare every populated numeric cache against the final workbook, after all operations."""
    chart = _document(parts, path)
    source = _one(chart.getElementsByTagNameNS(C, "externalData"), "workbook relationship")
    book_path = _target(parts, path, source.getAttributeNS(R, "id"), "package")
    with zipfile.ZipFile(io.BytesIO(parts[book_path])) as archive:
        workbook = {entry.filename: archive.read(entry) for entry in archive.infolist()}
    index = "xl/workbook.xml"
    sheets = _document(workbook, index).getElementsByTagNameNS(X, "sheet")
    cells = {}
    for series in chart.getElementsByTagNameNS(C, "ser"):
        for values in _elements(series, C, "val") + _elements(series, C, "yVal"):
            for reference in _elements(values, C, "numRef"):
                cache = _child(reference, C, "numCache")
                size = int(_child(cache, C, "ptCount").getAttribute("val"))
                seen = set()
                for node in _elements(cache, C, "pt"):
                    offset = int(node.getAttribute("idx"))
                    _need(0 <= offset < size and offset not in seen, "Invalid final chart index")
                    seen.add(offset)
                    tab, address = _address(_value(_child(reference, C, "f")), offset, size)
                    if tab not in cells:
                        item = _one([t for t in sheets if t.getAttribute("name") == tab], "chart worksheet")
                        member = _target(workbook, index, item.getAttributeNS(R, "id"), "worksheet")
                        grid = _document(workbook, member)
                        entries = grid.getElementsByTagNameNS(X, "c")
                        cells[tab] = {c.getAttribute("r").upper(): c for c in entries}
                        _need(len(cells[tab]) == len(entries), "Duplicate worksheet address")
                    cell = cells[tab].get(address)
                    _need(cell is not None and cell.getAttribute("t") in ("", "n"), "Missing final chart value")
                    _need(_real(_value(_child(node, C, "v"))) == _real(_value(_child(cell, X, "v"))),
                          "Final workbook and chart disagree at " + tab + "!" + address)


def notes_slide(parts, owner):
    """Look up an existing speaker-note body without creating a new notes part or template."""
    folder, leaf = posixpath.split(owner)
    links = posixpath.join(folder, "_rels", leaf + ".rels")
    if links not in parts:
        return None, None
    relations = _document(parts, links).getElementsByTagNameNS(PKG, "Relationship")
    choices = [r for r in relations if r.getAttribute("Type") == R + "/notesSlide"]
    if not choices:
        return None, None
    ref = _one(choices, "speaker notes relationship")
    path = _target(parts, owner, ref.getAttribute("Id"), "notesSlide")
    _need(path.startswith("ppt/notesSlides/"), "Unexpected speaker notes path")
    doc = _document(parts, path)
    _need(doc.documentElement.namespaceURI == P and doc.documentElement.localName == "notes",
          "Invalid notes document")
    bodies = [sp for sp in doc.getElementsByTagNameNS(P, "sp")
              if any(ph.getAttribute("type") == "body" for ph in sp.getElementsByTagNameNS(P, "ph"))]
    return path, (_one(bodies, "speaker notes body") if bodies else None)


def note_text(parts, owner):
    _, body = notes_slide(parts, owner)
    if body is None:
        return ""
    return "\n".join(_text(p) for p in body.getElementsByTagNameNS(A, "p"))


def _discard_unused(slide):
    removed = False
    for shape in list(slide.getElementsByTagNameNS(P, "sp")):
        placeholders = [ph for nv in _elements(shape, P, "nvSpPr") for meta in _elements(nv, P, "nvPr")
                        for ph in _elements(meta, P, "ph")]
        if not placeholders or _text(shape).strip() or shape.getElementsByTagNameNS(A, "fld"):
            continue
        if shape.getElementsByTagNameNS(A, "blip"):
            continue
        shape.parentNode.removeChild(shape)
        removed = True
    return removed


def _validate_operation(op):
    fields = {"op", "slide", "shape", "old", "new"}
    if isinstance(op, dict) and (op.get("op") == "notes" or op.get("op") == "text" and "shape" not in op):
        fields.remove("shape")
    variants = {"notes": set(), "text": set(), "cell": {"row", "column"}, "chart": {"series", "point"},
                "sync": {"row", "column", "chart_shape", "series", "point"}}
    _need(isinstance(op, dict) and op.get("op") in variants
          and set(op) == fields | variants[op["op"]], "Unexpected edit fields")
    op = dict(op)
    for key in ("old", "new"):
        if type(op[key]) in (int, float):
            op[key] = str(op[key])
            _real(op[key])
    _need(all(isinstance(op[k], str) and not re.search(r"[\x00-\x1f]", op[k]) for k in ("old", "new"))
          and (op["old"] or op["op"] == "notes" and op["new"].strip()) and op["old"] != op["new"], "Specify a nonempty original and a distinct replacement")
    return op


def _related(parts):
    """Collect reachable parts, including relationship files and cycles such as notes back links."""
    pending, seen = [""], set()
    while pending:
        owner = pending.pop()
        if owner in seen:
            continue
        seen.add(owner)
        folder, name = posixpath.split(owner)
        links = posixpath.join(folder, "_rels", name+".rels")
        if links not in parts:
            continue
        seen.add(links)
        for relation in _document(parts, links).getElementsByTagNameNS(PKG, "Relationship"):
            if relation.getAttribute("TargetMode") == "External":
                continue
            target = part_name(relation.getAttribute("Target").split("#", 1)[0].split("?", 1)[0])
            path = posixpath.normpath(posixpath.join(folder, target)).lstrip("/")
            _need(path in parts, "Missing related slide resource")
            pending.append(path)
    return seen


def _arrange(parts, original_order, order):
    if original_order == order:
        return
    path, rels = "ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"
    deck = _document(parts, path)
    listing = _child(deck.documentElement, P, "sldIdLst")
    ids = dict(zip(original_order, _elements(listing, P, "sldId")))
    removed = set(ids) - set(order)
    _need(not deck.getElementsByTagNameNS("*", "sectionLst"),
          "Resolve section boundaries before rearranging slides")
    for item in ids.values():
        listing.removeChild(item)
    for name in order:
        listing.appendChild(ids[name])
    parts[path] = deck.toxml(encoding="utf-8")
    if not removed:
        return
    previous = _related(parts)
    discarded = {ids[name].getAttributeNS(R, "id") for name in removed}
    _need(not any(node.getAttributeNS(R, "id") in discarded for node in deck.getElementsByTagName("*")),
          "A custom show still references a deleted slide")
    associations = _document(parts, rels)
    for link in list(associations.getElementsByTagNameNS(PKG, "Relationship")):
        if link.getAttribute("Id") in discarded:
            link.parentNode.removeChild(link)
    parts[rels] = associations.toxml(encoding="utf-8")
    unused = previous - _related(parts)
    _need(removed <= unused, "A retained slide or hyperlink still depends on a deleted page")
    for name in unused:
        del parts[name]
    manifest = _document(parts, "[Content_Types].xml")
    for entry in list(manifest.getElementsByTagNameNS("*", "Override")):
        if part_name(entry.getAttribute("PartName")).lstrip("/") in unused:
            entry.parentNode.removeChild(entry)
    parts["[Content_Types].xml"] = manifest.toxml(encoding="utf-8")


def _fixed_text(container):
    for props in container.getElementsByTagNameNS(A, "bodyPr"):
        for mode in ("normAutofit", "spAutoFit"):
            for child in _elements(props, A, mode):
                tag = (child.prefix + ":" if child.prefix else "") + "noAutofit"
                fixed = props.ownerDocument.createElementNS(A, tag)
                props.replaceChild(fixed, child)


def apply_revision(parts, operations, case_id):
    """Apply one ordered revision to a private part map, without changing the source map."""
    _need(isinstance(operations, list), "A revision requires an array of operations")
    revised = dict(parts)
    original_order = slide_parts(revised)
    revised = prepare_notes(revised, operations, original_order)
    order = list(original_order)
    documents, changed, charts = {}, set(), set()
    for edit in operations:
        _need(isinstance(edit, dict), "Each operation needs a descriptor")
        if edit.get("op") == "delete":
            _need(set(edit) == {"op", "slide"} and len(order) > 1, "Keep at least one slide")
            removed = _at(order, edit["slide"], "slide")
            _need(removed not in documents, "Do not edit and delete the same slide in one round")
            order.remove(removed)
            continue
        if edit.get("op") == "reorder":
            positions = edit["order"]
            _need(set(edit) == {"op", "order"} and isinstance(positions, list)
                  and all(type(i) is int for i in positions) and sorted(positions) == list(range(1, len(order)+1)),
                  "Supply each current slide number exactly once")
            order = [order[i-1] for i in positions]
            continue
        edit = _validate_operation(edit)
        part = _at(order, edit["slide"], "slide")
        if part not in documents:
            documents[part] = _document(revised, part)
        slide = documents[part]
        action = edit["op"]
        if action in ("chart", "sync"):
            chart_id = edit["chart_shape"] if action == "sync" else edit["shape"]
            charts.add(_update_chart(revised, part, _shape(slide, chart_id, "graphicFrame"), edit))
        if action == "notes":
            page, body = notes_slide(revised, part)
            _need(body is not None, "Select an existing speaker notes body")
            if edit["old"]:
                _replace_text(body, edit["old"], edit["new"])
            else:
                _set(_one(body.getElementsByTagNameNS(A, "t"), "new speaker notes field"), edit["new"])
            _fixed_text(body)
            revised[page] = body.ownerDocument.toxml(encoding="utf-8")
        if action == "text":
            if "shape" in edit:
                box = _shape(slide, edit["shape"], "sp")
            else:
                boxes = [shape for shape in slide.getElementsByTagNameNS(P, "sp") if any(
                    edit["old"] in "".join(_value(token) for token in run)
                    for para in shape.getElementsByTagNameNS(A, "p") for run in _chunks(para))]
                box = _one(boxes, "text shape matching the original span")
            _replace_text(box, edit["old"], edit["new"])
            _fixed_text(box)
            changed.add(part)
        if action in ("cell", "sync"):
            frame = _shape(slide, edit["shape"], "graphicFrame")
            table = _one(frame.getElementsByTagNameNS(A, "tbl"), "editable table")
            row = _at(_elements(table, A, "tr"), edit["row"], "table row")
            cell = _at(_elements(row, A, "tc"), edit["column"], "table column")
            _replace_text(cell, edit["old"], edit["new"], cell=True)
            _fixed_text(cell)
            changed.add(part)
    for name in sorted(charts):
        _final_points(revised, name)
    _arrange(revised, original_order, order)
    for index, part in enumerate(order):
        slide = documents.get(part) or _document(revised, part)
        cleanup = (part in changed or not operations) and _discard_unused(slide)
        if index == 0:
            _need(str(case_id) not in _text(slide), "Cover exposes the case identifier")
        if cleanup or part in changed:
            revised[part] = slide.toxml(encoding="utf-8")
    return revised


if __name__ == "__main__":
    argparse.ArgumentParser(description="OOXML operations for the slide revision toolbox.").print_help()

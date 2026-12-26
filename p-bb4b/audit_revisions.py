import sys; sys.dont_write_bytecode = True

import argparse
import hashlib
import io
import json
import posixpath
import re
import stat
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET


NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
}
RID = "{" + NS["r"] + "}id"
NUMERIC = re.compile(r"[+−-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+−-]?[0-9]+)?[%‰]?")
POINT_RANGE = re.compile(
    r"(?P<sheet>'(?:[^']|'')+'|[^'!\[\]]+)!\$?([A-Za-z]+)\$?([1-9]\d*)"
    r"(?::\$?([A-Za-z]+)\$?([1-9]\d*))?"
)


def part_name(raw):
    """Decode UTF-8 escapes in an internal OPC part reference without resolving external URIs."""
    if not raw or re.search(r"%(?![0-9a-fA-F]{2})|%(?:2f|5c)", raw, re.I):
        raise ValueError("Malformed internal Office part reference")
    value = re.sub(r"(?:%[0-9A-Fa-f]{2})+",
                   lambda m: bytes.fromhex(m[0].replace("%", "")).decode("utf-8"), raw)
    if value.startswith("//") or re.search(r"[:?#\\\x00-\x1f\x7f]", value):
        raise ValueError("Expected an internal Office part reference")
    return value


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


def package(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = {}
        for entry in archive.infolist():
            name = entry.filename
            if entry.is_dir():
                continue
            require(name and not name.startswith("/") and "\\" not in name and
                    not {".", "..", ""}.intersection(name.split("/")) and name not in members,
                    "Invalid or duplicate package part")
            members[name] = archive.read(entry)
    require("[Content_Types].xml" in members and "_rels/.rels" in members, "Incomplete Office package")
    return members


def parse(raw):
    require(not re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I), "Unsupported XML declaration")
    return ET.fromstring(raw)


def target(parts, owner, rel_id, kind):
    directory, name = posixpath.split(owner)
    relations = parse(parts[posixpath.join(directory, "_rels", name + ".rels")])
    matches = [item for item in relations if item.get("Id") == rel_id]
    require(len(matches) == 1 and matches[0].get("TargetMode", "Internal") == "Internal",
            "Expected one internal relationship")
    relation = matches[0]
    require(relation.get("Type", "").endswith("/" + kind), f"Unexpected {kind} relationship")
    value = part_name(relation.attrib["Target"])
    path = posixpath.normpath(posixpath.join(directory, value)).lstrip("/")
    require(path in parts, "Dangling Office relationship")
    return path


def sequence(parts):
    root = parse(parts["ppt/presentation.xml"])
    slide_ids = root.findall("./p:sldIdLst/p:sldId", NS)
    order = [target(parts, "ppt/presentation.xml", item.attrib[RID], "slide") for item in slide_ids]
    require(order and len(order) == len(set(order)), "Missing or repeated slide")
    return order


def fingerprint(element):
    # Prefix spellings may change on serialization. Element names and attributes must agree.
    content = element.text or ""
    if len(element) and not content.strip():
        content = ""
    children = tuple((fingerprint(child), (child.tail or "").strip()) for child in element)
    return element.tag, sorted(element.attrib.items()), content, children


def position(value, count=None):
    require(type(value) is int and value > 0 and (count is None or value <= count),
            "Index outside the revision target")
    return value - 1


def one(elements, context):
    require(len(elements) == 1, f"Expected a unique {context}")
    return elements[0]


def shape_by_id(slide, identifier):
    position(identifier)
    candidates = []
    for node in slide.iter():
        if node.tag not in ("{" + NS["p"] + "}sp", "{" + NS["p"] + "}graphicFrame"):
            continue
        name = node.find("./*/p:cNvPr", NS)
        if name is not None and name.get("id") == str(identifier):
            candidates.append(node)
    return one(candidates, "shape identifier")


def all_text(node):
    return "".join(part.text or "" for part in node.findall(".//a:t", NS))


def blank(slot):
    return (slot.find("p:nvSpPr/p:nvPr/p:ph", NS) is not None and
            not all_text(slot).strip() and slot.find(".//a:fld", NS) is None
            and slot.find(".//a:blip", NS) is None)


def remove_vacant(slide):
    empty = []
    for owner in slide.iter():
        for child in owner.findall("p:sp", NS):
            if blank(child):
                empty.append((owner, child))
    for owner, child in empty:
        owner.remove(child)
    return bool(empty)


def regular_runs(paragraph):
    segment = []
    for element in paragraph:
        if element.tag == "{" + NS["a"] + "}r":
            fragment = element.find("a:t", NS)
            if fragment is not None:
                segment.append(fragment)
        elif segment:
            yield segment
            segment = []
    if segment:
        yield segment


def rewrite(slot, before, after, cell):
    require(type(before) is str and before and type(after) is str, "Invalid text request")
    if cell:
        require(all_text(slot) == before, "Table source value does not match the requested edit")
    opportunities = []
    for para in slot.findall(".//a:p", NS):
        for runs in regular_runs(para):
            phrase = "".join(node.text or "" for node in runs)
            start = phrase.find(before)
            while start >= 0:
                opportunities.append((para, runs, start))
                start = phrase.find(before, start + 1)
    paragraph, runs, first = one(opportunities, "text match")
    original = all_text(paragraph)
    # Preserve the style boundary of every unchanged character, including any
    # suffix of a matched phrase in a run with distinct font properties.
    prefix = len(posixpath.commonprefix((before, after)))
    suffix = len(posixpath.commonprefix((before[prefix:][::-1], after[prefix:][::-1])))
    last = first + len(before) - suffix
    first += prefix
    after = after[prefix:len(after)-suffix]
    offset = 0
    for node in runs:
        chunk = node.text or ""
        end = offset + len(chunk)
        if first == last and chunk and end >= first:
            node.text = chunk[:first-offset] + after + chunk[first-offset:]
            break
        lo, hi = max(offset, first), min(end, last)
        if lo < hi:
            cut = hi - first if hi < last else len(after)
            node.text = chunk[:lo-offset] + after[lo-first:cut] + chunk[hi-offset:]
        offset = end
    if not cell:
        require(NUMERIC.findall(original) == NUMERIC.findall(all_text(paragraph)),
                "Unapproved number change in a text edit")


def excel_column(letters):
    column = 0
    for letter in letters.upper():
        column = column*26 + ord(letter)-64
    require(1 <= column <= 16384, "Invalid worksheet column")
    return column


def worksheet_reference(formula, offset, count):
    parsed = POINT_RANGE.fullmatch((formula or "").strip())
    require(parsed, "Chart cache must refer to a single worksheet vector")
    name, left, top, right, bottom = parsed.groups()
    if name.startswith("'"):
        name = name[1:-1].replace("''", "'")
    col, end = excel_column(left), excel_column(right or left)
    row, stop = int(top), int(bottom or top)
    require(row <= stop <= 1048576 and col <= end and (row == stop or col == end),
            "Unsupported or reversed chart reference")
    require(offset < count == stop-row+end-col+1, "Point or cache size disagrees with the worksheet range")
    if row == stop:
        col += offset
    else:
        row += offset
    chars = []
    while col:
        col, char = divmod(col-1, 26)
        chars.append(chr(65+char))
    return name, "".join(reversed(chars)) + str(row)


def edit_point(presentation, owner, frame, operation, charts, workbooks):
    chart_ref = one(frame.findall(".//c:chart", NS), "chart frame")
    chart_path = target(presentation, owner, chart_ref.attrib[RID], "chart")
    if chart_path not in charts:
        charts[chart_path] = parse(presentation[chart_path])
    chart = charts[chart_path]
    series = chart.findall(".//c:ser", NS)
    current = series[position(operation["series"], len(series))]
    point = position(operation["point"])
    values = one(current.findall("c:val/c:numRef", NS) + current.findall("c:yVal/c:numRef", NS),
                 "numeric series")
    count = int(one(values.findall("c:numCache/c:ptCount", NS), "cache count").attrib["val"])
    points = values.findall("c:numCache/c:pt", NS)
    indices = [int(pt.attrib["idx"]) for pt in points]
    require(len(set(indices)) == len(indices) and all(0 <= i < count for i in indices),
            "Duplicate or out-of-range cache index")
    candidates = [pt for pt in points if int(pt.attrib["idx"]) == point]
    node = one(one(candidates, "series point").findall("c:v", NS), "cached numeric value")
    sheet_name, address = worksheet_reference(values.findtext("c:f", namespaces=NS), point, count)
    embedded = one(chart.findall(".//c:externalData", NS), "embedded source")
    book_path = target(presentation, chart_path, embedded.attrib[RID], "package")
    require(book_path.lower().endswith(".xlsx"), "Chart workbook must be XLSX")
    if book_path not in workbooks:
        workbooks[book_path] = package(presentation[book_path]), {}
    parts, opened = workbooks[book_path]
    sheets = parse(parts["xl/workbook.xml"]).findall("s:sheets/s:sheet", NS)
    tab = one([s for s in sheets if s.get("name") == sheet_name], "worksheet")
    sheet_path = target(parts, "xl/workbook.xml", tab.attrib[RID], "worksheet")
    if sheet_path not in opened:
        opened[sheet_path] = parse(parts[sheet_path])
    cells = opened[sheet_path].findall(".//s:sheetData/s:row/s:c", NS)
    cell = one([c for c in cells if c.get("r", "").upper() == address], "spreadsheet address")
    require(cell.get("t", "n") == "n" and cell.find("s:f", NS) is None, "Expected a numeric literal")
    raw = one(cell.findall("s:v", NS), "worksheet value")
    old, new = Decimal(str(operation["old"])), Decimal(str(operation["new"]))
    require(old.is_finite() and new.is_finite() and Decimal(node.text) == old == Decimal(raw.text),
            "Source worksheet and chart cache disagree")
    raw.text = node.text = str(operation["new"])


def final_workbook_check(current, chart_path):
    """Read all final cache points from the delivered chart and the embedded numeric sheet."""
    chart = parse(current[chart_path])
    external = one(chart.findall(".//c:externalData", NS), "final workbook reference")
    workbook = package(current[target(current, chart_path, external.attrib[RID], "package")])
    index = "xl/workbook.xml"
    pages = parse(workbook[index]).findall("s:sheets/s:sheet", NS)
    grids = {}
    for series in chart.findall(".//c:ser", NS):
        refs = series.findall("c:val/c:numRef", NS) + series.findall("c:yVal/c:numRef", NS)
        for ref in refs:
            total = int(one(ref.findall("c:numCache/c:ptCount", NS), "series length").attrib["val"])
            visited = set()
            for pt in ref.findall("c:numCache/c:pt", NS):
                offset = int(pt.attrib["idx"])
                require(0 <= offset < total and offset not in visited, "Invalid final series index")
                visited.add(offset)
                tab, cell = worksheet_reference(ref.findtext("c:f", namespaces=NS), offset, total)
                if tab not in grids:
                    sheet = one([page for page in pages if page.get("name") == tab], "final worksheet")
                    sheet_xml = parse(workbook[target(workbook, index, sheet.attrib[RID], "worksheet")])
                    entries = sheet_xml.findall(".//s:sheetData/s:row/s:c", NS)
                    grids[tab] = {c.attrib["r"].upper(): c for c in entries}
                    require(len(grids[tab]) == len(entries), "Repeated worksheet address")
                actual = grids[tab][cell]
                require(actual.get("t", "n") == "n", "Expected a numeric worksheet value")
                cached = Decimal(one(pt.findall("c:v", NS), "numeric cache value").text)
                stored = Decimal(one(actual.findall("s:v", NS), "final workbook value").text)
                require(cached.is_finite() and stored.is_finite() and cached == stored,
                        "Final chart cache and workbook differ at " + tab + "!" + cell)


def fixed_frame(slot):
    for body in slot.findall(".//a:bodyPr", NS):
        for child in body.findall("a:normAutofit", NS) + body.findall("a:spAutoFit", NS):
            child.clear()
            child.tag = "{" + NS["a"] + "}noAutofit"


def note_body(parts, owner, notes):
    folder, leaf = posixpath.split(owner)
    rels = parse(parts[posixpath.join(folder, "_rels", leaf + ".rels")])
    note = one([r for r in rels if r.get("Type", "").endswith("/notesSlide")], "speaker notes link")
    path = target(parts, owner, note.attrib["Id"], "notesSlide")
    require(path.startswith("ppt/notesSlides/"), "Invalid speaker notes path")
    if path not in notes:
        notes[path] = parse(parts[path])
    require(notes[path].tag == "{" + NS["p"] + "}notes", "Invalid speaker notes root")
    return one([shape for shape in notes[path].findall(".//p:sp", NS)
                if shape.find("p:nvSpPr/p:nvPr/p:ph[@type='body']", NS) is not None], "speaker notes body")


def live_members(parts, override=None):
    included = set()
    pending = [""]
    while pending:
        source = pending.pop()
        if source in included:
            continue
        included.add(source)
        parent, leaf = posixpath.split(source)
        name = posixpath.join(parent, "_rels", leaf+".rels")
        if name not in parts:
            continue
        included.add(name)
        entries = override if override is not None and source == "ppt/presentation.xml" else parse(parts[name])
        for node in entries:
            if node.get("TargetMode", "Internal") != "Internal":
                continue
            target_name = part_name(node.attrib["Target"].split("#")[0].split("?")[0])
            path = posixpath.normpath(posixpath.join(parent, target_name)).lstrip("/")
            require(path in parts, "Missing linked package member")
            pending.append(path)
    return included


def audit_order(previous, current, final, changes):
    initial = sequence(previous)
    pages = list(initial)
    edits = []
    for op in changes:
        if op["op"] == "reorder":
            perm = op["order"]
            require(set(op) == {"op", "order"} and type(perm) is list and len(perm) == len(pages)
                    and len(set(perm)) == len(perm), "Invalid slide permutation")
            pages = [pages[position(i, len(pages))] for i in perm]
        elif op["op"] == "delete":
            require(set(op) == {"op", "slide"} and len(pages) > 1, "Invalid slide deletion")
            del pages[position(op["slide"], len(pages))]
        else:
            edits.append((pages[position(op["slide"], len(pages))], op))
    identical(final, pages, "current slide order")
    require(all(part in final for part, _ in edits), "An edited slide was discarded")
    if initial == final:
        require(previous.keys() == current.keys(), "Unexpected package inventory")
        return edits, set()
    index = "ppt/presentation.xml"
    root = parse(previous[index])
    require(not any(n.tag.endswith("}sectionLst") for n in root.iter()), "Unresolved slide sections")
    listing = one(root.findall("p:sldIdLst", NS), "presentation index")
    entries = listing.findall("p:sldId", NS)
    ids = dict(zip(initial, entries))
    for entry in entries:
        listing.remove(entry)
    listing.extend(ids[name] for name in pages)
    require(fingerprint(root) == fingerprint(parse(current[index])), "Unexpected presentation metadata change")
    affected = {index}
    removed = set(initial) - set(final)
    obsolete = set()
    if removed:
        rels, manifest = "ppt/_rels/presentation.xml.rels", "[Content_Types].xml"
        affected.update((rels, manifest))
        discarded = {ids[path].attrib[RID] for path in removed}
        require(not any(node.get(RID) in discarded for node in root.iter()), "Deleted page used by a custom show")
        graph = parse(previous[rels])
        for edge in list(graph):
            if edge.get("Id") in discarded:
                graph.remove(edge)
        require(fingerprint(graph) == fingerprint(parse(current[rels])), "Slide relationships changed")
        obsolete = live_members(previous) - live_members(previous, graph)
        require(removed <= obsolete, "A retained page references a deleted slide")
        types = parse(previous[manifest])
        for item in list(types):
            if item.tag.endswith("}Override") and part_name(item.attrib["PartName"]).lstrip("/") in obsolete:
                types.remove(item)
        require(fingerprint(types) == fingerprint(parse(current[manifest])), "Content-type registry drift")
    require(set(current) == set(previous)-obsolete, "Missing retained data or stale deleted resources")
    return edits, affected | obsolete


def verify_revision(previous, current, order, changes, case_id):
    from _notes import prepare_notes
    previous = prepare_notes(previous, changes, sequence(previous))
    edits, allowed = audit_order(previous, current, order, changes)
    expected = {name: parse(previous[name]) for name in order}
    charts, books, touched, notes = {}, {}, set(), {}
    for slide, op in edits:
        kind = op["op"]
        modifiers = {"notes": set(), "text": set(), "cell": {"row", "column"}, "chart": {"series", "point"},
                     "sync": {"row", "column", "chart_shape", "series", "point"}}
        required = {"op", "slide", "old", "new"}
        if kind != "notes" and (kind != "text" or "shape" in op):
            required.add("shape")
        require(kind in modifiers and set(op) == required | modifiers[kind],
                "Unknown operation or missing edit fields")
        op = dict(op)
        for key in ("old", "new"):
            if type(op[key]) in (int, float, Decimal):
                op[key] = str(float(op[key])) if type(op[key]) is Decimal else str(op[key])
                require(Decimal(op[key]).is_finite(), "Nonfinite slide value")
        require(all(type(op[key]) is str and not re.search(r"[\x00-\x1f]", op[key]) for key in ("old", "new"))
                and (op["old"] or kind == "notes" and op["new"].strip()) and op["old"] != op["new"], "Invalid edit text")
        part = expected[slide]
        if kind == "notes":
            slot = note_body(previous, slide, notes)
            if op["old"]:
                rewrite(slot, op["old"], op["new"], False)
            else:
                node = one(slot.findall(".//a:t", NS), "new speaker notes body")
                require(not node.text, "Speaker notes already populated")
                node.text = op["new"]
            fixed_frame(slot)
        elif kind != "chart":
            if "shape" in op:
                slot = shape_by_id(part, op["shape"])
            else:
                matches = [shape for shape in part.findall(".//p:sp", NS) if any(
                    op["old"] in "".join(t.text or "" for t in run)
                    for para in shape.findall(".//a:p", NS) for run in regular_runs(para))]
                slot = one(matches, "matching text shape")
            if kind == "text":
                require(slot.tag == "{" + NS["p"] + "}sp", "Text operation requires a native text shape")
            if kind in ("cell", "sync"):
                table = one(slot.findall(".//a:tbl", NS), "target table")
                rows = table.findall("a:tr", NS)
                tr = rows[position(op["row"], len(rows))]
                cells = tr.findall("a:tc", NS)
                slot = cells[position(op["column"], len(cells))]
            rewrite(slot, op["old"], op["new"], kind != "text")
            fixed_frame(slot)
            touched.add(slide)
        if kind in ("chart", "sync"):
            chart_slot = shape_by_id(part, op["shape" if kind == "chart" else "chart_shape"])
            edit_point(previous, slide, chart_slot, op, charts, books)

    for name in order:
        tree = expected[name]
        if (name in touched or not changes) and remove_vacant(tree):
            touched.add(name)
        if name in touched:
            actual = parse(current[name])
            require(fingerprint(tree) == fingerprint(actual),
                    f"Unexpected run, field, geometry or text change in {name}")
        if name == order[0]:
            require(str(case_id) not in all_text(tree), "The cover exposes the case identifier")

    for name, expected_notes in notes.items():
        require(fingerprint(parse(current[name])) == fingerprint(expected_notes), "Unapproved change to speaker notes")
        touched.add(name)
    for name, chart in charts.items():
        final_workbook_check(current, name)
        require(fingerprint(parse(current[name])) == fingerprint(chart), "Unexpected chart revision")
    for name, (parts, worksheets) in books.items():
        observed = package(current[name])
        require(observed.keys() == parts.keys(), "Workbook part inventory changed")
        for member in parts:
            if member in worksheets:
                require(fingerprint(parse(observed[member])) == fingerprint(worksheets[member]),
                        "Revised workbook value or cell formatting disagrees with the chart")
            else:
                require(observed[member] == parts[member], "Unrelated workbook part changed")
    for member in previous.keys() - touched - charts.keys() - books.keys() - allowed:
        require(digest(previous[member]) == digest(current[member]), f"Unapproved edit to {member}")


def check_table(table, plan):
    """Read the three horizontal rules and each measurement directly from DrawingML."""
    rows = table.findall("a:tr", NS)
    expected = [plan["headers"], *plan["rows"]]
    require(len(rows) == len(expected) >= 2 and len(plan["headers"]) ==
            len(table.findall("a:tblGrid/a:gridCol", NS)), "Wrong clinical table size")
    for i, (row, record) in enumerate(zip(rows, expected)):
        cells = row.findall("a:tc", NS)
        require(len(cells) == len(record) == len(plan["headers"]), "Missing column in the clinical table")
        for cell, value in zip(cells, record):
            observed = one(cell.findall("a:txBody/a:p/a:r/a:t", NS), "clinical table value")
            if type(value) in (Decimal, float, int):
                require(Decimal(observed.text) == Decimal(str(value)), "Incorrect value in generated table")
            else:
                identical(observed.text, value, "generated table text")
            for edge in ("L", "R", "T", "B"):
                line = one(cell.findall("a:tcPr/a:ln"+edge, NS), "table border")
                ruled = i == 0 and edge in ("T", "B") or i == len(rows)-1 and edge == "B"
                if ruled:
                    require(line.find("a:solidFill/a:srgbClr", NS) is not None and
                            int(line.get("w", "0")) > 0 and line.find("a:noFill", NS) is None,
                            "One of the three table rules is missing")
                else:
                    require(len(line) == 1 and line.find("a:noFill", NS) is not None,
                            "Unexpected line inside a three-rule table")


def check_generated_chart(parts, path, plan):
    chart = parse(parts[path])
    plot = one(chart.findall("c:chart/c:plotArea", NS), "chart plot area")
    kind = plan.get("type", "column")
    require(kind in ("bar", "column", "line"), "Unsupported chart type")
    expected = "lineChart" if kind == "line" else "barChart"
    graphic = one([item for item in plot if item.tag.endswith("Chart")], "native chart")
    require(graphic.tag == "{"+NS["c"]+"}"+expected, "Changed chart family")
    if kind != "line":
        direction = one(graphic.findall("c:barDir", NS), "bar orientation")
        require(direction.get("val") == ("bar" if kind == "bar" else "col"), "Incorrect chart orientation")
    for axis in ("catAx", "valAx"):
        position = one(plot.findall("c:"+axis+"/c:tickLblPos", NS), "tick position")
        require(position.get("val") == "low", "Axis labels must clear signed measurements")
    book_id = one(chart.findall("c:externalData", NS), "embedded data").attrib[RID]
    book = package(parts[target(parts, path, book_id, "package")])
    tab = one(parse(book["xl/workbook.xml"]).findall("s:sheets/s:sheet", NS), "chart worksheet")
    sheet = parse(book[target(book, "xl/workbook.xml", tab.attrib[RID], "worksheet")])
    strings = ["".join(t.text or "" for t in entry.findall(".//s:t", NS))
               for entry in parse(book["xl/sharedStrings.xml"]).findall("s:si", NS)]
    cells = sheet.findall("s:sheetData/s:row/s:c", NS)
    lookup = {node.attrib["r"]: node for node in cells}
    require(len(cells) == len(lookup), "Duplicate measurement in the workbook")
    addressed = set()

    def verify_vector(reference, values, numeric):
        cache = "numCache" if numeric else "strCache"
        points = reference.findall("c:"+cache+"/c:pt", NS)
        size = one(reference.findall("c:"+cache+"/c:ptCount", NS), "point count")
        require(len(values) == len(points) == int(size.attrib["val"]), "Incomplete chart cache")
        formula = one(reference.findall("c:f", NS), "chart formula").text
        for idx, (point, value) in enumerate(zip(points, values)):
            require(int(point.attrib["idx"]) == idx, "Unexpected chart category order")
            cached = one(point.findall("c:v", NS), "cached chart value").text
            name, address = worksheet_reference(formula, idx, len(values))
            require(name == tab.attrib["name"] and address in lookup, "Chart points to an unknown cell")
            addressed.add(address)
            cell = lookup[address]
            literal = one(cell.findall("s:v", NS), "literal worksheet value").text
            require(cell.find("s:f", NS) is None, "Unexpected formula in clinical evidence")
            if numeric:
                require(cell.get("t", "n") == "n" and Decimal(literal) == Decimal(cached) == Decimal(str(value)),
                        "Numeric chart point disagrees with the workbook or the clinical plan")
            else:
                require(cell.get("t") == "s" and 0 <= int(literal) < len(strings)
                        and strings[int(literal)] == cached == value, "Changed category or series label")

    actual = graphic.findall("c:ser", NS)
    require(len(actual) == len(plan["series"]) > 0, "Changed number of measured series")
    for i, (series, data) in enumerate(zip(actual, plan["series"])):
        for field in ("idx", "order"):
            require(int(one(series.findall("c:"+field, NS), "series order").attrib["val"]) == i,
                    "Incorrect order of chart series")
        if kind != "line":
            require(one(series.findall("c:invertIfNegative", NS), "signed bar style").get("val") == "0",
                    "Negative values must retain their fill")
        verify_vector(one(series.findall("c:tx/c:strRef", NS), "series name"), [data["name"]], False)
        verify_vector(one(series.findall("c:cat/c:strRef", NS), "category vector"), plan["categories"], False)
        verify_vector(one(series.findall("c:val/c:numRef", NS), "series vector"), data["values"], True)
    require(addressed == set(lookup), "Unreferenced chart data in the embedded workbook")


def verify_composition(inbox, inputs, plan, parts, order):
    require(isinstance(plan, list) and len(plan) == len(order), "Composition slide count mismatch")
    for page, name in zip(plan, order):
        root = parse(parts[name])
        tables = root.findall(".//a:tbl", NS)
        charts = root.findall(".//c:chart", NS)
        require(len(tables) == int("table" in page) and len(charts) == int("chart" in page),
                "Missing or undeclared editable clinical measurements")
        if tables:
            check_table(tables[0], page["table"])
        if charts:
            check_generated_chart(parts, target(parts, name, charts[0].attrib[RID], "chart"), page["chart"])
        table_runs = {run for table in tables for run in table.findall(".//a:t", NS)}
        lines = [node.text or "" for node in root.findall(".//a:t", NS) if node not in table_runs]
        identical(lines, [page["heading"], *page.get("points", [])], f"generated text in {name}")
        visuals = root.findall(".//a:blip", NS)
        if page.get("figure"):
            source = page["figure"]
            require(source in inputs, "Unverified figure source")
            embedded = one(visuals, "generated slide figure")
            media = target(parts, name, embedded.attrib["{" + NS["r"] + "}embed"], "image")
            require(digest(parts[media]) == inputs[source], "Incorrect embedded figure")
        else:
            require(not visuals, "Undeclared illustration")


def result_fields(spec):
    if type(spec) is dict and set(spec) in ({"fields"}, {"required_fields"}):
        inner = next(iter(spec.values()))
        if type(inner) in (dict, list):
            spec = inner
    if isinstance(spec, list):
        items = {}
        for entry in spec:
            name = entry["name"] if isinstance(entry, dict) else entry
            require(name not in items, "Duplicate field in output contract")
            items[name] = entry if isinstance(entry, dict) else {}
    else:
        require(isinstance(spec, dict), "Invalid field descriptor")
        if isinstance(spec.get("properties"), dict) or isinstance(spec.get("required"), list):
            items = spec.get("properties", {}).copy()
            required = spec.get("required", [])
            require(spec.get("type", "object") == "object" and isinstance(items, dict)
                    and isinstance(required, list) and len(set(required)) == len(required),
                    "Malformed result schema")
            for key in required:
                items.setdefault(key, {})
        else:
            items = spec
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
        require(isinstance(facts, dict) and key in facts, "Unknown evidence reference")
        facts = facts[key]
    return facts


def proof_inventory(case, review, folder, files):
    spec = case.get("output_contract", {})
    required = spec.get("required_files", []) if type(spec) is dict else []
    requested = next((n for n in required if type(n) is str and n.lower().endswith(".pdf")), None)
    if review.get("mode") != "rendered":
        require(requested is None, "Missing required PDF")
        return set()
    name = case.get("render_pdf", requested or "visual_review.pdf")
    require(review["pdf"] == name and name in files and files[name] == review["pdf_sha256"],
            "Missing or altered slide PDF")
    raw = (folder/name).read_bytes()
    require(raw.startswith(b"%PDF-") and b"%%EOF" in raw[-1024:], "Incomplete PDF proof")
    sequence = [f"previews/slide-{i:03d}.png" for i in range(1, len(review["pages"])+1)]
    identical(review["previews"], sequence, "ordered slide previews")
    for path, page in zip(sequence, review["pages"]):
        require(path in files and files[path] == page["preview_sha256"], "Missing or altered PNG preview")
        data = (folder/path).read_bytes()
        require(data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and data.endswith(b"IEND\xaeB\x60\x82")
                and min(int.from_bytes(data[i:i+4], "big") for i in (16, 20)) > 0, "Incomplete PNG proof")
    return {name, *sequence}


def check_review(record, checksum, count, required):
    """Bind the recorded local render to the delivered deck and validate every page entry."""
    require(type(required) is bool and isinstance(record, dict), "Invalid visual check policy")
    require(record.get("deck_sha256") == checksum, "Visual review belongs to a different presentation")
    if record.get("mode") == "xml-only":
        require(not required and set(record) == {"mode", "reason", "deck_sha256"}
                and type(record["reason"]) is str and record["reason"].strip(), "Missing required visual proof")
        return "xml-only"
    require(record.get("mode") == "rendered" and set(record) == {"mode", "deck_sha256", "pdf_sha256", "pages", "pdf", "previews"}
            and re.fullmatch("[0-9a-f]{64}", record["pdf_sha256"]), "Invalid rendered PDF record")
    require(type(record["pages"]) is list and len(record["pages"]) == count, "Incorrect rendered page count")
    for page in record["pages"]:
        require(type(page) is dict and set(page) == {"words", "warnings", "raster_sha256", "preview_sha256"}
                and type(page["words"]) is int and page["words"] >= 0
                and re.fullmatch("[0-9a-f]{64}", page["raster_sha256"]), "Incomplete page proof")
        alerts = page["warnings"]
        require(type(alerts) is list and alerts == sorted(set(alerts)) and set(alerts) <= {"overlap", "overflow"}
                and not (required and alerts), "Unresolved layout issue in page proof")
    return "rendered"


def verify_result(case, filename, checksum, rounds, slides, links, result, mode, review):
    descriptors = result_fields(case["output_contract"])
    fixed = {"case_id": case["case_id"], "status": "completed"}
    fixed.update(all_present=all(key in result and result[key] is not None for key in descriptors),
                 provenance="content_map.json",
                  uncertainty='Edit validation preserves supplied evidence. Rendering can vary with fonts and software.')
    require(fixed["all_present"], "Incomplete result binding")
    require(type(links) is dict and set(links) == set(descriptors)-set(fixed), "Incomplete field bindings")
    for field, assigned in case.get("deck_links", {}).items():
        identical(links[field], assigned, "case field binding")
    evidence = {"deck": filename, "revision_count": rounds, "slide_count": slides, "history": "change_log.md",
                "index": "content_map.json", "reproduce": "reproduce.sh", "checksum": checksum, "render_mode": mode}
    if mode == "rendered":
        evidence.update(pdf=review["pdf"], previews=review["previews"])
    evidence.update(evidence_map="evidence_map.json", reproduce="reproduce.py", reproduce_py="reproduce.py", reproduce_sh="reproduce.sh")
    bound = {k: dereference(v, evidence) for k, v in links.items()}
    identical(result, {**fixed, **bound}, "result.json")
    for key, spec in descriptors.items():
        validate_value(result[key], spec)


LAUNCHER = ('#!/bin/sh\nset -eu\nhere=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
            'exec python3 -B "$here/replay/revise.py" rebuild --inbox "$1" --stage "$2" --publish "$3" '
            '--rounds "$here/replay/rounds.json"\n')


REPLAY_CODE = {"revise.py", "_surgery.py", "_notes.py", "_record.py", "_scratch.py", "_m3.py", "_delivery.py", "_contrast.py", "audit_revisions.py"}


def reproduction(folder, rounds, links):
    from _m3 import work_plan
    replay = folder / "replay"
    launcher = LAUNCHER
    plan = work_plan()
    if plan:
        launcher = LAUNCHER.rstrip() + ' --plan "$here/replay/plan.json"\n'
        snapshot = json.dumps(plan, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        require((replay / "plan.json").read_bytes() == snapshot.encode("utf-8"), "Changed revision plan")
    require((folder / "reproduce.sh").read_bytes() == launcher.encode("utf-8"), "Incorrect replay command")
    identical(read_json(replay / "rounds.json"), rounds, "reproduction rounds")
    identical(read_json(replay / "links.json"), links, "reproduction bindings")
    for script in REPLAY_CODE:
        contents = (replay / script).read_bytes()
        require(contents.strip() and contents.startswith(b"import sys; sys.dont_write_bytecode = True\n"),
                "Incomplete replay code")
        require(contents == Path(__file__).with_name(script).read_bytes(), "Changed replay program: " + script)
        compile(contents.decode("utf-8"), script, "exec")


def audit(inbox, out, computed=None):
    require(inbox != out and inbox not in out.parents and out not in inbox.parents,
            "Separate the source and publication directories")
    inputs = file_inventory(inbox)
    require({"case.json", "task.md"} <= inputs.keys(), "Missing case information")
    files = file_inventory(out)
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, read_json))
    identity = case["case_id"]
    require(type(identity) in (int, str), "Invalid case identifier")
    index = read_json(out / "content_map.json")
    require(set(index) == {"case_id", "source_hashes", "filename", "rounds", "versions", "links", "visual_review"},
            "Unexpected content map fields")
    identical(index["case_id"], identity, "case ID")
    identical(index["source_hashes"], inputs, "source fingerprints")
    filename = case.get("filename", "revised.pptx")
    require(type(filename) is str and not re.search(r"[:\\/\x00-\x1f]", filename)
            and filename.lower().endswith(".pptx") and filename in files,
            "Invalid final deck filename")
    identical(index["filename"], filename, "requested filename")
    rounds = index["rounds"]
    require(isinstance(rounds, list) and rounds and all(type(items) is list for items in rounds),
            "Incomplete revision history")
    if "revisions" in case:
        identical(rounds, case["revisions"], "declared operations")
    source = case.get("source_deck")
    require(bool(source) != bool(case.get("compose")), "Choose exactly one starting deck or composition")
    if source:
        require(source in inputs and not re.search(r"[:\\\x00-\x1f]", source), "Unknown source deck")
    entries = []
    history = ["# Revision history\n\n"]
    previous = None
    version_paths = {f"versions/v{i}/deck.pptx" for i in range(len(rounds)+1)}
    replay = {"replay/" + name for name in REPLAY_CODE | {"links.json", "positions.json", "rounds.json"}}
    from _m3 import work_plan
    if work_plan():
        replay.add("replay/plan.json")
    primary = {filename, "change_log.md", "content_map.json", "reproduce.sh", "result.json"}
    if computed is not None:
        primary.update(("reproduce.py", "evidence_map.json"))
    rendered = proof_inventory(case, index["visual_review"], out, files)
    require(set(files) == primary | replay | version_paths | rendered, "Missing or extra file in revision delivery")
    for n in range(len(rounds)+1):
        path = f"versions/v{n}/deck.pptx"
        blob = (out / path).read_bytes()
        package_hash = digest(blob)
        parts = package(blob)
        order = sequence(parts)
        if n == 0:
            if source:
                require(package_hash == inputs[source], "Initial archive does not match the original deck")
            else:
                verify_composition(inbox, inputs, case["compose"], parts, order)
        else:
            verify_revision(previous, parts, order, rounds[n-1], identity)
            changed = [str(i) for i, name in enumerate(order, 1) if previous[name] != parts[name]]
            history.append(f"- v{n} | {len(rounds[n-1])} operations | changed slides "
                           f"{', '.join(changed) or 'none'}\n")
        if n == 0:
            initial = order
        locations = {name: pos for pos, name in enumerate(order, 1)}
        mapping = [locations.get(name) for name in initial]
        if n:
            history.append("  - v0 to current | " + ", ".join(
                f"{i} -> {dest if dest is not None else 'deleted'}" for i, dest in enumerate(mapping, 1)) + "\n")
        entries.append({"number": n, "sha256": package_hash, "source_positions": mapping,
                        "slides": [{"part": name, "sha256": digest(parts[name])} for name in order]})
        previous = parts
    identical(index["versions"], entries, "revision hashes")
    identical(read_json(out/"replay"/"positions.json"), [v["source_positions"] for v in entries], "replay mapping")
    require(files[filename] == entries[-1]["sha256"], "Final deck differs from the last archived revision")
    require((out / "change_log.md").read_bytes() == "".join(history).encode(), "Incorrect revision history")
    reproduction(out, rounds, index["links"])
    count = len(entries[-1]["slides"])
    mode = check_review(index["visual_review"], files[filename], count, case.get("require_render", False))
    result = read_json(out / "result.json")
    if computed is not None:
        result = {key: result[key] for key in computed}
    verify_result(case, filename, files[filename], len(rounds), count,
                  index["links"], result, mode, index["visual_review"])
    identical(file_inventory(inbox), inputs, "source fingerprints after verification")
    return len(rounds)


def main(computed=None):
    parser = argparse.ArgumentParser(description="Audit slide edits, source locks and archived deck revisions.")
    parser.add_argument("--inbox", type=Path, default=Path("/input"))
    parser.add_argument("--publish", type=Path, default=Path("/app/output"))
    args = parser.parse_args()
    try:
        count = audit(args.inbox.resolve(), args.publish.resolve(), computed)
    except (ArithmeticError, AttributeError, KeyError, IndexError, OSError, RuntimeError, SyntaxError,
            TypeError, ValueError, ET.ParseError, zipfile.BadZipFile, re.error) as exc:
        print(f"Revision audit failed: {exc}", file=sys.stderr)
        return 2
    print(f"Verified {count} deck revisions against the source material.")
    return 0


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(main, checking=True))

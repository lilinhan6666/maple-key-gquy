import sys; sys.dont_write_bytecode = True

import argparse
import hashlib
import io
import json
import posixpath
import re
import stat
import struct
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET


NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
}
RID = "{" + NS["r"] + "}id"
DECK = "ppt/presentation.xml"
EMBED = "{" + NS["r"] + "}embed"
P = "{" + NS["p"] + "}"
A = "{" + NS["a"] + "}"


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
    require(relation.get("Type") == NS["r"] + "/" + kind, f"Unexpected {kind} relationship")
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


def one(elements, context):
    require(len(elements) == 1, f"Expected a unique {context}")
    return elements[0]


def unique_part(parts, owner, kind):
    folder, base = posixpath.split(owner)
    relationships = parse(parts[posixpath.join(folder, "_rels", base + ".rels")])
    links = [entry.attrib["Id"] for entry in relationships if entry.get("Type", "").endswith("/" + kind)]
    return target(parts, owner, one(links, kind + " link"), kind)


def original_locks(parts):
    protected = re.compile(r"ppt/(?:slideMasters|slideLayouts|theme)/[^/]+\.xml")
    return {name: digest(data) for name, data in parts.items() if protected.fullmatch(name)}


def bindings(parts, case):
    presentation = parse(parts[DECK])
    master_id = presentation.find("p:sldMasterIdLst/p:sldMasterId", NS).attrib[RID]
    master = target(parts, DECK, master_id, "slideMaster")
    options = [target(parts, master, item.attrib[RID], "slideLayout")
               for item in parse(parts[master]).findall("p:sldLayoutIdLst/p:sldLayoutId", NS)]
    default = next((n for n, part in enumerate(options, 1) if parse(parts[part]).get("type") == "blank"),
                   len(options))
    number = case.get("layout", default)
    require(type(number) is int and 1 <= number <= len(options), "Layout index is outside the first master")
    chosen = options[number - 1]
    require(unique_part(parts, chosen, "slideMaster") == master, "Layout does not point back to its master")
    theme = unique_part(parts, master, "theme")
    measure = one(presentation.findall("p:sldSz", NS), "slide size")
    return master, chosen, theme, number, int(measure.attrib["cx"]), int(measure.attrib["cy"])


def literal_rgb(value):
    require(re.fullmatch(r"[a-fA-F0-9]{6}", value), "Invalid RGB color")
    return value.upper()


def template_color(master, layout, theme):
    palette = one(theme.findall("a:themeElements/a:clrScheme", NS), "theme palette")
    mapped = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
    for node in [master.find("p:clrMap", NS), layout.find("p:clrMapOvr/a:overrideClrMapping", NS)]:
        if node is not None:
            mapped.update(node.attrib)
    paint = layout.find("p:cSld/p:bg", NS)
    if paint is None:
        paint = master.find("p:cSld/p:bg", NS)
    if paint is not None:
        rule = one(list(paint), "background definition")
        if rule.tag == P + "bgPr":
            rule = one(rule.findall("a:solidFill", NS), "solid background")
        else:
            require(rule.tag == P + "bgRef" and rule.get("idx") == "1001", "Unsupported backdrop style")
            style = theme.find("a:themeElements/a:fmtScheme/a:bgFillStyleLst", NS)[0]
            marker = one(list(style), "background placeholder")
            require(style.tag == A + "solidFill" and marker.tag == A + "schemeClr"
                    and marker.get("val") == "phClr" and not len(marker), "Unsupported theme background")
        color = one(list(rule), "background color")
    else:
        color = ET.Element(A + "schemeClr", val="bg1")
    if color.tag == A + "schemeClr":
        require(not len(color), "Unsupported theme color transformation")
        key = color.attrib["val"]
        item = one([entry for entry in palette if entry.tag == A + mapped.get(key, key)], "theme color")
        color = one(list(item), "color under the scheme key")
    require(not len(color) and color.tag in (A + "srgbClr", A + "sysClr"), "Unsupported template color")
    return literal_rgb(color.attrib["val" if color.tag == A + "srgbClr" else "lastClr"])


def coordinates(transform):
    require(int(transform.get("rot", 0)) % 21600000 == 0, "Rotated frame cannot be audited")
    position = one(transform.findall("a:off", NS), "frame origin")
    size = one(transform.findall("a:ext", NS), "frame size")
    return [int(position.attrib["x"]), int(position.attrib["y"]), int(size.attrib["cx"]), int(size.attrib["cy"])]


def frame(shape):
    paths = {P + "grpSp": "p:grpSpPr/a:xfrm", P + "graphicFrame": "p:xfrm"}
    return shape.find(paths.get(shape.tag, "p:spPr/a:xfrm"), NS)


def decorations(master, layout, extra, width, height):
    boxes = []
    layers = [layout] if layout.get("showMasterSp") in ("0", "false") else [master, layout]
    for layer in layers:
        for item in layer.find("p:cSld/p:spTree", NS):
            if item.tag not in {P + tag for tag in ("sp", "pic", "graphicFrame", "cxnSp", "grpSp")}:
                continue
            transform = frame(item)
            if item.find("*/p:nvPr/p:ph", NS) is None:
                require(transform is not None, "Template artwork has no frame")
                boxes.append(coordinates(transform))
    require(isinstance(extra, list), "Invalid keep-out list")
    zones = []
    for rect in boxes + extra:
        require(type(rect) is list and len(rect) == 4 and all(type(v) is int for v in rect),
                "Keep-out geometry must use four integer EMU values")
        x, y, w, h = rect
        left, top = max(0, x), max(0, y)
        right, bottom = min(width, x + max(w, 1)), min(height, y + max(h, 1))
        if left < right and top < bottom:
            zones.append([left, top, right - left, bottom - top])
    return zones


def fits(rect, area):
    x, y, w, h = rect
    left, top, width, height = area
    return w > 0 and h > 0 and x >= left and y >= top and x + w <= left + width and y + h <= top + height


def intersects(first, second):
    x, y, w, h = first
    a, b, c, d = second
    return a < x + w and b < y + h and x < a + c and y < b + d


def verify_profile(case, original, output, profile):
    reference = bindings(original, case)
    require(bindings(output, case) == reference, "Master, layout, theme or canvas changed")
    master, chosen, theme, index, width, height = reference
    master_xml, layout_xml = parse(original[master]), parse(original[chosen])
    background = template_color(master_xml, layout_xml, parse(original[theme]))
    zones = decorations(master_xml, layout_xml, case.get("keep_out", []), width, height)
    safe = profile["safe"]
    require(type(safe) is list and len(safe) == 4 and all(type(v) is int for v in safe)
            and fits(safe, (0, 0, width, height)) and not any(intersects(safe, area) for area in zones),
            "Unsafe placement region")
    identical(profile, {"layout": index, "layout_part": chosen, "width": width, "height": height,
                        "background": background, "zones": zones, "safe": safe}, "probed geometry and color")
    for page in (master, chosen):
        if page == chosen or layout_xml.get("showMasterSp") not in ("0", "false"):
            artwork = parse(original[page]).find("p:cSld/p:spTree", NS)
            visible = "".join(t.text or "" for shape in artwork if shape.find("*/p:nvPr/p:ph", NS) is None
                              for t in shape.iter(A + "t"))
            require(str(case["case_id"]) not in visible, "Template artwork exposes the case identifier")
        for image in parse(original[page]).findall(".//a:blip", NS):
            key = image.attrib[EMBED]
            old = target(original, page, key, "image")
            new = target(output, page, key, "image")
            require(original[old] == output[new], "Template artwork changed")


def pixels(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[8:16] == b"\x00\x00\x00\rIHDR":
        return struct.unpack_from(">II", data, 16)
    require(data[:2] == b"\xff\xd8", "Expected PNG or JPEG evidence")
    cursor = 2
    while cursor < len(data):
        require(data[cursor] == 255, "Invalid JPEG segment")
        while data[cursor] == 255:
            cursor += 1
        marker = data[cursor]
        cursor += 1
        if marker in (0xD9, 0xDA):
            break
        if marker == 1 or 0xD0 <= marker <= 0xD8:
            continue
        length = int.from_bytes(data[cursor:cursor+2], "big")
        require(length >= 2 and cursor + length <= len(data), "Truncated JPEG segment")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            require(length >= 8, "Invalid JPEG frame")
            height, width = struct.unpack_from(">HH", data, cursor + 3)
            return width, height
        cursor += length
    raise ValueError("JPEG has no readable dimensions")


def picture(parts, page, item, rect):
    blip = one(item.findall("p:blipFill/a:blip", NS), "embedded picture")
    media = parts[target(parts, page, blip.attrib[EMBED], "image")]
    if rect is not None:
        for crop in item.findall(".//a:srcRect", NS) + item.findall(".//a:fillRect", NS):
            require(all(int(v) == 0 for v in crop.attrib.values()), "Picture cropped during migration")
        require(item.find("p:blipFill/a:tile", NS) is None, "Unexpected picture tiling")
        px, py = pixels(media)
        require(px > 0 and py > 0 and abs(rect[2]*py - rect[3]*px)*100 <= rect[3]*px*2,
                "Picture aspect distortion exceeds two percent")
    return digest(media)


def luminance(rgb):
    channels = [v/255 for v in bytes.fromhex(rgb)]
    light = [v/12.92 if v <= 0.04045 else ((v + 0.055)/1.055)**2.4 for v in channels]
    return sum(a*b for a, b in zip(light, (0.2126, 0.7152, 0.0722)))


def paint_of(properties, transparent=False):
    paints = {A + k for k in ("noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill")}
    color = one([child for child in properties if child.tag in paints], "explicit fill")
    if transparent:
        require(color.tag == A + "noFill", "Shape or cell obscures the expected backdrop")
        return None
    rgb = one(list(color), "explicit RGB value")
    require(color.tag == A + "solidFill" and rgb.tag == A + "srgbClr" and not len(rgb),
            "Use opaque untransformed RGB for migrated text and backgrounds")
    return literal_rgb(rgb.attrib["val"])


def text_signature(body, backdrop, ratios=None):
    lines = []
    for paragraph in body.findall("a:p", NS):
        fragments = []
        for child in paragraph:
            if child.tag == A + "br":
                fragments.append("\n")
            if child.tag not in (A + "r", A + "fld"):
                continue
            phrase = child.findtext("a:t", default="", namespaces=NS) or ""
            fragments.append(phrase)
            if backdrop is not None and phrase.strip():
                ink = paint_of(one(child.findall("a:rPr", NS), "run properties"))
                low, high = sorted((luminance(ink), luminance(backdrop)))
                ratio = (high + 0.05)/(low + 0.05)
                require(ratio >= 3.0, "Severely reduced text contrast below 3:1")
                if ratios is not None:
                    ratios.append(ratio)
        lines.append("".join(fragments))
    return tuple("\n".join(lines).split())


def table_signature(table, backdrop, rect, ratios=None):
    rows = []
    if backdrop is not None:
        props = one(table.findall("a:tblPr", NS), "table properties")
        paint_of(props, transparent=True)
        require(props.find("a:tableStyleId", NS) is None and props.find("a:tableStyle", NS) is None,
                "Unexpected table styling can override the measured backdrop")
        widths = [int(node.attrib["w"]) for node in table.findall("a:tblGrid/a:gridCol", NS)]
        heights = [int(node.attrib["h"]) for node in table.findall("a:tr", NS)]
        require(widths and heights and min(widths + heights) > 0 and
                [sum(widths), sum(heights)] == rect[2:], "Table dimensions differ from its visible frame")
    for row in table.findall("a:tr", NS):
        cells = []
        for cell in row.findall("a:tc", NS):
            if backdrop is not None:
                paint_of(one(cell.findall("a:tcPr", NS), "cell properties"), transparent=True)
            cells.append(text_signature(one(cell.findall("a:txBody", NS), "cell text frame"), backdrop, ratios))
        rows.append(tuple(cells))
    require(rows and rows[0] and all(len(row) == len(rows[0]) for row in rows), "Ragged table")
    return tuple(rows)


def objects(group, source):
    for node in group:
        if node.tag in (P + "nvGrpSpPr", P + "grpSpPr", P + "extLst"):
            continue
        if source and node.tag == P + "grpSp":
            yield from objects(node, True)
        else:
            yield node


def _sheet_contents(blob):
    """Read the embedded Excel cells using their worksheet relationships."""
    book = package(blob)
    shared = []
    if "xl/sharedStrings.xml" in book:
        for item in parse(book["xl/sharedStrings.xml"]).findall("x:si", NS):
            shared.append("".join(v.text or "" for v in item.findall(".//x:t", NS)))
    workbook = "xl/workbook.xml"
    sheets = {}
    for tab in parse(book[workbook]).findall("x:sheets/x:sheet", NS):
        part = target(book, workbook, tab.attrib[RID], "worksheet")
        name = tab.attrib["name"]
        require(name not in sheets, "Duplicate assay worksheet name")
        cells = sheets[name] = {}
        for node in parse(book[part]).findall("x:sheetData/x:row/x:c", NS):
            address = node.attrib["r"]
            require(address not in cells, "Duplicate workbook cell")
            value = node.findtext("x:v", None, NS)
            kind = node.get("t", "n")
            if kind == "s":
                require(value is not None and 0 <= int(value) < len(shared), "Missing Excel text")
                value = shared[int(value)]
            elif kind == "inlineStr":
                value = "".join(t.text or "" for t in node.findall("x:is//x:t", NS))
            cells[address] = value
    return sheets


def _range_values(sheets, reference):
    label, point, cells = reference.rpartition("!")
    require(point, "A chart formula must name the source worksheet")
    if label.startswith("'") and label.endswith("'"):
        label = label[1:-1].replace("''", "'")
    require(label in sheets, "Unresolved chart worksheet")
    addresses = cells.replace("$", "").split(":")
    require(1 <= len(addresses) <= 2, "Unsupported workbook range")

    def coordinates(value):
        pair = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", value)
        require(pair, "Expected Excel cell coordinates")
        column = 0
        for letter in pair[1]:
            column = 26*column + ord(letter) - 64
        return column, int(pair[2])

    def column(index):
        text = ""
        while index:
            index, n = divmod(index-1, 26)
            text = chr(n+65) + text
        return text

    x, y = coordinates(addresses[0])
    end_x, end_y = coordinates(addresses[-1])
    require(x <= end_x and y <= end_y and (x == end_x or y == end_y)
            and end_x-x + end_y-y < 100000, "Expected a bounded, one-dimensional chart range")
    return [sheets[label].get(column(i)+str(j)) for i in range(x, end_x+1) for j in range(y, end_y+1)]


def _compare_cache(ref, sheets, numeric):
    formula = one(ref.findall("c:f", NS), "chart formula").text
    values = _range_values(sheets, formula)
    cache = one(ref.findall("c:numCache" if numeric else "c:strCache", NS), "chart cache")
    count = int(one(cache.findall("c:ptCount", NS), "chart point count").attrib["val"])
    require(count == len(values), "The Excel range length differs from the chart series")
    found = {}
    for point in cache.findall("c:pt", NS):
        index = int(point.attrib["idx"])
        require(index not in found and 0 <= index < count, "Misplaced chart point")
        found[index] = one(point.findall("c:v", NS), "chart point value").text
    for i, expected in enumerate(values):
        observed = found.get(i)
        if numeric and observed is not None and expected is not None:
            a, b = Decimal(observed), Decimal(expected)
            require(a.is_finite() and b.is_finite() and a == b, "Chart value differs from Excel")
        else:
            require(observed == expected, "Chart text or missing point differs from Excel")


def chart_signature(parts, page, frame, migrated, identity):
    ref = one(frame.findall("a:graphic/a:graphicData/c:chart", NS), "editable chart")
    part = target(parts, page, ref.attrib[RID], "chart")
    root = parse(parts[part])
    external = one(root.findall("c:externalData", NS), "embedded assay workbook")
    workbook = target(parts, part, external.attrib[RID], "package")
    require(workbook.lower().endswith(".xlsx"), "Expected a native Excel workbook")
    sheets = _sheet_contents(parts[workbook])
    plot = one(root.findall("c:chart/c:plotArea", NS), "chart plotting area")
    series = plot.findall("*/c:ser", NS)
    require(series, "No native assay series")
    negative = False
    for record in series:
        for section in ("tx", "cat", "val", "xVal", "yVal", "bubbleSize"):
            for kind in ("numRef", "strRef"):
                for link in record.findall(f"c:{section}/c:{kind}", NS):
                    _compare_cache(link, sheets, kind == "numRef")
        for value in record.findall("c:val//c:pt/c:v", NS) + record.findall("c:yVal//c:pt/c:v", NS):
            if value.text:
                number = Decimal(value.text)
                require(number.is_finite(), "Nonfinite value in chart cache")
                negative = negative or number < 0
    axes = plot.findall("c:catAx", NS) + plot.findall("c:dateAx", NS)
    if series[0].find("c:xVal", NS) is not None:
        axes.extend(item for item in plot.findall("c:valAx", NS)
                    if item.find("c:axPos", NS).get("val") in ("b", "t"))
    for axis in axes:
        if negative:
            labels = axis.findall("c:tickLblPos", NS)
            if migrated:
                require(one(labels, "category tick placement").get("val") == "low",
                        "Negative observations require LOW category labels")
            for element in labels:
                axis.remove(element)
    if identity is not None:
        text = [v.text or "" for v in root.findall(".//a:t", NS) + root.findall(".//c:strCache/c:pt/c:v", NS)]
        require(str(identity) not in "".join(text), "Cover chart exposes the case identifier")
    external.attrib.pop(RID)

    def signature(node):
        return (node.tag, tuple(sorted(node.attrib.items())), node.text if not len(node) else None,
                tuple(signature(child) for child in node))

    return (signature(root), digest(parts[workbook]))


def speaker_body(parts, page, check_links=False):
    directory, filename = posixpath.split(page)
    rels = parse(parts[posixpath.join(directory, "_rels", filename+".rels")])
    ids = [v.attrib["Id"] for v in rels if v.get("Type") == NS["r"]+"/notesSlide"]
    if not ids:
        return ""
    notes = target(parts, page, one(ids, "notes link"), "notesSlide")
    if check_links:
        require(unique_part(parts, notes, "slide") == page, "Speaker notes belong to another slide")
        master = unique_part(parts, notes, "notesMaster")
        require(unique_part(parts, DECK, "notesMaster") == master, "Incorrect notes master")
        unique_part(parts, master, "theme")
    bodies = []
    for shape in parse(parts[notes]).findall("p:cSld/p:spTree/p:sp", NS):
        if shape.find("p:nvSpPr/p:nvPr/p:ph[@type='body']", NS) is not None:
            paragraphs = []
            for para in shape.findall("p:txBody/a:p", NS):
                paragraphs.append("".join("\v" if t.tag == A+"br" else t.text or ""
                                          for t in para.iter() if t.tag in (A+"t", A+"br")))
            bodies.append("\n".join(paragraphs))
    return one(bodies, "notes body") if bodies else ""


def content(parts, page, profile=None, identity=None, ratios=None):
    root = parse(parts[page])
    tree = one(root.findall("p:cSld/p:spTree", NS), "slide object tree")
    backdrop = None
    if profile is not None:
        require(unique_part(parts, page, "slideLayout") == profile["layout_part"], "Slide bound to wrong layout")
        require(root.get("showMasterSp") not in ("false", "0") and root.get("show") not in ("false", "0"),
                "Slide content or master is hidden")
        backdrop = paint_of(one(root.findall("p:cSld/p:bg/p:bgPr", NS), "solid slide backdrop"))
        require(backdrop == profile["background"], "Wrong background for the chosen layout")
        require(all(n.tag not in (A + "normAutofit", A + "spAutoFit") for n in root.iter()),
                "Autofit is enabled on a shape or cell")
        if identity is not None:
            require(str(identity) not in "".join(t.text or "" for t in tree.iter(A + "t")),
                    "Cover exposes the case identifier")
    result, placed = [], []
    slots = {}
    if profile is not None:
        layout = parse(parts[profile["layout_part"]])
        for ph in layout.findall("p:cSld/p:spTree/p:sp/p:nvSpPr/p:nvPr/p:ph", NS):
            slot_key = (ph.get("type", "obj"), ph.get("idx", "0"))
            slots[slot_key] = slots.get(slot_key, 0) + 1
    for item in objects(tree, profile is None):
        rect = None
        if profile is not None:
            metadata = one(item.findall("*/p:cNvPr", NS), "shape properties")
            require(metadata.get("hidden") not in ("1", "true"), "Hidden migrated content")
            rect = coordinates(frame(item))
            require(fits(rect, profile["safe"]) and not any(intersects(rect, zone) for zone in profile["zones"]),
                    "Content crosses a keep-out zone or the safe boundary")
            require(not any(intersects(rect, other) for other in placed), "Overlapping content frames")
            placed.append(rect)
        if item.tag == P + "sp":
            if profile is not None:
                paint_of(one(item.findall("p:spPr", NS), "shape properties"), transparent=True)
            body = item.find("p:txBody", NS)
            words = text_signature(body, backdrop, ratios) if body is not None else ()
            if profile is not None:
                require(words, "Empty text frame or unused template placeholder")
                style = one(body.findall("a:bodyPr", NS), "text frame properties")
                require(style.get("wrap") == "square" and style.get("anchor") == "ctr",
                        "Body text must wrap and be centered vertically")
                placeholder = item.find("p:nvSpPr/p:nvPr/p:ph", NS)
                title = metadata.get("name") == "Assay heading"
                if placeholder is not None:
                    slot_key = (placeholder.get("type", "obj"), placeholder.get("idx", "0"))
                    require(slots.get(slot_key, 0) > 0, "Reused or unknown layout placeholder")
                    slots[slot_key] -= 1
                    require(title == (slot_key[0] in ("title", "ctrTitle")), "Inconsistent heading role")
                if title:
                    runs = body.findall(".//a:r/a:rPr", NS)
                    require(runs and all(1400 <= int(r.get("sz", "0")) <= 2800 for r in runs),
                            "Heading size must stay within 14 to 28 points")
            if words:
                result.append(("text", words))
        elif item.tag == P + "graphicFrame":
            graphic = one(item.findall("a:graphic/a:graphicData", NS), "native graphic")
            if graphic.find("c:chart", NS) is not None:
                require(graphic.get("uri") == NS["c"] and len(graphic) == 1, "Ambiguous chart frame")
                result.append(("chart", chart_signature(parts, page, item, profile is not None, identity)))
            else:
                table = one(graphic.findall("a:tbl", NS), "native table")
                result.append(("table", table_signature(table, backdrop, rect, ratios)))
        elif item.tag == P + "pic":
            result.append(("image", picture(parts, page, item, rect)))
        else:
            raise ValueError("Unsupported shape type in " + page)
    return result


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


def check_review(record, checksum, count, required, strict_layout=False):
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
                and not (strict_layout and alerts), "Unresolved layout issue in page proof")
    return "rendered"


def verify_result(case, facts, links, result):
    facts.update(evidence_map="evidence_map.json", reproduce="reproduce.py", reproduce_py="reproduce.py", speaker_notes="speaker_notes.md")
    entries = result_fields(case["output_contract"])
    expected = {"status": "completed", "case_id": case["case_id"]}
    expected.update(all_present=all(key in result and result[key] is not None for key in entries),
                 provenance="transplant.json",
                  uncertainty='Contrast is calculated from solid fills. Local font metrics may affect line breaks.')
    require(expected["all_present"], "Incomplete result binding")
    require(type(links) is dict and set(links) == set(entries)-set(expected), "Missing or extra bindings")
    for name, given in case.get("deck_links", {}).items():
        identical(links[name], given, "requested selector")
    for name, route in links.items():
        expected[name] = dereference(route, facts)
    identical(result, expected, "result.json")
    for key, spec in entries.items():
        validate_value(result[key], spec)


def source_files(case, inputs):
    case = dict(case)
    choices = [n for n in sorted(inputs) if n.casefold().endswith((".pptx", ".potx"))
               and not Path(n).name.startswith("~$")]

    def preference(name):
        leaf = Path(name).name.lower()
        score = 8 if leaf.endswith(".potx") else 0
        if re.search("template|master|theme|brand|模板|母版", leaf):
            score += 4
        if re.search("source|draft|starting|trial|assay|results|原稿|源文件", leaf):
            score -= 2
        return score

    if "template" not in case:
        case["template"] = max((n for n in choices if n != case.get("source_deck")), key=preference)
    if "source_deck" not in case:
        case["source_deck"] = min((n for n in choices if n != case["template"] and n.lower().endswith(".pptx")),
                                  key=preference)
    require(case["template"] != case["source_deck"], "Template and source must be distinct")
    for key in ("template", "source_deck"):
        require(case[key] in inputs and not re.search(r"[:\\\x00-\x1f]", case[key]), "Unverified attachment")
    return case


def audit(inbox, out):
    require(inbox != out and inbox not in out.parents and out not in inbox.parents, "Overlapping audit paths")
    inputs, delivered = file_inventory(inbox), file_inventory(out)
    require("case.json" in inputs, "Missing case description")
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, read_json))
    identifier = case["case_id"]
    require(type(identifier) in (int, str), "Invalid case ID")
    case = source_files(case, inputs)
    name = case.get("filename", "adapted.pptx")
    from _m3 import safe_name
    require(safe_name(name).lower().endswith(".pptx") and name in delivered,
            "Invalid final deck filename")
    certificate = read_json(out / "transplant.json")
    rendered = proof_inventory(case, certificate["visual_review"], out, delivered)
    require(set(delivered) == {name, "result.json", "transplant.json"} | rendered, "Unexpected delivery inventory")
    require(set(certificate) == {"source_hashes", "links", "profile", "locks", "visual_review"}, "Incorrect index structure")
    identical(certificate["source_hashes"], inputs, "input checksums")
    source = package((inbox / case["source_deck"]).read_bytes())
    original = package((inbox / case["template"]).read_bytes())
    migrated = package((out / name).read_bytes())
    locks = original_locks(original)
    identical(certificate["locks"], locks, "template locks")
    identical(original_locks(migrated), locks, "delivered template parts")
    profile = certificate["profile"]
    verify_profile(case, original, migrated, profile)
    pages, observed = sequence(source), sequence(migrated)
    require(len(pages) == len(observed), "Slide count changed in migration")
    require(set(observed) == {part for part in migrated if re.fullmatch(r"ppt/slides/[^/]+\.xml", part)},
            "Unexpected slide outside presentation order")
    for i, (before, after) in enumerate(zip(pages, observed), 1):
        expected = content(source, before)
        actual = content(migrated, after, profile, identifier if i == 1 else None)
        require(actual == expected, f"Source text, table, chart, media or order changed on slide {i}")
        require(speaker_body(source, before) == speaker_body(migrated, after, True),
                f"Speaker notes changed on slide {i}")
    facts = {"deck": name, "slide_count": len(observed), "checksum": delivered[name], "index": "transplant.json",
             "layout": profile["layout"], "background": profile["background"]}
    facts["render_mode"] = check_review(certificate["visual_review"], delivered[name], len(observed),
                                        case.get("require_render", False), case.get("strict_layout", False))
    if rendered:
        review = certificate["visual_review"]
        facts.update(pdf=review["pdf"], previews=review["previews"])
    verify_result(case, facts, certificate["links"], read_json(out / "result.json"))
    identical(file_inventory(inbox), inputs, "inputs at end of audit")
    return len(observed)


def main():
    cli = argparse.ArgumentParser(description="Verify template identity, contrast, geometry and source retention.")
    cli.add_argument("--inbox", type=Path, default=Path("/input"))
    cli.add_argument("--publish", type=Path, default=Path("/app/output"))
    args = cli.parse_args()
    try:
        total = audit(args.inbox.resolve(), args.publish.resolve())
    except (ArithmeticError, AttributeError, IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError,
            zipfile.BadZipFile, ET.ParseError, struct.error, re.error) as exc:
        print(f"Template audit failed: {exc}", file=sys.stderr)
        return 2
    print(f"Verified {total} slides against the source deck and native template.")
    return 0


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(main, checking=True))

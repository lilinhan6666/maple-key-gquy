import sys; sys.dont_write_bytecode = True

import argparse
import io
import math
import posixpath
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

from _record import archive, ensure, unzip

try:
    from pptx import Presentation
    from pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData
    from pptx.enum.chart import XL_TICK_LABEL_POSITION
    from pptx.oxml import parse_xml
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt
except ImportError:
    Presentation = None


UNIT = 12700  # DrawingML units per point
DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
SLIDE = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
LINK = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CTYPE = "{http://schemas.openxmlformats.org/package/2006/content-types}"
DECK = "ppt/presentation.xml"
CHART = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"



@dataclass
class Block:
    kind: str
    value: object
    title: bool = False
    source_role: str = ""
    placeholder: object = None


def _source_role(element):
    ph = element.find(SLIDE+"nvSpPr/"+SLIDE+"nvPr/"+SLIDE+"ph")
    return ph.get("type", "obj") if ph is not None else ""


def _assign_placeholders(blocks, layout):
    """Match semantic text roles once. Empty layout placeholders never reach the slide."""
    slots = []
    for shape in layout.findall(SLIDE+"cSld/"+SLIDE+"spTree/"+SLIDE+"sp"):
        ph = shape.find(SLIDE+"nvSpPr/"+SLIDE+"nvPr/"+SLIDE+"ph")
        if ph is not None:
            slots.append(dict(ph.attrib))
    for block in blocks:
        if block.kind != "text":
            continue
        wanted = ("title", "ctrTitle") if block.title else ("body", "obj", "subTitle")
        candidates = [slot for slot in slots if slot.get("type", "obj") in wanted]
        if candidates:
            block.placeholder = next((s for s in candidates if s.get("type", "obj") == block.source_role),
                                     candidates[0])
            slots.remove(block.placeholder)


def _attach_slot(box, block, bounds):
    # Write the local transform before binding the placeholder. Do not inherit its layout coordinates.
    box.left, box.top, box.width, box.height = bounds
    box.name = "Assay heading" if block.title else "Assay observation " + str(box.shape_id)
    if block.placeholder is not None:
        props = box._element.find(SLIDE+"nvSpPr")
        props.find(SLIDE+"cNvSpPr").attrib.pop("txBox", None)
        identity = OxmlElement("p:ph")
        for key, value in block.placeholder.items():
            identity.set(key, value)
        props.find(SLIDE+"nvPr").append(identity)



def part_name(raw):
    """Decode UTF-8 escapes in an internal OPC part reference without resolving external URIs."""
    if not raw or re.search(r"%(?![0-9a-fA-F]{2})|%(?:2f|5c)", raw, re.I):
        raise ValueError("Malformed internal Office part reference")
    value = re.sub(r"(?:%[0-9A-Fa-f]{2})+",
                   lambda m: bytes.fromhex(m[0].replace("%", "")).decode("utf-8"), raw)
    if value.startswith("//") or re.search(r"[:?#\\\x00-\x1f\x7f]", value):
        raise ValueError("Expected an internal Office part reference")
    return value


def _inventory(shapes, parts, owner):
    """Read in drawing order, including material nested in groups."""
    for item in shapes:
        if item.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _inventory(item.shapes, parts, owner)
        elif item._element.tag == SLIDE + "pic":
            ensure(item._element.find(".//" + DRAW + "videoFile") is None
                   and item._element.find(".//" + DRAW + "audioFile") is None,
                   "Replace multimedia with a still before migration")
            try:
                image = item.image
            except (ValueError, AttributeError, KeyError) as exc:
                raise ValueError("Provide an embedded PNG or JPEG for each picture") from exc
            ensure(image.ext.lower() in ("png", "jpg", "jpeg"), "Only PNG and JPEG pictures are supported")
            yield Block("picture", (image.blob, image.size))
        elif item.has_chart:
            chart = _read_chart(parts, owner, item._element)
            chart["chart_type"] = item.chart.chart_type
            yield Block("chart", chart)
        elif item.has_table:
            grid = []
            for row in item.table.rows:
                ensure(not any(c.is_merge_origin or c.is_spanned for c in row.cells),
                       "Expand merged table cells before adapting the slide")
                grid.append([c.text for c in row.cells])
            ensure(grid and grid[0] and all(len(r) == len(grid[0]) for r in grid), "Malformed table grid")
            yield Block("table", grid)
        elif item.has_text_frame and item._element.tag == SLIDE + "sp":
            ensure(item._element.find(".//" + DRAW + "blip") is None,
                   "Convert an image fill to a separate picture before migration")
            if item.text.strip():
                yield Block("text", item.text, source_role=_source_role(item._element))
            else:
                ensure(item.is_placeholder or item.shape_type == MSO_SHAPE_TYPE.TEXT_BOX,
                       "A non-text graphic needs a separate source picture")
        else:
            raise ValueError("Unsupported drawing. Supply text, unmerged tables or embedded pictures.")


def _ink(background):
    # Either black or white always clears the 4.5:1 threshold for a solid background.
    rgb = [n / 255 for n in bytes.fromhex(background)]
    linear = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb]
    light = sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))
    return "000000" if (light + 0.05) ** 2 >= 0.0525 else "FFFFFF"


def _measure(text):
    total = 0.0
    for char in text:
        if unicodedata.combining(char):
            continue
        if char == "\t":
            total += 3.2
        elif char.isspace():
            total += 0.35
        elif unicodedata.east_asian_width(char) in ("W", "F") or char in "MW@%":
            total += 1.07
        elif char in "ilI.,:;|'!":
            total += 0.37
        else:
            total += 0.77 if char.isupper() else 0.63
    return total


def _line_count(text, width, font):
    limit = width / (font * UNIT)
    if limit < 1.1:
        return math.inf
    lines = 0
    for paragraph in re.split(r"[\n\v]", text):
        lines += 1
        used = 0
        for word in re.findall(r"\s+|[\u2e80-\u9fff]|[^\s\u2e80-\u9fff]+", paragraph):
            advance = _measure(word)
            if advance > limit and not word.isspace():
                return math.inf
            if used + advance > limit:
                lines += 1
                used = 0
            used += advance
    return lines


def _divide(total, weights):
    pieces = [int(total * w / sum(weights)) for w in weights]
    pieces[-1] += total - sum(pieces)
    return pieces


def _fit(block, width, font, image_cap):
    if block.kind == "chart":
        # Reserve enough space for the legend, signed tick labels and the title.
        if width < 180*UNIT or image_cap < 110*UNIT:
            return None
        return width, min(image_cap, round(width*0.65)), None
    if block.kind == "picture":
        _, (px, py) = block.value
        scale = min(width / px, image_cap / py)
        return (round(px * scale), round(py * scale), None)
    if block.kind == "text":
        if block.title:
            ceiling = min(28, max(14, font + 6))
            # Prefer two balanced lines, then fit longer clinical titles at the readable minimum.
            sizes = range(ceiling, 13, -1)
            options = [(size, _line_count(block.value, width, size)) for size in sizes]
            viable = [(size, count) for size, count in options if math.isfinite(count)]
            if not viable:
                return None
            size, lines = next(((s, n) for s, n in viable if n <= 2), viable[-1])
        else:
            size = font
            lines = _line_count(block.value, width, font)
        if math.isfinite(lines):
            return width, round((lines * size * 1.38 + 4) * UNIT), size
        return None
    size = max(11, font - 3)
    columns = list(zip(*block.value))
    weights = [max(3, max(_measure(s) for s in column)) ** 0.67 for column in columns]
    col_widths = _divide(width, weights)
    row_heights = []
    for row in block.value:
        lines = max(_line_count(text, w - 12 * UNIT, size) for text, w in zip(row, col_widths))
        if not math.isfinite(lines):
            return None
        row_heights.append(round((size * 1.38 * lines + 10) * UNIT))
    return width, sum(row_heights), (size, col_widths, row_heights)


def _rows(blocks, area):
    """Choose a readable font, then pack successive objects into one- or two-column rows."""
    x, y, width, height = area
    gap = min(14 * UNIT, height // 30, width // 30)
    for font, fraction in ((22, 0.62), (20, 0.54), (18, 0.45), (16, 0.40),
                           (14, 0.33), (12, 0.27), (11, 0.20)):
        best = {0: (0, [])}
        for i, block in enumerate(blocks):
            if i not in best:
                continue
            used, rows = best[i]
            choices = [[width]]
            if not block.title and i + 1 < len(blocks) and not blocks[i+1].title:
                for split in (0.5, 0.6, 0.4):
                    choices.append(_divide(width - gap, (split, 1 - split)))
            for widths in choices:
                j = i + len(widths)
                boxes = [_fit(b, w, font, int(height * fraction)) for b, w in zip(blocks[i:j], widths)]
                if any(box is None or min(box[:2]) <= 0 for box in boxes):
                    continue
                row_height = max(box[1] for box in boxes)
                needed = used + (gap if i else 0) + row_height
                if needed > height or j in best and best[j][0] <= needed:
                    continue
                best[j] = needed, rows + [(widths, boxes, row_height)]
        if len(blocks) not in best:
            continue
        used, rows = best[len(blocks)]
        space = min((height - used) // (len(rows) + 1), 28 * UNIT)
        top = y + ((height - used) // 2 if len(rows) == 1 else space)
        positions = []
        for widths, boxes, row_height in rows:
            left = x
            for allotted, (w, h, details) in zip(widths, boxes):
                positions.append(((left + (allotted - w) // 2, top + (row_height - h) // 2, w, h), details))
                left += allotted + gap
            top += row_height + gap + space
        return positions
    raise ValueError("Slide content is too dense for the clear area. Split the source slide or choose another layout.")


def _type(frame, value, size, ink, bold, in_table=False):
    frame.text = value
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    for paragraph in frame.paragraphs:
        paragraph.space_before = paragraph.space_after = Pt(0)
        paragraph.line_spacing = 1.0
        paragraph.alignment = PP_ALIGN.LEFT
        for run in paragraph.runs:
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.color.rgb = RGBColor.from_string(ink)
            run.font.name = "+mj-lt" if bold and not in_table else "+mn-lt"


def _draw_chart(slide, record, bounds):
    """Create a bound, editable frame and carry over the precise original Excel ranges."""
    if record["xy"]:
        data = BubbleChartData() if record["bubble"] else XyChartData()
        for title, abscissas, values, sizes in record["series"]:
            series = data.add_series(title)
            for index, (x, y) in enumerate(zip(abscissas, values)):
                if sizes is None:
                    series.add_data_point(x, y)
                else:
                    series.add_data_point(x, y, sizes[index])
    else:
        data = CategoryChartData()
        data.categories = record["series"][0][1]
        for title, labels, values, sizes in record["series"]:
            data.add_series(title, values)
    frame = slide.shapes.add_chart(record["chart_type"], *bounds, data)
    chart = frame.chart
    workbook = chart.part.chart_workbook.xlsx_part
    ensure(workbook is not None, "Chart creation did not produce an editable workbook")
    # Preserve formula expressions, number formats, blank points, chart titles
    # and workbook metadata. Rebuilding these from floats can alter precision.
    workbook.blob = record["workbook"]
    relation = chart._chartSpace.find(CHART+"externalData").get("{"+REL+"}id")
    restored = parse_xml(_chart_xml(record, relation))
    chart._chartSpace.clear()
    chart._chartSpace.attrib.update(restored.attrib)
    for element in list(restored):
        chart._chartSpace.append(element)
    if record["negative"] and chart._chartSpace.find(".//"+CHART+"catAx") is not None:
        chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW


def _draw(slide, item, place, ink):
    bounds, settings = place
    if item.kind == "chart":
        _draw_chart(slide, item.value, bounds)
    elif item.kind == "picture":
        slide.shapes.add_picture(io.BytesIO(item.value[0]), *bounds)
    elif item.kind == "text":
        box = slide.shapes.add_textbox(*bounds)
        box.fill.background()
        _type(box.text_frame, item.value, settings, ink, item.title)
        _attach_slot(box, item, bounds)
    else:
        size, widths, heights = settings
        shape = slide.shapes.add_table(len(heights), len(widths), *bounds)
        table = shape.table
        props = table._tbl.tblPr
        props.clear()
        props.append(OxmlElement("a:noFill"))
        for column, width in zip(table.columns, widths):
            column.width = width
        for i, (row, height) in enumerate(zip(table.rows, heights)):
            row.height = height
            for j, cell in enumerate(row.cells):
                _type(cell.text_frame, item.value[i][j], size, ink, i == 0, True)
                cell.margin_left = cell.margin_right = Pt(5)
                cell.margin_top = cell.margin_bottom = Pt(3)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.fill.background()
                if i == 0:
                    border = OxmlElement("a:lnB")
                    border.set("w", str(UNIT))
                    fill = OxmlElement("a:solidFill")
                    rgb = OxmlElement("a:srgbClr")
                    rgb.set("val", ink)
                    fill.append(rgb)
                    border.append(fill)
                    cell._tc.get_or_add_tcPr().insert(0, border)


def _restore(original, produced):
    """Retain the original serialization and ensure inherited artwork is still reachable."""
    prefixes = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")
    for path, blob in original.items():
        if not path.startswith(prefixes) or not path.endswith((".xml", ".rels")):
            continue
        ensure(path in produced, "Template part lost during adaptation: " + path)
        produced[path] = blob
        if path.endswith(".rels"):
            base = posixpath.dirname(posixpath.dirname(path))
            for link in ET.fromstring(blob):
                if link.get("TargetMode") == "External":
                    continue
                target = posixpath.normpath(posixpath.join(base, part_name(link.attrib["Target"]))).lstrip("/")
                ensure(target in produced, "Missing inherited template resource: " + target)
                if target.startswith("ppt/media/"):
                    ensure(produced[target] == original[target], "An inherited image was replaced")
    return archive(produced)


def _dimensions(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and data.endswith(b"IEND\xaeB\x60\x82"):
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    ensure(data.startswith(b"\xff\xd8") and b"\xff\xd9" in data, "Provide a complete PNG or JPEG")
    cursor = 2
    while cursor+4 <= len(data) and data[cursor] == 255:
        while cursor < len(data) and data[cursor] == 255:
            cursor += 1
        code = data[cursor]
        cursor += 1
        if code in (217, 218):
            break
        length = int.from_bytes(data[cursor:cursor+2], "big")
        ensure(2 <= length <= len(data)-cursor, "Invalid JPEG segment")
        if 192 <= code <= 207 and code not in (196, 200, 204):
            ensure(length >= 8, "Incomplete image")
            return (int.from_bytes(data[cursor+5:cursor+7], "big"),
                    int.from_bytes(data[cursor+3:cursor+5], "big"))
        cursor += length
    raise ValueError("Unknown JPEG dimensions")


def _links(owner):
    folder, leaf = posixpath.split(owner)
    return posixpath.join(folder, "_rels", leaf+".rels")


def _resolve(parts, owner, link):
    ensure(link.get("TargetMode", "Internal") == "Internal", "Expected an embedded asset")
    relative = part_name(link.attrib["Target"])
    path = posixpath.normpath(posixpath.join(posixpath.dirname(owner), relative)).lstrip("/")
    ensure(path in parts and not path.startswith("../"), "Unresolved presentation relationship")
    return path


def _follow(parts, owner, node, kind, attr="id"):
    key = node.attrib["{"+REL+"}"+attr]
    records = [r for r in ET.fromstring(parts[_links(owner)]) if r.get("Id") == key]
    ensure(len(records) == 1 and records[0].get("Type") == REL+"/"+kind, "Wrong relationship type")
    return _resolve(parts, owner, records[0])


def _read_text(body):
    paras = []
    for para in body.findall(DRAW+"p"):
        paras.append("".join("\v" if run.tag == DRAW+"br" else run.findtext(DRAW+"t", "")
                             for run in para if run.tag in (DRAW+"r", DRAW+"fld", DRAW+"br")))
    return "\n".join(paras)


def _chart_cache(group, numeric=False):
    cache = next((tag for tag in group.iter() if tag.tag in
                  {CHART+k for k in ("strCache", "numCache", "strLit", "numLit")}), None)
    ensure(cache is not None, "Supply a category chart with cached point values")
    count = int(cache.find(CHART+"ptCount").attrib["val"])
    ensure(0 < count <= 100000, "Unsupported assay chart point count")
    values, indices = [None]*count, set()
    for point in cache.findall(CHART+"pt"):
        index = int(point.attrib["idx"])
        ensure(0 <= index < count and index not in indices, "Duplicate or misplaced chart point")
        indices.add(index)
        value = point.findtext(CHART+"v", "")
        if numeric and value:
            try:
                number = Decimal(value)
            except InvalidOperation:
                raise ValueError("Invalid numeric assay point") from None
            ensure(number.is_finite(), "Nonfinite assay point")
            values[index] = number
        elif not numeric:
            values[index] = value
    return values


def _read_chart(parts, owner, shape):
    node = shape.find(DRAW+"graphic/"+DRAW+"graphicData/"+CHART+"chart")
    path = _follow(parts, owner, node, "chart")
    root = ET.fromstring(parts[path])
    external = root.find(CHART+"externalData")
    ensure(external is not None, "An editable assay chart needs an embedded workbook")
    book = _follow(parts, path, external, "package")
    ensure(book.lower().endswith(".xlsx"), "Supply a native embedded Excel workbook")
    refs = list(ET.fromstring(parts[_links(path)]))
    ensure(all(ref.get("TargetMode", "Internal") == "Internal" and
               (ref.get("Id") == external.get("{"+REL+"}id") or
                ref.get("Type", "").rsplit("/", 1)[-1] in ("chartStyle", "chartColorStyle"))
               for ref in refs), "Use self-contained charts without linked artwork")
    ensure(not any(node is not external and any(k.startswith("{"+REL+"}") for k in node.attrib)
                   for node in root.iter()), "Use chart series without external objects")
    plot = root.find(CHART+"chart/"+CHART+"plotArea")
    series = []
    groups = [child for child in plot if child.findall(CHART+"ser")]
    ensure(len(groups) == 1, "Use one chart family per editable assay panel")
    group = groups[0]
    xy = group.tag in (CHART+"scatterChart", CHART+"bubbleChart")
    bubble = group.tag == CHART+"bubbleChart"
    for entry in group.findall(CHART+"ser"):
        axis = entry.find(CHART+("xVal" if xy else "cat"))
        points = entry.find(CHART+("yVal" if xy else "val"))
        ensure(axis is not None and points is not None, "Provide cached assay measurements and axis values")
        labels = _chart_cache(axis, xy)
        values = _chart_cache(points, True)
        ensure(len(labels) == len(values), "Axis and series point counts disagree")
        ensure(all(c is not None for c in labels), "Missing chart category labels or coordinates")
        if not xy and series:
            ensure(labels == series[0][1], "Chart series have different categorical scales")
        sizes = _chart_cache(entry.find(CHART+"bubbleSize"), True) if bubble else None
        ensure(sizes is None or len(sizes) == len(values), "Missing bubble sizes")
        title = entry.findtext(CHART+"tx/.//"+CHART+"v", "")
        series.append((title, labels, values, sizes))
    negative = any(v is not None and v < 0 for _, _, values, _ in series for v in values)
    return {"xml": parts[path], "workbook": parts[book], "xy": xy, "bubble": bubble,
            "series": series, "negative": negative}


def _chart_xml(record, relation):
    """Position category labels below signed clinical observations on both output paths."""
    root = ET.fromstring(record["xml"])
    root.find(CHART+"externalData").set("{"+REL+"}id", relation)
    if record["negative"]:
        axes = list(root.iter(CHART+"catAx")) + list(root.iter(CHART+"dateAx"))
        if record["xy"]:
            axes.extend(item for item in root.iter(CHART+"valAx")
                        if item.find(CHART+"axPos").get("val") in ("b", "t"))
        for axis in axes:
            labels = axis.find(CHART+"tickLblPos")
            if labels is None:
                labels = ET.Element(CHART+"tickLblPos")
                successor = next((node for node in axis if node.tag in
                                  (CHART+"spPr", CHART+"txPr", CHART+"crossAx")), None)
                axis.insert(list(axis).index(successor) if successor is not None else len(axis), labels)
            labels.set("val", "low")
    for prefix, uri in (("c", CHART[1:-1]), ("a", DRAW[1:-1]), ("r", REL)):
        ET.register_namespace(prefix, uri)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _read_blocks(parts, owner, container):
    for shape in container:
        if shape.tag in (SLIDE+"nvGrpSpPr", SLIDE+"grpSpPr", SLIDE+"extLst"):
            continue
        if shape.tag == SLIDE+"grpSp":
            yield from _read_blocks(parts, owner, shape)
        elif shape.tag == SLIDE+"sp":
            ensure(shape.find(".//"+DRAW+"blip") is None, "Supply a separate embedded picture")
            body = shape.find(SLIDE+"txBody")
            text = _read_text(body) if body is not None else ""
            if text.strip():
                yield Block("text", text, source_role=_source_role(shape))
            else:
                props = shape.find(SLIDE+"nvSpPr/"+SLIDE+"cNvSpPr")
                ensure(shape.find(".//"+SLIDE+"ph") is not None or
                       (props is not None and props.get("txBox") in ("1", "true")),
                       "Replace unsupported diagrams with approved embedded pictures")
        elif shape.tag == SLIDE+"pic":
            ensure(not any(node.tag in (DRAW+"videoFile", DRAW+"audioFile") for node in shape.iter()),
                   "Replace multimedia with an approved still")
            ref = shape.find(SLIDE+"blipFill/"+DRAW+"blip")
            blob = parts[_follow(parts, owner, ref, "image", "embed")]
            size = _dimensions(blob)
            ensure(min(size) > 0, "Empty picture")
            yield Block("picture", (blob, size))
        elif shape.tag == SLIDE+"graphicFrame":
            if shape.find(DRAW+"graphic/"+DRAW+"graphicData/"+CHART+"chart") is not None:
                yield Block("chart", _read_chart(parts, owner, shape))
                continue
            table = shape.find(DRAW+"graphic/"+DRAW+"graphicData/"+DRAW+"tbl")
            ensure(table is not None, "Use native tables or editable charts in graphic frames")
            grid = []
            for row in table.findall(DRAW+"tr"):
                values = []
                for cell in row.findall(DRAW+"tc"):
                    ensure(all(cell.get(k, "1") == "1" for k in ("gridSpan", "rowSpan"))
                           and all(cell.get(k, "0") in ("0", "false") for k in ("hMerge", "vMerge")),
                           "Expand merged cells before migration")
                    values.append(_read_text(cell.find(DRAW+"txBody")))
                grid.append(values)
            ensure(grid and grid[0] and all(len(r) == len(grid[0]) for r in grid), "Invalid table grid")
            yield Block("table", grid)
        else:
            raise ValueError("Supply text, unmerged tables or embedded PNG and JPEG pictures")


def _body(text, size, color, bold, cell=False):
    face = "+mj-lt" if bold and not cell else "+mn-lt"
    tag = "a:txBody" if cell else "p:txBody"
    markup = [f'<{tag}><a:bodyPr wrap="square" anchor="ctr" lIns="0" tIns="0" rIns="0" bIns="0">'
              '<a:noAutofit/></a:bodyPr><a:lstStyle/>']
    for paragraph in text.split("\n"):
        markup.append('<a:p><a:pPr algn="l"><a:buNone/></a:pPr>')
        for i, phrase in enumerate(paragraph.split("\v")):
            if i:
                markup.append("<a:br/>")
            markup.append(f'<a:r><a:rPr sz="{size*100}" b="{int(bold)}"><a:solidFill>'
                          f'<a:srgbClr val="{color}"/></a:solidFill><a:latin typeface="{face}"/>'
                          f'</a:rPr><a:t>{escape(phrase)}</a:t></a:r>')
        markup.append('</a:p>')
    return "".join(markup)+f"</{tag}>"


def _native_object(number, block, placement, ink, image_link):
    (x, y, w, h), settings = placement
    attrs = f'<p:cNvPr id="{number}" name="{block.kind} {number}"/>'
    geometry = f'<a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/>'
    box = f'<a:xfrm>{geometry}</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
    if block.kind == "text":
        name = "Assay heading" if block.title else f"Assay observation {number}"
        props = '<p:cNvSpPr txBox="1"/><p:nvPr/>'
        if block.placeholder is not None:
            meta = "".join(f" {k}={quoteattr(v)}" for k, v in block.placeholder.items()
                           if k in ("type", "idx", "orient", "sz", "hasCustomPrompt"))
            props = f'<p:cNvSpPr/><p:nvPr><p:ph{meta}/></p:nvPr>'
        return (f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="{name}"/>{props}</p:nvSpPr>'
                f'<p:spPr>{box}<a:noFill/></p:spPr>{_body(block.value, settings, ink, block.title)}</p:sp>')
    if block.kind == "picture":
        return (f'<p:pic><p:nvPicPr>{attrs}<p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
                f'<p:blipFill><a:blip r:embed="{image_link}"/><a:stretch><a:fillRect/></a:stretch>'
                f'</p:blipFill><p:spPr>{box}</p:spPr></p:pic>')
    if block.kind == "chart":
        return (f'<p:graphicFrame><p:nvGraphicFramePr>{attrs}<p:cNvGraphicFramePr/><p:nvPr/>'
                f'</p:nvGraphicFramePr><p:xfrm>{geometry}</p:xfrm><a:graphic>'
                f'<a:graphicData uri="{CHART[1:-1]}"><c:chart xmlns:c="{CHART[1:-1]}" r:id="{image_link}"/>'
                '</a:graphicData></a:graphic></p:graphicFrame>')
    size, widths, heights = settings
    columns = "".join(f'<a:gridCol w="{width}"/>' for width in widths)
    cells = []
    for i, row in enumerate(block.value):
        cells.append(f'<a:tr h="{heights[i]}">')
        for text in row:
            body = _body(text, size, ink, i == 0, True)
            line = (f'<a:lnB w="{UNIT}"><a:solidFill><a:srgbClr val="{ink}"/></a:solidFill></a:lnB>'
                    if i == 0 else "")
            cells.append(f'<a:tc>{body}<a:tcPr marL="63500" marR="63500" marT="38100" marB="38100" '
                         f'anchor="ctr">{line}<a:noFill/></a:tcPr></a:tc>')
        cells.append('</a:tr>')
    return (f'<p:graphicFrame><p:nvGraphicFramePr>{attrs}<p:cNvGraphicFramePr/><p:nvPr/>'
            f'</p:nvGraphicFramePr><p:xfrm>{geometry}</p:xfrm><a:graphic>'
            '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            f'<a:tbl><a:tblPr><a:noFill/></a:tblPr><a:tblGrid>{columns}</a:tblGrid>{"".join(cells)}'
            '</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')


def _native_deck(base, source, profile):
    """Build a fresh index around the original template's intact master and artwork graph."""
    def serialize(node):
        # Office package readers expect the OPC registry and relationships in a default namespace.
        if node.tag in (LINK+"Relationships", CTYPE+"Types"):
            ET.register_namespace("", node.tag[1:].split("}")[0])
        else:
            ET.register_namespace("p", SLIDE[1:-1])
            ET.register_namespace("r", REL)
        return ET.tostring(node, encoding="utf-8", xml_declaration=True)

    def connect(links, kind, target):
        name = f"part{len(links)+1}"
        ET.SubElement(links, LINK+"Relationship", Id=name, Type=REL+"/"+kind, Target=target)
        return name

    original = ET.fromstring(base[DECK])
    master_list = original.find(SLIDE+"sldMasterIdLst")
    target = ET.Element(SLIDE+"presentation")
    target.append(master_list)
    slides = ET.SubElement(target, SLIDE+"sldIdLst")
    target.append(original.find(SLIDE+"sldSz"))
    ET.SubElement(target, SLIDE+"notesSz", cx="6858000", cy="9144000")
    links = ET.Element(LINK+"Relationships")
    for master in master_list.findall(SLIDE+"sldMasterId"):
        path = _follow(base, DECK, master, "slideMaster")
        master.set("{"+REL+"}id", connect(links, "slideMaster", posixpath.relpath(path, "ppt")))
    files = {}
    pending = [name for name in base if name.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/"))
               and name.endswith(".xml")]
    while pending:
        path = pending.pop()
        if path in files:
            continue
        ensure(not path.startswith("ppt/slides/"), "A template master references a sample slide")
        files[path] = base[path]
        refs = _links(path)
        if refs in base:
            files[refs] = base[refs]
            for link in ET.fromstring(base[refs]):
                if link.get("TargetMode", "Internal") == "Internal":
                    pending.append(_resolve(base, path, link))
    types = ET.fromstring(base["[Content_Types].xml"])
    for entry in list(types):
        if entry.tag == CTYPE+"Override" and part_name(entry.get("PartName", "")).lstrip("/") not in files:
            types.remove(entry)
    office = "application/vnd.openxmlformats-officedocument.presentationml."
    ET.SubElement(types, CTYPE+"Override", PartName="/"+DECK, ContentType=office+"presentation.main+xml")
    top = ET.Element(LINK+"Relationships")
    connect(top, "officeDocument", DECK)
    files["_rels/.rels"] = serialize(top)
    order = ET.fromstring(source[DECK]).findall(SLIDE+"sldIdLst/"+SLIDE+"sldId")
    ensure(order, "The starting presentation has no slides")
    ink = _ink(profile["background"])
    for i, entry in enumerate(order, 1):
        owner = _follow(source, DECK, entry, "slide")
        tree = ET.fromstring(source[owner]).find(SLIDE+"cSld/"+SLIDE+"spTree")
        blocks = list(_read_blocks(source, owner, tree))
        placements = _arrange(blocks, profile)
        _assign_placeholders(blocks, ET.fromstring(base[profile["layout_part"]]))
        part = f"ppt/slides/slide{i}.xml"
        rid = connect(links, "slide", posixpath.relpath(part, "ppt"))
        ET.SubElement(slides, SLIDE+"sldId", {"id": str(i+255), "{"+REL+"}id": rid})
        ET.SubElement(types, CTYPE+"Override", PartName="/"+part, ContentType=office+"slide+xml")
        refs = ET.Element(LINK+"Relationships")
        connect(refs, "slideLayout", posixpath.relpath(profile["layout_part"], "ppt/slides"))
        children = []
        for j, (block, place) in enumerate(zip(blocks, placements), 2):
            image_id = None
            if block.kind == "picture":
                blob = block.value[0]
                ext = "png" if blob.startswith(b"\x89PNG") else "jpeg"
                path = f"ppt/media/adapted-{i}-{j}.{ext}"
                while path in files:
                    path = path.replace("adapted-", "adapted-x", 1)
                files[path] = blob
                ET.SubElement(types, CTYPE+"Override", PartName="/"+path, ContentType="image/"+ext)
                image_id = connect(refs, "image", posixpath.relpath(path, "ppt/slides"))
            elif block.kind == "chart":
                chart_path = f"ppt/charts/assay-{i}-{j}.xml"
                book_path = f"ppt/embeddings/assay-{i}-{j}.xlsx"
                ensure(chart_path not in files and book_path not in files, "Template asset name conflict")
                chart_links = ET.Element(LINK+"Relationships")
                rel = connect(chart_links, "package", posixpath.relpath(book_path, "ppt/charts"))
                files[_links(chart_path)] = serialize(chart_links)
                files[chart_path] = _chart_xml(block.value, rel)
                files[book_path] = block.value["workbook"]
                for path, kind in ((chart_path, "drawingml.chart+xml"), (book_path, "spreadsheetml.sheet")):
                    ET.SubElement(types, CTYPE+"Override", PartName="/"+path,
                                  ContentType="application/vnd.openxmlformats-officedocument."+kind)
                image_id = connect(refs, "chart", posixpath.relpath(chart_path, "ppt/slides"))
            children.append(_native_object(j, block, place, ink, image_id))
        files[_links(part)] = serialize(refs)
        files[part] = (
            f'<p:sld xmlns:p="{SLIDE[1:-1]}" xmlns:a="{DRAW[1:-1]}" xmlns:r="{REL}"><p:cSld>'
            f'<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{profile["background"]}"/></a:solidFill></p:bgPr></p:bg>'
            '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            f'<p:grpSpPr/>{"".join(children)}</p:spTree></p:cSld></p:sld>').encode("utf-8")
    files[DECK], files[_links(DECK)], files["[Content_Types].xml"] = map(serialize, (target, links, types))
    return _restore(base, files)


def _arrange(blocks, profile):
    ensure(blocks, "An empty starting slide needs explicit content")
    title = next((b for b in blocks if b.source_role in ("title", "ctrTitle")), None)
    first = blocks[0]
    if title is None and first.kind == "text" and not first.source_role and first.value.count("\n") < 2:
        title = first
    if title is not None:
        title.title = True
    return _rows(blocks, profile["safe"])


def _note_body(parts, page):
    refs = ET.fromstring(parts[_links(page)])
    links = [item for item in refs if item.get("Type") == REL+"/notesSlide"]
    if not links:
        return ""
    ensure(len(links) == 1, "Ambiguous speaker notes relationship")
    notes = ET.fromstring(parts[_resolve(parts, page, links[0])])
    bodies = [shape.find(SLIDE+"txBody") for shape in notes.iter(SLIDE+"sp")
              if _source_role(shape) == "body"]
    ensure(len(bodies) <= 1, "Multiple speaker notes bodies")
    return _read_text(bodies[0]) if bodies and bodies[0] is not None else ""


def _carry_notes(source, deck, profile):
    """Copy the presenter's actual note text without importing a second design theme."""
    order = SLIDE+"sldIdLst/"+SLIDE+"sldId"
    notes = [_note_body(source, _follow(source, DECK, node, "slide"))
             for node in ET.fromstring(source[DECK]).findall(order)]
    if not any(notes):
        return deck
    files = unzip(deck)
    types = ET.fromstring(files["[Content_Types].xml"])
    office = "application/vnd.openxmlformats-officedocument.presentationml."

    def connect(owner, dest, kind):
        rels = _links(owner)
        tree = ET.fromstring(files[rels]) if rels in files else ET.Element(LINK+"Relationships")
        keys = {node.get("Id") for node in tree}
        index = 1
        while f"rId{index}" in keys:
            index += 1
        key = f"rId{index}"
        ET.SubElement(tree, LINK+"Relationship", Id=key, Type=REL+"/"+kind,
                      Target=posixpath.relpath(dest, posixpath.dirname(owner)))
        ET.register_namespace("", LINK[1:-1])
        files[rels] = ET.tostring(tree, encoding="utf-8", xml_declaration=True)
        return key

    def related(owner, kind):
        matches = [item for item in ET.fromstring(files[_links(owner)]) if item.get("Type") == REL+"/"+kind]
        ensure(len(matches) <= 1, "Ambiguous master or theme link")
        return _resolve(files, owner, matches[0]) if matches else None

    namespaces = f'xmlns:p="{SLIDE[1:-1]}" xmlns:a="{DRAW[1:-1]}" xmlns:r="{REL}"'
    start = ('<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
             '<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>')
    finish = '</p:spTree></p:cSld>'
    speaker = ('<p:sp><p:nvSpPr><p:cNvPr id="2" name="Presentation notes"/><p:cNvSpPr/>'
               '<p:nvPr><p:ph type="body" idx="3"/></p:nvPr></p:nvSpPr><p:spPr/>')
    master = related(DECK, "notesMaster")
    if master is None:
        master = "ppt/notesMasters/notesMaster1.xml"
        ensure(master not in files, "Disconnected notes master")
        color_map = ('<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
                     'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
                     'accent6="accent6" hlink="hlink" folHlink="folHlink"/>')
        files[master] = (f'<p:notesMaster {namespaces}>{start}{speaker}</p:sp>{finish}'
                         f'{color_map}</p:notesMaster>').encode()
        ET.SubElement(types, CTYPE+"Override", PartName="/"+master, ContentType=office+"notesMaster+xml")
        connect(DECK, master, "notesMaster")
        design = related(related(profile["layout_part"], "slideMaster"), "theme")
        connect(master, design, "theme")
    for index, (node, content) in enumerate(zip(ET.fromstring(files[DECK]).findall(order), notes), 1):
        if not content:
            continue
        page = _follow(files, DECK, node, "slide")
        part = f"ppt/notesSlides/notesSlide{index}.xml"
        ensure(part not in files, "Unexpected generated notes")
        body = _body(content, 12, "000000", False)
        files[part] = (f'<p:notes {namespaces}>{start}{speaker}{body}</p:sp>{finish}'
                       '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>').encode()
        ET.SubElement(types, CTYPE+"Override", PartName="/"+part, ContentType=office+"notesSlide+xml")
        connect(page, part, "notesSlide")
        connect(part, master, "notesMaster")
        connect(part, page, "slide")
    ET.register_namespace("", CTYPE[1:-1])
    files["[Content_Types].xml"] = ET.tostring(types, encoding="utf-8", xml_declaration=True)
    return archive(files)


def migrate(template, source, profile):
    """Return a template-bound PPTX with one slide for every slide in the source."""
    original = unzip(template)
    parts = unzip(source)
    if Presentation is None or b"presentationml.template.main+xml" in original["[Content_Types].xml"]:
        return _carry_notes(parts, _native_deck(original, parts, profile), profile)
    destination = Presentation(io.BytesIO(template))
    incoming = Presentation(io.BytesIO(source))
    ensure(len(incoming.slides) > 0, "The starting presentation contains no slides")
    ensure((destination.slide_width, destination.slide_height) == (profile["width"], profile["height"]),
           "Template size does not match the probe")
    layout = destination.slide_layouts[profile["layout"] - 1]
    ensure(str(layout.part.partname).lstrip("/") == profile["layout_part"], "Selected layout changed")
    for entry in list(destination.slides._sldIdLst):
        destination.part.drop_rel(entry.rId)
        destination.slides._sldIdLst.remove(entry)
    ink = _ink(profile["background"])
    for source_slide in incoming.slides:
        blocks = list(_inventory(source_slide.shapes, parts, str(source_slide.part.partname).lstrip("/")))
        placements = _arrange(blocks, profile)
        _assign_placeholders(blocks, ET.fromstring(original[profile["layout_part"]]))
        slide = destination.slides.add_slide(layout)
        for shape in list(slide.shapes):
            slide.shapes._spTree.remove(shape._element)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = RGBColor.from_string(profile["background"])
        for item, place in zip(blocks, placements):
            _draw(slide, item, place, ink)
    stream = io.BytesIO()
    destination.save(stream)
    return _carry_notes(parts, _restore(original, unzip(stream.getvalue())), profile)


if __name__ == "__main__":
    argparse.ArgumentParser(description="Native slide layout engine for the template adaptation toolbox.").print_help()

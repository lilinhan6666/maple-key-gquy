import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers.expat import ExpatError
from xml.sax.saxutils import escape
import argparse
import contextlib
import io
import re
import math
import subprocess
from _m3 import plan_args
import tempfile
import unicodedata
import zipfile

from _surgery import apply_revision, note_text, slide_parts
from _record import archive, attachment, begin, bind, confirm_delivery, ensure, filename, hashes, install, paths, read, proof_files, save, sha, unzip


def _photo(data, suffix):
    if suffix == ".png":
        ensure(data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and b"IDAT" in data
               and data.endswith(b"IEND\xaeB\x60\x82"), "Invalid source PNG")
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    ensure(suffix in (".jpeg", ".jpg") and data.startswith(b"\xff\xd8") and b"\xff\xd9" in data,
           "Use a PNG or JPEG source figure")
    offset = 2
    while offset + 4 <= len(data) and data[offset] == 255:
        offset += 1
        while offset < len(data) and data[offset] == 255:
            offset += 1
        tag = data[offset]
        length = int.from_bytes(data[offset+1:offset+3], "big")
        ensure(length >= 2 and offset+1+length <= len(data), "Invalid JPEG segment size")
        if 192 <= tag <= 207 and tag not in (196, 200, 204):
            ensure(length >= 8, "Incomplete image size")
            return int.from_bytes(data[offset+6:offset+8], "big"), int.from_bytes(data[offset+4:offset+6], "big")
        if tag in (217, 218):
            break
        offset += length+1
    raise ValueError("Missing image dimensions")


def _anchor(x, y, w, h):
    x, y, w, h = (round(inches*914400) for inches in (x, y, w, h))
    ensure(min(w, h) > 0, "Invalid frame size")
    return (f'<a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>')


def _text_box(number, value, frame, size, ink):
    ensure(isinstance(value, str) and value.strip() and not any(ord(c) < 32 for c in value),
           "Each text field should contain a single nonempty paragraph")
    em = sum(1 if unicodedata.east_asian_width(c) in ("W", "F") else 0.55 for c in value)
    ensure(math.ceil(em*size/(frame[2]*72))*size*1.28 <= frame[3]*72,
           "Text exceeds its visual budget. Shorten or split the slide.")
    name = "Heading" if number == 2 else f"Detail {number-2}"
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="{name}"/><p:cNvSpPr txBox="1"/>'
            f'<p:nvPr/></p:nvSpPr><p:spPr>{_anchor(*frame)}<a:noFill/></p:spPr>'
            '<p:txBody><a:bodyPr wrap="square" lIns="0" tIns="0" rIns="0" bIns="0">'
            '<a:noAutofit/></a:bodyPr><a:lstStyle/><a:p><a:r>'
            f'<a:rPr sz="{size*100}" b="{int(number == 2)}"><a:solidFill><a:srgbClr val="{ink}"/>'
            '</a:solidFill><a:latin typeface="Aptos"/><a:ea typeface="Microsoft YaHei"/></a:rPr>'
            f'<a:t>{escape(value)}</a:t></a:r></a:p></p:txBody></p:sp>')


def _theme():
    keys = "dk1 lt1 dk2 lt2 accent1 accent2 accent3 accent4 accent5 accent6 hlink folHlink".split()
    colors = "102F45 FFFFFF 173E51 F8FAFC 007E83 204C72 936A20 A24152 2A6682 478472 00598C 703C79".split()
    palette = "".join(f'<a:{k}><a:srgbClr val="{v}"/></a:{k}>' for k, v in zip(keys, colors))
    fonts = "".join(f'<a:{kind}Font><a:latin typeface="Aptos"/><a:ea typeface="Microsoft YaHei"/>'
                    f'<a:cs typeface="Arial"/></a:{kind}Font>' for kind in ("major", "minor"))
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    lines = "".join(f'<a:ln w="{size}">{fill}</a:ln>' for size in (6350, 12700, 19050))
    effects = '<a:effectStyle><a:effectLst/></a:effectStyle>'*3
    return (f'<a:themeElements><a:clrScheme name="Serum">{palette}</a:clrScheme>'
            f'<a:fontScheme name="Clinic">{fonts}</a:fontScheme><a:fmtScheme name="Simple">'
            f'<a:fillStyleLst>{fill*3}</a:fillStyleLst><a:lnStyleLst>{lines}</a:lnStyleLst>'
            f'<a:effectStyleLst>{effects}</a:effectStyleLst><a:bgFillStyleLst>{fill*3}</a:bgFillStyleLst>'
            '</a:fmtScheme></a:themeElements>')


def _literal(value, label):
    ensure(type(value) in (str, int, float) and (type(value) is not float or math.isfinite(value)),
           "Use finite literal values for " + label)
    text = str(value)
    ensure(text.strip() and not re.search(r"[\x00-\x1f]", text), "Blank or multiline " + label)
    return text


def _add_table(slide, plan, frame, dark):
    try:
        from pptx.dml.color import RGBColor
        from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
        from pptx.oxml.xmlchemy import OxmlElement
        from pptx.util import Inches, Pt
    except ImportError as exc:
        raise ValueError("Install python-pptx for native table composition") from exc
    ensure(type(plan) is dict and set(plan) == {"headers", "rows"}, "Supply table headers and rows")
    headers, rows = plan["headers"], plan["rows"]
    ensure(isinstance(headers, list) and headers and isinstance(rows, list) and rows
           and all(isinstance(s, str) for s in headers), "Supply named columns and measured rows")
    grid = [headers, *rows]
    ensure(all(type(row) is list and len(row) == len(headers) for row in grid), "Ragged clinical table")
    cells = [[_literal(value, "table cell") for value in row] for row in grid]
    # Allocate more room to long headings and treatment labels. Do not hide overflow with AutoFit.
    widths = [max(sum(1 if unicodedata.east_asian_width(c) in ("W", "F") else .58 for c in text)
                  for text in column) for column in zip(*cells)]
    required = sum(widths)
    available = frame[2]*72 - 12*len(headers)
    size = min(17, int(available/required), int((frame[3]*72/len(grid)-5)/1.35))
    ensure(size >= 11, "Split the clinical table into fewer rows or shorter columns")
    width = frame[2]*72
    height = min(frame[3], len(grid)*.64)
    x, y = frame[0], frame[1]+(frame[3]-height)/2
    table = slide.shapes.add_table(len(grid), len(headers), Inches(x), Inches(y), Inches(frame[2]),
                                   Inches(height)).table
    # Disable inherited banding and style rules, including vertical gridlines.
    table._tbl.tblPr.clear()
    ink, bg = ("FFFFFF", "102F45") if dark else ("103248", "F8FAFC")
    for j, extent in enumerate(widths):
        table.columns[j].width = Pt(12 + (width-12*len(headers))*extent/required)
    for i, row in enumerate(cells):
        for j, text in enumerate(row):
            cell = table.cell(i, j)
            cell.margin_top = cell.margin_bottom = Pt(1)
            cell.margin_left = cell.margin_right = Pt(4)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            body = cell.text_frame
            body.word_wrap = False
            body.auto_size = MSO_AUTO_SIZE.NONE
            para = body.paragraphs[0]
            para.alignment = PP_ALIGN.LEFT if j == 0 else PP_ALIGN.RIGHT
            run = para.add_run()
            run.text = text
            run.font.name, run.font.size, run.font.bold = "Aptos", Pt(size), i == 0
            run.font.color.rgb = RGBColor.from_string(ink)
            props = cell._tc.get_or_add_tcPr()
            for side in ("L", "R", "T", "B"):
                border = OxmlElement("a:ln" + side)
                props.append(border)
                if (side == "T" and i == 0) or (side == "B" and i in (0, len(grid)-1)):
                    border.set("w", "12700" if side == "B" and i == 0 else "19050")
                    fill = OxmlElement("a:solidFill")
                    color = OxmlElement("a:srgbClr")
                    color.set("val", ink)
                    fill.append(color)
                    border.append(fill)
                else:
                    border.append(OxmlElement("a:noFill"))
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string(bg)


def _add_chart(slide, plan, frame, dark):
    try:
        from pptx.chart.data import CategoryChartData
        from pptx.dml.color import RGBColor
        from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
        from pptx.oxml.ns import qn
        from pptx.oxml.xmlchemy import OxmlElement
        from pptx.util import Inches, Pt
    except ImportError as exc:
        raise ValueError("Install python-pptx for native chart composition") from exc
    kinds = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
             "line": XL_CHART_TYPE.LINE_MARKERS}
    ensure(type(plan) is dict and set(plan) <= {"type", "categories", "series"},
           "Supply chart type, categories and series")
    kind = plan.get("type", "column")
    labels, series = plan["categories"], plan["series"]
    ensure(kind in kinds and type(labels) is list and labels and type(series) is list and series,
           "A chart requires a supported type, categories and series")
    ensure(all(type(s) is str and _literal(s, "category") and not s.startswith("=") for s in labels),
           "Use literal category labels")
    ensure(len(set(labels)) == len(labels), "Chart categories must be distinct")
    data = CategoryChartData()
    data.categories = labels
    names = set()
    for spec in series:
        ensure(type(spec) is dict and set(spec) == {"name", "values"}, "Supply a series name and numeric values")
        name, values = spec["name"], spec["values"]
        ensure(type(name) is str and _literal(name, "series name") and not name.startswith("=")
               and name not in names, "Use distinct literal series names")
        names.add(name)
        ensure(type(values) is list and len(values) == len(labels)
               and all(type(v) in (int, float) and math.isfinite(v) for v in values),
               "Each category requires one finite measurement per series")
        data.add_series(name, values)
    chart = slide.shapes.add_chart(kinds[kind], *(Inches(value) for value in frame), data).chart
    ink = RGBColor.from_string("FFFFFF" if dark else "103248")
    colors = ("8EDBD1", "F8D291", "C9D8FF", "FAC0C7") if dark else ("006D6A", "214F84", "984154", "72581B")
    chart.font.name, chart.font.size, chart.font.color.rgb = "Aptos", Pt(13), ink
    # Office applications can use a white chart canvas on dark slides when the
    # background is inherited. Give both chart and plot an explicit canvas.
    for area in (chart.element, chart.element.plotArea):
        props = OxmlElement("c:spPr")
        fill = OxmlElement("a:solidFill")
        color = OxmlElement("a:srgbClr")
        color.set("val", "102F45" if dark else "F8FAFC")
        fill.append(color)
        props.append(fill)
        following = area.find(qn("c:txPr"))
        if following is None:
            area.append(props)
        else:
            following.addprevious(props)
    chart.has_title = False
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.legend.include_in_layout = False
    chart.legend.font.size, chart.legend.font.color.rgb = Pt(13), ink
    for axis in (chart.category_axis, chart.value_axis):
        axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        axis.tick_labels.font.size, axis.tick_labels.font.color.rgb = Pt(12), ink
    for i, item in enumerate(chart.series):
        color = RGBColor.from_string(colors[i % len(colors)])
        if kind == "line":
            item.format.line.color.rgb = color
            item.format.line.width = Pt(2.5)
            item.marker.format.fill.solid()
            item.marker.format.fill.fore_color.rgb = color
        else:
            item.invert_if_negative = False
            item.format.fill.solid()
            item.format.fill.fore_color.rgb = color


def _with_measurements(blob, pages):
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise ValueError("Install python-pptx to compose native tables and charts") from exc
    deck = Presentation(io.BytesIO(blob))
    for index, page in enumerate(pages):
        views = [name for name in ("table", "chart") if name in page]
        y = 2.02 + .52*len(page.get("points", []))
        width = 11.95 if len(views) == 1 else 5.81
        for side, name in enumerate(views):
            frame = (.69+side*6.14, y, width, 7.02-y)
            creator = _add_table if name == "table" else _add_chart
            creator(deck.slides[index], page[name], frame, index == 0)
    stream = io.BytesIO()
    deck.save(stream)
    parts = unzip(stream.getvalue())
    # Spreadsheet timestamps should not change an otherwise identical clinical replay.
    for path in parts:
        if path.endswith(".xlsx"):
            book = unzip(parts[path])
            key = "docProps/core.xml"
            book[key] = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", b"2000-01-01T00:00:00Z", book[key])
            parts[path] = archive(book)
    return archive(parts)


def compose(pages, root, seals):
    """Keep the text and image path standard-library only, adding editable data on demand."""
    ensure(isinstance(pages, list) and pages, "Provide at least one slide in compose")
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/"
    mime = "application/vnd.openxmlformats-officedocument."
    namespaces = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                  'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                  f'xmlns:r="{rel}"')
    group = ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
             '<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>')
    blank = '<p:cSld>' + group + '</p:spTree></p:cSld>'
    files = {}
    types = []

    def put(path, kind, tag, contents, attrs=""):
        content = ("theme" if kind == "theme" else "presentationml." + kind) + "+xml"
        types.append(f'<Override PartName="/{path}" ContentType="{mime}{content}"/>')
        files[path] = f'<{tag} {namespaces}{attrs}>{contents}</{tag}>'.encode("utf-8")

    def links(path, pairs):
        body = "".join(f'<Relationship Id="rId{i}" Type="{rel}/{kind}" Target="{target}"/>'
                       for i, (kind, target) in enumerate(pairs, 1))
        files[path] = f'<Relationships xmlns="{pkg}relationships">{body}</Relationships>'.encode("utf-8")

    links("_rels/.rels", [("officeDocument", "ppt/presentation.xml")])
    put("ppt/theme/theme1.xml", "theme", "a:theme", _theme(), ' name="Serum"')
    layout = "slideLayouts/slideLayout1.xml"
    master = "slideMasters/slideMaster1.xml"
    put("ppt/"+layout, "slideLayout", "p:sldLayout", blank, ' type="blank" preserve="1"')
    put("ppt/"+master, "slideMaster", "p:sldMaster", blank +
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
        'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" '
        'folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>')
    links("ppt/slideLayouts/_rels/slideLayout1.xml.rels", [("slideMaster", "../"+master)])
    links("ppt/slideMasters/_rels/slideMaster1.xml.rels",
          [("slideLayout", "../"+layout), ("theme", "../theme/theme1.xml")])
    entries = []
    targets = [("slideMaster", master)]
    for index, page in enumerate(pages, 1):
        ensure(isinstance(page, dict) and set(page) <= {"heading", "points", "figure", "table", "chart"},
               "Unexpected slide content field")
        points = page.get("points", [])
        ensure(isinstance(points, list) and len(points) <= 5, "Supply at most five short points")
        bg, ink, body = ("102F45", "FFFFFF", "CAE4EF") if index == 1 else ("F8FAFC", "103248", "173E51")
        width = 5.55 if "figure" in page else 11.9
        measured = "table" in page or "chart" in page
        ensure(not measured or "figure" not in page, "Give a source bitmap a separate slide from editable evidence")
        top = .25 if measured else (1.55 if index == 1 and len(points) <= 2 else 0.54)
        text = _text_box(2, page["heading"], (0.68, top, width, 1.52), 36 if index == 1 else 30, ink)
        top += 1.65
        step = .52 if measured else min((7.05-top)/max(len(points), 1), 1.22)
        for j, line in enumerate(points):
            text += _text_box(j+3, line, (0.72, top+j*step, width-0.08, step-0.05), 20, body)
        resources = [("slideLayout", "../"+layout)]
        if "figure" in page:
            file = attachment(root, seals, page["figure"])
            image = file.read_bytes()
            ext = file.suffix.lower()
            w, h = _photo(image, ext)
            ensure(min(w, h) > 0, "Invalid figure proportions")
            scale = 5.9/max(w, h)
            frame = _anchor(9.72-w*scale/2, 3.75-h*scale/2, w*scale, h*scale)
            picture = f"media/figure{index}" + (".png" if ext == ".png" else ".jpg")
            files["ppt/"+picture] = image
            resources.append(("image", "../"+picture))
            text += ('<p:pic><p:nvPicPr><p:cNvPr id="9" name="Figure"/><p:cNvPicPr/>'
                     '<p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rId2"/><a:stretch>'
                     f'<a:fillRect/></a:stretch></p:blipFill><p:spPr>{frame}</p:spPr></p:pic>')
        path = f"slides/slide{index}.xml"
        targets.append(("slide", path))
        entries.append(f'<p:sldId id="{index+255}" r:id="rId{index+1}"/>')
        put("ppt/"+path, "slide", "p:sld",
            f'<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg}"/></a:solidFill></p:bgPr></p:bg>'
            + group + text + '</p:spTree></p:cSld>')
        links(f"ppt/slides/_rels/slide{index}.xml.rels", resources)
    put("ppt/presentation.xml", "presentation.main", "p:presentation",
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:sldIdLst>' + "".join(entries) + '</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>')
    links("ppt/_rels/presentation.xml.rels", targets)
    files["[Content_Types].xml"] = (
        f'<Types xmlns="{pkg}content-types"><Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="png" ContentType="image/png"/><Default Extension="jpg" ContentType="image/jpeg"/>'
        + "".join(types) + '</Types>').encode("utf-8")
    blob = archive(files)
    if any("table" in page or "chart" in page for page in pages):
        return _with_measurements(blob, pages)
    return blob


def pdf_region(file, page, bounds, dpi):
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import pymupdf as pdf
        except ImportError:
            try:
                import fitz as pdf
            except ImportError as exc:
                raise ValueError("Install PyMuPDF for PDF region extraction") from exc
    ensure(72 <= dpi <= 1200, "Choose a crop resolution between 72 and 1200 dpi")
    with pdf.open(str(file)) as doc:
        ensure(not doc.needs_pass and 1 <= page <= len(doc), "Unavailable PDF page")
        source = doc[page-1]
        area = pdf.Rect(*bounds)
        ensure(not area.is_empty and all(math.isfinite(v) for v in bounds)
               and source.rect.contains(area), "Region outside PDF page")
        return source.get_pixmap(dpi=dpi, clip=area, alpha=False).tobytes("png")


REPLAY = """#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 -B "$here/replay/revise.py" rebuild --inbox "$1" --stage "$2" --publish "$3" --rounds "$here/replay/rounds.json"
"""
CODE = ("revise.py", "_surgery.py", "_notes.py", "_record.py", "_scratch.py", "_m3.py", "_delivery.py", "_contrast.py", "audit_revisions.py")
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def version(work, n):
    return work / "versions" / f"v{n}" / "deck.pptx"


def describe(blob, index, origin=None):
    data = unzip(blob)
    slides = [{"part": path, "sha256": sha(data[path])} for path in slide_parts(data)]
    return {"number": index, "sha256": sha(blob), "slides": slides,
            "source_positions": positions(origin or slides, slides)}


def positions(old, new):
    index = {page["part"]: i for i, page in enumerate(new, 1)}
    return [index.get(page["part"]) for page in old]


def inspect(root, work, case, seals):
    ensure(("source_deck" in case) != ("compose" in case), "Choose source_deck or compose")
    save(work / "revision_state.json", {})
    if "source_deck" in case:
        blob = attachment(root, seals, case["source_deck"]).read_bytes()
    else:
        blob = compose(case["compose"], root, seals)
    parts = unzip(blob)
    slides = []
    for i, member in enumerate(slide_parts(parts), 1):
        tree = ET.fromstring(parts[member])
        entries = []
        for node in tree.iter():
            if node.tag not in (P+"sp", P+"graphicFrame", P+"pic"):
                continue
            meta = node.find(".//" + P + "cNvPr")
            if meta is not None:
                entries.append({"shape": int(meta.get("id")), "name": meta.get("name"),
                                "kind": node.tag.split("}")[-1],
                                "strings": [item.text or "" for item in node.iter(A+"t")]})
        slides.append({"slide": i, "part": member, "objects": entries, "notes": note_text(parts, member)})
    save(work / "objects.json", slides)
    state = {"case_id": case["case_id"], "source_hashes": seals,
             "filename": filename(case.get("filename", "revised.pptx")),
             "rounds": [], "versions": [describe(blob, 0)]}
    save(version(work, 0), blob)
    save(work / "revision_state.json", state)
    return state


def load_version(work, state, n):
    ensure(0 <= n < len(state["versions"]), "Version index out of bounds")
    blob = version(work, n).read_bytes()
    ensure(describe(blob, n, state["versions"][0]["slides"]) == state["versions"][n],
           "A prior version changed on disk")
    return blob


def patch(work, case, state, operations, number):
    ensure(number == len(state["versions"]), "Apply revisions in order, starting at one")
    if "revisions" in case:
        declared = case["revisions"]
        ensure(isinstance(declared, list) and 1 <= number <= len(declared)
               and operations == declared[number-1], "Edit round differs from the case")
    original = unzip(load_version(work, state, number-1))
    revised = apply_revision(original, operations, case["case_id"])
    blob = archive(revised)
    details = describe(blob, number, state["versions"][0]["slides"])
    save(version(work, number), blob)
    state["rounds"].append(operations)
    state["versions"].append(details)
    save(work / "revision_state.json", state)


def changes(old, new):
    original = {page["part"]: page["sha256"] for page in old["slides"]}
    return [i for i, page in enumerate(new["slides"], 1) if page["sha256"] != original[page["part"]]]


def history(state):
    text = "# Revision history\n\n"
    for n, ops in enumerate(state["rounds"], 1):
        touched = changes(*state["versions"][n-1:n+1])
        listed = ", ".join(map(str, touched)) or "none"
        text += f"- v{n} | {len(ops)} operations | changed slides {listed}\n"
        mapping = state["versions"][n]["source_positions"]
        text += "  - v0 to current | " + ", ".join(
            f"{i} -> {position or 'deleted'}" for i, position in enumerate(mapping, 1)) + "\n"
    return text


def difference(work, state, a, b):
    before, after = (unzip(load_version(work, state, n)) for n in (a, b))
    ensure(a < b, "Choose two increasing version numbers")
    files = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    comparison = {"from_version": a, "to_version": b,
                  "slide_map": positions(state["versions"][a]["slides"], state["versions"][b]["slides"]),
                  "slide_xml_changes": changes(state["versions"][a], state["versions"][b]),
                  "changed_parts": files}
    save(work / "comparison.json", comparison)
    print(comparison)


def extract(args, root, work, state):
    entries = []
    if args.pdf:
        ensure(args.region and args.page, "Select one PDF page and a rectangle in points")
        file = attachment(root, state["source_hashes"], args.pdf)
        area = args.region
        blob = pdf_region(file, args.page, area, args.dpi)
        name = f"figures/page-{args.page}-{sha(blob)[:12]}.png"
        save(work / name, blob)
        entries.append({"file": name, "part": args.pdf, "page": args.page, "region": area,
                        "dpi": args.dpi, "sha256": sha(blob)})
    else:
        ensure(not args.region and not args.page, "A PDF selector is required for a page crop")
        for part, blob in unzip(load_version(work, state, 0)).items():
            if part.startswith("ppt/media/") and Path(part).suffix.lower() in (
                    ".png", ".jpg", ".jpeg", ".svg", ".gif", ".tiff", ".emf", ".wmf", ".bmp"):
                name = "figures/" + sha(blob)[:12] + "-" + Path(part).name
                save(work / name, blob)
                entries.append({"file": name, "part": part, "sha256": sha(blob)})
    save(work / "figures.json", entries)
    print(f"Extracted {len(entries)} figure assets")


def publish(root, work, dest, case, state, links):
    rounds = state["rounds"]
    ensure(rounds and rounds == case.get("revisions", rounds), "Apply all requested revisions before packaging")
    last = load_version(work, state, len(rounds))
    evidence = {"deck": state["filename"], "revision_count": len(rounds),
                "slide_count": len(state["versions"][-1]["slides"]), "history": "change_log.md",
                "index": "content_map.json", "reproduce": "reproduce.sh", "checksum": sha(last)}
    from _m3 import encoded, is_draft, work_plan
    direct = is_draft(dest)
    with (contextlib.nullcontext(dest) if direct else Scratch(dir=work)) as tmp:
        out = Path(tmp)
        review, rendered = proof_files(case, last, work, out, evidence)
        result, routes = bind(case, evidence, links)
        for n in range(len(rounds)+1):
            save(version(out, n), load_version(work, state, n))
        save(out / state["filename"], last)
        save(out / "content_map.json", dict(state, links=routes, visual_review=review))
        save(out / "change_log.md", history(state))
        launcher = REPLAY
        supplemental = []
        if work_plan():
            save(out / "replay" / "plan.json", encoded(work_plan()))
            supplemental.append("replay/plan.json")
            launcher = REPLAY.rstrip() + ' --plan "$here/replay/plan.json"\n'
        save(out / "reproduce.sh", launcher)
        save(out / "replay" / "rounds.json", rounds)
        save(out / "replay" / "positions.json", [entry["source_positions"] for entry in state["versions"]])
        save(out / "replay" / "links.json", routes)
        for name in CODE:
            save(out / "replay" / name, Path(__file__).with_name(name).read_bytes())
        confirm_delivery(out, [*rendered, *supplemental, state["filename"], "content_map.json", "change_log.md", "reproduce.sh", "replay/rounds.json", "replay/links.json", "replay/positions.json"] + ["replay/"+s for s in CODE] + [f"versions/v{i}/deck.pptx" for i in range(len(rounds)+1)], case, result)
        save(out / "result.json", result)
        checker = Path(__file__).with_name("audit_revisions.py")
        verified = subprocess.run([sys.executable, "-B", "-S", checker, "--inbox", root, "--candidate", "--publish", out, *plan_args()])
        ensure(verified.returncode == 0, "Candidate failed revision audit")
        if not direct:
            install(out, dest)
    print(f"Published {len(rounds)} revisions and the replay kit")


def perform(args):
    root, work, dest, case, seals = begin(args)
    if args.action in ("inspect", "rebuild"):
        state = inspect(root, work, case, seals)
        if args.action == "inspect":
            print(f"Inspected {len(state['versions'][0]['slides'])} slides")
            return
        rounds = read(args.rounds)
        ensure(isinstance(rounds, list), "Invalid reproduction record")
        for i, edits in enumerate(rounds, 1):
            patch(work, case, state, edits, i)
        ensure(read(args.rounds.with_name("positions.json")) ==
               [entry["source_positions"] for entry in state["versions"]], "Unexpected replay page mapping")
        supplied = read(args.rounds.with_name("links.json"))
        ensure(all(supplied[k] == v for k, v in case.get("deck_links", {}).items()), "Changed case bindings")
        publish(root, work, dest, dict(case, deck_links=supplied), state, [])
        return
    state = read(work / "revision_state.json")
    ensure(state and state["source_hashes"] == seals, "Inspect the current source before continuing")
    last = len(state["rounds"])
    if args.action == "extract-figs":
        extract(args, root, work, state)
    elif args.action == "patch":
        round_no = last+1 if args.round is None else args.round
        ensure(round_no == last+1, "Unexpected revision number")
        if args.edits:
            operations = read(args.edits)
        elif "revisions" in case:
            ensure(round_no <= len(case["revisions"]), "No further declared revisions")
            operations = case["revisions"][round_no-1]
        else:
            ensure(round_no == 1, "Supply an explicit additional edit list")
            operations = []
        patch(work, case, state, operations, round_no)
        print(f"Saved version {round_no}")
    elif args.action == "diff":
        difference(work, state, last-1 if args.start is None else args.start,
                   last if args.end is None else args.end)
    elif args.action == "pack-repro":
        publish(root, work, dest, case, state, args.link)
    ensure(hashes(root) == seals, "The input changed during processing")


def parser():
    cli = argparse.ArgumentParser(description="Generate or revise a native academic slide deck in ordered rounds.")
    sub = cli.add_subparsers(dest="action", required=True)
    common = argparse.ArgumentParser(add_help=False)
    paths(common)
    sub.add_parser("inspect", parents=[common], help="capture v0 and locate shape identifiers")
    extract_cli = sub.add_parser("extract-figs", parents=[common], help="extract source media or a PDF region")
    extract_cli.add_argument("--pdf", help="input-relative PDF")
    extract_cli.add_argument("--page", type=int)
    extract_cli.add_argument("--region", type=float, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    extract_cli.add_argument("--dpi", type=int, default=300)
    edit = sub.add_parser("patch", parents=[common], help="apply one round to the most recent version")
    edit.add_argument("--round", type=int, help="one-based revision number")
    edit.add_argument("--edits", type=Path, help="a JSON array of explicit edit operations")
    diff = sub.add_parser("diff", parents=[common], help="report changed package parts and slide XML")
    diff.add_argument("--start", type=int)
    diff.add_argument("--end", type=int)
    package = sub.add_parser("pack-repro", parents=[common], help="audit and publish versions and reproduction files")
    package.add_argument("--link", action="append", default=[], help="exact result field=selector")
    replay = sub.add_parser("rebuild", parents=[common], help="replay the published revision series")
    replay.add_argument("--rounds", type=Path, required=True)
    return cli


def _main():
    try:
        perform(parser().parse_args())
    except (OSError, ValueError, KeyError, AttributeError, IndexError, TypeError, ArithmeticError, RuntimeError,
            zipfile.BadZipFile, ET.ParseError, ExpatError) as problem:
        print(f"Revision stopped: {problem}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(_main))

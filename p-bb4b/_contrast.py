import sys; sys.dont_write_bytecode = True

"""Read native PowerPoint text and its solid background from the delivered OOXML."""
import argparse
import colorsys
import re
from xml.etree import ElementTree as ET


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def luminance(color):
    rgb = [int(color[i:i+2], 16)/255 for i in (0, 2, 4)]
    linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]
    return sum(v*w for v, w in zip(linear, (.2126, .7152, .0722)))


def contrast_ratio(ink, paper):
    low, high = sorted((luminance(ink), luminance(paper)))
    return (high+.05)/(low+.05)


def channels(color):
    return [int(color[i:i+2], 16)/255 for i in (0, 2, 4)]


def color_of(node, palette, under):
    if node is None:
        return None
    kind, key = node.tag.split("}")[-1], node.get("val", "")
    if kind == "schemeClr":
        key = palette.get(key, "")
    elif kind == "sysClr":
        key = node.get("lastClr", "")
    elif kind != "srgbClr":
        return None
    if not re.fullmatch("[0-9A-Fa-f]{6}", key):
        return None
    values = channels(key)
    opacity = 1
    for modifier in node:
        action = modifier.tag.split("}")[-1]
        fraction = int(modifier.get("val", "0"))/100000
        if action == "alpha":
            opacity = fraction
        elif action == "alphaMod":
            opacity *= fraction
        elif action in ("lumMod", "lumOff"):
            hue, light, sat = colorsys.rgb_to_hls(*values)
            light = light * fraction if action == "lumMod" else light + fraction
            values = colorsys.hls_to_rgb(hue, max(0, min(1, light)), sat)
        elif action == "shade":
            values = [x*fraction for x in values]
        elif action == "tint":
            values = [1-(1-x)*fraction for x in values]
        else:
            return None
    if not 0 <= opacity <= 1:
        raise ValueError("Invalid color opacity")
    if opacity < 1:
        if not under:
            return None
        values = [v*opacity + base*(1-opacity) for v, base in zip(values, channels(under))]
    return "".join(f"{max(0, min(255, round(v*255))):02X}" for v in values)


def fill(props, palette, under):
    if props is None:
        return under
    solid = props.find(A+"solidFill")
    if solid is not None:
        return color_of(next(iter(solid), None), palette, under)
    if any(props.find(A+k) is not None for k in ("pattFill", "gradFill", "blipFill")):
        return None
    return under


def slide_contrast(parts, part, root, number, related, target):
    """Use the slide's own design chain, including transparent table backgrounds."""
    design = [root]
    owner = part
    for kind in ("slideLayout", "slideMaster", "theme"):
        name = related(parts, owner, kind)
        if not name:
            break
        design.append(ET.fromstring(parts[name]))
        owner = name
    colors = {"dk1": "000000", "lt1": "FFFFFF"}
    mapping = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
    for item in reversed(design):
        scheme = item.find(".//"+A+"clrScheme")
        if scheme is not None:
            for slot in scheme:
                rgb = color_of(next(iter(slot), None), {}, None)
                if rgb:
                    colors[slot.tag.split("}")[-1]] = rgb
        for tag in (P+"clrMap", A+"overrideClrMapping"):
            node = item.find(".//"+tag)
            if node is not None:
                mapping.update(node.attrib)
    colors.update({k: colors[v] for k, v in mapping.items() if v in colors})
    base = colors["bg1"]
    for item in design:
        bg = item.find(P+"cSld/"+P+"bg")
        if bg is None:
            continue
        ref = bg.find(P+"bgRef")
        base = (color_of(next(iter(ref), None), colors, base) if ref is not None
                else fill(bg.find(P+"bgPr"), colors, base))
        break
    checks, unresolved = [], []

    def inspect(name, props, bg, fallback=None):
        ink = None
        for style in props:
            if style is None:
                continue
            if style.find(A+"noFill") is not None:
                raise ValueError(f"Slide {number}, {name} has invisible text")
            if style.find(A+"solidFill") is not None:
                ink = fill(style, colors, bg)
                break
        else:
            ink = fallback
        if not ink or not bg:
            if name not in unresolved:
                unresolved.append(name)
            return
        ratio = contrast_ratio(ink, bg)
        if ratio < 4.5:
            raise ValueError(f"Slide {number}, {name} text contrast {ratio:.3f} is below 4.5:1")
        value = {"object": name, "foreground": ink, "background": bg, "ratio": round(ratio, 5)}
        if value not in checks:
            checks.append(value)

    for shape in root.iter(P+"sp"):
        meta = shape.find(P+"nvSpPr/"+P+"cNvPr")
        label = meta.get("name") if meta is not None else "Text"
        bg = fill(shape.find(P+"spPr"), colors, base)
        ref = shape.find(P+"style/"+A+"fontRef")
        inherited = color_of(next(iter(ref), None), colors, bg) if ref is not None else colors["tx1"]
        for para in shape.findall(P+"txBody/"+A+"p"):
            for run in para:
                if not run.findtext(A+"t", "").strip():
                    continue
                level = para.find(A+"pPr")
                idx = int(level.get("lvl", 0)) if level is not None else 0
                default = shape.find(P+"txBody/"+A+f"lstStyle/{A}lvl{idx+1}pPr/{A}defRPr")
                inspect(label, [run.find(A+"rPr"), para.find(A+"pPr/"+A+"defRPr"), default], bg, inherited)
    for i, table in enumerate(root.iter(A+"tbl"), 1):
        backing = fill(table.find(A+"tblPr"), colors, base)
        styled = bool(table.findtext(A+"tblPr/"+A+"tableStyleId"))
        for r, row in enumerate(table.findall(A+"tr"), 1):
            for c, cell in enumerate(row.findall(A+"tc"), 1):
                props = cell.find(A+"tcPr")
                bg = fill(props, colors, backing)
                if styled and (props is None or not any(props.find(A+k) is not None for k in ("noFill", "solidFill"))):
                    bg = None
                for para in cell.findall(A+"txBody/"+A+"p"):
                    for run in para.findall(A+"r"):
                        if run.findtext(A+"t", "").strip():
                            inspect(f"Table {i} R{r}C{c}", [run.find(A+"rPr"), para.find(A+"pPr/"+A+"defRPr")],
                                    bg, colors["tx1"])
    for i, chart in enumerate(root.iter(C+"chart"), 1):
        obj = ET.fromstring(parts[target(parts, part, chart.attrib[RID], "chart")])
        backdrop = fill(obj.find(C+"spPr"), colors, base)
        for label in ("catAx", "valAx", "dLbls", "legend", "title"):
            for item in obj.iter(C+label):
                for font in item.iter():
                    if font.tag in (A+"rPr", A+"defRPr") and font.find(A+"solidFill") is not None:
                        inspect(f"Chart {i} {label}", [font], fill(item.find(C+"spPr"), colors, backdrop))
    return {"minimum_ratio": min((row["ratio"] for row in checks), default=None),
            "threshold": 4.5, "checked": checks, "unresolved": unresolved}


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()

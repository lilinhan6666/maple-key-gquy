import sys; sys.dont_write_bytecode = True

import argparse
import math
import unicodedata
from collections import Counter
from xml.etree import ElementTree as ET

from _record import ensure


INK, SUBTLE, GUIDE = "#152D3D", "#465C6C", "#DCE4E9"
FONT = "Arial, 'Noto Sans CJK SC', 'Microsoft YaHei', 'SimHei', 'WenQuanYi Zen Hei', sans-serif"
PALETTE = ("#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9",
           "#60358E", "#962D38", "#327D36", "#815B24", "#17476A", "#484848")
STROKES = ("none", "14 7", "4 6", "14 6 4 6", "22 6", "9 4 3 4",
           "2 4", "18 4 2 4 2 4", "8 8", "2 6 8 6", "26 4 5 4", "10 4 10 8")
SYMBOLS = (
    "M -8 0 A 8 8 0 1 0 8 0 A 8 8 0 1 0 -8 0 Z",
    "M -7 -7 H 7 V 7 H -7 Z",
    "M 0 -9 L 9 7 H -9 Z",
    "M 0 -10 L 9 0 L 0 10 L -9 0 Z",
    "M -3 -9 H 3 V -3 H 9 V 3 H 3 V 9 H -3 V 3 H -9 V -3 H -3 Z",
    "M -9 -7 H 9 L 0 9 Z",
    "M -9 0 L -4 -8 H 4 L 9 0 L 4 8 H -4 Z",
    "M -9 -8 L 9 0 L -9 8 Z",
    "M 0 -10 L 3 -3 L 10 -3 L 4 2 L 6 9 L 0 5 L -6 9 L -4 2 L -10 -3 L -3 -3 Z",
    "M -9 -5 L -5 -9 L 0 -4 L 5 -9 L 9 -5 L 4 0 L 9 5 L 5 9 L 0 4 L -5 9 L -9 5 L -4 0 Z",
    "M 9 -8 L -9 0 L 9 8 Z",
    "M 0 -9 L 9 -3 L 6 8 H -6 L -9 -3 Z",
)
LEFT, RIGHT, TOP, BOTTOM = 145, 1145, 169, 665


def coord(value):
    result = format(value, ".5f").rstrip("0").rstrip(".")
    return "0" if result == "-0" else result


def span(values, margin, zero=False):
    lo, hi = min(values), max(values)
    if zero:
        lo, hi = min(0., lo), max(0., hi)
    if lo == hi:
        return (0., 1.) if zero else (lo-1., hi+1.)
    pad = (hi-lo)*margin
    return lo if zero and lo == 0 else lo-pad, hi if zero and hi == 0 else hi+pad


def ticks(lower, upper, log=False):
    target = (upper-lower)/5
    unit = 10**math.floor(math.log10(target))
    ensure(unit > 0, "Rescale very small chart measurements")
    step = next((unit*q for q in (1, 2, 2.5, 5, 10) if unit*q >= target), None)
    ensure(step and math.isfinite(step), "Rescale the axis to show distinct tick marks")
    first, last = math.ceil(lower/step-1e-9), math.floor(upper/step+1e-9)
    marks = [(i*step, format(10**(i*step) if log else i*step, ".8g")) for i in range(first, last+1)]
    ensure(len(marks) >= 2 and len(marks) == len({name for _, name in marks}),
           "Recenter the measurements so each tick can be labeled distinctly")
    return marks


def em(text):
    return sum(0 if unicodedata.combining(c) else 1.04 if unicodedata.east_asian_width(c) in ("W", "F")
               or c in "MWmw@%" else 0.35 if c in "il., :|!'-" else 0.57 if c.isdigit()
               else 0.81 if c.isupper() else 0.63 for c in text)


def wrap(text, width):
    """Break on word boundaries where possible, including unspaced CJK and long identifiers."""
    parts = []
    while em(text) > width:
        end = next(i for i in range(1, len(text)+1) if em(text[:i]) > width)-1
        # Prefer a natural break unless it would create an extra line.
        cut = max((i for i in range(max(1, end*2//3), end+1)
                   if text[i-1] in " -/,，。" and em(text[i:]) <= width*(math.ceil(em(text)/width)-1)), default=end)
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return parts + [text]


def label(root, key, text, x, y, size, width, align="middle", color=INK, weight="400", **attrs):
    size = min(size, int(width/max(em(text), 1)))
    ensure(size >= 8, f"Label too long for the chart area: {text}")
    style = {"id": key, "x": coord(x), "y": coord(y), "font-family": FONT,
             "font-size": str(size), "font-weight": weight, "text-anchor": align, "fill": color}
    ET.SubElement(root, "text", {**style, **attrs}).text = text


def line(parent, xa, ya, xb, yb, color, width, **attrs):
    ET.SubElement(parent, "line", {"x1": coord(xa), "y1": coord(ya), "x2": coord(xb),
                                   "y2": coord(yb), "stroke": color, "stroke-width": str(width), **attrs})


def rect(parent, x, y, width, height, color, **attrs):
    ET.SubElement(parent, "rect", {"x": coord(x), "y": coord(y), "width": coord(width),
                                   "height": coord(height), "fill": color, **attrs})


def symbol(parent, x, y, index, scale=1, **attrs):
    transform = f"translate({coord(x)} {coord(y)})" + (f" scale({coord(scale)})" if scale < 1 else "")
    ET.SubElement(parent, "path", {"class": "symbol", "transform": transform, "d": SYMBOLS[index],
                                   "fill": PALETTE[index], "stroke": INK, "stroke-width": "1.2", **attrs})


def heading(root, case, summary, letter, refs):
    title, kind = case["title"], summary["kind"]
    start, extra = (78 if letter else 45), (34 if len(title) > 58 else 0)
    if letter:
        label(root, "panel-label", letter, 34, 51, 38, 50, weight="700", **{"class": "panel-label"})
    if extra:
        mid = len(title)//2
        cut = min((i for i in range(mid-10, mid+11) if title[i-1] in " -/,，。"), key=lambda i: abs(i-mid), default=mid)
        parts = [title[:cut].rstrip(), title[cut:].lstrip()]
        size = min(26, int(1060/max(map(em, parts))))
        for j, part in enumerate(parts):
            label(root, ("title", "title-2")[j], part, start, 39+35*j, size, 1060, "start", INK, "700")
    else:
        label(root, "title", title, start, 51, 34, 1080, "start", INK, "700")
    descriptions = {"sd": "Mean ± 1 SD", "sem": "Mean ± 1 SEM", "ci95_t": "Mean and Student-t 95% CI",
                    "ci95": "Approximate 95% CI (mean ± 1.96 SEM)", "none": "Mean, no error bars"}
    detail = {"strip": "Individual observations", "scatter": "Individual observations, no error bars",
              "heatmap": "Cell means", "hist": "Frequency per bin",
              "box": "Median and quartiles, whiskers within 1.5 × IQR"}.get(kind, descriptions[summary["error"]])
    if case.get("y_err"):
        detail = "Reported values ± supplied error"
    scales = [f"log {axis}" for axis in "xy" if case.get(axis+"scale") == "log"]
    detail += "".join(f"   /   {value}" for value in scales)
    label(root, "summary", f"N = {summary['n']}   /   {detail}", start+2, 86+extra, 20, 1090, "start", SUBTLE)
    groups = [] if kind == "heatmap" else [g for g in summary["groups"] if g]
    cols = 2 if any(em(group) > 25 for group in groups) else 3
    for i, group in enumerate(groups):
        x = 158 + (335 if cols == 3 else 500)*(i % cols)
        y = extra + (112 + (i//cols)*32 if len(groups) > cols else 128)
        if kind == "line":
            line(root, x-22, y, x+22, y, PALETTE[i], 3,
                 **{"id": f"sample-{i+1}", "class": "sample", "stroke-dasharray": STROKES[i]})
        symbol(root, x, y, i, **{"id": f"key-{i+1}", "class": "key"})
        label(root, f"legend-{i+1}", group, x+33, y+6, 18, 260 if cols == 3 else 450, "start", INK, "600")
    top = TOP+extra+32*max(0, math.ceil(len(groups)/cols)-2)
    count = max((em(f"{name} (x = {v})") for _, v, name, _, _ in refs), default=0)
    columns = 3 if count <= 26 else 2 if count <= 44 else 1
    for i, (key, value, name, color, dash) in enumerate(refs):
        x, y = 130 + 1020/columns*(i % columns), top+28*(i//columns)
        line(root, x-22, y, x+22, y, color, 2, **{"stroke-dasharray": dash})
        axis = "y" if key[0] == "h" else "x"
        label(root, key+"-label", f"{name} ({axis} = {value})".strip(), x+32, y+5, 16,
              1020/columns-68, "start", color)
    return top+28*math.ceil(len(refs)/columns)


def trend(root, summary, j, group, x_at, y_at):
    gaps = {g["x"] for g in summary["gaps"] if g["group"] == group}
    values = {p["x"]: p["y"] for p in summary["points"] if p["group"] == group}
    style = {"id": f"series-{j+1}", "fill": "none", "stroke": PALETTE[j],
             "stroke-width": "3.5", "stroke-linejoin": "round", "stroke-dasharray": STROKES[j]}
    commands, pen = [], "M"
    for name in summary["xs"]:
        if name in gaps:
            pen = "M"
        elif name in values:
            x, y = coord(x_at(name)), coord(y_at(values[name]))
            commands.append(f"{pen} {x} {y}" if gaps else f"{x},{y}")
            pen = "L"
    tag, field = ("path", "d") if gaps else ("polyline", "points")
    ET.SubElement(root, tag, {**style, field: " ".join(commands)})


def spread(parent, x, y, index, band, rank, count, role):
    step = min(21, .64*band/max(count-1, 1))
    offset = (rank-(count-1)/2)*step
    symbol(parent, x+offset, y, index, min(1, step/21), **{"class": role})


def box(node, point, x, y_at, width, index, band, show):
    a, b = x-width/2, x+width/2
    low, q1, mid, q3, high = [y_at(point[k]) for k in ("low", "q1", "y", "q3", "high")]
    rect(node, a, q3, width, q1-q3, PALETTE[index], stroke=INK, **{"class": "box"})
    line(node, a, mid, b, mid, INK, 3, **{"class": "median"})
    for start, stop in ((low, q1), (q3, high)):
        line(node, x, start, x, stop, INK, 2, **{"class": "whisker"})
    for cap in (low, high):
        line(node, x-width/4, cap, x+width/4, cap, INK, 2, **{"class": "whisker-cap"})
    counts = Counter(point["values" if show else "outliers"])
    for v, count in counts.items():
        role = "outlier" if v < point["low"] or v > point["high"] else "observation"
        for rank in range(count):
            spread(node, x, y_at(v), index, band, rank, count, role)


def gray(fraction):
    return "#" + f"{round(245-202*fraction):02X}"*3


def date_ticks(positions, x_at):
    # Source readers canonicalize date strings. Preserve fractional seconds when present.
    last, spacing = -math.inf, 150 if any(" " in d for d in positions) else 105
    for name in sorted(positions, key=positions.get):
        pixel = x_at(name)
        if pixel-last >= spacing:
            yield positions[name], name
            last = pixel


def panel(root, case, summary, letter=""):
    kind, points = summary["kind"], summary["points"]
    xs, groups, positions = summary["xs"], summary["groups"], summary["x_values"]
    ordinal = kind in ("bar", "box", "strip", "heatmap")
    heat = kind == "heatmap"
    category_axis = ordinal or summary["x_type"] == "category" and kind != "hist"
    logx, logy = (case.get(k+"scale") == "log" for k in "xy")
    ensure(not logx or (kind in ("line", "scatter") and summary["x_type"] == "numeric"),
           "A logarithmic x axis requires numeric line or scatter coordinates")
    ensure(not logy or kind not in ("bar", "hist", "heatmap"), "Cannot use log y with a zero baseline or matrix")
    hlines, vlines = case.get("hlines", []), case.get("vlines", [])
    ensure(not heat or not (hlines or vlines), "A heatmap has no continuous reference axes")
    refs = []
    for axis, rules in (("h", hlines), ("v", vlines)):
        for i, rule in enumerate(rules, 1):
            j = len(refs)
            refs.append((f"{axis}line-{i}", rule["value"], rule["label"], PALETTE[(j+1)%12], STROKES[j%11+1]))

    def vpos(value):
        if summary["x_type"] == "date":
            from _data import date_value
            return date_value(value)[1]
        if category_axis:
            ensure(str(value) in positions, "Reference x must match an observed category")
            return positions[str(value)] + (0.5 if ordinal else 0)
        number = float(value)
        ensure(math.isfinite(number), "A reference line requires a finite coordinate")
        return number

    def tx(value):
        ensure(not logx or value > 0, "Logarithmic x coordinates must be positive")
        return math.log10(value) if logx else value

    def ty(value):
        ensure(not logy or value > 0, "Logarithmic measurements and error limits must be positive")
        return math.log10(value) if logy else value

    vx = [vpos(rule["value"]) for rule in vlines]
    if ordinal:
        xmin, xmax = 0., float(len(xs))
    elif kind == "hist":
        xmin, xmax = min([points[0]["left"]]+vx), max([points[-1]["right"]]+vx)
    else:
        xmin, xmax = span([tx(v) for v in list(positions.values())+vx], .05)
    if heat:
        ymin, ymax = 0., float(len(groups))
        lo, hi = min(p["y"] for p in points), max(p["y"] for p in points)
    else:
        levels = [ty(rule["value"]) for rule in hlines]
        for p in points:
            limits = p["values"] if kind == "box" else (p["y"]-p["error"], p["y"]+p["error"])
            levels.extend(ty(v) for v in limits)
        ymin, ymax = span(levels, .1, kind in ("bar", "hist"))
    for first, last in ((xmin, xmax), (ymin, ymax)):
        ensure(math.isfinite(last-first) and (last-first)/5 > 0, "Rescale this axis to a representable range")

    rect(root, 0, 0, 1200, 800, "#FFFFFF")
    top = heading(root, case, summary, letter, refs)
    rotate = category_axis and (len(xs) > 7 or max(map(em, xs))*13 > (800 if heat else 960)/len(xs)-10)
    bottom = (577 if kind == "bar" else 605) if rotate else BOTTOM
    ensure(bottom-top > 195, "Reduce the number of reference lines or legend entries")
    vertical = wrap(case["y_label"], (bottom-top+12)/11)
    right = 1035 if heat else RIGHT
    yticks = [] if heat else ticks(ymin, ymax, logy)
    if heat:
        rows = [wrap(name, 22) for name in groups]
        ylabel_width = max(78, 10*max(em(part) for row in rows for part in row))
    else:
        ylabel_width = max(78, 10*max(em(name) for _, name in yticks))
    left = max(LEFT, int(ylabel_width+62))+20*(len(vertical)-1)
    extent = dict(left=left, right=right, top=top, bottom=bottom, xmin=xmin, xmax=xmax, ymin=ymin, ymax=ymax)
    extent.update({k: summary[k] for k in ("kind", "error", "n")})
    root.attrib.update({"data-"+k: str(v) for k, v in extent.items()})

    def xp(value):
        return left+(value-xmin)/(xmax-xmin)*(right-left)

    def yp(value):
        return bottom-(value-ymin)/(ymax-ymin)*(bottom-top)

    def x_at(key):
        return xp(tx(positions[key]+(.5 if ordinal else 0)))

    def y_at(value):
        return yp(ty(value))

    label(root, "x-label", case["x_label"], min(665, (left+right)/2), 774, 22, 1040, weight="700")
    for j, part in enumerate(vertical):
        key = "y-label" if not j else f"y-label-{j+1}"
        label(root, key, part, 0, 0, 22 if len(vertical) == 1 else 13, bottom-top+12, weight="700",
              transform=f"translate({36+j*20} {coord((top+bottom)/2)}) rotate(-90)")
    if heat:
        for j, row in enumerate(rows):
            for k, part in enumerate(row):
                key = f"row-{j+1}" + (f"-{k+1}" if k else "")
                y = yp(len(groups)-j-.5)+5 + 13*(k-(len(row)-1)/2)
                label(root, key, part, left-12, y, 17 if len(row) == 1 else 10, ylabel_width, "end")
        for j in range(64):
            rect(root, right+24, top+(bottom-top)*j/64, 18, (bottom-top)/64+.2,
                 gray(1-j/63 if lo < hi else .5), **{"class": "colorbar"})
        for i, (v, y) in enumerate(((hi, top+14), (lo, bottom))):
            label(root, f"colorbar-{i}", f"{v:.6g}", right+49, y, 16, 104, "start")
    else:
        for i, (value, name) in enumerate(yticks, 1):
            y = yp(value)
            if value or logy:
                line(root, left, y, right, y, GUIDE, 1.4)
            label(root, f"y-tick-{i}", name, left-20, y+6, 18, ylabel_width, "end", SUBTLE)
        if not logy and ymin <= 0 <= ymax:
            line(root, left, y_at(0), right, y_at(0), INK, 2, id="zero")
    if category_axis:
        for i, name in enumerate(xs, 1):
            x, key = x_at(name), f"category-{i}"
            if rotate:
                parts = wrap(name, 14)
                for k, part in enumerate(parts):
                    xx = x+(k-(len(parts)-1)/2)*16+4
                    yy = bottom+(48 if kind == "bar" else 20)
                    label(root, key if not k else key+f"-{k+1}", part, 0, 0, 11, 145, "end",
                          transform=f"translate({coord(xx)} {yy}) rotate(-90)", **{"class": "category"})
            else:
                label(root, key, name, x, bottom+55 if kind == "bar" else bottom+37,
                      18, (right-left)/len(xs)-10, **{"class": "category"})
    else:
        line(root, left, bottom, right, bottom, SUBTLE, 1.3)
        dates = summary["x_type"] == "date" and kind != "hist"
        marks = date_ticks(positions, x_at) if dates else ticks(xmin, xmax, logx)
        for i, (value, name) in enumerate(marks, 1):
            x = xp(value)
            line(root, x, bottom, x, bottom+7, SUBTLE, 1.5)
            label(root, f"x-tick-{i}", name, x, bottom+37, 16 if dates else 18,
                  144 if dates and " " in name else 100, color=SUBTLE)
    if kind == "line":
        for j, group in enumerate(groups):
            trend(root, summary, j, group, x_at, y_at)
    band = (right-left)/len(xs)/len(groups)
    width = min(126, .56*band)
    if kind == "strip":
        counts = Counter((p["group"], p["x"], p["y"]) for p in points)
        seen = Counter()
    for i, p in enumerate(points, 1):
        attrs = {"data-"+key: str(p[key]) for key in ("x", "y", "n", "group", "error")}
        node = ET.SubElement(root, "g", {"id": f"datum-{i}", **attrs})
        j = groups.index(p["group"])
        if heat:
            fraction = (p["y"]-lo)/(hi-lo) if hi != lo else .5
            x, y = positions[p["x"]], len(groups)-j
            w, h = (right-left)/len(xs), (bottom-top)/len(groups)
            rect(node, xp(x), yp(y), w, h, gray(fraction), stroke="#FFFFFF", **{"class": "cell"})
            label(node, f"value-{i}", f"{p['y']:.5g}", xp(x+.5), yp(y-.5)+5, min(18, int(h*.6)),
                  w-4, color=INK if fraction < .55 else "#FFFFFF")
            continue
        y = y_at(p["y"])
        if kind == "hist":
            rect(node, xp(p["left"]), y, xp(p["right"])-xp(p["left"]), y_at(0)-y,
                 PALETTE[0], stroke="#FFFFFF", **{"class": "bin"})
            continue
        x = x_at(p["x"])
        if ordinal:
            x += (j+.5-len(groups)/2)*.8*band
        index = int(positions[p["x"]]) if ordinal and not p["group"] else j
        if kind == "strip":
            key = p["group"], p["x"], p["y"]
            spread(node, x, y, index, band, seen[key], counts[key], "symbol")
            seen[key] += 1
            continue
        if kind == "box":
            box(node, p, x, y_at, width, index, band, case.get("show_points"))
            continue
        if kind == "bar":
            a, b = sorted((y, y_at(0)))
            rect(node, x-width/2, a, width, b-a, PALETTE[index], **{"class": "bar"})
            if index >= 6:
                for r in range(5, int(b-a), 7+(index-6)*2):
                    line(node, x-width/2, a+r, x+width/2, a+r, "#FFFFFF", 1.5, **{"class": "hatch"})
        if summary["error"] != "none" or case.get("y_err"):
            upper, lower = y_at(p["y"]+p["error"]), y_at(p["y"]-p["error"])
            line(node, x, upper, x, lower, INK, 2.5, **{"class": "error"})
            cap = min(8, width/2) if kind == "bar" else 8
            for end in (upper, lower):
                line(node, x-cap, end, x+cap, end, INK, 2.5, **{"class": "cap"})
        symbol(node, x, bottom+27 if kind == "bar" else y, index, min(1, band/26) if kind == "bar" else 1)

    for key, value, name, color, dash in refs:
        if key.startswith("h"):
            a, b, c, d = left, y_at(value), right, y_at(value)
        else:
            a, b, c, d = xp(tx(vpos(value))), top, xp(tx(vpos(value))), bottom
        line(root, a, b, c, d, color, 2, id=key, **{"stroke-dasharray": dash})


def draw(case: dict, summary: dict) -> bytes:
    """Render a native SVG. Panel-specific prefixes keep all evidence IDs unique."""
    root = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "width": "1200", "height": "800",
                              "viewBox": "0 0 1200 800", "data-kind": summary["kind"], "data-n": str(summary["n"])})
    if "panels" in summary:
        rect(root, 0, 0, 1200, 800, "#FFFFFF")
        for i, (spec, result) in enumerate(zip(case["panels"], summary["panels"])):
            letter = "ABCD"[i]
            x, y = 600*(i % 2), 200 if len(case["panels"]) == 2 else 400*(i//2)
            group = ET.SubElement(root, "g", id="panel-"+letter, transform=f"translate({x} {y}) scale(0.5)")
            panel(group, spec, result, letter)
            for item in group.findall(".//*[@id]"):
                item.set("id", letter+"-"+item.get("id"))
    else:
        panel(root, case, summary)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


if __name__ == "__main__":
    argparse.ArgumentParser(description="Generate an editable SVG from individual or summarized measures.").print_help()

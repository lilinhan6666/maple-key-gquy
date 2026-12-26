import sys; sys.dont_write_bytecode = True

"""Strict template binding and a deterministic rasterizer for this package's two SVG grammars."""
import argparse
import html
import math
import re
import struct
import zlib
from pathlib import Path
from xml.etree import ElementTree


def hydrate(report_bytes, case, facts, inbox):
    """Expand only computed scalar evidence into the study's supplied narrative."""
    root = Path(inbox)
    template = case.get("report_template")
    if template is None and (root/"report_template.md").is_file():
        template = "report_template.md"
    if template is None:
        return report_bytes
    if not isinstance(template, str) or not template.strip():
        raise ValueError("The report template must be nonempty text or a relative Markdown path")
    if "\n" not in template and "{{" not in template and template.lower().endswith((".md", ".txt")):
        parts = template.split("/")
        if any(piece in ("", "..", ".") or "\\" in piece or ":" in piece for piece in parts):
            raise ValueError("Unsafe report template path")
        source = root
        for part in parts:
            source = source/part
            if source.is_symlink() or getattr(source.lstat(), "st_file_attributes", 0) & 1024:
                raise ValueError("Redirected report template")
        if not source.is_file() or root.resolve() not in source.resolve().parents:
            raise ValueError("Expected an input report template")
        template = source.read_text(encoding="utf-8-sig")
    mapping = case.get("report_metrics", case.get("metrics", {}))
    if not isinstance(mapping, dict):
        raise ValueError("Use a report_metrics mapping of metric names to computed selectors")

    def substitute(match):
        name = match.group(1).strip()
        route = mapping.get(name, name)
        if isinstance(route, dict):
            route = route.get("selector")
        if not isinstance(route, str) or not route:
            raise ValueError("Each report metric needs an evidence selector")
        path = [route] if route in facts else route.split(".")
        value = facts
        for part in path:
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
                value = value[int(part)]
            else:
                raise ValueError("Unknown report metric: "+name)
        if value is None:
            return "unavailable"
        if not isinstance(value, (str, bool, float, int)) or isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Expected a scalar report metric: "+name)
        return html.escape(str(value), quote=False).replace("|", r"\|").replace("\n", " ").replace("\r", " ")

    narrative = re.sub(r"\{\{\s*([^{}]+?)\s*\}\}", substitute, template)
    if "{{" in narrative or "}}" in narrative:
        raise ValueError("An unresolved report metric remains")
    return report_bytes.rstrip()+b"\n\n"+(narrative.strip()+"\n").encode("utf-8")


# Five columns of seven dots per glyph, least significant bit at the top.
_GLYPHS = {
    "A":"7e0909097e", "B":"7f49494936", "C":"3e41414122", "D":"7f4141221c", "E":"7f49494941",
    "F":"7f09090901", "G":"3e4149497a", "H":"7f0808087f", "I":"00417f4100", "J":"2040413f01",
    "K":"7f08142241", "L":"7f40404040", "M":"7f020c027f", "N":"7f0408107f", "O":"3e4141413e",
    "P":"7f09090906", "Q":"3e4151215e", "R":"7f09192946", "S":"2649494932", "T":"01017f0101",
    "U":"3f4040403f", "V":"1f2040201f", "W":"7f2018207f", "X":"6314081463", "Y":"0304780403",
    "Z":"6151494543", "0":"3e5149453e", "1":"00427f4000", "2":"6249494946", "3":"2241494936",
    "4":"1814127f10", "5":"2745454539", "6":"3e49494930", "7":"0171090503", "8":"3649494936",
    "9":"064949493e", " ":"0000000000", "-":"0808080808", "+":"08083e0808", ".":"0060600000",
    "=":"1414141414", "/":"6010080403", "(":"001c224100", ")":"0041221c00", "_":"4040404040",
    "|":"00007f0000", ":":"0036360000", ",":"0040300000", "·":"0008080000", "%":"6313086463",
    "[":"007f414100", "]":"0041417f00", "µ":"7c2020201c", "μ":"7c2020201c", "β":"7e49493600",
    "α":"3048483078", "±":"48487e4848", "≤":"4854546262", "≥":"6262545448", "−":"0808080808",
    "°":"0609090600", "?":"0201590502"
}


def render_png(svg_bytes):
    """Render verified cohort chart marks, labels and axes without a system SVG engine."""
    if isinstance(svg_bytes, str):
        svg_bytes = svg_bytes.encode()
    if b"<!" in svg_bytes:
        raise ValueError("Unexpected SVG declaration")
    tree = ElementTree.fromstring(svg_bytes)
    left, top, w, h = map(int, tree.attrib["viewBox"].split())
    if left or top or min(w, h) <= 0 or w*h > 32000000:
        raise ValueError("Unsupported chart extent")
    pixels = bytearray(b"\xff"*(3*w*h))

    def rect(x, y, width, height, color):
        a, b = max(round(x), 0), min(round(x+width), w)
        if b <= a:
            return
        ink = color*(b-a)
        for j in range(max(round(y), 0), min(round(y+height), h)):
            start = 3*(j*w+a)
            pixels[start:start+len(ink)] = ink

    def line(x1, y1, x2, y2, weight, col):
        steps = max(1, round(max(abs(x2-x1), abs(y2-y1))))
        for i in range(steps+1):
            x = x1+(x2-x1)*i/steps
            y = y1+(y2-y1)*i/steps
            rect(x, y, weight, weight, col)

    for el in tree.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("svg", "g", "title"):
            continue
        attr = el.attrib
        hue = attr.get("stroke", attr.get("fill", "#123551"))
        if hue in ("white", "#ffffff"):
            continue
        digits = hue.lstrip("#")
        color = bytes.fromhex("".join(d*2 for d in digits) if len(digits) == 3 else digits)
        if len(color) != 3:
            raise ValueError("Unsupported chart color")
        x, y = float(attr.get("x", 0)), float(attr.get("y", 0))
        if tag == "rect":
            rect(x, y, float(attr["width"]), float(attr["height"]), color)
        elif tag == "circle":
            cx, cy, r = (float(attr[k]) for k in ("cx", "cy", "r"))
            for j in range(math.ceil(cy-r), math.floor(cy+r)+1):
                dx = math.sqrt(max(0, r*r-(cy-j)**2))
                rect(cx-dx, j, 2*dx+1, 1, color)
        elif tag == "line":
            line(*(float(attr[k]) for k in ("x1", "y1", "x2", "y2", "stroke-width")), color)
        elif tag == "path":
            path = re.fullmatch(r"M(\d+) (\d+)V(\d+)H(\d+)", attr["d"])
            if not path:
                raise ValueError("Unexpected chart axis")
            x1, y1, y2, x2 = map(int, path.groups())
            line(x1, y1, x1, y2, 1, color)
            line(x1, y2, x2, y2, 1, color)
        elif tag == "text":
            label = el.text or ""
            scale = max(1, int(float(attr.get("font-size", 16))/7))
            anchor = {"end": 1, "middle": .5}.get(attr.get("text-anchor"), 0)
            x -= anchor*6*len(label)*scale
            for char in label:
                glyph = _GLYPHS.get(char, _GLYPHS.get(char.upper(), _GLYPHS["?"]))
                for i, bits in enumerate(bytes.fromhex(glyph)):
                    for j in range(7):
                        if bits & (1 << j):
                            rect(x+i*scale, y+(j-7)*scale, scale, scale, color)
                x += 6*scale
        else:
            raise ValueError("Unexpected cohort chart element")

    def chunk(key, body):
        return struct.pack(">I", len(body))+key+body+struct.pack(">I", zlib.crc32(key+body))
    raw = b"".join(b"\0"+pixels[i:i+3*w] for i in range(0, len(pixels), 3*w))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            +chunk(b"pHYs", struct.pack(">IIB", 11811, 11811, 1))
            +chunk(b"IDAT", zlib.compress(raw, 6))+chunk(b"IEND", b""))



def reconciliation_ledgers(losses, estimates):
    """One-to-one reconciliation admits no repeated key or mirrored row."""
    import json
    ledgers = {"missing": [], "duplicates": [], "mismatches": [], "outliers": []}
    for item in losses:
        reason = item["why"]
        category = "missing" if reason in {"empty_arm", "no_roster", "no_reading"} else (
            "outliers" if reason in {"below_floor", "above_ceiling"} else "mismatches")
        ledgers[category].append(item)
    for participant in estimates["flagged"]:
        ledgers["outliers"].append({"participant": participant, "why": "within_arm_tukey"})
    return {k+".json": (json.dumps(v, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode()
            for k, v in ledgers.items()}


if __name__ == "__main__":
    argparse.ArgumentParser(description="Render the cohort plots and bind study narrative metrics.").parse_args()

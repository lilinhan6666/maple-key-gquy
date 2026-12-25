"""Full 148 CSS named colors, hsl/rgb/var() parser, <style> expansion & stripping, opacity & cross-tspan terms."""

import sys

sys.dont_write_bytecode = True

import colorsys
import math
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Complete 148 CSS Color Module Level 4 / SVG 1.1 standard named colors
CSS_NAMED_COLORS: Dict[str, str] = {
    "aliceblue": "#F0F8FF", "antiquewhite": "#FAEBD7", "aqua": "#00FFFF", "aquamarine": "#7FFFD4",
    "azure": "#F0FFFF", "beige": "#F5F5DC", "bisque": "#FFE4C4", "black": "#000000",
    "blanchedalmond": "#FFEBCD", "blue": "#0000FF", "blueviolet": "#8A2BE2", "brown": "#A52A2A",
    "burlywood": "#DEB887", "cadetblue": "#5F9EA0", "chartreuse": "#7FFF00", "chocolate": "#D2691E",
    "coral": "#FF7F50", "cornflowerblue": "#6495ED", "cornsilk": "#FFF8DC", "crimson": "#DC143C",
    "cyan": "#00FFFF", "darkblue": "#00008B", "darkcyan": "#008B8B", "darkgoldenrod": "#B8860B",
    "darkgray": "#A9A9A9", "darkgreen": "#006400", "darkgrey": "#A9A9A9", "darkkhaki": "#BDB76B",
    "darkmagenta": "#8B008B", "darkolivegreen": "#556B2F", "darkorange": "#FF8C00", "darkorchid": "#9932CC",
    "darkred": "#8B0000", "darksalmon": "#E9967A", "darkseagreen": "#8FBC8F", "darkslateblue": "#483D8B",
    "darkslategray": "#2F4F4F", "darkslategrey": "#2F4F4F", "darkturquoise": "#00CED1", "darkviolet": "#9400D3",
    "deeppink": "#FF1493", "deepskyblue": "#00BFFF", "dimgray": "#696969", "dimgrey": "#696969",
    "dodgerblue": "#1E90FF", "firebrick": "#B22222", "floralwhite": "#FFFAF0", "forestgreen": "#228B22",
    "fuchsia": "#FF00FF", "gainsboro": "#DCDCDC", "ghostwhite": "#F8F8FF", "gold": "#FFD700",
    "goldenrod": "#DAA520", "gray": "#808080", "green": "#008000", "greenyellow": "#ADFF2F",
    "grey": "#808080", "honeydew": "#F0FFF0", "hotpink": "#FF69B4", "indianred": "#CD5C5C",
    "indigo": "#4B0082", "ivory": "#FFFFF0", "khaki": "#F0E68C", "lavender": "#E6E6FA",
    "lavenderblush": "#FFF0F5", "lawngreen": "#7CFC00", "lemonchiffon": "#FFFACD", "lightblue": "#ADD8E6",
    "lightcoral": "#F08080", "lightcyan": "#E0FFFF", "lightgoldenrodyellow": "#FAFAD2", "lightgray": "#D3D3D3",
    "lightgreen": "#90EE90", "lightgrey": "#D3D3D3", "lightpink": "#FFB6C1", "lightsalmon": "#FFA07A",
    "lightseagreen": "#20B2AA", "lightskyblue": "#87CEFA", "lightslategray": "#778899", "lightslategrey": "#778899",
    "lightsteelblue": "#B0C4DE", "lightyellow": "#FFFFE0", "lime": "#00FF00", "limegreen": "#32CD32",
    "linen": "#FAF0E6", "magenta": "#FF00FF", "maroon": "#800000", "mediumaquamarine": "#66CDAA",
    "mediumblue": "#0000CD", "mediumorchid": "#BA55D3", "mediumpurple": "#9370DB", "mediumseagreen": "#3CB371",
    "mediumslateblue": "#7B68EE", "mediumspringgreen": "#00FA9A", "mediumturquoise": "#48D1CC", "mediumvioletred": "#C71585",
    "midnightblue": "#191970", "mintcream": "#F5FFFA", "mistyrose": "#FFE4E1", "moccasin": "#FFE4B5",
    "navajowhite": "#FFDEAD", "navy": "#000080", "oldlace": "#FDF5E6", "olive": "#808000",
    "olivedrab": "#6B8E23", "orange": "#FFA500", "orangered": "#FF4500", "orchid": "#DA70D6",
    "palegoldenrod": "#EEE8AA", "palegreen": "#98FB98", "paleturquoise": "#AFEEEE", "palevioletred": "#DB7093",
    "papayawhip": "#FFEFD5", "peachpuff": "#FFDAB9", "peru": "#CD853F", "pink": "#FFC0CB",
    "plum": "#DDA0DD", "powderblue": "#B0E0E6", "purple": "#800080", "rebeccapurple": "#663399",
    "red": "#FF0000", "rosybrown": "#BC8F8F", "royalblue": "#4169E1", "saddlebrown": "#8B4513",
    "salmon": "#FA8072", "sandybrown": "#F4A460", "seagreen": "#2E8B57", "seashell": "#FFF5EE",
    "sienna": "#A0522D", "silver": "#C0C0C0", "skyblue": "#87CEEB", "slateblue": "#6A5ACD",
    "slategray": "#708090", "slategrey": "#708090", "snow": "#FFFAFA", "springgreen": "#00FF7F",
    "steelblue": "#4682B4", "tan": "#D2B48C", "teal": "#008080", "thistle": "#D8BFD8",
    "tomato": "#FF6347", "turquoise": "#40E0D0", "violet": "#EE82EE", "wheat": "#F5DEB3",
    "white": "#FFFFFF", "whitesmoke": "#F5F5F5", "yellow": "#FFFF00", "yellowgreen": "#9ACD32",
}

VAR_FUNC_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^)]+))?\)")
RGB_RE = re.compile(r"^rgba?\(\s*([^)]+)\s*\)$", re.IGNORECASE)
HSL_RE = re.compile(r"^hsla?\(\s*([^)]+)\s*\)$", re.IGNORECASE)
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")

PRESENTATION_PROPS = {
    "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin",
    "opacity", "fill-opacity", "stroke-opacity", "font-family", "font-size", "font-weight",
    "font-style", "text-anchor", "dominant-baseline", "visibility", "display",
    "marker-end", "marker-start", "marker-mid",
}


def resolve_css_vars(value: str, css_vars: Dict[str, str], max_depth: int = 8) -> str:
    """Recursively resolve CSS var(--token, fallback) expressions."""
    out = value.strip()
    for _ in range(max_depth):
        if "var(" not in out:
            break

        def _repl(match: re.Match) -> str:
            var_name = match.group(1).strip()
            fallback = (match.group(2) or "").strip()
            if var_name in css_vars:
                return css_vars[var_name]
            return fallback

        updated = VAR_FUNC_RE.sub(_repl, out)
        if updated == out:
            break
        out = updated
    return out.strip()


def parse_color_to_hex(raw: Optional[str], css_vars: Optional[Dict[str, str]] = None) -> Tuple[Optional[str], Optional[float]]:
    """Parse hex, rgb/rgba, hsl/hsla, var(), or 148 CSS named colors into (#RRGGBB, alpha)."""
    if raw is None:
        return None, None
    val = resolve_css_vars(str(raw), css_vars or {}).strip()
    if not val:
        return None, None
    low = val.lower()
    if low in ("none", "transparent", "inherit", "currentcolor") or low.startswith("url("):
        return None, 0.0 if low == "transparent" else None

    if low in CSS_NAMED_COLORS:
        return CSS_NAMED_COLORS[low], 1.0

    if low.startswith("#"):
        h = low[1:]
        if len(h) == 3 and all(c in "0123456789abcdef" for c in h):
            return f"#{h[0]*2}{h[1]*2}{h[2]*2}".upper(), 1.0
        if len(h) == 4 and all(c in "0123456789abcdef" for c in h):
            alpha = int(h[3] * 2, 16) / 255.0
            return f"#{h[0]*2}{h[1]*2}{h[2]*2}".upper(), round(alpha, 4)
        if len(h) == 6 and all(c in "0123456789abcdef" for c in h):
            return f"#{h}".upper(), 1.0
        if len(h) == 8 and all(c in "0123456789abcdef" for c in h):
            alpha = int(h[6:8], 16) / 255.0
            return f"#{h[:6]}".upper(), round(alpha, 4)
        return None, None

    m_rgb = RGB_RE.match(val)
    if m_rgb:
        parts = [p for p in re.split(r"[\s,/]+", m_rgb.group(1).strip()) if p]
        if len(parts) >= 3:
            rgb_vals = []
            for p in parts[:3]:
                if p.endswith("%"):
                    rgb_vals.append(max(0, min(255, int(round(float(p[:-1]) * 2.55)))))
                else:
                    rgb_vals.append(max(0, min(255, int(round(float(p))))))
            alpha = 1.0
            if len(parts) >= 4:
                ap = parts[3]
                alpha = float(ap[:-1]) / 100.0 if ap.endswith("%") else float(ap)
            return f"#{rgb_vals[0]:02X}{rgb_vals[1]:02X}{rgb_vals[2]:02X}", max(0.0, min(1.0, alpha))

    m_hsl = HSL_RE.match(val)
    if m_hsl:
        parts = [p for p in re.split(r"[\s,/]+", m_hsl.group(1).strip()) if p]
        if len(parts) >= 3:
            h_str = parts[0].lower()
            if h_str.endswith("deg"):
                h_deg = float(h_str[:-3])
            elif h_str.endswith("rad"):
                h_deg = math.degrees(float(h_str[:-3]))
            elif h_str.endswith("turn"):
                h_deg = float(h_str[:-4]) * 360.0
            else:
                h_deg = float(h_str)
            s_val = float(parts[1].rstrip("%")) / 100.0
            l_val = float(parts[2].rstrip("%")) / 100.0
            r, g, b = colorsys.hls_to_rgb((h_deg % 360.0) / 360.0, max(0.0, min(1.0, l_val)), max(0.0, min(1.0, s_val)))
            alpha = 1.0
            if len(parts) >= 4:
                ap = parts[3]
                alpha = float(ap[:-1]) / 100.0 if ap.endswith("%") else float(ap)
            return f"#{int(round(r*255)):02X}{int(round(g*255)):02X}{int(round(b*255)):02X}", max(0.0, min(1.0, alpha))

    return None, None


def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def nearest_palette_color(hex_color: str, palette: Sequence[str]) -> str:
    """Map an off-palette color to the perceptually nearest color in the locked palette."""
    if not palette:
        return hex_color.upper()
    norm = hex_color.upper()
    upper_pal = [p.upper() for p in palette]
    if norm in upper_pal:
        return norm
    r1, g1, b1 = hex_to_rgb(norm)
    best = upper_pal[0]
    best_dist = 10**9
    for cand in upper_pal:
        r2, g2, b2 = hex_to_rgb(cand)
        # Redmean weighted RGB distance
        rmean = (r1 + r2) * 0.5
        dr, dg, db = r1 - r2, g1 - g2, b1 - b2
        dist = math.sqrt((2 + rmean / 256.0) * dr * dr + 4 * dg * dg + (2 + (255 - rmean) / 256.0) * db * db)
        if dist < best_dist:
            best_dist = dist
            best = cand
    return best


def _local_tag(elem: ET.Element) -> str:
    return elem.tag.split("}", 1)[-1] if "}" in elem.tag else elem.tag


def _parse_decls(block: str) -> Dict[str, str]:
    decls: Dict[str, str] = {}
    for item in block.split(";"):
        if ":" not in item:
            continue
        k, v = item.split(":", 1)
        k = k.strip()
        v = v.strip()
        if v.endswith("!important"):
            v = v[:-10].strip()
        if k and v:
            decls[k] = v
    return decls


def _selector_specificity(selector: str) -> Tuple[int, int, int]:
    s = selector.strip()
    ids = len(re.findall(r"#[A-Za-z0-9_-]+", s))
    classes = len(re.findall(r"\.[A-Za-z0-9_-]+", s))
    tags = len(re.findall(r"(?:^|\s)([A-Za-z][A-Za-z0-9_-]*)", s))
    return (ids, classes, tags)


def _match_simple_selector(elem: ET.Element, token: str) -> bool:
    token = token.strip()
    if not token or token == "*":
        return True
    tag_part = ""
    id_part = None
    class_parts: List[str] = []
    m_tag = re.match(r"^([A-Za-z][A-Za-z0-9_-]*)", token)
    if m_tag:
        tag_part = m_tag.group(1)
    for m_id in re.finditer(r"#([A-Za-z0-9_-]+)", token):
        id_part = m_id.group(1)
    for m_cl in re.finditer(r"\.([A-Za-z0-9_-]+)", token):
        class_parts.append(m_cl.group(1))
    if tag_part and _local_tag(elem) != tag_part:
        return False
    if id_part is not None and elem.get("id") != id_part:
        return False
    if class_parts:
        el_classes = set((elem.get("class") or "").split())
        if not all(c in el_classes for c in class_parts):
            return False
    return True


def _match_selector_chain(elem: ET.Element, ancestors: Sequence[ET.Element], selector: str) -> bool:
    parts = [p for p in selector.replace(">", " ").split() if p]
    if not parts:
        return False
    if not _match_simple_selector(elem, parts[-1]):
        return False
    if len(parts) == 1:
        return True
    anc_idx = len(ancestors) - 1
    for tok in reversed(parts[:-1]):
        found = False
        while anc_idx >= 0:
            if _match_simple_selector(ancestors[anc_idx], tok):
                found = True
                anc_idx -= 1
                break
            anc_idx -= 1
        if not found:
            return False
    return True


def expand_and_strip_style_blocks(root: ET.Element) -> Dict[str, Any]:
    """Parse :root vars + CSS rules from <style>, inline onto elements, strip <style> blocks."""
    css_vars: Dict[str, str] = {}
    rules: List[Tuple[Tuple[int, int, int], int, str, Dict[str, str]]] = []
    style_blocks_removed = 0
    order = 0

    parent_map = {child: parent for parent in root.iter() for child in parent}
    style_elems = [el for el in root.iter() if _local_tag(el) == "style"]

    for st_el in style_elems:
        raw_css = CSS_COMMENT_RE.sub("", "".join(st_el.itertext()))
        for match in CSS_RULE_RE.finditer(raw_css):
            sel_group = match.group(1).strip()
            decls = _parse_decls(match.group(2))
            for sel in [s.strip() for s in sel_group.split(",") if s.strip()]:
                if sel in (":root", "svg"):
                    for k, v in decls.items():
                        if k.startswith("--"):
                            css_vars[k] = v
                else:
                    # Also collect custom properties defined elsewhere
                    for k, v in decls.items():
                        if k.startswith("--"):
                            css_vars.setdefault(k, v)
                    non_var = {k: v for k, v in decls.items() if not k.startswith("--")}
                    if non_var:
                        rules.append((_selector_specificity(sel), order, sel, non_var))
                        order += 1
        parent = parent_map.get(st_el)
        if parent is not None:
            parent.remove(st_el)
            style_blocks_removed += 1

    # Resolve nested CSS vars
    for k in list(css_vars.keys()):
        css_vars[k] = resolve_css_vars(css_vars[k], css_vars)

    rules.sort(key=lambda r: (r[0], r[1]))

    def _walk(elem: ET.Element, ancestors: List[ET.Element]) -> None:
        # 1. Start with existing XML presentation attributes (lowest specificity vs CSS/inline)
        computed: Dict[str, str] = {}
        for prop in PRESENTATION_PROPS:
            if prop in elem.attrib:
                computed[prop] = resolve_css_vars(elem.attrib[prop], css_vars)
        # 2. Apply matching <style> rules in specificity order
        for _, _, sel, decls in rules:
            if _match_selector_chain(elem, ancestors, sel):
                for prop, val in decls.items():
                    if prop in PRESENTATION_PROPS:
                        computed[prop] = resolve_css_vars(val, css_vars)
        # 3. Inline style="" has highest precedence; expand it into attributes and remove style=""
        inline_style = elem.attrib.pop("style", None)
        if inline_style:
            inline_decls = _parse_decls(inline_style)
            for prop, val in inline_decls.items():
                if prop.startswith("--"):
                    css_vars[prop] = resolve_css_vars(val, css_vars)
                elif prop in PRESENTATION_PROPS:
                    computed[prop] = resolve_css_vars(val, css_vars)
        # Write expanded presentation attributes back onto element
        for prop, val in computed.items():
            elem.set(prop, val)

        ancestors.append(elem)
        for child in list(elem):
            _walk(child, ancestors)
        ancestors.pop()

    _walk(root, [])
    return {
        "style_blocks_removed": style_blocks_removed,
        "css_vars": css_vars,
        "rules_expanded": len(rules),
    }


def compute_effective_opacities(root: ET.Element) -> Dict[int, float]:
    """Compute effective hierarchical opacity per element WITHOUT double-multiplying mutations."""
    eff_map: Dict[int, float] = {}

    def _walk(elem: ET.Element, parent_eff: float) -> None:
        raw_op = elem.get("opacity")
        try:
            own = max(0.0, min(1.0, float(raw_op))) if raw_op is not None else 1.0
        except ValueError:
            own = 1.0
        eff = round(parent_eff * own, 6)
        eff_map[id(elem)] = eff
        for child in elem:
            _walk(child, eff)

    _walk(root, 1.0)
    return eff_map


def replace_terms_single_pass_across_tspans(root: ET.Element, terms_map: Dict[str, str]) -> int:
    """Longest-first single-pass term replacement supporting terms split across sibling <tspan>s."""
    if not terms_map:
        return 0
    sorted_keys = sorted((k for k in terms_map.keys() if k), key=len, reverse=True)
    if not sorted_keys:
        return 0
    pattern = re.compile("|".join(re.escape(k) for k in sorted_keys))
    replacements_made = 0

    def _replace_text(s: str) -> Tuple[str, int]:
        cnt = 0

        def _cb(m: re.Match) -> str:
            nonlocal cnt
            cnt += 1
            return terms_map[m.group(0)]

        return pattern.sub(_cb, s), cnt

    for text_el in root.iter():
        if _local_tag(text_el) != "text":
            continue
        children = list(text_el)
        tspans = [c for c in children if _local_tag(c) == "tspan"]
        if not tspans:
            if text_el.text:
                new_txt, c = _replace_text(text_el.text)
                if c:
                    text_el.text = new_txt
                    replacements_made += c
            continue

        # Collect ordered text segments across text_el.text, each tspan.text, and tspan.tail
        segments: List[Tuple[ET.Element, str, str]] = []
        if text_el.text:
            segments.append((text_el, "text", text_el.text))
        for ts in tspans:
            segments.append((ts, "text", ts.text or ""))
            if ts.tail:
                segments.append((ts, "tail", ts.tail))

        combined = "".join(seg[2] for seg in segments)
        if not combined or not pattern.search(combined):
            continue

        # Compute single-pass matches on combined string
        matches = list(pattern.finditer(combined))
        if not matches:
            continue

        # Map each segment's [start, end) character span in combined
        offsets: List[Tuple[int, int]] = []
        pos = 0
        for _, _, txt in segments:
            offsets.append((pos, pos + len(txt)))
            pos += len(txt)

        # Build updated text for each segment: put replacement at start segment, blank covered chars in later spans
        new_seg_texts = [seg[2] for seg in segments]
        # Process matches in reverse order so character offsets remain valid
        for m in reversed(matches):
            ms, me = m.start(), m.end()
            rep = terms_map[m.group(0)]
            replacements_made += 1
            first_hit = True
            for idx, (ss, se) in enumerate(offsets):
                if se <= ms or ss >= me:
                    continue
                local_s = max(0, ms - ss)
                local_e = min(se - ss, me - ss)
                cur = new_seg_texts[idx]
                if first_hit:
                    new_seg_texts[idx] = cur[:local_s] + rep + cur[local_e:]
                    first_hit = False
                else:
                    new_seg_texts[idx] = cur[:local_s] + cur[local_e:]

        for (el, attr, _), new_val in zip(segments, new_seg_texts):
            setattr(el, attr, new_val)

    return replacements_made

import sys; sys.dont_write_bytecode = True

import argparse
import csv
import io
import math
import re
import shutil
import subprocess
import unicodedata
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path


_ACTIONS = {"replace", "wrap", "erase", "keep"}
_LANGUAGES = {"en", "zh", "en-zh", "zh-en"}
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
_NUM = r"[+−-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+−-]?[0-9]+)?"
_UNIT = (r"(?:°[CF]|℃|[%‰]|[fpnuµμmk]?(?:mol|g|L|M|m|s|Hz|Pa|U|W|V|A|Da|IU|Eq|kat|J)"
         r"(?:/(?:[fpnuµμmkd]?(?:mol|g|L|m|s)|min|h))?|min|h|hr|hrs|days?)(?![a-zA-Z])")
_SCRIPT = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀-₉₊₋"
_FORMULA = rf"[A-Za-z0-9µμ]*[{_SCRIPT}]+[A-Za-z0-9µμ{_SCRIPT}]*"
_ATOM = re.compile(
    rf"pH\s*(?:=\s*)?{_NUM}|(?<![a-zA-Z])[nNpP]\s*(?:<=|>=|[=<>≤≥≠≈])\s*{_NUM}|"
    rf"(?:IC|EC|LC|ED|LD)[0-9]+|{_FORMULA}|[\u0370-\u03ff\u1f00-\u1fff]+|"
    rf"(?:(?:<=|>=|[=<>≤≥≠≈])\s*)?{_NUM}(?:\s*±\s*{_NUM})?(?:\s*{_UNIT})?|(?<![a-zA-Z]){_UNIT}|[±≤≥≠≈µ−′×]"
)
# Extra spans for line breaking. Scientific notation may be separated by
# spaces without making the exponent or its trailing unit a new phrase.
_QUANTITY = re.compile(
    rf"(?:(?:{_NUM})\s*[×x]\s*)?(?:{_NUM})(?:\s*\^?[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?"
    rf"(?:\s*(?:±|–|to)\s*{_NUM})?\s*(?:{_UNIT}|mmHg|bpm|[µμm]?IU|CFU|cells?|copies|[µμm]?Bq)"
)
_EXPONENT = re.compile(rf"{_NUM}\s*[×x]\s*10(?:\^[−+-]?\d+|[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)")
_GROUP = re.compile(r"[(（]\s*(?:[nNpP]|pH)\s*(?:[=<>≤≥≠≈]|<=|>=)[^()（）]*[)）]")
_SCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹₊₋⁺⁻", "01234567890123456789+-+-")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _written(text):
    return (type(text) is str and text.strip() and text == text.strip()
            and all(c == "\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)
            and all(line and line.strip() == line for line in text.split("\n")))


def _locale(text, language, protected=()):
    for glyph in text:
        if not glyph.isalpha() or glyph == "µ":
            continue
        script = unicodedata.name(glyph, "")
        if language == "zh" and _HAN.fullmatch(glyph):
            continue
        _require(script.startswith(("LATIN ", "GREEK ")), "Output contains a script outside the language lock")
    if language == "zh" and not _HAN.search(text):
        residue = _ATOM.sub("", text)
        for literal in protected:
            residue = residue.replace(literal, "")
        # Scientific acronyms, plural acronyms, chemical/biomedical CamelCase and symbolic variables are language-neutral.
        words = re.findall("[A-Za-z]+", residue)
        _require(all(len(token) == 1
                     or token in ("Cmax", "Tmax", "pH", "kDa", "mRNA", "qPCR", "siRNA", "miRNA", "cDNA")
                     or (token.isupper() and len(token) <= 6)
                     or bool(re.fullmatch(r"[A-Z]{2,5}s", token))
                     or bool(re.fullmatch(r"[A-Z][a-z]?(?:[A-Z][a-z]?)+", token))
                     for token in words)
                 and not re.search(r"[A-Z]{2,}\s+[A-Z]{2,}", residue),
                 "A Chinese label requires Chinese text or a recognized scientific symbol")


# The hyphen in a marker such as IL-6 is part of its name, not a minus sign.
_MARKER_ID = re.compile(r"(?<![A-Za-z0-9_])([A-Z]{2,})-[0-9]+(?![A-Za-z0-9_]|[.][0-9])")


def _protected(source, target, formula=False, marker_terms=()):
    if marker_terms:
        # Only a declared marker may change its numeric suffix. Compare
        # all other numbers, including quantities in this same label.
        before, after = list(_MARKER_ID.finditer(source)), list(_MARKER_ID.finditer(target))
        if len(before) == len(after):
            for old, new in reversed(list(zip(before, after))):
                if old[0] in marker_terms and old[1] == new[1]:
                    target = target[:new.start()] + old[0] + target[new.end():]
    # An approved typesetting correction may raise or lower a plain digit.
    # This comparison applies only to the request, never to a visual reading.
    if formula:
        # Compare only explicitly requested typographic fixes. Do not use
        # compatibility normalization when checking the resulting figure.
        def notation(text):
            text = text.replace("℃", "°C").replace("µ", "μ").replace("−", "-")
            text = text.replace("<=", "≤").replace(">=", "≥").replace("+/-", "±")
            text = re.sub(r"(?<![A-Za-z])u(?=(?:mol|g|L|M|m|s|A|V|W|S|Pa)\b)", "μ", text)
            text = re.sub(r"(?<=\d)\s*(?:deg|o)\s*C\b", "°C", text)
            text = re.sub(r"(?<=[A-Za-z0-9])\^\{?([+-]?\d+)\}?", r"\1", text.replace("×", "x"))
            text = re.sub(r"(?<=[A-Za-z0-9])_\{?(\d+)\}?", r"\1", text)
            return re.sub(r"\s+", " ", text).strip()

        previous, corrected = notation(source), notation(target)
        if len(previous) == len(corrected) and all(
                a == b or a == b.translate(_SCRIPTS) for a, b in zip(previous, corrected)):
            return
        if previous.replace(" ", "") == corrected.translate(_SCRIPTS).replace(" ", ""):
            return
    def tokens(text):
        return [re.sub(r"[ \t\r\n\f\v]+", "", item[0]) for item in _ATOM.finditer(text)]

    # A translation may reorder whole measurements. Their glyphs remain literal.
    required, supplied = tokens(source), tokens(target)
    if bool(_HAN.search(source)) != bool(_HAN.search(target)):
        required.sort()
        supplied.sort()
    _require(required == supplied, "A protected qualifier, unit or formula changed")


def _width(text):
    # Integer units of 0.01 em avoid unstable ties in the line-breaking search.
    return sum(0 if unicodedata.combining(c) else 33 if c.isspace()
               else 100 if unicodedata.east_asian_width(c) in ("W", "F") else 60 for c in text)


def _splits(text):
    forbidden = {i for pattern in (_ATOM, _QUANTITY, _EXPONENT, _GROUP) for atom in pattern.finditer(text)
                 for i in range(atom.start()+1, atom.end())}
    for index in range(1, len(text)):
        if index in forbidden:
            continue
        if text[index] == " " and text[index-1] != " ":
            yield (text[:index], text[index:].lstrip(" "))
        elif (index > 1 and len(text)-index > 1
              and (_HAN.fullmatch(text[index-1]) or text[index-1] in "，：；、")
              and _HAN.fullmatch(text[index])):
            yield (text[:index], text[index:])


def _break_cost(lines):
    """Prefer a nearby clause boundary to an isolated article or preposition."""
    if len(lines) != 2:
        return 0
    left, right = lines
    if left[-1] in "，：；、,:;—":
        lengths = [_width(line) for line in lines]
        return -sum(lengths)//3 if 2*min(lengths) >= max(lengths) else -180
    if re.search(r"(?:^|\s)(?:a|an|the|of|in|for|to|with|and|or|from|by|at|on|after|before)$", left, re.I):
        return 480
    if re.match(r"(?:(?:and|or|with|for|from|after|before|during|in|to)\b|以及|及其|与|并|和)", right, re.I):
        return -180
    return 0


def _layout(target, box, settings, force):
    size, smallest, limit = settings
    width, height = box[2]-box[0], box[3]-box[1]
    if "\n" in target:
        choices = [target.split("\n")]
    else:
        choices = [] if force else [[target]]
        if limit == 2:
            choices.extend(list(pair) for pair in _splits(target))
    ranked = []
    for lines in choices:
        if len(lines) > limit or any(not line for line in lines):
            continue
        lengths = [_width(line) for line in lines]
        if not min(lengths):
            continue
        # The upper bound in each dimension gives the largest feasible integer size.
        px = min(size, (100*width)//max(lengths), (5*height)//(6*len(lines)))
        if px >= smallest:
            ranked.append(((-px, len(lines), max(lengths)-min(lengths)+_break_cost(lines)), lines, px))
    _require(ranked, "Label cannot fit its box at the approved size and line limit")
    _, lines, px = min(ranked, key=lambda option: option[0])
    return lines, px


def anchored_override(label):
    override = label.get("override_protected", False)
    _require(type(override) is bool, "Use a boolean for override_protected")
    if override:
        box = label.get("box")
        _require(label.get("action", "replace") == "replace" and not label.get("unlocated")
                 and not label.get("not_in_figure") and "grid" not in label
                 and type(box) is list and len(box) == 4 and all(type(v) is int for v in box)
                 and 0 <= box[0] < box[2] and 0 <= box[1] < box[3],
                 "override_protected requires a located replacement with an explicit box")
    return override


def _approved(label, terms, language, scenario=None, protected_terms=()):
    override = anchored_override(label)
    original, requested = label["original"], label.get("replacement")
    mode = label["action"]
    locales = language.split("-")
    protected, marker_terms = [], set()
    for term in protected_terms:
        _require(_written(term), "Use literal protected terms")
        token = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])")
        count = len(token.findall(original))
        if count and override:
            marker_terms.update(match[0] for match in _MARKER_ID.finditer(term))
        elif count:
            protected.append((term, token, count))
    if mode == "erase":
        _require(requested in (None, ""), "Erase does not accept replacement text")
        _require(not protected, "Erasure would remove a protected term")
        return ""
    if mode == "keep":
        _require(requested is None or requested == original, "Retained text cannot be rewritten")
        target = original
        if target in protected_terms:
            return target
    elif mode == "wrap":
        target = original if requested is None else requested
        _require(_written(target), "Invalid title")
    else:
        entry = terms.get(original, {})
        _require(type(entry) is dict, "Glossary entries must map languages to literal strings")
        if requested is None:
            _require(all(part in entry for part in locales), "A replacement requires supplied wording")
            requested = "\n".join(entry[part] for part in locales)
        _require(_written(requested), "Invalid approval text")
        target = requested
        for lang, wording in zip(locales, target.split("\n")):
            if lang in entry:
                _require(entry[lang] == wording, "Explicit wording conflicts with the approved glossary")
    parts = target.split("\n")
    if mode == "wrap" and len(locales) == 1:
        _require(len(parts) <= 2, "A wrapped title may contain only two lines")
        if len(parts) == 2:
            _require(tuple(parts) in _splits(" ".join(parts))
                     and not re.match(rf"[{_SCRIPT}]", parts[1]), "Do not split a scientific expression")
        parts = [" ".join(parts)]
    for term, pattern, count in protected:
        _require(all(len(pattern.findall(part)) == count for part in parts),
                 "A protected English term changed: " + term)
    if len(locales) == 1 and mode == "keep":
        _require(len(parts) <= 2, "Preserved text exceeds two lines")
        _locale(target, language, protected_terms)
    else:
        _require(len(parts) == len(locales), "Expected one supplied line per requested language")
        for index, (lang, line) in enumerate(zip(locales, parts)):
            _locale(line, lang, protected_terms)
            if mode in ("replace", "wrap"):
                source = original.split("\n")
                before = source[index] if len(source) == len(locales) else original.replace("\n", " ")
                _protected(before, line, scenario == "formula_fix", marker_terms)
    return target


def _permissions(scope, name, available):
    given = scope.get(name, sorted(available))
    _require(type(given) is list and given and all(type(s) is str and s in available for s in given),
             "Unknown or empty permission list")
    return set(given)


def _font_settings(font):
    family = font.get("family", "sans-serif")
    size, smallest, limit = font.get("size_px", 16), font.get("min_px", 12), font.get("line_limit", 2)
    _require(_written(family) and "\n" not in family, "A font family name is required")
    _require(type(size) is int and type(smallest) is int and 1 <= smallest <= size,
             "Invalid font size range")
    _require(type(limit) is int and limit in (1, 2), "A label may occupy one or two lines")
    index = font.get("font_index", 0)
    _require(type(index) is int and index >= 0, "font_index must be a nonnegative integer")
    return size, smallest, limit


def plan(case, scope, font, terms, width, height):
    """Resolve case-approved strings against the language, geometry and font budgets."""
    _require(all(isinstance(p, dict) for p in (case, scope, font, terms)), "Expected JSON objects")
    _require(type(width) is int and type(height) is int and min(width, height) > 0, "Invalid canvas")
    language = case.get("language")
    _require(language in _permissions(scope, "languages", _LANGUAGES), "Language outside declared scope")
    actions = _permissions(scope, "actions", _ACTIONS)
    area_limit = scope.get("max_area_fraction", 1.0)
    _require(type(area_limit) in (int, float) and math.isfinite(area_limit) and 0 < area_limit <= 1,
             "Invalid editable area fraction")
    labels = case.get("labels")
    _require(type(labels) is list and (labels or case.get("edit_mode", "full_frame") == "full_frame"), "Local repair requires boxes")
    settings = _font_settings(font)
    output, ids = [], set()
    for label in labels:
        _require(type(label) is dict and {"key", "box", "action", "original"} <= set(label),
                 "A label needs key, box, action and original")
        key, box, action, source = (label[field] for field in ("key", "box", "action", "original"))
        _require(type(key) is str and re.fullmatch(r"[A-Za-z0-9_-]+", key)
                 and not re.fullmatch(r"CON|PRN|NUL|AUX|COM[1-9]|LPT[1-9]", key, re.I)
                 and key.lower() not in ids, "Invalid or repeated label key")
        ids.add(key.lower())
        _require((label.get("not_in_figure") or action in actions) and _written(source),
                 "Disallowed action or missing source text")
        _require(type(box) is list and len(box) == 4 and all(type(v) is int for v in box),
                 "Expected four integer pixel coordinates")
        x0, y0, x1, y1 = box
        _require(0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height, "Label outside the canvas")
        area = (x1-x0)*(y1-y0)
        if label.get("not_in_figure"):
            _require(not anchored_override(label) and label.get("unlocated") and action == "keep",
                     "An absent term cannot be edited")
            output.append({"key": key, "box": box, "action": action, "original": source,
                           "expected": "", "lines": [], "size_px": None,
                           "unlocated": True, "not_in_figure": True})
            continue
        rescue = {k: label[k] for k in ("erase", "erase_box", "mask") if k in label}
        if label.get("unlocated"):
            expected = _approved(label, terms, language, case.get("scenario"), case.get("protected_terms", ()))
            lines = expected.split("\n") if expected else []
            px = None
            if action not in ("erase", "keep"):
                # The canvas is a search area, not a measured text box.
                # Preserve the approved wording and skip speculative fit checks.
                px = settings[0]
                if action == "wrap":
                    lines, px = _layout(expected, (0, 0, px * max(1, len(expected)), 3*px), settings, True)
                _require(len(lines) <= settings[2], "The approved text exceeds the line limit")
            output.append({"key": key, "box": box, "action": action, "original": source,
                           "expected": expected, "lines": lines, "size_px": px, "unlocated": True, **rescue})
            continue
        _require(area < width*height, "Full-frame label regions are forbidden")
        if action != "keep":
            _require(area <= area_limit*width*height, "Editable area exceeds the declared correction budget")
        for prior in output:
            if prior.get("unlocated"):
                continue
            x, y, right, bottom = prior["box"]
            _require(x1 <= x or right <= x0 or y1 <= y or bottom <= y0, "Overlapping label boxes")
        expected = _approved(label, terms, language, case.get("scenario"), case.get("protected_terms", ()))
        if action == "erase":
            lines, size = [], None
        elif action == "keep":
            lines, size = source.split("\n"), None
            _require(len(lines) <= settings[2], "Preserved label exceeds the line limit")
        else:
            lines, size = _layout(expected, box, settings, action == "wrap")
        output.append({"key": key, "box": box, "action": action, "original": source,
                       "expected": expected, "lines": lines, "size_px": size, **rescue})
        if label.get("override_protected"):
            output[-1]["override_protected"] = True
    return output


def _recognize(executable, path, language, segmentation):
    """Read only the edited middle panel of a hash-bound three-times proof."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("Install Pillow to read review strips") from exc
    data = io.BytesIO()
    with Image.open(path, formats=["PNG"]) as strip:
        step = strip.width//3
        strip.crop((step, 0, 2*step, strip.height)).save(data, "PNG")
    languages = "+".join({"en": "eng", "zh": "chi_sim"}[lang] for lang in language.split("-"))
    command = [executable, "stdin", "stdout", "-l", languages, "--psm", segmentation, "tsv"]
    try:
        process = subprocess.run(command, input=data.getvalue(), capture_output=True, timeout=12)
        if process.returncode:
            return None
        table = csv.DictReader(io.StringIO(process.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE)
        if not {"level", "text", "conf", "block_num", "par_num", "line_num"} <= set(table.fieldnames or []):
            return None
        lines, scores = {}, []
        for row in table:
            if row["level"] != "5" or not (row["text"] or "").strip():
                continue
            key = (row["block_num"], row["par_num"], row["line_num"])
            lines.setdefault(key, []).append(row["text"].strip())
            scores.append(float(row["conf"]))
        return "\n".join(" ".join(words) for words in lines.values()), min(scores, default=0)
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError, csv.Error, TypeError):
        return None


def _conflicting_symbols(expected, observed, whole_canvas):
    """Detect a near match solely to reject it, never to certify a reading."""
    variants = {"µ": "[µμ]", "μ": "[µμ]", "−": "[−-]", "-": "[−-]",
                "′": "[′']", "'": "[′']", "×": "[×x]", "x": "[×x]"}
    if not any(ch in variants for ch in expected):
        return False
    pattern = "".join(variants.get(ch, re.escape(ch)) for ch in expected)
    match = re.search(pattern, observed) if whole_canvas else re.fullmatch(pattern, observed)
    return match is not None and match[0] != expected


def screen_readings(stage, labels, language, warnings=None):
    """Use local OCR as corroboration. An unavailable engine never produces a claimed reading."""
    from _pixels import fold
    executable = shutil.which("tesseract")
    if not executable:
        if warnings is not None:
            warnings.append("Optional Tesseract OCR unavailable. No independent text reading.")
        return {}
    readings, cache = {}, {}
    for row in labels:
        if row.get("not_in_figure"):
            continue
        key = row["key"]
        segment = "11" if row.get("unlocated") else "7" if len(row["lines"]) == 1 else "6"
        bounds = (tuple(row["box"]), segment)
        if bounds not in cache:
            cache[bounds] = _recognize(executable, stage/"strips"/(key+".png"), language, segment)
        inference = cache[bounds]
        if inference is None:
            continue
        text, confidence = inference
        expected = "\n".join(row["lines"])
        target, actual = fold(expected), fold(text)
        whole_canvas = row.get("unlocated", False)
        erase = row.get("action") == "erase"
        if whole_canvas:
            # Keep the actual OCR line breaks and spacing. Matching a substring
            # of a longer identifier cannot identify an unlocated occurrence.
            lines = text.splitlines()
            wanted = fold(row["original"]) if erase else target
            match = next((span for i in range(len(lines)) for n in (1, 2) if i+n <= len(lines)
                          and fold(span := "\n".join(lines[i:i+n])) == wanted), None)
            if match is not None:
                readings[key] = match
                if not erase:
                    continue
        elif actual or erase:
            readings[key] = text
        conflict = (erase and bool(readings.get(key)) or
                    not whole_canvas and actual != target and confidence >= 85 or
                    _conflicting_symbols(target, actual, whole_canvas))
        if conflict:
            message = "Local OCR conflicts with the approved label: " + key
            if warnings is None:
                raise ValueError(message)
            warnings.append(message)
    if warnings is not None and cache and not any(cache.values()):
        warnings.append("Optional OCR returned no usable text. Check the enlarged strips.")
    return readings


_CJK_FACES = ("NotoSansCJK-Regular.ttc", "NotoSansSC-Regular.otf", "msyh.ttc", "NotoSansSC-VF.ttf")
_SYMBOL_FACES = ("DejaVuSans.ttf", "segoeui.ttf", "arial.ttf")


def _load_face(loader, name, size, index):
    try:
        return loader(name, size=size, index=index)
    except OSError:
        # Matplotlib often supplies this face on hosts without a system installation.
        # Resolve the font as data so matplotlib's import cannot write a font cache.
        if name == "DejaVuSans.ttf" and (package := find_spec("matplotlib")) and package.origin:
            bundled = Path(package.origin).parent / "mpl-data" / "fonts" / "ttf" / name
            if bundled.is_file():
                return loader(str(bundled), size=size, index=index)
        raise


def _typeface(settings, size, inbox, chosen, text=""):
    try:
        from PIL import ImageFont
    except ImportError as exc:
        raise ValueError("Install Pillow for approved clean-plate lettering") from exc
    family = settings.get("family", settings.get("primary_font", "sans-serif"))
    declared = settings.get("font_file", settings.get("file"))
    if declared:
        packaged = inbox/declared
        _require(packaged.is_file() and not packaged.is_symlink() and inbox in packaged.resolve().parents,
                 "Select an input-relative font file")
        _require(chosen is None or chosen.resolve() == packaged.resolve(), "Choose the declared font file")
        chosen = packaged
    def _family_candidates(name):
        low = str(name).strip().casefold()
        if low in ("sans-serif", "sans", ""):
            return list((_CJK_FACES if _HAN.search(text) else ()) + _SYMBOL_FACES)
        if low in ("noto sans cjk sc", "notosanscjksc", "noto sans sc"):
            return ["NotoSansCJK-Regular.ttc", "NotoSansSC-Regular.otf", "NotoSansSC-VF.ttf", "msyh.ttc"]
        if low in ("dejavu sans", "dejavusans"):
            return ["DejaVuSans.ttf"]
        if re.search(r"[/\\:]", str(name)):
            return []
        return [str(name)+".ttf", str(name).replace(" ", "")+".ttf", str(name)+".otf"]

    explicit_file = chosen is not None
    if explicit_file:
        _require(chosen.is_file() and not chosen.is_symlink(), "Choose a regular font file")
        options = [str(chosen)]
    else:
        _require(not re.search(r"[/\\:]", family), "Use a font family name or a declared font file")
        options = _family_candidates(family)
        fallbacks = settings.get("fallback_fonts", [])
        if isinstance(fallbacks, str):
            fallbacks = [fallbacks]
        for fb in (fallbacks if isinstance(fallbacks, list) else []):
            options.extend(_family_candidates(fb))
        if family.casefold() in ("sans-serif", "noto sans cjk sc", "dejavu sans", "arial", "helvetica") or fallbacks:
            options.extend((_CJK_FACES if _HAN.search(text) else ()) + _SYMBOL_FACES)
        options = list(dict.fromkeys(options))
    for name in options:
        collection = bool(re.fullmatch(r"NotoSansCJK.*\.ttc", Path(name).name, re.IGNORECASE))
        is_ttc = Path(name).suffix.casefold() in (".ttc", ".otc")
        if explicit_file or is_ttc:
            index = settings.get("font_index", 2 if collection else 0)
        else:
            index = 0
        _require(type(index) is int and index >= 0, "font_index must be a nonnegative integer")
        try:
            face = _load_face(ImageFont.truetype, name, size, index)
        except OSError:
            continue
        if explicit_file and family.casefold() != "sans-serif" and not (collection and "font_index" in settings):
            _require(face.getname()[0].casefold() == family.casefold(), "Font family differs from the rules")
        return face
    _require(not explicit_file and family.casefold() == "sans-serif" and "font_index" not in settings,
             "Supply the approved font and a valid face index")
    try:
        return ImageFont.load_default(size=size)
    except TypeError as exc:
        raise ValueError("Supply a scalable font with --font") from exc


@lru_cache(maxsize=16)
def _unicode_map(path, index, modified):
    """Read the actual face, including a TTC subfont. Do not rely on its family name."""
    try:
        from fontTools.ttLib import TTFont, TTLibError
    except ImportError:
        return None
    try:
        with TTFont(path, fontNumber=index, lazy=True) as sfnt:
            cmap = sfnt.getBestCmap()
            if cmap:
                return frozenset(code for code, name in cmap.items() if name != ".notdef")
    except (OSError, TTLibError, ValueError, KeyError, IndexError):
        pass
    return None


def _supports(face):
    path = getattr(face, "path", None)
    if isinstance(path, (str, Path)):
        try:
            codes = _unicode_map(str(path), getattr(face, "index", 0), Path(path).stat().st_mtime_ns)
        except OSError:
            codes = None
        if codes is not None:
            return lambda char: ord(char) in codes

    # Pillow's .notdef raster is the fallback when a file or fontTools is absent.
    def raster(char):
        glyph = face.getmask(char)
        return glyph.size, bytes(glyph)
    missing = raster("\U0010ffff")
    return lambda char: raster(char) != missing


def _faces_for_text(settings, size, inbox, chosen, text):
    """Resolve every code point first, then shape adjacent characters in the same face."""
    try:
        from PIL import ImageFont
    except ImportError as exc:
        raise ValueError("Install Pillow for clean-plate lettering") from exc
    selected = {}
    remaining = set(text) - {"\n"}

    def assign(face):
        supports = _supports(face)
        for char in list(remaining):
            if supports(char):
                selected[char] = face
                remaining.remove(char)

    assign(_typeface(settings, size, inbox, chosen, text))
    for name in _SYMBOL_FACES + _CJK_FACES:
        if not remaining:
            break
        try:
            index = settings.get("font_index", 2) if name == _CJK_FACES[0] else 0
            local = inbox/name
            if local.is_file() and not local.is_symlink() and local.resolve().parent == inbox.resolve():
                name = str(local)
            face = _load_face(ImageFont.truetype, name, size, index)
        except OSError:
            continue
        assign(face)
    _require(not remaining, "No available typeface for " + ", ".join(f"U+{ord(c):04X}" for c in sorted(remaining)))
    return selected


def _line_runs(line, faces):
    """Measure runs on a common baseline, accounting for negative side bearings."""
    groups = []
    for char in line:
        face = faces[char]
        if not groups or groups[-1][0] is not face:
            groups.append([face, ""])
        groups[-1][1] += char
    advance = 0
    runs, boxes = [], []
    for face, text in groups:
        x = round(advance)
        left, top, right, bottom = face.getbbox(text, anchor="ls")
        boxes.append((x+left, top, x+right, bottom))
        runs.append((face, text, x))
        advance += face.getlength(text)
    lefts, tops, rights, bottoms = zip(*boxes)
    return runs, min(lefts), min(tops), max(rights), max(bottoms)


def _select_edits(labels, keys, mask=None):
    allowed = {row["key"]: row for row in labels if row["action"] != "keep"
               and not row.get("not_in_figure")
               and (not row.get("unlocated") or row.get("mask") or mask is not None)}
    selected = keys or list(allowed)
    _require(selected and len(set(selected)) == len(selected) and set(selected) <= allowed.keys(),
             "Choose distinct, located edits on the clean plate")
    rows = [allowed[key] for key in selected]
    _require(len(rows) == 1 or all(not row.get("unlocated") or row.get("mask") for row in rows),
             "Use a distinct mask per label or select one key for the full-canvas mask")
    return rows


def authorized_mask(size, labels, inbox, keys=(), mask=None):
    """Use the union of authorized erase regions, narrowed by any supplied masks."""
    try:
        from PIL import Image, ImageChops
    except ImportError as exc:
        raise ValueError("Install Pillow for pixel masks") from exc

    def binary(image):
        if "transparency" in image.info:
            image = image.convert("RGBA")
        alpha = image.getchannel("A") if "A" in image.getbands() else None
        channel = alpha if alpha is not None and alpha.getextrema()[0] < 255 else image.convert("L")
        return channel.point(lambda value: 255 if value else 0)

    combined = Image.new("L", size)
    for row in _select_edits(labels, keys, mask):
        left, top, right, bottom = row["box"]
        region = row.get("erase_box", row.get("erase", row["box"]))
        _require(isinstance(region, (list, tuple)) and len(region) == 4 and all(type(v) is int for v in region),
                 "Use integer bounds for the erase box")
        x, y, end_x, end_y = region
        _require(0 <= left <= x < end_x <= right <= size[0] and 0 <= top <= y < end_y <= bottom <= size[1],
                 "Erase bounds must stay inside the approved box")
        if "mask" not in row:
            combined.paste(255, tuple(region))
            continue
        name = row["mask"]
        _require(isinstance(name, str) and name and not Path(name).is_absolute(), "Use an input-relative PNG mask")
        file = inbox/name
        _require(file.is_file() and not file.is_symlink() and inbox.resolve() in file.resolve().parents,
                 "Mask must be a regular input PNG")
        with Image.open(file, formats=["PNG"]) as source:
            _require(source.size in (size, (right-left, bottom-top)), "Mask must match the canvas or label box")
            crop = region if source.size == size else (x-left, y-top, end_x-left, end_y-top)
            patch = binary(source.crop(tuple(crop)))
        combined.paste(255, tuple(region), patch)
    if mask is not None:
        _require(mask.size == size, "Use a full-canvas mask")
        combined = ImageChops.multiply(combined, binary(mask))
    _require(combined.getbbox(), "No authorized erase pixels")
    return combined


def typeset_clean(original, clean, labels, font, inbox, keys, chosen=None, *, report=None, mask=None):
    """Render a clean plate through the selected binary mask onto the immutable source."""
    try:
        from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageStat
    except ImportError as exc:
        raise ValueError("Install Pillow for clean-plate lettering") from exc
    from _pixels import _flat_background, _ink_mask, _ring_paper, white
    _require(clean.size == original.size, "Use a clean plate on the source pixel grid")
    selected = _select_edits(labels, keys, mask)
    authorized = authorized_mask(original.size, labels, inbox, keys, mask)
    _, minimum, _ = _font_settings(font)
    align = font.get("align", "center")
    _require(align in ("left", "center", "right"), "Unsupported label alignment")
    color_field = next((field for field in ("color", "color_hex", "rgb") if field in font), None)
    if color_field:
        color = font[color_field]
        if isinstance(color, str):
            color = ImageColor.getrgb(color)
        _require(isinstance(color, (tuple, list)) and len(color) == 3
                 and all(type(value) is int and 0 <= value <= 255 for value in color), "Invalid font RGB")
    source = original if original.mode == "RGB" else white(original)
    result = original.copy()
    warnings, glyph_fonts = [], {}
    for row in selected:
        key = row["key"]
        region = tuple(row["box"])
        per_label = authorized_mask(original.size, [row], inbox, [key], mask) if len(selected) > 1 else authorized
        bounds = per_label.crop(region).getbbox()
        _require(bounds, "Mask excludes the entire label: " + key)
        box = tuple(value + region[i % 2] for i, value in enumerate(bounds))
        aperture = per_label.crop(box)
        tile = clean.crop(box).convert(original.mode)
        old = source.crop(box)
        fill = _flat_background(old)
        if fill is not None:
            ink = ImageChops.multiply(_ink_mask(old, fill, 32), aperture)
            area = ink.histogram()[255]
            residue = _ink_mask(white(tile), fill, 32).histogram(ink)[255]
            _require(residue * 2 <= area, "Remove the old lettering before typesetting " + key)
            if residue * 20 > area:
                warnings.append("Inspect possible residual ink on the clean plate: " + key)
        if row["action"] == "erase":
            result.paste(tile, box, aperture)
            continue
        if not color_field:
            paper = _ring_paper(source, box)
            foreground = ImageChops.multiply(_ink_mask(old, paper, 32), aperture)
            color = ImageStat.Stat(old, foreground).median if foreground.getbbox() else (24, 41, 56)
        text = "\n".join(row["lines"])
        for size in range(row["size_px"], minimum-1, -1):
            faces = _faces_for_text(font, size, inbox, chosen, text)
            lines = [_line_runs(line, faces) for line in row["lines"]]
            leading = max(1, size//5)
            height = sum(b-t for _, _, t, _, b in lines) + leading*(len(lines)-1)
            if height > tile.height or any(r-l > tile.width for _, l, _, r, _ in lines):
                continue
            y = (tile.height-height)//2
            lettering = Image.new("L", tile.size)
            pen = ImageDraw.Draw(lettering)
            for runs, left, top, right, bottom in lines:
                gap = tile.width-(right-left)
                origin = {"left": 0, "center": gap//2, "right": gap}[align] - left
                for face, fragment, x in runs:
                    pen.text((origin+x, y-top), fragment, font=face, fill=255, anchor="ls")
                y += bottom-top+leading
            if ImageChops.subtract(lettering, aperture).getbbox():
                if size > minimum:
                    continue
                warnings.append("The erase mask clips glyphs. Check the strip for " + key)
            tile.paste(tuple(color), (0, 0, *tile.size), lettering)
            result.paste(tile, box, aperture)
            glyph_fonts[key] = {c: " ".join(faces[c].getname()) for c in sorted(faces)}
            break
        else:
            raise ValueError("Rendered text exceeds the approved box at minimum size: " + key)
    if report is not None:
        difference = ImageChops.difference(result, original)
        outside = ImageChops.invert(authorized)
        delta = Image.new("L", result.size)
        for channel in difference.split():
            delta = ImageChops.lighter(delta, channel)
        report.update(outside_changed_pixels=sum(delta.histogram(outside)[1:]),
                      authorized_pixels=authorized.histogram()[255], glyph_fonts=glyph_fonts, warnings=warnings)
    return result


if __name__ == "__main__":
    argparse.ArgumentParser(description="Language and layout checks for the figure proofsheet.").print_help()

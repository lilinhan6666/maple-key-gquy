import sys; sys.dont_write_bytecode = True

import argparse
import re
from decimal import Decimal, InvalidOperation, localcontext


_GLYPHS = str.maketrans("０１２３４５６７８９＋－．，／％＜＞", "0123456789+-.,/%<>")
_HIDDEN = str.maketrans("", "", "\u200b\u200c\u200d\u2060")
_DAMAGED = {
    "Âµ": "µ", "Î¼": "μ", "Â±": "±", "Â°": "°", "âˆ’": "−",
    "â€‹": "\u200b", "ï»¿": "\ufeff",
}
_MARKERS = {
    "": "blank", "ND": "not_detected", "N.D.": "not_detected",
    "NOT DETECTED": "not_detected", "未检出": "not_detected",
    ">ULOQ": "above_uloq", "<LLOQ": "below_loq",
    "<LOD": "below_lod", "BDL": "below_lod", "<LOQ": "below_loq", "BQL": "below_loq",
    "NA": "missing", "N/A": "missing", "NULL": "missing", "NAN": "missing", "未测": "missing",
}
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_RANGE = re.compile(
    rf"(?:\[\s*({_NUMBER})\s*,\s*({_NUMBER})\s*\]|({_NUMBER})\s*(?:\.\.|–|—|~|至|to|-)\s*({_NUMBER}))"
    r"\s*([a-zA-Zμµ%°][a-zA-Zμµ%°/0-9⁻²³^\-]*)?"
)
_READING = re.compile(
    rf"(?P<limit>[<>≤≥])?\s*(?P<amount>{_NUMBER})(?:\s*±\s*(?P<error>{_NUMBER}))?"
    r"\s*(?P<unit>[a-zA-Zμµ%°][a-zA-Zμµ%°/0-9⁻²³^\-]*)?"
)


def _recover(text):
    # Only reverse a complete encoding round trip or a known damaged symbol.
    if re.search(r"[ÂÃÎÏâïäåæçèéð\x80-\x9f]", text):
        for codec in ("latin-1", "cp1252"):
            try:
                return text.encode(codec).decode("utf-8")
            except UnicodeError:
                continue
    for broken, original in _DAMAGED.items():
        text = text.replace(broken, original)
    return text


def scrub(text):
    """Repair only recognized defects and record each applied operation in order."""
    changes = []
    for name, transform in (
        ("mojibake", _recover),
        ("bom", lambda s: s.replace("\ufeff", "")),
        ("zero_width", lambda s: s.translate(_HIDDEN)),
        ("fullwidth", lambda s: s.translate(_GLYPHS)),
        ("trimmed", str.strip),
    ):
        revised = transform(text)
        if revised != text:
            changes.append(name)
            text = revised
    return text, changes


def _catalog():
    # The exponents refer to grams, moles and litres. No cross-dimension defaults.
    units = {"": ("ratio", 0), "1": ("ratio", 0), "%": ("ratio", -2)}
    for prefix, power in (("", 0), ("k", 3), ("m", -3), ("u", -6),
                          ("n", -9), ("p", -12), ("f", -15)):
        units[prefix + "L"] = ("volume", power)
        units[prefix + "M"] = ("amount/L", power)
        for base, kind in (("g", "mass"), ("mol", "amount")):
            symbol = prefix + base
            units[symbol] = (kind, power)
            for volume, divisor in (("L", 0), ("dL", -1), ("mL", -3), ("uL", -6)):
                units[symbol + "/" + volume] = (kind + "/L", power-divisor)
    units.update({"K": ("temperature", 0), "°C": ("temperature", 0),
                  "W": ("power", 0), "mW": ("power", -3), "MW": ("power", 6),
                  "uW": ("power", -6), "kW": ("power", 3)})
    for prefix, scale in (("", 0), ("m", -3), ("c", -2), ("u", -6), ("n", -9)):
        for symbol, exponent in (("²", 2), ("⁻²", -2), ("³", 3), ("⁻³", -3)):
            for suffix in (symbol, "^" + str(exponent)):
                units[prefix + "m" + suffix] = ("length" + str(exponent), scale*exponent)
    return units


_UNITS = _catalog()


def _scale(source, target):
    def lookup(symbol):
        if not isinstance(symbol, str):
            raise ValueError("Specify the measurement unit as text")
        key = symbol.strip().replace("µ", "u").replace("μ", "u")
        if key not in _UNITS:
            raise ValueError(f"Unknown measurement unit {symbol!r}")
        return _UNITS[key]

    kind, exponent = lookup(source)
    other_kind, other_exponent = lookup(target)
    if kind != other_kind:
        raise ValueError(f"Cannot convert between {source!r} and {target!r}")
    return exponent-other_exponent


def check_units(assumed_unit, target_unit):
    """Reject invalid declarations before reading even an all-missing column."""
    _scale(assumed_unit, target_unit)


def _decimal(token):
    if len(token) > 512:
        raise ValueError("Measurement is too long")
    number = Decimal(token)
    if not number.is_finite() or abs(number.as_tuple().exponent) > 1000:
        raise ValueError("Unsupported measurement exponent")
    return number if number else number.copy_abs()


def scientific(text):
    digits = str.maketrans("⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "+-0123456789")
    return re.sub(r"(?<=[0-9])\s*[×·]\s*10(?:\^([+-]?[0-9]+)|([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))",
                  lambda m: "e" + (m[1] or m[2].translate(digits)), text.replace("−", "-"))


def quantify(clean_text, assumed_unit, target_unit, rule=None):
    """Enforce a single unit for the observed value and its optional uncertainty."""
    check_units(assumed_unit, target_unit)
    record = {"state": "invalid", "value": None, "spread": None,
              "origin": assumed_unit.strip(), "destination": target_unit.strip(),
              "multiplier": None, "shift": None}
    rule = rule or {}
    token = scientific(clean_text.strip())
    marker = _MARKERS.get(token.upper())
    if marker:
        record["state"] = marker
        limit_name = {"below_lod": "lod", "below_loq": "loq", "above_uloq": "uloq"}.get(marker)
        if limit_name:
            record["direction"] = ">" if marker == "above_uloq" else "<"
            value = rule.get(limit_name, rule.get("limits", {}).get(limit_name))
            if value is not None:
                boundary = quantify(str(value), assumed_unit, target_unit)
                if boundary["state"] != "observed" or boundary["spread"] is not None:
                    raise ValueError("Supply a compatible numeric " + limit_name + " limit")
                for key in ("origin", "destination", "multiplier", "shift"):
                    record[key] = boundary[key]
                record["bound"] = boundary["value"]
        return record
    parsed = _READING.fullmatch(token)
    span = _RANGE.fullmatch(token)
    upper = None
    codes = {str(code).strip().casefold() for code in rule.get("missing_codes", [])}
    matched = token.casefold() in codes
    if parsed and not parsed["limit"]:
        try:
            number = _decimal(parsed["amount"])
            if not parsed["error"]:
                matched |= any(re.fullmatch(_NUMBER, code) and _decimal(code) == number for code in codes)
            if number == 0 and not rule.get("allow_zero_missing", False):
                if matched:
                    record["zero_protected"] = True
                matched = False
        except (InvalidOperation, ValueError):
            return record
    if matched:
        record["state"] = "missing"
        return record
    if span:
        left, right, low, high, label = span.groups()
        try:
            lower, upper = _decimal(left or low), _decimal(right or high)
        except (ValueError, InvalidOperation):
            return record
        if lower > upper or -999 in (lower, upper):
            return record
        parsed = {"amount": left or low, "error": None, "unit": label, "limit": None}
    elif not parsed:
        return record
    if parsed["unit"]:
        record["origin"] = parsed["unit"]
    try:
        center = _decimal(parsed["amount"])
        error = _decimal(parsed["error"]) if parsed["error"] else None
    except (ValueError, InvalidOperation):
        return record
    if error is not None and (error < 0 or parsed["limit"]):
        return record
    if center == -999:
        record["state"] = "sentinel"
        return record
    try:
        delta = _scale(record["origin"], record["destination"])
    except ValueError:
        record["state"] = "unit_error"
        return record
    with localcontext() as context:
        context.prec = 2048
        offsets = {"°C": Decimal("273.15")}
        shift = offsets.get(record["origin"], Decimal(0)) - offsets.get(record["destination"], Decimal(0))

        def endpoint(v):
            scaled = v.scaleb(delta)
            return format(scaled + shift if shift else scaled, "f")

        record.update(multiplier=format(Decimal(1).scaleb(delta), "f"), shift=format(shift, "f") if shift else "0")
        if parsed["limit"]:
            record.update(state="censored", bound=endpoint(center), direction=parsed["limit"])
        elif upper is None:
            record.update(state="observed", value=endpoint(center),
                          spread=None if error is None else format(error.scaleb(delta), "f"))
        else:
            record.update(state="interval", lower=endpoint(lower), upper=endpoint(upper))
    return record


CLASSES = {"observed": "observed", "blank": "missing", "missing": "missing", "sentinel": "missing",
           "not_detected": "not_detected", "below_lod": "censored", "below_loq": "censored",
           "above_uloq": "censored", "interval": "censored", "censored": "censored",
           "invalid": "invalid", "unit_error": "invalid"}


def quantity_rules(rules, case):
    merged = {}
    for field, raw in rules.items():
        if not isinstance(raw, dict) or not {"assume", "target"} <= raw.keys() or raw.keys() - {
                "assume", "target", "missing_codes", "allow_zero_missing", "soft_range",
                "lod", "loq", "uloq", "limits"}:
            raise ValueError("Set units and supported limits for " + field)
        codes = case.get("missing_codes", [])
        codes = codes.get(field, []) if isinstance(codes, dict) else codes
        rule = dict(raw)
        rule.setdefault("missing_codes", codes)
        rule.setdefault("allow_zero_missing", case.get("allow_zero_missing", False))
        if (not isinstance(rule["missing_codes"], list)
                or any(type(x) not in (int, float, str) for x in rule["missing_codes"])
                or type(rule["allow_zero_missing"]) is not bool):
            raise ValueError("Supply missing codes as a list and allow_zero_missing as a boolean")
        check_units(rule["assume"], rule["target"])
        if "soft_range" in rule:
            bounds = rule["soft_range"]
            if not isinstance(bounds, list) or len(bounds) != 2:
                raise ValueError("soft_range requires [minimum, maximum] in target units")
            low, high = (_decimal(str(bound)) for bound in bounds)
            if low > high:
                raise ValueError("Reversed soft_range")
        if not isinstance(rule.get("limits", {}), dict) or set(rule.get("limits", {})) - {"lod", "loq", "uloq"}:
            raise ValueError("Use lod, loq or uloq for limits")
        for tag in ("lod", "loq", "uloq"):
            if tag in rule or tag in rule.get("limits", {}):
                mark = ">ULOQ" if tag == "uloq" else "<" + tag.upper()
                quantify(mark, rule["assume"], rule["target"], rule)
        merged[field] = rule
    return merged


if __name__ == "__main__":
    argparse.ArgumentParser(description="Cell and unit handling for the assay cleaning commands.").print_help()

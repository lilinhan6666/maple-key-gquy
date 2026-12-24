"""String-first multi-encoding/SQLite profiling, text hygiene, 5-state + true-zero guard, Decimal SI units, dates."""

import sys

sys.dont_write_bytecode = True

import csv
import re
import sqlite3
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ZERO_WIDTH_CHARS = ("\u200b", "\u200c", "\u200d", "\u2060", "\ufeff")
DEFAULT_SENTINELS = {"-999", "-9999", "9999", "na", "n/a", "nan", "null", "none", "nil", "#n/a", "err", "error"}
NON_DETECT_TOKENS = {"nd", "n.d.", "bdl", "below detection", "below_dl", "undetected"}
ALLOWED_PRAGMAS = {"table_info", "table_list", "database_list", "index_list", "foreign_key_list", "query_only"}

SUPERSCRIPT_TO_ASCII = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")

# Case-sensitive exact rational SI unit scale table: unit -> (dimension, Fraction scale to canonical, Fraction offset)
# Note: strictly distinguishes mW (1e-3 W) vs MW (1e6 W), mA vs MA, mV vs MV, cm² vs m², cm⁻² vs m⁻²!
UNIT_DEFS: Dict[str, Tuple[str, Fraction, Fraction]] = {
    # Power -> canonical W
    "nW": ("power", Fraction(1, 10**9), Fraction(0)),
    "μW": ("power", Fraction(1, 10**6), Fraction(0)),
    "µW": ("power", Fraction(1, 10**6), Fraction(0)),
    "uW": ("power", Fraction(1, 10**6), Fraction(0)),
    "mW": ("power", Fraction(1, 10**3), Fraction(0)),
    "W": ("power", Fraction(1), Fraction(0)),
    "kW": ("power", Fraction(10**3), Fraction(0)),
    "MW": ("power", Fraction(10**6), Fraction(0)),
    # Current -> canonical A
    "nA": ("current", Fraction(1, 10**9), Fraction(0)),
    "μA": ("current", Fraction(1, 10**6), Fraction(0)),
    "µA": ("current", Fraction(1, 10**6), Fraction(0)),
    "uA": ("current", Fraction(1, 10**6), Fraction(0)),
    "mA": ("current", Fraction(1, 10**3), Fraction(0)),
    "A": ("current", Fraction(1), Fraction(0)),
    "kA": ("current", Fraction(10**3), Fraction(0)),
    "MA": ("current", Fraction(10**6), Fraction(0)),
    # Voltage -> canonical V
    "μV": ("voltage", Fraction(1, 10**6), Fraction(0)),
    "µV": ("voltage", Fraction(1, 10**6), Fraction(0)),
    "uV": ("voltage", Fraction(1, 10**6), Fraction(0)),
    "mV": ("voltage", Fraction(1, 10**3), Fraction(0)),
    "V": ("voltage", Fraction(1), Fraction(0)),
    "kV": ("voltage", Fraction(10**3), Fraction(0)),
    "MV": ("voltage", Fraction(10**6), Fraction(0)),
    # Length -> canonical m
    "nm": ("length", Fraction(1, 10**9), Fraction(0)),
    "μm": ("length", Fraction(1, 10**6), Fraction(0)),
    "µm": ("length", Fraction(1, 10**6), Fraction(0)),
    "um": ("length", Fraction(1, 10**6), Fraction(0)),
    "mm": ("length", Fraction(1, 10**3), Fraction(0)),
    "cm": ("length", Fraction(1, 10**2), Fraction(0)),
    "m": ("length", Fraction(1), Fraction(0)),
    # Area -> canonical m²
    "mm²": ("area", Fraction(1, 10**6), Fraction(0)),
    "cm²": ("area", Fraction(1, 10**4), Fraction(0)),
    "m²": ("area", Fraction(1), Fraction(0)),
    # Inverse area / areal density -> canonical m⁻²
    "cm⁻²": ("inv_area", Fraction(10**4), Fraction(0)),
    "mm⁻²": ("inv_area", Fraction(10**6), Fraction(0)),
    "m⁻²": ("inv_area", Fraction(1), Fraction(0)),
    # Current density -> canonical A/m²
    "mA/cm²": ("current_density", Fraction(10), Fraction(0)),
    "A/cm²": ("current_density", Fraction(10**4), Fraction(0)),
    "A/m²": ("current_density", Fraction(1), Fraction(0)),
    # Irradiance -> canonical W/m²
    "mW/cm²": ("irradiance", Fraction(10), Fraction(0)),
    "W/m²": ("irradiance", Fraction(1), Fraction(0)),
    # Percentage / dimensionless -> canonical %
    "%": ("percent", Fraction(1), Fraction(0)),
    "frac": ("percent", Fraction(100), Fraction(0)),
    # Temperature (affine!) -> canonical K
    "K": ("temperature", Fraction(1), Fraction(0)),
    "°C": ("temperature", Fraction(1), Fraction(27315, 100)),
    "℃": ("temperature", Fraction(1), Fraction(27315, 100)),
    "degC": ("temperature", Fraction(1), Fraction(27315, 100)),
}

MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

TYPO_SCI_RE = re.compile(
    r"^([+-]?\d+(?:\.\d+)?)\s*(?:×|x|X|\*)\s*10(?:\^([+-]?\d+)|([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+))$"
)
CENSORED_RE = re.compile(r"^\s*(<=|>=|<|>|≤|≥)\s*(.+?)\s*$")
PM_RE = re.compile(r"^\s*(.+?)\s*(?:±|\+/-)\s*(.+?)\s*$")
INTERVAL_RE = re.compile(
    r"^\s*\[?\s*([+-]?\d+(?:\.\d+)?)\s*(?:to|~|–|—|-)\s*([+-]?\d+(?:\.\d+)?)\s*\]?\s*([A-Za-z%°℃μµ/²³⁻^0-9]*)\s*$"
)
NUM_AND_UNIT_RE = re.compile(
    r"^\s*([+-]?\d+(?:\.\d+)?(?:\s*(?:×|x|X|\*)\s*10(?:\^[+-]?\d+|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+)|[eE][+-]?\d+)?)\s*([A-Za-z%°℃μµ/²³⁻^0-9]*)\s*$"
)


def decode_text_auto(path: Path) -> Tuple[str, str, bool]:
    """Decode CSV/TSV across UTF-8-SIG, UTF-8, UTF-16, and GB18030; report if BOM was present."""
    raw = path.read_bytes()
    has_bom = False
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16", True
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig", True
    for enc in ("utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(enc), enc, has_bom
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace", has_bom


def repair_text_hygiene(raw: str) -> Tuple[str, List[str]]:
    """Strip BOM/zero-width chars and normalize full-width ASCII ONLY (NEVER fold sub/superscripts!)."""
    fixes: List[str] = []
    s = raw
    if "\ufeff" in s:
        s = s.replace("\ufeff", "")
        fixes.append("bom_stripped")
    zw_found = any(ch in s for ch in ZERO_WIDTH_CHARS if ch != "\ufeff")
    if zw_found:
        for ch in ZERO_WIDTH_CHARS:
            s = s.replace(ch, "")
        fixes.append("zero_width_stripped")

    # Convert full-width ASCII (U+FF01..U+FF5E) and ideographic space (U+3000) without touching ²/₂/⁻
    fw_changed = False
    chars: List[str] = []
    for ch in s:
        cp = ord(ch)
        if 0xFF01 <= cp <= 0xFF5E:
            chars.append(chr(cp - 0xFEE0))
            fw_changed = True
        elif cp == 0x3000:
            chars.append(" ")
            fw_changed = True
        else:
            chars.append(ch)
    if fw_changed:
        s = "".join(chars)
        fixes.append("fullwidth_ascii_normalized")
    return s.strip(), fixes


def _build_sqlite_frozen_uri(db_path: Path) -> str:
    p = db_path.resolve().as_posix()
    esc = p.replace("%", "%25").replace("?", "%3F").replace("#", "%23")
    return f"file:{esc}?mode=ro&immutable=1" if esc.startswith("/") else f"file:///{esc}?mode=ro&immutable=1"


def _ro_authorizer(action: int, arg1: Optional[str], arg2: Optional[str], db_name: Optional[str], trigger: Optional[str]) -> int:
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    if hasattr(sqlite3, "SQLITE_RECURSIVE"):
        allowed.add(sqlite3.SQLITE_RECURSIVE)
    if action in allowed:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and (arg1 or "").lower() in ALLOWED_PRAGMAS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def load_table_string_first(path: Path, table: Optional[str] = None, query: Optional[str] = None) -> Dict[str, Any]:
    """Read CSV/TSV or frozen read-only SQLite strictly as strings preserving >=16-digit IDs and leading zeros."""
    ext = path.suffix.lower()
    if ext in (".sqlite", ".db", ".sqlite3"):
        wal = Path(str(path) + "-wal")
        if wal.is_file() and wal.stat().st_size > 0:
            raise ValueError(f"unmerged_wal_detected:{wal.name}")
        conn = sqlite3.connect(_build_sqlite_frozen_uri(path), uri=True)
        try:
            conn.execute("PRAGMA query_only = ON;")
            conn.set_authorizer(_ro_authorizer)
            if not query:
                if not table:
                    tbls = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
                    if not tbls:
                        raise ValueError("sqlite_no_tables")
                    table = tbls[0]
                safe_t = table.replace('"', '""')
                query = f'SELECT * FROM "{safe_t}"'
            cur = conn.execute(query)
            cols = [str(d[0]) for d in (cur.description or [])]
            rows = [{c: ("" if v is None else str(v)) for c, v in zip(cols, tup)} for tup in cur.fetchall()]
            return {"columns": cols, "rows": rows, "encoding": "sqlite", "had_bom": False, "source": str(path)}
        finally:
            conn.close()

    text, enc, had_bom = decode_text_auto(path)
    lines = [ln for ln in text.splitlines() if ln.strip() != ""]
    if not lines:
        return {"columns": [], "rows": [], "encoding": enc, "had_bom": had_bom, "source": str(path)}
    delim = "\t" if (ext == ".tsv" or lines[0].count("\t") > lines[0].count(",")) else ","
    reader = csv.DictReader(lines, delimiter=delim)
    raw_cols = [str(c) for c in (reader.fieldnames or []) if c is not None]
    clean_cols = [repair_text_hygiene(c)[0] for c in raw_cols]
    col_map = dict(zip(raw_cols, clean_cols))
    rows = []
    for r in reader:
        out_r: Dict[str, str] = {}
        for rk, v in r.items():
            if rk is None:
                continue
            out_r[col_map[str(rk)]] = "" if v is None else str(v)
        rows.append(out_r)
    return {"columns": clean_cols, "rows": rows, "encoding": enc, "had_bom": had_bom, "source": str(path)}


def parse_decimal_token(num_str: str) -> Tuple[Optional[Decimal], int]:
    """Parse standard or typographic scientific notation into exact Decimal + significant digit count."""
    s = num_str.strip().replace("−", "-")
    m_typo = TYPO_SCI_RE.match(s)
    if m_typo:
        mant_str = m_typo.group(1)
        exp_raw = m_typo.group(2) if m_typo.group(2) is not None else m_typo.group(3).translate(SUPERSCRIPT_TO_ASCII)
        try:
            mant = Decimal(mant_str)
            exp = int(exp_raw)
            val = mant * (Decimal(10) ** exp)
            sig = _count_sig_digits(mant_str)
            return val, sig
        except (InvalidOperation, ValueError):
            return None, 0
    try:
        d = Decimal(s)
        if not d.is_finite():
            return None, 0
        mant_part = re.split(r"[eE]", s)[0]
        return d, _count_sig_digits(mant_part)
    except InvalidOperation:
        return None, 0


def _count_sig_digits(mant_str: str) -> int:
    s = mant_str.lstrip("+-")
    if "." in s:
        stripped = s.replace(".", "").lstrip("0")
        return max(1, len(stripped))
    stripped = s.lstrip("0")
    return max(1, len(stripped))


def _format_decimal_sig(val: Decimal, orig_decimal_places: Optional[int], orig_sig: int, scale_is_pow10: bool) -> str:
    """Format converted Decimal preserving trailing significant zeros cleanly."""
    if val == 0:
        if orig_decimal_places is not None and orig_decimal_places > 0:
            return f"0.{'0' * orig_decimal_places}"
        return "0"
    if scale_is_pow10 and orig_sig > 0:
        # Preserve exact significant figures on pure power-of-10 SI conversions
        tup = val.as_tuple()
        mag = len(tup.digits) + tup.exponent - 1
        target_exp = mag - orig_sig + 1
        if target_exp <= 0:
            q = Decimal(1).scaleb(target_exp)
            return format(val.quantize(q), "f")
        return format(val, "f")
    if orig_decimal_places is not None:
        q = Decimal(1).scaleb(-orig_decimal_places)
        return format(val.quantize(q), "f")
    s = format(val, "f")
    return s


def convert_decimal_unit(
    val: Decimal,
    src_unit: str,
    dst_unit: str,
    is_delta: bool = False,
    orig_sig: int = 3,
    orig_dp: Optional[int] = None,
) -> Tuple[Optional[Decimal], Optional[str], Optional[str]]:
    """Exact rational-verified Decimal SI conversion (affine K/°C offset NEVER applied when is_delta=True)."""
    if src_unit == dst_unit or not dst_unit:
        return val, _format_decimal_sig(val, orig_dp, orig_sig, True), None
    if src_unit not in UNIT_DEFS or dst_unit not in UNIT_DEFS:
        return None, None, f"unknown_unit:{src_unit}->{dst_unit}"
    dim_s, sc_s, off_s = UNIT_DEFS[src_unit]
    dim_d, sc_d, off_d = UNIT_DEFS[dst_unit]
    if dim_s != dim_d:
        return None, None, f"incompatible_unit_dimensions:{src_unit}({dim_s})->{dst_unit}({dim_d})"

    val_frac = Fraction(val)
    if is_delta:
        # For ± error widths or intervals difference, NEVER add affine temperature offset!
        out_frac = val_frac * sc_s / sc_d
        back_frac = out_frac * sc_d / sc_s
    else:
        canon = val_frac * sc_s + off_s
        out_frac = (canon - off_d) / sc_d
        back_frac = (out_frac * sc_d + off_d - off_s) / sc_s

    if back_frac != val_frac:
        return None, None, "rational_inverse_check_failed"

    out_dec = Decimal(out_frac.numerator) / Decimal(out_frac.denominator)
    ratio = sc_s / sc_d
    is_pow10 = (off_s == off_d == 0) and (ratio.numerator in (1, 10, 100, 1000, 10**4, 10**6, 10**9) and ratio.denominator in (1, 10, 100, 1000, 10**4, 10**6, 10**9))
    dp_hint = orig_dp if (dim_s == "temperature" and not is_delta) else orig_dp
    if dim_s == "temperature" and not is_delta:
        dp_hint = max(orig_dp or 0, 2)
    formatted = _format_decimal_sig(out_dec, dp_hint, orig_sig, is_pow10)
    return out_dec, formatted, None


def parse_five_state_measurement(
    raw_value: str,
    default_unit: str = "",
    target_unit: str = "",
    sentinel_codes: Optional[Sequence[str]] = None,
    allow_zero_as_missing: bool = False,
) -> Dict[str, Any]:
    """Classify a measurement into 5 states + handle intervals/±/censored bounds with true-zero protection."""
    cleaned, hy_fixes = repair_text_hygiene(raw_value)
    warnings: List[str] = []
    sentinels = {s.lower() for s in (sentinel_codes if sentinel_codes is not None else DEFAULT_SENTINELS)}

    # Guard against accidentally putting 0 or 0.0 into missing_codes
    zero_in_sentinels = any(tok in ("0", "0.0", "0.00") for tok in sentinels)
    if zero_in_sentinels and not allow_zero_as_missing:
        sentinels = {s for s in sentinels if s not in ("0", "0.0", "0.00")}
        warnings.append("true_zero_protected_against_missing_code")

    if cleaned == "":
        return {"state": "blank_missing", "value": "", "hygiene_fixes": hy_fixes, "warnings": warnings}

    low = cleaned.lower()
    if low in NON_DETECT_TOKENS:
        return {"state": "non_detect", "value": "", "raw_token": cleaned, "hygiene_fixes": hy_fixes, "warnings": warnings}

    if low in sentinels:
        return {"state": "invalid_sentinel", "value": "", "raw_token": cleaned, "hygiene_fixes": hy_fixes, "warnings": warnings}

    # 1. Censored limit (<LOD, <=0.05 mW, >ULOQ)
    m_cens = CENSORED_RE.match(cleaned)
    if m_cens:
        op, rest = m_cens.group(1), m_cens.group(2).strip()
        state_name = "censored_lt" if op in ("<", "<=", "≤") else "censored_gt"
        m_nu = NUM_AND_UNIT_RE.match(rest)
        bound_str = ""
        if m_nu:
            d_val, sig = parse_decimal_token(m_nu.group(1))
            src_u = m_nu.group(2) or default_unit
            dp = len(m_nu.group(1).split(".")[1]) if "." in m_nu.group(1) and "e" not in m_nu.group(1).lower() and "×" not in m_nu.group(1) else None
            if d_val is not None:
                _, fmt, err = convert_decimal_unit(d_val, src_u, target_unit or src_u, is_delta=False, orig_sig=sig, orig_dp=dp)
                if err:
                    warnings.append(f"unit_conflict_retained:{err}")
                    bound_str = format(d_val, "f")
                else:
                    bound_str = fmt or ""
        return {
            "state": state_name,
            "value": "",  # NEVER impute censored limit as point estimate!
            "bound": bound_str,
            "raw_token": cleaned,
            "hygiene_fixes": hy_fixes,
            "warnings": warnings,
        }

    # 2. Plus-minus value ± error (preserving both components; affine offset NEVER added to error!)
    m_pm = PM_RE.match(cleaned)
    if m_pm:
        left_part, right_part = m_pm.group(1).strip(), m_pm.group(2).strip()
        m_l = NUM_AND_UNIT_RE.match(left_part)
        m_r = NUM_AND_UNIT_RE.match(right_part)
        if m_l and m_r:
            dv, sig_v = parse_decimal_token(m_l.group(1))
            de, sig_e = parse_decimal_token(m_r.group(1))
            src_u = m_r.group(2) or m_l.group(2) or default_unit
            dst_u = target_unit or src_u
            dp_v = len(m_l.group(1).split(".")[1]) if "." in m_l.group(1) else None
            dp_e = len(m_r.group(1).split(".")[1]) if "." in m_r.group(1) else None
            if dv is not None and de is not None:
                _, fmt_v, err_v = convert_decimal_unit(dv, src_u, dst_u, is_delta=False, orig_sig=sig_v, orig_dp=dp_v)
                _, fmt_e, err_e = convert_decimal_unit(de, src_u, dst_u, is_delta=True, orig_sig=sig_e, orig_dp=dp_e)
                if err_v or err_e:
                    warnings.append(f"unit_conflict_retained:{err_v or err_e}")
                    return {"state": "unit_conflict", "value": cleaned, "hygiene_fixes": hy_fixes, "warnings": warnings}
                return {
                    "state": "valid_pm",
                    "value": fmt_v or "",
                    "err": fmt_e or "",
                    "unit": dst_u,
                    "hygiene_fixes": hy_fixes,
                    "warnings": warnings,
                }

    # 3. Interval (low-high) — NEVER collapse to midpoint!
    m_int = INTERVAL_RE.match(cleaned)
    if m_int and not cleaned.startswith("-"):
        d_lo, sig_lo = parse_decimal_token(m_int.group(1))
        d_hi, sig_hi = parse_decimal_token(m_int.group(2))
        src_u = m_int.group(3) or default_unit
        dst_u = target_unit or src_u
        dp_lo = len(m_int.group(1).split(".")[1]) if "." in m_int.group(1) else None
        dp_hi = len(m_int.group(2).split(".")[1]) if "." in m_int.group(2) else None
        if d_lo is not None and d_hi is not None:
            _, fmt_lo, err1 = convert_decimal_unit(d_lo, src_u, dst_u, is_delta=False, orig_sig=sig_lo, orig_dp=dp_lo)
            _, fmt_hi, err2 = convert_decimal_unit(d_hi, src_u, dst_u, is_delta=False, orig_sig=sig_hi, orig_dp=dp_hi)
            if err1 or err2:
                warnings.append(f"unit_conflict_retained:{err1 or err2}")
                return {"state": "unit_conflict", "value": cleaned, "hygiene_fixes": hy_fixes, "warnings": warnings}
            return {
                "state": "interval",
                "value": "",  # Never collapse interval to midpoint!
                "low": fmt_lo or "",
                "high": fmt_hi or "",
                "unit": dst_u,
                "hygiene_fixes": hy_fixes,
                "warnings": warnings,
            }

    # 4. Scalar measurement (including true zero 0 / 0.0 / 0 mW and typographic sci notation)
    m_nu = NUM_AND_UNIT_RE.match(cleaned)
    if m_nu:
        d_val, sig = parse_decimal_token(m_nu.group(1))
        src_u = m_nu.group(2) or default_unit
        dst_u = target_unit or src_u
        dp = len(m_nu.group(1).split(".")[1]) if "." in m_nu.group(1) and "e" not in m_nu.group(1).lower() and "×" not in m_nu.group(1) else None
        if d_val is not None:
            _, fmt, err = convert_decimal_unit(d_val, src_u, dst_u, is_delta=False, orig_sig=sig, orig_dp=dp)
            if err:
                warnings.append(f"unit_conflict_retained:{err}")
                return {"state": "unit_conflict", "value": cleaned, "hygiene_fixes": hy_fixes, "warnings": warnings}
            return {
                "state": "valid",
                "value": fmt or "0",
                "decimal": str(d_val),
                "unit": dst_u,
                "hygiene_fixes": hy_fixes,
                "warnings": warnings,
            }

    return {"state": "invalid_sentinel", "value": "", "raw_token": cleaned, "hygiene_fixes": hy_fixes, "warnings": warnings}


def normalize_date_value(raw: str) -> Tuple[str, str, Optional[str]]:
    """Normalize unambiguous dates to YYYY-MM-DD; preserve ambiguous MM/DD vs DD/MM verbatim."""
    cleaned, _ = repair_text_hygiene(raw)
    if not cleaned:
        return "", "blank_missing", None

    # ISO YYYY-MM-DD or YYYY/MM/DD or YYYY.MM.DD
    m_iso = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", cleaned)
    if m_iso:
        y, mo, da = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1 <= mo <= 12 and 1 <= da <= 31:
            return f"{y:04d}-{mo:02d}-{da:02d}", "valid_date", None

    # Named month: 04 Mar 2026 or Mar 4, 2026
    m_dmy_name = re.match(r"^(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})$", cleaned)
    if m_dmy_name and m_dmy_name.group(2).lower() in MONTH_NAMES:
        return f"{int(m_dmy_name.group(3)):04d}-{MONTH_NAMES[m_dmy_name.group(2).lower()]:02d}-{int(m_dmy_name.group(1)):02d}", "valid_date", None
    m_mdy_name = re.match(r"^([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})$", cleaned)
    if m_mdy_name and m_mdy_name.group(1).lower() in MONTH_NAMES:
        return f"{int(m_mdy_name.group(3)):04d}-{MONTH_NAMES[m_mdy_name.group(1).lower()]:02d}-{int(m_mdy_name.group(2)):02d}", "valid_date", None

    # Slash/dash numeric A/B/YYYY
    m_num = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$", cleaned)
    if m_num:
        a, b, y = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
        if a > 12 and 1 <= b <= 12:
            return f"{y:04d}-{b:02d}-{a:02d}", "valid_date", None
        if b > 12 and 1 <= a <= 12:
            return f"{y:04d}-{a:02d}-{b:02d}", "valid_date", None
        if 1 <= a <= 12 and 1 <= b <= 12 and a == b:
            return f"{y:04d}-{a:02d}-{b:02d}", "valid_date", None
        if 1 <= a <= 12 and 1 <= b <= 12 and a != b:
            return cleaned, "AMBIGUOUS_DATE", f"ambiguous_date_preserved:{cleaned}"

    return cleaned, "unparsed_date", f"unparsed_date_preserved:{cleaned}"


def profile_source_dataset(table: Dict[str, Any]) -> Dict[str, Any]:
    """Generate field profile summary and draft starter Spec (flagged review_required)."""
    cols = table["columns"]
    rows = table["rows"]
    col_profiles: List[Dict[str, Any]] = []
    id_candidates: List[str] = []
    date_candidates: List[str] = []

    for c in cols:
        vals = [r.get(c, "") for r in rows]
        non_empty = [v for v in vals if v.strip() != ""]
        max_len = max((len(v.strip()) for v in non_empty), default=0)
        has_leading_zero = any(re.fullmatch(r"0\d+", v.strip()) for v in non_empty)
        has_long_digits = any(re.fullmatch(r"\d{16,}", v.strip()) for v in non_empty)
        has_date_like = sum(1 for v in non_empty if re.search(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4}", v)) > max(0, len(non_empty) // 2)
        if has_leading_zero or has_long_digits or "id" in c.lower():
            id_candidates.append(c)
        elif has_date_like or "date" in c.lower():
            date_candidates.append(c)
        col_profiles.append(
            {
                "column": c,
                "non_empty": len(non_empty),
                "blank": len(vals) - len(non_empty),
                "unique": len(set(v.strip() for v in non_empty)),
                "max_len": max_len,
                "has_leading_zero_digits": has_leading_zero,
                "has_16plus_digit_id": has_long_digits,
                "sample_values": non_empty[:4],
            }
        )

    starter_spec = {
        "review_required": True,
        "source": {"path": Path(table["source"]).name},
        "key_cols": id_candidates[:1] or (cols[:1] if cols else []),
        "id_cols": id_candidates,
        "date_cols": date_candidates,
        "measurements": [],
        "dedup": {"strategy": "most_complete"},
        "allow_zero_as_missing": False,
    }
    return {
        "source": table["source"],
        "encoding": table["encoding"],
        "had_bom": table["had_bom"],
        "row_count": len(rows),
        "columns": col_profiles,
        "starter_spec": starter_spec,
    }

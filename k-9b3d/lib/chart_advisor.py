"""Data profiling chart advisor with dictionary precedence, rejection rationales, and Okabe-Ito luminance audit."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import math
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Okabe-Ito colorblind-safe palette ordered to maximize adjacent grayscale luminance contrast (min delta_L >= 0.16)
OKABE_ITO_PALETTE: List[Dict[str, str]] = [
    {"name": "blue", "hex": "#0072B2", "marker": "o", "linestyle": "-", "hatch": ""},
    {"name": "orange", "hex": "#E69F00", "marker": "s", "linestyle": "--", "hatch": "//"},
    {"name": "vermilion", "hex": "#D55E00", "marker": "D", "linestyle": "-.", "hatch": ".."},
    {"name": "sky_blue", "hex": "#56B4E9", "marker": "v", "linestyle": ":", "hatch": "xx"},
    {"name": "bluish_green", "hex": "#009E73", "marker": "^", "linestyle": "-", "hatch": "\\\\"},
    {"name": "yellow", "hex": "#F0E442", "marker": "X", "linestyle": "--", "hatch": "++"},
    {"name": "reddish_purple", "hex": "#CC79A7", "marker": "P", "linestyle": "-.", "hatch": "--"},
    {"name": "black", "hex": "#000000", "marker": "*", "linestyle": ":", "hatch": "oo"},
]

ALLOWED_PRAGMAS = {"table_info", "table_list", "database_list", "index_list", "foreign_key_list", "query_only"}
MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "."}
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?$")


def relative_luminance(hex_color: str) -> float:
    """Compute perceptual grayscale luminance L in [0, 1] for print/grayscale contrast verification."""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    return round(0.2126 * r + 0.7152 * g + 0.0722 * b, 4)


def audit_palette_grayscale_separation(palette: Sequence[Dict[str, str]], min_delta: float = 0.05) -> Dict[str, Any]:
    """Check adjacent grayscale luminance differences across the palette."""
    lums = [relative_luminance(c["hex"]) for c in palette]
    pairs = []
    min_obs = 1.0
    for i in range(len(palette) - 1):
        d = round(abs(lums[i] - lums[i + 1]), 4)
        min_obs = min(min_obs, d)
        pairs.append({"pair": f"{palette[i]['name']}-{palette[i+1]['name']}", "delta_l": d, "ok": d >= min_delta})
    return {"min_adjacent_delta_l": round(min_obs, 4), "min_threshold": min_delta, "passed": min_obs >= min_delta, "pairs": pairs}


def _decode_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _sqlite_ro_uri(db_path: Path) -> str:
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


def load_source_table(path: Path, table: Optional[str] = None, query: Optional[str] = None) -> Dict[str, Any]:
    """Load CSV/TSV or frozen read-only SQLite table."""
    ext = path.suffix.lower()
    if ext in (".sqlite", ".db", ".sqlite3"):
        wal = Path(str(path) + "-wal")
        if wal.is_file() and wal.stat().st_size > 0:
            raise ValueError(f"unmerged_wal_detected:{wal.name}")
        conn = sqlite3.connect(_sqlite_ro_uri(path), uri=True)
        try:
            conn.execute("PRAGMA query_only = ON;")
            conn.set_authorizer(_ro_authorizer)
            if not query:
                if not table:
                    tbls = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
                    if not tbls:
                        raise ValueError("sqlite_no_tables")
                    table = tbls[0]
                safe_t = table.replace('"', '""')
                query = f'SELECT * FROM "{safe_t}"'
            cur = conn.execute(query)
            cols = [str(d[0]) for d in (cur.description or [])]
            rows = [{c: ("" if v is None else str(v).strip()) for c, v in zip(cols, tup)} for tup in cur.fetchall()]
            return {"columns": cols, "rows": rows, "source": str(path)}
        finally:
            conn.close()

    text = _decode_text(path)
    lines = [ln for ln in text.splitlines() if ln.strip() != ""]
    if not lines:
        return {"columns": [], "rows": [], "source": str(path)}
    delim = "\t" if (ext == ".tsv" or lines[0].count("\t") > lines[0].count(",")) else ","
    reader = csv.DictReader(lines, delimiter=delim)
    cols = [str(c).strip() for c in (reader.fieldnames or []) if c is not None]
    rows = [{str(k).strip(): ("" if v is None else str(v).strip()) for k, v in r.items() if k is not None} for r in reader]
    return {"columns": cols, "rows": rows, "source": str(path)}


def load_data_dictionary(input_dir: Path, dict_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Load data dictionary (JSON or CSV) whose column type declarations ALWAYS override auto-inference."""
    candidates = [dict_path] if dict_path else [
        input_dir / "data_dictionary.json",
        input_dir / "dictionary.json",
        input_dir / "schema.json",
        input_dir / "data_dictionary.csv",
        input_dir / "dictionary.csv",
    ]
    for cand in candidates:
        if cand is None or not cand.is_file():
            continue
        if cand.suffix.lower() == ".json":
            raw = json.loads(_decode_text(cand))
            if isinstance(raw, dict) and isinstance(raw.get("columns"), (dict, list)):
                raw = raw["columns"]
            out: Dict[str, Dict[str, Any]] = {}
            if isinstance(raw, dict):
                for col, val in raw.items():
                    if isinstance(val, str):
                        out[str(col)] = {"type": val.lower()}
                    elif isinstance(val, dict):
                        out[str(col)] = {k: v for k, v in val.items()}
                        if "type" in out[str(col)]:
                            out[str(col)]["type"] = str(out[str(col)]["type"]).lower()
            elif isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and (item.get("column") or item.get("name")):
                        cn = str(item.get("column") or item.get("name"))
                        out[cn] = dict(item)
                        if "type" in out[cn]:
                            out[cn]["type"] = str(out[cn]["type"]).lower()
            return out
        if cand.suffix.lower() == ".csv":
            rows = list(csv.DictReader(_decode_text(cand).splitlines()))
            out = {}
            for r in rows:
                low = {str(k).strip().lower(): (v or "").strip() for k, v in r.items() if k}
                cn = low.get("column") or low.get("name") or low.get("field")
                tp = low.get("type") or low.get("role") or low.get("scale")
                if cn and tp:
                    out[cn] = {"type": tp.lower(), "unit": low.get("unit", ""), "description": low.get("description", "")}
            return out
    return {}


def parse_float_safe(v: Any) -> Optional[float]:
    if v is None:
        return None
    s = str(v).strip()
    if s.lower() in MISSING_TOKENS:
        return None
    try:
        f = float(s)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except ValueError:
        return None


def classify_columns(
    table: Dict[str, Any],
    data_dict: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Classify each column into continuous/nominal/ordinal/datetime/identifier (dictionary ALWAYS overrides)."""
    valid_types = {"continuous", "nominal", "ordinal", "datetime", "identifier"}
    rows = table["rows"]
    n_rows = len(rows)
    classified: List[Dict[str, Any]] = []

    for col in table["columns"]:
        vals = [str(r.get(col, "")).strip() for r in rows if str(r.get(col, "")).strip().lower() not in MISSING_TOKENS]
        uniq = sorted(set(vals))
        dict_entry = data_dict.get(col)
        if dict_entry and str(dict_entry.get("type", "")).lower() in valid_types:
            inferred_type = str(dict_entry["type"]).lower()
            source = "data_dictionary_override"
        else:
            source = "auto_inferred"
            cl = col.lower()
            num_vals = [parse_float_safe(v) for v in vals]
            n_num = sum(1 for x in num_vals if x is not None)
            n_iso = sum(1 for v in vals if ISO_DATE_RE.match(v))
            has_lead_zero = any(re.fullmatch(r"0\d+", v) for v in vals)
            if vals and n_iso >= max(1, int(0.8 * len(vals))):
                inferred_type = "datetime"
            elif has_lead_zero or cl == "id" or cl.endswith("_id") or (len(uniq) == n_rows and n_num < len(vals)):
                inferred_type = "identifier"
            elif vals and n_num >= max(1, int(0.85 * len(vals))):
                all_int = all(abs(x - round(x)) < 1e-9 for x in num_vals if x is not None)
                if all_int and 2 <= len(uniq) <= 5 and ("level" in cl or "tier" in cl or "grade" in cl or "stage" in cl):
                    inferred_type = "ordinal"
                else:
                    inferred_type = "continuous"
            elif any(k in cl for k in ("tier", "grade", "level", "stage", "rank")):
                inferred_type = "ordinal"
            else:
                inferred_type = "nominal"

        classified.append(
            {
                "column": col,
                "type": inferred_type,
                "classification_source": source,
                "n_valid": len(vals),
                "n_unique": len(uniq),
                "unit": (dict_entry or {}).get("unit", ""),
                "sample_values": uniq[:5],
            }
        )
    return classified


def advise_charts(table: Dict[str, Any], data_dict: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Recommend publication chart types with explicit written rejection rationales for alternatives."""
    cols = classify_columns(table, data_dict)
    by_type: Dict[str, List[Dict[str, Any]]] = {t: [] for t in ("continuous", "nominal", "ordinal", "datetime", "identifier")}
    for c in cols:
        by_type[c["type"]].append(c)

    recommendations: List[Dict[str, Any]] = []
    rejected_alternatives: List[Dict[str, str]] = []

    cont_cols = [c["column"] for c in by_type["continuous"]]
    nom_cols = [c["column"] for c in by_type["nominal"]]
    ord_cols = [c["column"] for c in by_type["ordinal"]]
    dt_cols = [c["column"] for c in by_type["datetime"]]

    # 1. Time-series (datetime + continuous)
    if dt_cols and cont_cols:
        recommendations.append(
            {
                "chart_type": "line",
                "x": dt_cols[0],
                "y": cont_cols[0],
                "reason": "Ordered ISO datetime axis with continuous optoelectronic response preserves temporal continuity and trend slope.",
            }
        )
        rejected_alternatives.append(
            {
                "rejected_chart": "grouped_bar",
                "context": f"{dt_cols[0]} vs {cont_cols[0]}",
                "reason": "Grouped bar charts break continuous temporal spacing, introduce visual clutter, and obscure rate-of-change trajectories.",
            }
        )

    # 2. Nominal/ordinal grouping vs continuous outcome
    grp_candidates = nom_cols + ord_cols
    if grp_candidates and cont_cols:
        gc = grp_candidates[0]
        g_meta = next(c for c in cols if c["column"] == gc)
        rec_chart = "box" if g_meta["n_unique"] <= 8 else "box"
        recommendations.append(
            {
                "chart_type": rec_chart,
                "group_col": gc,
                "value_col": cont_cols[0],
                "rotate_or_facet": g_meta["n_unique"] > 8,
                "reason": "Box/violin plots with overlaid observations show full distribution, spread, and outliers rather than hiding variance behind bar height.",
            }
        )
        rejected_alternatives.append(
            {
                "rejected_chart": "pie",
                "context": f"nominal/ordinal grouping ({gc})",
                "reason": "Pie charts are prohibited for unordered categorical comparisons because human angle perception is imprecise and cannot display continuous dispersion.",
            }
        )
        if gc in nom_cols:
            rejected_alternatives.append(
                {
                    "rejected_chart": "line",
                    "context": f"unordered nominal axis ({gc})",
                    "reason": "Connecting unordered nominal categories with lines implies a spurious continuous ordering between independent conditions.",
                }
            )

    # 3. Continuous vs continuous
    if len(cont_cols) >= 2:
        recommendations.append(
            {
                "chart_type": "scatter",
                "x": cont_cols[0],
                "y": cont_cols[1],
                "reason": "Scatter plot with OLS trendline and 95% CI band exposes bivariate linearity, leverage points, and residual spread.",
            }
        )
        rejected_alternatives.append(
            {
                "rejected_chart": "bar",
                "context": f"continuous pair ({cont_cols[0]} vs {cont_cols[1]})",
                "reason": "Bar charts cannot represent joint continuous x-y covariance or regression uncertainty bands.",
            }
        )

    # 4. Pre/Post paired columns detected
    pre_c = next((c for c in cont_cols if c.lower().endswith("_pre") or "before" in c.lower()), None)
    post_c = next((c for c in cont_cols if c.lower().endswith("_post") or "after" in c.lower()), None)
    if pre_c and post_c:
        recommendations.append(
            {
                "chart_type": "paired",
                "pre_col": pre_c,
                "post_col": post_c,
                "reason": "Paired slope trajectory lines directly show within-device changes before vs after treatment.",
            }
        )
        rejected_alternatives.append(
            {
                "rejected_chart": "unpaired_bar",
                "context": f"paired {pre_c} vs {post_c}",
                "reason": "Unpaired bars conceal individual device trajectories and underestimate paired consistency.",
            }
        )

    palette_audit = audit_palette_grayscale_separation(OKABE_ITO_PALETTE)
    return {
        "status": "completed",
        "source": table["source"],
        "row_count": len(table["rows"]),
        "columns": cols,
        "recommendations": recommendations,
        "rejected_alternatives": rejected_alternatives,
        "palette": OKABE_ITO_PALETTE,
        "palette_grayscale_audit": palette_audit,
    }

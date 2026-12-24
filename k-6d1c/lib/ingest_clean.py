"""Multi-encoding CSV/TSV & frozen read-only SQLite ingestion, mirror check, cleaning, join guard, AST derive."""

import sys

sys.dont_write_bytecode = True

import ast
import csv
import math
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "nil", ".", "-", "--"}
AMBIGUOUS_DATE_RE = re.compile(r"^\s*(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\s*$")

ALLOWED_PRAGMAS = {"table_info", "table_list", "database_list", "index_list", "foreign_key_list", "query_only"}
SAFE_AST_FUNCS: Dict[str, Callable[..., float]] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "log": math.log,
    "log10": math.log10,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "pow": pow,
}


def decode_text_auto(path: Path) -> Tuple[str, str]:
    """Decode text across UTF-8-SIG, UTF-8, UTF-16, and GB18030 without crashing."""
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    for enc in ("utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def load_delimited_table(path: Path, delimiter: Optional[str] = None) -> Dict[str, Any]:
    """Load CSV/TSV preserving leading-zero strings and exact true-zero tokens."""
    text, encoding = decode_text_auto(path)
    lines = [ln for ln in text.splitlines() if ln.strip() != ""]
    if not lines:
        return {"columns": [], "rows": [], "encoding": encoding, "delimiter": delimiter or ",", "source": str(path)}
    if delimiter is None:
        if path.suffix.lower() == ".tsv":
            delimiter = "\t"
        else:
            head = lines[0]
            delimiter = "\t" if head.count("\t") > head.count(",") else (";" if head.count(";") > head.count(",") and "," not in head else ",")
    reader = csv.DictReader(lines, delimiter=delimiter)
    cols = [str(c).strip() for c in (reader.fieldnames or []) if c is not None]
    rows: List[Dict[str, str]] = []
    for raw_row in reader:
        clean_row = {}
        for k, v in raw_row.items():
            if k is None:
                continue
            clean_row[str(k).strip()] = "" if v is None else str(v).strip()
        rows.append(clean_row)
    return {"columns": cols, "rows": rows, "encoding": encoding, "delimiter": delimiter, "source": str(path)}


def _build_sqlite_frozen_uri(db_path: Path) -> str:
    """Build SQLite mode=ro&immutable=1 URI via pure-Python percent escaping."""
    p = db_path.resolve().as_posix()
    escaped = p.replace("%", "%25").replace("?", "%3F").replace("#", "%23")
    if escaped.startswith("/"):
        return f"file:{escaped}?mode=ro&immutable=1"
    return f"file:///{escaped}?mode=ro&immutable=1"


def _ro_authorizer(action: int, arg1: Optional[str], arg2: Optional[str], db_name: Optional[str], trigger: Optional[str]) -> int:
    allowed_actions = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
    }
    if hasattr(sqlite3, "SQLITE_RECURSIVE"):
        allowed_actions.add(sqlite3.SQLITE_RECURSIVE)
    if action in allowed_actions:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        if (arg1 or "").lower() in ALLOWED_PRAGMAS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_DENY


def open_frozen_sqlite(db_path: Path) -> sqlite3.Connection:
    """Open SQLite strictly read-only & immutable; reject unmerged non-empty -wal files."""
    if not db_path.is_file():
        raise FileNotFoundError(f"missing_sqlite_file:{db_path}")
    wal_path = Path(str(db_path) + "-wal")
    if wal_path.is_file() and wal_path.stat().st_size > 0:
        raise ValueError(f"unmerged_wal_detected:{wal_path.name}")
    uri = _build_sqlite_frozen_uri(db_path)
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only = ON;")
    conn.set_authorizer(_ro_authorizer)
    return conn


def query_frozen_sqlite(db_path: Path, sql: str) -> Dict[str, Any]:
    """Execute read-only SELECT/WITH query on a frozen SQLite snapshot."""
    stripped = sql.strip()
    first_kw = re.match(r"^\s*([A-Za-z]+)", stripped)
    if not first_kw or first_kw.group(1).upper() not in ("SELECT", "WITH"):
        raise ValueError("sqlite_readonly_only_select_or_with_allowed")
    conn = open_frozen_sqlite(db_path)
    try:
        cur = conn.execute(stripped)
        cols = [d[0] for d in (cur.description or [])]
        rows: List[Dict[str, str]] = []
        for tup in cur.fetchall():
            rec: Dict[str, str] = {}
            for c, v in zip(cols, tup):
                rec[c] = "" if v is None else str(v).strip()
            rows.append(rec)
        return {"columns": cols, "rows": rows, "source": str(db_path), "query": stripped}
    finally:
        conn.close()


def inspect_sqlite_schema(db_path: Path) -> Dict[str, Any]:
    conn = open_frozen_sqlite(db_path)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        schema: Dict[str, List[str]] = {}
        counts: Dict[str, int] = {}
        for t in tables:
            safe_t = t.replace('"', '""')
            schema[t] = [r[1] for r in conn.execute(f'PRAGMA table_info("{safe_t}")').fetchall()]
            counts[t] = int(conn.execute(f'SELECT COUNT(*) FROM "{safe_t}"').fetchone()[0])
        return {"tables": tables, "schema": schema, "row_counts": counts}
    finally:
        conn.close()


def load_source(source_spec: Dict[str, Any], base_dir: Path) -> Dict[str, Any]:
    """Load a table from CSV/TSV or frozen SQLite snapshot."""
    kind = str(source_spec.get("kind", "")).lower()
    raw_path = str(source_spec.get("path", ""))
    p = Path(raw_path) if Path(raw_path).is_absolute() else (base_dir / raw_path)
    if not kind:
        kind = "sqlite" if p.suffix.lower() in (".sqlite", ".db", ".sqlite3") else "csv"
    if kind == "sqlite":
        sql = source_spec.get("query")
        if not sql:
            tbl = str(source_spec.get("table", "")).replace('"', '""')
            if not tbl:
                raise ValueError("sqlite_source_requires_table_or_query")
            sql = f'SELECT * FROM "{tbl}"'
        return query_frozen_sqlite(p, str(sql))
    return load_delimited_table(p, delimiter=source_spec.get("delimiter"))


def is_missing_value(val: Any) -> bool:
    """Strictly distinguish true numeric zero (0 / 0.0 / '0') from missing values."""
    if val is None:
        return True
    if isinstance(val, (int, float)):
        return math.isnan(val)
    s = str(val).strip()
    return s.lower() in MISSING_TOKENS


def parse_number(val: Any) -> Optional[float]:
    """Parse float preserving true zero 0.0; return None only for missing/non-numeric."""
    if is_missing_value(val):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "")
    try:
        num = float(s)
        return None if math.isnan(num) or math.isinf(num) else num
    except ValueError:
        return None


def reconcile_mirror_sources(
    primary_rows: Sequence[Dict[str, Any]],
    mirror_rows: Sequence[Dict[str, Any]],
    key_col: str,
    numeric_cols: Sequence[str] = (),
    tol: float = 1e-6,
) -> Dict[str, Any]:
    """Cross-check two mirror copies of a dataset WITHOUT concatenating or doubling n."""
    p_by_key = {str(r.get(key_col, "")).strip(): r for r in primary_rows if str(r.get(key_col, "")).strip()}
    m_by_key = {str(r.get(key_col, "")).strip(): r for r in mirror_rows if str(r.get(key_col, "")).strip()}
    p_keys = set(p_by_key.keys())
    m_keys = set(m_by_key.keys())
    only_primary = sorted(p_keys - m_keys)
    only_mirror = sorted(m_keys - p_keys)
    common = sorted(p_keys & m_keys)
    shared_cols = sorted(set(primary_rows[0].keys()) & set(mirror_rows[0].keys())) if (primary_rows and mirror_rows) else []
    num_set = set(numeric_cols)

    cell_diffs: List[Dict[str, Any]] = []
    for k in common:
        pr, mr = p_by_key[k], m_by_key[k]
        for col in shared_cols:
            if col == key_col:
                continue
            pv, mv = pr.get(col, ""), mr.get(col, "")
            if is_missing_value(pv) and is_missing_value(mv):
                continue
            if col in num_set:
                pn, mn = parse_number(pv), parse_number(mv)
                if pn is not None and mn is not None and abs(pn - mn) <= tol:
                    continue
            elif str(pv).strip() == str(mv).strip():
                continue
            cell_diffs.append({"key": k, "column": col, "primary": pv, "mirror": mv})

    identical = (len(only_primary) == 0 and len(only_mirror) == 0 and len(cell_diffs) == 0 and len(primary_rows) == len(mirror_rows))
    return {
        "primary_n": len(primary_rows),
        "mirror_n": len(mirror_rows),
        "common_keys": len(common),
        "only_in_primary": only_primary,
        "only_in_mirror": only_mirror,
        "cell_diff_count": len(cell_diffs),
        "cell_diffs_sample": cell_diffs[:20],
        "exact_match": identical,
    }


def safe_join_tables(
    left_rows: Sequence[Dict[str, Any]],
    right_rows: Sequence[Dict[str, Any]],
    join_keys: Sequence[str],
    how: str = "left",
    allow_many_to_many: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Join two tables with strict anti-many-to-many row inflation protection."""
    def _k(row: Dict[str, Any]) -> Tuple[str, ...]:
        return tuple(str(row.get(c, "")).strip() for c in join_keys)

    left_counts: Dict[Tuple[str, ...], int] = {}
    right_index: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    for r in left_rows:
        k = _k(r)
        left_counts[k] = left_counts.get(k, 0) + 1
    for r in right_rows:
        k = _k(r)
        right_index.setdefault(k, []).append(r)

    left_dup = any(c > 1 for c in left_counts.values())
    right_dup = any(len(v) > 1 for v in right_index.values())
    cardinality = f"{'m' if left_dup else '1'}:{'m' if right_dup else '1'}"

    joined: List[Dict[str, Any]] = []
    for lr in left_rows:
        k = _k(lr)
        matches = right_index.get(k)
        if not matches:
            if how == "left":
                joined.append(dict(lr))
            continue
        for rr in matches:
            merged = dict(lr)
            for col, val in rr.items():
                if col not in join_keys:
                    merged[col] = val
            joined.append(merged)

    if cardinality == "m:m" and len(joined) > max(len(left_rows), len(right_rows)) and not allow_many_to_many:
        raise ValueError(
            f"join_row_inflation:cardinality=m:m,left={len(left_rows)},right={len(right_rows)},joined={len(joined)}"
        )
    return joined, {"cardinality": cardinality, "left_n": len(left_rows), "right_n": len(right_rows), "joined_n": len(joined)}


def _eval_ast_node(node: ast.AST, env: Dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise KeyError(f"missing_var:{node.id}")
        return float(env[node.id])
    if isinstance(node, ast.UnaryOp):
        v = _eval_ast_node(node.operand, env)
        if isinstance(node.op, ast.UAdd):
            return +v
        if isinstance(node.op, ast.USub):
            return -v
        raise ValueError("unsupported_unary_op")
    if isinstance(node, ast.BinOp):
        lval = _eval_ast_node(node.left, env)
        rval = _eval_ast_node(node.right, env)
        if isinstance(node.op, ast.Add):
            return lval + rval
        if isinstance(node.op, ast.Sub):
            return lval - rval
        if isinstance(node.op, ast.Mult):
            return lval * rval
        if isinstance(node.op, ast.Div):
            if abs(rval) < 1e-15:
                raise ZeroDivisionError("division_by_zero")
            return lval / rval
        if isinstance(node.op, ast.Pow):
            return lval ** rval
        raise ValueError("unsupported_bin_op")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_AST_FUNCS or node.keywords:
            raise ValueError("disallowed_ast_call")
        fn = SAFE_AST_FUNCS[node.func.id]
        args = [_eval_ast_node(a, env) for a in node.args]
        return float(fn(*args))
    raise ValueError(f"disallowed_ast_node:{type(node).__name__}")


def validate_safe_expr(expr: str) -> ast.Expression:
    """Parse and statically validate derive expression AST against strict allowlist."""
    tree = ast.parse(expr, mode="eval")
    allowed_types = (
        ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Constant, ast.Call, ast.Load,
        ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.UAdd, ast.USub,
    )
    for node in ast.walk(tree):
        if not isinstance(node, allowed_types):
            raise ValueError(f"unsafe_derive_ast:{type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError(f"unsafe_dunder_name:{node.id}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_AST_FUNCS:
                raise ValueError("unsafe_derive_function")
    return tree


def apply_derivations(rows: List[Dict[str, Any]], derive_specs: Sequence[Dict[str, Any]]) -> None:
    """Apply AST-safe derived columns (ratio, diff, expr, bin) onto typed rows in place."""
    for spec in derive_specs:
        name = str(spec["name"])
        kind = str(spec.get("kind", "expr")).lower()
        if kind == "ratio":
            num_c, den_c = str(spec["numerator"]), str(spec["denominator"])
            scale = float(spec.get("scale", 1.0))
            for r in rows:
                a, b = parse_number(r.get(num_c)), parse_number(r.get(den_c))
                r[name] = (a / b) * scale if (a is not None and b is not None and abs(b) > 1e-15) else None
        elif kind == "diff":
            a_c, b_c = str(spec["a"]), str(spec["b"])
            for r in rows:
                a, b = parse_number(r.get(a_c)), parse_number(r.get(b_c))
                r[name] = (a - b) if (a is not None and b is not None) else None
        elif kind == "expr":
            tree = validate_safe_expr(str(spec["expr"]))
            for r in rows:
                env: Dict[str, float] = {}
                for k, v in r.items():
                    pv = parse_number(v)
                    if pv is not None:
                        env[k] = pv
                try:
                    val = _eval_ast_node(tree, env)
                    r[name] = None if (math.isnan(val) or math.isinf(val)) else val
                except (KeyError, ZeroDivisionError, ValueError):
                    r[name] = None
        elif kind == "bin":
            src_c = str(spec["source"])
            edges = [float(x) for x in spec["edges"]]
            labels = [str(x) for x in spec["labels"]]
            if len(labels) != len(edges) - 1:
                raise ValueError(f"invalid_bin_edges_labels:{name}")
            for r in rows:
                v = parse_number(r.get(src_c))
                if v is None:
                    r[name] = None
                    continue
                assigned = None
                for i in range(len(labels)):
                    lo, hi = edges[i], edges[i + 1]
                    if (v >= lo and v < hi) or (i == len(labels) - 1 and v >= lo and v <= hi):
                        assigned = labels[i]
                        break
                r[name] = assigned
        else:
            raise ValueError(f"unsupported_derive_kind:{kind}")


def clean_and_prepare_cohort(
    raw_rows: Sequence[Dict[str, Any]],
    study_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """Type-coerce preserving leading-zero IDs and true 0, track exclusion ledger, and run AST derives."""
    id_col = str(study_cfg.get("id_col", "device_id"))
    key_cols = [str(c) for c in (study_cfg.get("row_key_cols") or [id_col])]
    id_cols_set: Set[str] = set(study_cfg.get("id_cols") or [id_col]) | set(key_cols)
    numeric_cols: Set[str] = set(study_cfg.get("numeric_cols") or [])
    date_cols: Set[str] = set(study_cfg.get("date_cols") or [])
    required_cols: List[str] = [str(c) for c in (study_cfg.get("required_cols") or [])]
    dedup_key = bool(study_cfg.get("deduplicate_by_key", True))
    filters = study_cfg.get("filters") or []
    soft_bounds = study_cfg.get("soft_bounds") or {}
    derive_specs = study_cfg.get("derive") or []

    warnings: List[str] = []
    exclusions: List[Dict[str, Any]] = []
    ambiguous_dates_seen = False

    def _make_key(row: Dict[str, Any], idx: int) -> str:
        parts = [str(row.get(c, "")).strip() for c in key_cols]
        return "|".join(parts) if any(parts) else f"row_{idx + 1}"

    typed_rows: List[Dict[str, Any]] = []
    seen_keys: Set[str] = set()

    for idx, raw in enumerate(raw_rows):
        row: Dict[str, Any] = {}
        for col, val in raw.items():
            if col in id_cols_set:
                row[col] = "" if val is None else str(val).strip()
            elif col in numeric_cols:
                row[col] = parse_number(val)
            elif col in date_cols:
                s = "" if val is None else str(val).strip()
                m = AMBIGUOUS_DATE_RE.match(s)
                if m and int(m.group(1)) <= 12 and int(m.group(2)) <= 12 and int(m.group(1)) != int(m.group(2)):
                    ambiguous_dates_seen = True
                row[col] = s  # Preserve date string verbatim on ambiguity
            else:
                row[col] = None if is_missing_value(val) else str(val).strip()

        rkey = _make_key(row, idx)
        row["_row_key"] = rkey

        # Stage 1: Missing primary key
        if any(is_missing_value(row.get(c)) for c in key_cols):
            exclusions.append({"row_key": rkey, "stage": "key_validation", "reason": "missing_key", "detail": ",".join(key_cols)})
            continue

        # Stage 2: Duplicate key
        if dedup_key and rkey in seen_keys:
            exclusions.append({"row_key": rkey, "stage": "deduplication", "reason": "duplicate_key", "detail": rkey})
            continue
        seen_keys.add(rkey)

        # Stage 3: User inclusion/exclusion filters
        excluded_by_filter = False
        for flt in filters:
            col = str(flt["column"])
            op = str(flt.get("op", "in")).lower()
            target = flt.get("value")
            val = row.get(col)
            keep = True
            if op == "eq":
                keep = val == target
            elif op == "ne":
                keep = val != target
            elif op == "in":
                keep = val in (target if isinstance(target, list) else [target])
            elif op == "not_in":
                keep = val not in (target if isinstance(target, list) else [target])
            elif op == "gte":
                pv = parse_number(val)
                keep = pv is not None and pv >= float(target)
            elif op == "lte":
                pv = parse_number(val)
                keep = pv is not None and pv <= float(target)
            if not keep:
                exclusions.append(
                    {
                        "row_key": rkey,
                        "stage": "inclusion_filter",
                        "reason": str(flt.get("reason", f"filter_{col}_{op}")),
                        "detail": f"{col}={val}",
                    }
                )
                excluded_by_filter = True
                break
        if excluded_by_filter:
            continue

        # Stage 4: Required non-missing columns (note: numeric 0.0 is NOT missing!)
        missing_req = [c for c in required_cols if is_missing_value(row.get(c))]
        if missing_req:
            exclusions.append(
                {
                    "row_key": rkey,
                    "stage": "completeness",
                    "reason": "missing_required_field",
                    "detail": ",".join(missing_req),
                }
            )
            continue

        # Soft out-of-range check (non-blocking warning only, row stays in primary cohort!)
        for col, bounds in soft_bounds.items():
            pv = parse_number(row.get(col))
            if pv is None:
                continue
            lo = bounds.get("min")
            hi = bounds.get("max")
            if (lo is not None and pv < float(lo)) or (hi is not None and pv > float(hi)):
                warnings.append(f"soft_out_of_range:{rkey}:{col}={pv}")

        typed_rows.append(row)

    if ambiguous_dates_seen:
        warnings.append("ambiguous_date_preserved_verbatim")

    if derive_specs:
        apply_derivations(typed_rows, derive_specs)

    by_stage: Dict[str, int] = {}
    for ex in exclusions:
        k = f"{ex['stage']}:{ex['reason']}"
        by_stage[k] = by_stage.get(k, 0) + 1

    return {
        "rows": typed_rows,
        "cohort_flow": {
            "raw_n": len(raw_rows),
            "excluded_n": len(exclusions),
            "analytic_n": len(typed_rows),
            "consistent": (len(raw_rows) - len(exclusions)) == len(typed_rows),
            "excluded_by_reason": by_stage,
        },
        "exclusions": exclusions,
        "warnings": list(dict.fromkeys(warnings)),
    }

"""Multi-table CSV/TSV/JSON/SQLite ingestion, 4 independent raw quality ledgers, cleaned snapshot (never 0-fill missing), column_roles, and AST derive."""

import sys

sys.dont_write_bytecode = True

import ast
import csv
import json
import math
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "nil", ".", "-", "--"}
ALLOWED_PRAGMAS = {"table_info", "table_list", "database_list", "index_list", "foreign_key_list", "query_only"}
EXPLICIT_CATEGORICAL_ROLES = {
    "categorical", "categorical_coded", "group", "nominal", "ordinal", "low_cardinality_integer_group",
}
STRICT_BLOCKED_ROLES = EXPLICIT_CATEGORICAL_ROLES | {"identifier"}
OBVIOUS_CATEGORY_CODE_TOKENS = {
    "class", "group", "category", "cat", "cluster", "code", "label", "type", "species", "cultivar",
}
SAFE_AST_FUNCS: Dict[str, Callable[..., float]] = {
    "abs": abs, "min": min, "max": max, "round": round,
    "log": math.log, "log10": math.log10, "sqrt": math.sqrt, "exp": math.exp, "pow": pow,
}


def is_obvious_category_code_name(col_name: str) -> bool:
    """Return True only when the column name explicitly signals a categorical code (class/group/code/species/etc.)."""
    tokens = [t for t in re.split(r"[^a-z0-9]+", str(col_name).strip().lower()) if t]
    return any(tok in OBVIOUS_CATEGORY_CODE_TOKENS for tok in tokens)


def decode_text_auto(path: Path) -> Tuple[str, str]:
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


def open_frozen_sqlite(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise FileNotFoundError(f"missing_sqlite_file:{db_path}")
    wal = Path(str(db_path) + "-wal")
    if wal.is_file() and wal.stat().st_size > 0:
        raise ValueError(f"unmerged_wal_detected:{wal.name}")
    conn = sqlite3.connect(_sqlite_ro_uri(db_path), uri=True)
    conn.execute("PRAGMA query_only = ON;")
    conn.set_authorizer(_ro_authorizer)
    return conn


def query_frozen_sqlite(db_path: Path, sql: str) -> Dict[str, Any]:
    s = sql.strip()
    m = re.match(r"^\s*([A-Za-z]+)", s)
    kw = m.group(1).upper() if m else ""
    if kw not in ("SELECT", "WITH", "PRAGMA"):
        raise ValueError("sqlite_readonly_only_select_with_or_whitelisted_pragma_allowed")
    if kw == "PRAGMA":
        pm = re.match(r"^\s*PRAGMA\s+([A-Za-z_][A-Za-z0-9_]*)", s, re.IGNORECASE)
        if not pm or pm.group(1).lower() not in ALLOWED_PRAGMAS:
            raise ValueError("sqlite_pragma_not_in_whitelist")
    conn = open_frozen_sqlite(db_path)
    try:
        cur = conn.execute(s)
        cols = [str(d[0]) for d in (cur.description or [])]
        rows = [{c: ("" if v is None else str(v).strip()) for c, v in zip(cols, tup)} for tup in cur.fetchall()]
        return {"columns": cols, "rows": rows, "source": str(db_path), "query": s}
    finally:
        conn.close()


def load_table_any(path: Path, table: Optional[str] = None, query: Optional[str] = None) -> Dict[str, Any]:
    """Load CSV, TSV, JSON (list of dicts), or frozen read-only SQLite table/query."""
    ext = path.suffix.lower()
    if ext in (".sqlite", ".db", ".sqlite3"):
        if query:
            return query_frozen_sqlite(path, query)
        conn = open_frozen_sqlite(path)
        try:
            if not table:
                tbls = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
                if not tbls:
                    raise ValueError("sqlite_no_tables")
                table = tbls[0]
            safe_t = table.replace('"', '""')
            cur = conn.execute(f'SELECT * FROM "{safe_t}"')
            cols = [str(d[0]) for d in (cur.description or [])]
            rows = [{c: ("" if v is None else str(v).strip()) for c, v in zip(cols, tup)} for tup in cur.fetchall()]
            return {"columns": cols, "rows": rows, "source": str(path), "table": table}
        finally:
            conn.close()

    if ext == ".json":
        text, _ = decode_text_auto(path)
        data = json.loads(text)
        if isinstance(data, dict):
            for k in ("rows", "data", "records"):
                if isinstance(data.get(k), list):
                    data = data[k]
                    break
        if not isinstance(data, list) or (data and not isinstance(data[0], dict)):
            raise ValueError(f"unsupported_json_table:{path.name}")
        cols: List[str] = []
        rows: List[Dict[str, str]] = []
        for item in data:
            for k in item.keys():
                if str(k) not in cols:
                    cols.append(str(k))
            rows.append({str(k): ("" if v is None else str(v).strip()) for k, v in item.items()})
        return {"columns": cols, "rows": rows, "source": str(path)}

    text, enc = decode_text_auto(path)
    lines = [ln for ln in text.splitlines() if ln.strip() != ""]
    if not lines:
        return {"columns": [], "rows": [], "encoding": enc, "source": str(path)}
    delim = "\t" if (ext == ".tsv" or lines[0].count("\t") > lines[0].count(",")) else ","
    reader = csv.DictReader(lines, delimiter=delim)
    cols = [str(c).strip() for c in (reader.fieldnames or []) if c is not None]
    rows = [{str(k).strip(): ("" if v is None else str(v).strip()) for k, v in r.items() if k is not None} for r in reader]
    return {"columns": cols, "rows": rows, "encoding": enc, "source": str(path)}


def discover_all_tables(input_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Discover all CSV/TSV/JSON data tables and SQLite tables under read-only /input."""
    tables: Dict[str, Dict[str, Any]] = {}
    skip_json = {"case.json", "plan.json", "spec.json", "config.json", "style.json"}
    if not input_dir.is_dir():
        return tables
    for f in sorted(p for p in input_dir.rglob("*") if p.is_file()):
        ext = f.suffix.lower()
        rel = f.relative_to(input_dir).as_posix()
        if ext in (".csv", ".tsv"):
            tables[rel] = load_table_any(f)
        elif ext == ".json" and f.name.lower() not in skip_json:
            try:
                tables[rel] = load_table_any(f)
            except Exception:
                continue
        elif ext in (".sqlite", ".db", ".sqlite3"):
            conn = open_frozen_sqlite(f)
            try:
                t_names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
            finally:
                conn.close()
            for tn in t_names:
                tables[f"{rel}::{tn}"] = load_table_any(f, table=tn)
    return tables


def is_missing(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, (int, float)):
        return math.isnan(val)
    return str(val).strip().lower() in MISSING_TOKENS


def parse_float(val: Any) -> Optional[float]:
    if is_missing(val):
        return None
    if isinstance(val, (int, float)):
        return None if (math.isnan(val) or math.isinf(val)) else float(val)
    s = str(val).strip().replace(",", "")
    try:
        v = float(s)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        return None


def _quantile(s_vals: Sequence[float], q: float) -> float:
    n = len(s_vals)
    if n == 0:
        return float("nan")
    if n == 1:
        return s_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    return s_vals[lo] * (1.0 - (pos - lo)) + s_vals[hi] * (pos - lo)


def audit_raw_table_quality(
    table_name: str,
    columns: Sequence[str],
    rows: Sequence[Dict[str, str]],
    explicit_roles: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Audit raw columns BEFORE derive: 4 independent quality ledgers + row_quality.csv + cleaned.csv (missing left blank, never 0-filled)."""
    missing_ledger: List[Dict[str, Any]] = []
    invalid_num_ledger: List[Dict[str, Any]] = []
    exact_dup_ledger: List[Dict[str, Any]] = []
    outlier_ledger: List[Dict[str, Any]] = []
    low_card_int_cols: List[Dict[str, Any]] = []
    strict_categorical_cols: List[str] = []
    advisory_low_card_int_cols: List[str] = []
    col_roles: Dict[str, str] = {}
    exp_roles = {str(k): str(v).strip().lower() for k, v in (explicit_roles or {}).items()}

    n_rows = len(rows)
    row_missing_cols: List[List[str]] = [[] for _ in range(n_rows)]
    row_invalid_cols: List[List[str]] = [[] for _ in range(n_rows)]
    row_tukey_cols: List[List[str]] = [[] for _ in range(n_rows)]
    row_modz_cols: List[List[str]] = [[] for _ in range(n_rows)]
    cleaned_rows: List[Dict[str, str]] = [dict(r) for r in rows]

    for col in columns:
        vals = [r.get(col, "") for r in rows]
        miss_rows: List[int] = []
        non_miss: List[Tuple[int, str]] = []
        for idx, v in enumerate(vals):
            if is_missing(v):
                miss_rows.append(idx + 1)
                row_missing_cols[idx].append(col)
                cleaned_rows[idx][col] = ""  # strictly leave missing blank, NEVER fill with 0!
            else:
                non_miss.append((idx + 1, v))
        if miss_rows:
            missing_ledger.append({
                "table": table_name, "column": col, "missing_count": len(miss_rows),
                "total_rows": n_rows, "missing_pct": round(100.0 * len(miss_rows) / max(n_rows, 1), 2),
                "sample_rows": ",".join(str(x) for x in miss_rows[:10]),
            })

        parsed_nums: List[Tuple[int, float]] = []
        non_num_items: List[Tuple[int, str]] = []
        for ridx, raw_v in non_miss:
            fv = parse_float(raw_v)
            if fv is not None:
                parsed_nums.append((ridx, fv))
            else:
                non_num_items.append((ridx, raw_v))

        forced_role = exp_roles.get(col)
        is_numeric_col = len(non_miss) > 0 and (len(parsed_nums) / len(non_miss)) >= 0.70
        has_leading_zero = any(re.fullmatch(r"0\d+", v) for _, v in non_miss)
        col_low = col.lower()
        looks_id = has_leading_zero or col_low.endswith("_id") or col_low == "id"

        if forced_role in EXPLICIT_CATEGORICAL_ROLES:
            is_int_code = bool(parsed_nums) and all(abs(v - round(v)) < 1e-9 for _, v in parsed_nums)
            col_roles[col] = "low_cardinality_integer_group" if is_int_code else "categorical"
            strict_categorical_cols.append(col)
            if is_int_code:
                uniq_vals = sorted(set(int(round(v)) for _, v in parsed_nums))
                low_card_int_cols.append({
                    "table": table_name, "column": col, "unique_values": uniq_vals,
                    "n_non_missing": len(parsed_nums), "strict_block": True,
                    "advisory": "explicit_categorical_group_role",
                })
            continue
        if forced_role == "identifier":
            col_roles[col] = "identifier"
            strict_categorical_cols.append(col)
            continue

        if (forced_role == "continuous") or (is_numeric_col and not looks_id):
            for ridx, bad_s in non_num_items:
                invalid_num_ledger.append({"table": table_name, "column": col, "row": ridx, "raw_value": bad_s})
                row_invalid_cols[ridx - 1].append(f"{col}={bad_s}")
                cleaned_rows[ridx - 1][col] = ""  # invalid numeric string -> blank (never 0)

            nums = [v for _, v in parsed_nums]
            all_int = bool(nums) and all(abs(v - round(v)) < 1e-9 for v in nums)
            uniq_vals = sorted(set(nums))
            is_low_int = all_int and 2 <= len(uniq_vals) <= 6 and len(nums) >= max(6, len(uniq_vals) * 2)
            if forced_role != "continuous" and is_low_int and is_obvious_category_code_name(col):
                col_roles[col] = "low_cardinality_integer_group"
                strict_categorical_cols.append(col)
                low_card_int_cols.append({
                    "table": table_name, "column": col,
                    "unique_values": [int(round(u)) for u in uniq_vals],
                    "n_non_missing": len(nums), "strict_block": True,
                    "advisory": "treat_as_categorical_group_not_continuous_predictor",
                })
            else:
                col_roles[col] = "continuous"
                if is_low_int:
                    advisory_low_card_int_cols.append(col)
                    low_card_int_cols.append({
                        "table": table_name, "column": col,
                        "unique_values": [int(round(u)) for u in uniq_vals],
                        "n_non_missing": len(nums), "strict_block": False,
                        "advisory": "low_cardinality_integer_predictor_advisory",
                    })
                if len(nums) >= 4:
                    s_nums = sorted(nums)
                    q1, med, q3 = _quantile(s_nums, 0.25), _quantile(s_nums, 0.5), _quantile(s_nums, 0.75)
                    iqr = q3 - q1
                    lo_f, hi_f = q1 - 1.5 * iqr, q3 + 1.5 * iqr
                    abs_devs = sorted(abs(v - med) for v in nums)
                    mad = _quantile(abs_devs, 0.5)
                    for ridx, v in parsed_nums:
                        tukey_flag = (iqr > 0) and (v < lo_f or v > hi_f)
                        mod_z = (0.6745 * (v - med) / mad) if mad > 1e-12 else 0.0
                        mz_flag = abs(mod_z) > 3.5
                        if tukey_flag:
                            row_tukey_cols[ridx - 1].append(col)
                        if mz_flag:
                            row_modz_cols[ridx - 1].append(col)
                        if tukey_flag or mz_flag:
                            outlier_ledger.append({
                                "table": table_name, "column": col, "row": ridx, "value": round(v, 6),
                                "tukey_iqr": tukey_flag, "modified_z": round(mod_z, 4), "modified_z_flag": mz_flag,
                            })
        elif looks_id:
            col_roles[col] = "identifier"
        else:
            col_roles[col] = "categorical"

    # 3. Exact duplicate groups across ALL raw columns (retained by default!)
    row_groups: Dict[Tuple[str, ...], List[int]] = {}
    for i, r in enumerate(rows):
        sig = tuple(str(r.get(c, "")) for c in columns)
        row_groups.setdefault(sig, []).append(i + 1)
    row_dup_gid: Dict[int, str] = {}
    dup_group_id = 0
    for sig, idxs in row_groups.items():
        if len(idxs) > 1:
            dup_group_id += 1
            gid = f"DUP-{dup_group_id:03d}"
            for ridx in idxs:
                row_dup_gid[ridx] = gid
            exact_dup_ledger.append({
                "table": table_name, "dup_group_id": gid, "count": len(idxs),
                "rows": ",".join(str(x) for x in idxs), "sample_first_col": sig[0] if sig else "",
            })

    row_quality_rows: List[Dict[str, Any]] = []
    for idx in range(n_rows):
        rnum = idx + 1
        gid = row_dup_gid.get(rnum, "")
        out_cols = sorted(set(row_tukey_cols[idx] + row_modz_cols[idx]))
        row_quality_rows.append({
            "table": table_name,
            "row_index": rnum,
            "has_missing": bool(row_missing_cols[idx]),
            "missing_cols": ";".join(row_missing_cols[idx]),
            "has_invalid_numeric": bool(row_invalid_cols[idx]),
            "invalid_numeric_cols": ";".join(row_invalid_cols[idx]),
            "is_exact_duplicate": bool(gid),
            "dup_group_id": gid,
            "is_tukey_outlier": bool(row_tukey_cols[idx]),
            "is_modified_z_outlier": bool(row_modz_cols[idx]),
            "outlier_cols": ";".join(out_cols),
        })

    # Build deduplicated_rows strictly from cleaned_rows (missing/invalid already blanked)
    seen_sigs: Set[Tuple[str, ...]] = set()
    dedup_rows: List[Dict[str, str]] = []
    for r in cleaned_rows:
        sig = tuple(str(r.get(c, "")) for c in columns)
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            dedup_rows.append(dict(r))

    return {
        "table": table_name,
        "raw_n": n_rows,
        "exact_duplicate_group_count": len(exact_dup_ledger),
        "exact_duplicate_extra_rows": n_rows - len(dedup_rows),
        "cleaned_rows": cleaned_rows,
        "deduplicated_rows": dedup_rows,
        "row_quality_rows": row_quality_rows,
        "column_roles": col_roles,
        "low_cardinality_integer_cols": low_card_int_cols,
        "strict_categorical_cols": sorted(set(strict_categorical_cols)),
        "advisory_low_card_int_cols": sorted(set(advisory_low_card_int_cols)),
        "ledgers": {
            "missing": missing_ledger,
            "invalid_numeric": invalid_num_ledger,
            "exact_duplicates": exact_dup_ledger,
            "outliers": outlier_ledger,
        },
    }


def write_inspect_digest_and_starter(
    work_dir: Path,
    case_id: Optional[str],
    tables: Dict[str, Dict[str, Any]],
    summary: Dict[str, Any],
) -> Dict[str, Any]:
    """Write human-readable /app/work/inspect_digest.md and prefilled /app/work/plan.starter.json."""
    work_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# 统计输入画像摘要 (`{case_id or 'pv-stat-audit'}`)",
        "",
        f"共发现 **{len(summary)}** 张数据表。",
        "",
        "| 表名 | 行数 | 连续列 | 分类/整数编码分组列 | 精确重复组 |",
        "| --- | --- | --- | --- | --- |",
    ]
    starter_sources: Dict[str, Any] = {}
    starter_roles: Dict[str, str] = {}
    starter_tests: List[Dict[str, Any]] = []

    for tname, sinfo in summary.items():
        roles = sinfo["column_roles"]
        conts = [c for c, rl in roles.items() if rl == "continuous"]
        grps = [c for c, rl in roles.items() if rl in ("categorical", "low_cardinality_integer_group")]
        lines.append(f"| `{tname}` | {sinfo['raw_n']} | {', '.join(conts[:5]) or '-'} | {', '.join(grps[:5]) or '-'} | {sinfo['exact_duplicate_groups']} |")
        src_path = tname.split("::")[0]
        src_cfg: Dict[str, Any] = {"path": src_path}
        if "::" in tname:
            src_cfg["table"] = tname.split("::", 1)[1]
        alias = re.sub(r"[^A-Za-z0-9_]+", "_", Path(tname.replace("::", "_")).stem).strip("_") or "tbl"
        if alias in starter_sources:
            alias = f"{alias}_{len(starter_sources) + 1}"
        starter_sources[alias] = src_cfg
        for lc in sinfo.get("low_cardinality_integer_cols", []):
            if lc.get("strict_block", True):
                starter_roles[lc["column"]] = "categorical"
        if conts:
            starter_tests.append({"id": f"desc_{alias}_{conts[0]}", "table": alias, "method": "describe", "value_col": conts[0], "group_col": grps[0] if grps else None})
        if conts and grps:
            starter_tests.append({"id": f"auto_{alias}_{conts[0]}_by_{grps[0]}", "table": alias, "method": "auto", "value_col": conts[0], "group_col": grps[0]})

    lines.extend(["", "> 注意：严禁使用记忆中的公开数据集数值替代原表计算，请始终以脚本对 `/input` 实算输出为准。", ""])
    (work_dir / "inspect_digest.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    starter = {"sources": starter_sources, "column_roles": starter_roles, "derive": [], "tests": starter_tests}
    (work_dir / "plan.starter.json").write_text(json.dumps(starter, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return starter


def _eval_ast(node: ast.AST, env: Dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise KeyError(node.id)
        return float(env[node.id])
    if isinstance(node, ast.UnaryOp):
        v = _eval_ast(node.operand, env)
        if isinstance(node.op, ast.UAdd):
            return +v
        if isinstance(node.op, ast.USub):
            return -v
        raise ValueError("unsupported_unary")
    if isinstance(node, ast.BinOp):
        a, b = _eval_ast(node.left, env), _eval_ast(node.right, env)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.Div):
            if abs(b) < 1e-15:
                raise ZeroDivisionError()
            return a / b
        if isinstance(node.op, ast.Pow):
            return a ** b
        raise ValueError("unsupported_binop")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_AST_FUNCS or node.keywords:
            raise ValueError("unsafe_call")
        return float(SAFE_AST_FUNCS[node.func.id](*[_eval_ast(a, env) for a in node.args]))
    raise ValueError(f"unsafe_ast:{type(node).__name__}")


def apply_ast_derivations(rows: List[Dict[str, Any]], derives: Sequence[Dict[str, Any]]) -> None:
    """Validate and apply AST-safe derived columns (expr, ratio, and bin/threshold) after raw quality auditing."""
    allowed = (
        ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Constant, ast.Call, ast.Load,
        ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.UAdd, ast.USub,
    )
    for spec in derives:
        name = str(spec["name"])
        dtype = str(spec.get("type") or "").strip().lower()
        if not dtype:
            if "bins" in spec or "threshold" in spec:
                dtype = "bin"
            elif ("numerator" in spec or "num" in spec) and ("denominator" in spec or "den" in spec):
                dtype = "ratio"
            else:
                dtype = "expr"

        if dtype == "bin":
            src_col = str(spec.get("source") or spec.get("column") or spec.get("col") or spec.get("source_col") or "")
            if not src_col:
                raise ValueError(f"bin_derive_missing_source:{name}")
            if "bins" in spec and isinstance(spec["bins"], list) and len(spec["bins"]) >= 2:
                edges = [float(x) for x in spec["bins"]]
                labels_raw = spec.get("labels")
                labels = [str(x) for x in labels_raw] if isinstance(labels_raw, list) else [f"bin_{i + 1}" for i in range(len(edges) - 1)]
                if len(labels) != len(edges) - 1:
                    raise ValueError(f"bin_labels_length_mismatch:{name}")
                right_closed = bool(spec.get("right", True))
                for r in rows:
                    fv = parse_float(r.get(src_col))
                    if fv is None:
                        r[name] = ""
                        continue
                    assigned = ""
                    for i in range(len(edges) - 1):
                        lo, hi = edges[i], edges[i + 1]
                        if right_closed:
                            in_bin = (lo <= fv <= hi) if i == 0 else (lo < fv <= hi)
                        else:
                            in_bin = (lo <= fv <= hi) if i == len(edges) - 2 else (lo <= fv < hi)
                        if in_bin:
                            assigned = labels[i]
                            break
                    r[name] = assigned
            elif "threshold" in spec:
                thr = float(spec["threshold"])
                labels_raw = spec.get("labels")
                labels = [str(x) for x in labels_raw] if (isinstance(labels_raw, list) and len(labels_raw) == 2) else [f"<= {thr}", f"> {thr}"]
                strict_lt = bool(spec.get("strict_lt", False))
                for r in rows:
                    fv = parse_float(r.get(src_col))
                    if fv is None:
                        r[name] = ""
                    elif (fv < thr) if strict_lt else (fv <= thr):
                        r[name] = labels[0]
                    else:
                        r[name] = labels[1]
            else:
                raise ValueError(f"bin_derive_missing_bins_or_threshold:{name}")
            continue

        if dtype == "ratio" and not spec.get("expr"):
            num_c = str(spec.get("numerator") or spec.get("num") or spec.get("a") or "")
            den_c = str(spec.get("denominator") or spec.get("den") or spec.get("b") or "")
            if not num_c or not den_c:
                raise ValueError(f"ratio_derive_missing_columns:{name}")
            for r in rows:
                nv, dv = parse_float(r.get(num_c)), parse_float(r.get(den_c))
                if nv is None or dv is None or abs(dv) < 1e-15:
                    r[name] = ""
                else:
                    val = nv / dv
                    r[name] = "" if (math.isnan(val) or math.isinf(val)) else str(round(val, 8))
            continue

        expr = str(spec["expr"])
        tree = ast.parse(expr, mode="eval")
        for n in ast.walk(tree):
            if not isinstance(n, allowed):
                raise ValueError(f"unsafe_derive_ast:{type(n).__name__}")
            if isinstance(n, ast.Name) and n.id.startswith("__"):
                raise ValueError(f"unsafe_dunder:{n.id}")
            if isinstance(n, ast.Call) and (not isinstance(n.func, ast.Name) or n.func.id not in SAFE_AST_FUNCS):
                raise ValueError("unsafe_derive_func")
        for r in rows:
            env = {k: fv for k, v in r.items() if (fv := parse_float(v)) is not None}
            try:
                val = _eval_ast(tree, env)
                r[name] = "" if (math.isnan(val) or math.isinf(val)) else str(round(val, 8))
            except (KeyError, ZeroDivisionError, ValueError):
                r[name] = ""


def _eval_filter_ast(node: ast.AST, row: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_filter_ast(node.body, row)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [_eval_filter_ast(el, row) for el in node.elts]
    if isinstance(node, ast.Name):
        raw = row.get(node.id, "")
        fv = parse_float(raw)
        return fv if fv is not None else str(raw).strip()
    if isinstance(node, ast.UnaryOp):
        v = _eval_filter_ast(node.operand, row)
        if isinstance(node.op, ast.Not):
            return not bool(v)
        if isinstance(node.op, ast.USub) and isinstance(v, (int, float)):
            return -v
        if isinstance(node.op, ast.UAdd) and isinstance(v, (int, float)):
            return +v
        raise ValueError("unsafe_filter_unary")
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(bool(_eval_filter_ast(v, row)) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(bool(_eval_filter_ast(v, row)) for v in node.values)
        raise ValueError("unsafe_filter_boolop")
    if isinstance(node, ast.Compare):
        left = _eval_filter_ast(node.left, row)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval_filter_ast(comp, row)
            if isinstance(op, ast.Eq):
                ok = (left == right) if type(left) is type(right) else (str(left) == str(right))
            elif isinstance(op, ast.NotEq):
                ok = (left != right) if type(left) is type(right) else (str(left) != str(right))
            elif isinstance(op, ast.In):
                ok = left in right or str(left) in [str(x) for x in right]
            elif isinstance(op, ast.NotIn):
                ok = left not in right and str(left) not in [str(x) for x in right]
            elif isinstance(left, (int, float)) and isinstance(right, (int, float)):
                if isinstance(op, ast.Lt):
                    ok = left < right
                elif isinstance(op, ast.LtE):
                    ok = left <= right
                elif isinstance(op, ast.Gt):
                    ok = left > right
                elif isinstance(op, ast.GtE):
                    ok = left >= right
                else:
                    raise ValueError("unsafe_filter_cmp")
            else:
                ok = False
            if not ok:
                return False
            left = right
        return True
    raise ValueError(f"unsafe_filter_ast:{type(node).__name__}")


def _row_matches_dict_filter(row: Dict[str, Any], flt: Dict[str, Any]) -> bool:
    if "col" in flt and "op" in flt:
        col, op, target = str(flt["col"]), str(flt["op"]).strip().lower(), flt.get("value")
        raw = row.get(col, "")
        fv = parse_float(raw)
        tfv = parse_float(target) if not isinstance(target, (list, tuple, set)) else None
        if op in ("==", "eq"):
            return (fv == tfv) if (fv is not None and tfv is not None) else (str(raw).strip() == str(target).strip())
        if op in ("!=", "ne"):
            return (fv != tfv) if (fv is not None and tfv is not None) else (str(raw).strip() != str(target).strip())
        if op == "in" and isinstance(target, (list, tuple, set)):
            return str(raw).strip() in [str(x).strip() for x in target] or (fv is not None and fv in [parse_float(x) for x in target])
        if op == "not_in" and isinstance(target, (list, tuple, set)):
            return str(raw).strip() not in [str(x).strip() for x in target]
        if fv is None or tfv is None:
            return False
        if op in (">", "gt"):
            return fv > tfv
        if op in (">=", "gte"):
            return fv >= tfv
        if op in ("<", "lt"):
            return fv < tfv
        if op in ("<=", "lte"):
            return fv <= tfv
        raise ValueError(f"unsupported_filter_op:{op}")

    for col, cond in flt.items():
        raw = row.get(str(col), "")
        fv = parse_float(raw)
        if isinstance(cond, (list, tuple, set)):
            if str(raw).strip() not in [str(x).strip() for x in cond] and not (fv is not None and fv in [parse_float(x) for x in cond]):
                return False
        elif isinstance(cond, dict):
            for op, target in cond.items():
                if not _row_matches_dict_filter(row, {"col": col, "op": op, "value": target}):
                    return False
        else:
            tfv = parse_float(cond)
            if fv is not None and tfv is not None:
                if fv != tfv:
                    return False
            elif str(raw).strip() != str(cond).strip():
                return False
    return True


def filter_rows_by_where(rows: Sequence[Dict[str, Any]], where: Any) -> List[Dict[str, Any]]:
    """Safely filter rows using string AST expression, dict, or list of dict conditions."""
    if not where:
        return list(rows)
    if isinstance(where, str):
        tree = ast.parse(where, mode="eval")
        allowed = (
            ast.Expression, ast.BoolOp, ast.Compare, ast.UnaryOp, ast.Name, ast.Constant,
            ast.List, ast.Tuple, ast.Set, ast.Load, ast.And, ast.Or, ast.Not, ast.UAdd, ast.USub,
            ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
        )
        for n in ast.walk(tree):
            if not isinstance(n, allowed):
                raise ValueError(f"unsafe_where_ast:{type(n).__name__}")
            if isinstance(n, ast.Name) and n.id.startswith("__"):
                raise ValueError(f"unsafe_where_dunder:{n.id}")
        return [r for r in rows if bool(_eval_filter_ast(tree, r))]
    if isinstance(where, dict):
        return [r for r in rows if _row_matches_dict_filter(r, where)]
    if isinstance(where, list):
        cur = list(rows)
        for item in where:
            cur = filter_rows_by_where(cur, item)
        return cur
    raise ValueError(f"unsupported_where_type:{type(where).__name__}")

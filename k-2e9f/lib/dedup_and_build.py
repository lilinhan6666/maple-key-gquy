"""Row cleaning, 4 deterministic deduplication strategies, row lineage, and cell-level change ledger."""

import sys

sys.dont_write_bytecode = True

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lib.profile_and_parse import (
    normalize_date_value,
    parse_five_state_measurement,
    repair_text_hygiene,
)


def _canonical_row_digest(row: Dict[str, Any], exclude_keys: Sequence[str] = ("_src_idx",)) -> str:
    payload = {k: row[k] for k in sorted(row.keys()) if k not in exclude_keys}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _completeness_score(row: Dict[str, Any], scored_cols: Sequence[str]) -> int:
    score = 0
    for c in scored_cols:
        v = str(row.get(c, "")).strip()
        if v != "":
            score += 1
    return score


def clean_rows_and_deduplicate(
    raw_rows: Sequence[Dict[str, str]],
    columns: Sequence[str],
    spec: Dict[str, Any],
) -> Dict[str, Any]:
    """Run full five-state cleaning, Decimal unit conversion, date hygiene, and 4-mode deduplication."""
    key_cols = [str(c) for c in (spec.get("key_cols") or [])]
    id_cols = set(str(c) for c in (spec.get("id_cols") or [])) | set(key_cols)
    date_cols = set(str(c) for c in (spec.get("date_cols") or []))
    meas_specs = {str(m["column"]): m for m in (spec.get("measurements") or [])}
    missing_codes = spec.get("missing_codes")
    allow_zero = bool(spec.get("allow_zero_as_missing", False))
    soft_bounds = spec.get("soft_bounds") or {}
    dedup_cfg = spec.get("dedup") or {}
    strategy = str(dedup_cfg.get("strategy", "exact")).lower()
    if strategy not in ("exact", "most_complete", "authority", "hold"):
        raise ValueError(f"unsupported_dedup_strategy:{strategy}")

    warnings: List[str] = []
    cell_changes: List[Dict[str, Any]] = []
    transformed: List[Dict[str, Any]] = []
    extra_cols: List[str] = []

    def _add_extra_col(name: str) -> None:
        if name not in extra_cols and name not in columns:
            extra_cols.append(name)

    for src_idx, raw in enumerate(raw_rows):
        out: Dict[str, Any] = {"_src_idx": src_idx + 1}
        # First clean IDs so row_key is stable
        for col in columns:
            raw_val = raw.get(col, "")
            if col in id_cols:
                hy_val, hy_fixes = repair_text_hygiene(raw_val)
                out[col] = hy_val  # String-first: keeps >=16-digit IDs & "000" != "0"!
                if hy_fixes:
                    cell_changes.append(
                        {"source_row": src_idx + 1, "column": col, "before": raw_val, "after": hy_val, "rule": ",".join(hy_fixes), "state": "id_hygiene"}
                    )
            elif col in date_cols:
                norm_d, d_state, d_warn = normalize_date_value(raw_val)
                out[col] = norm_d
                flag_col = f"{col}_date_flag"
                _add_extra_col(flag_col)
                out[flag_col] = d_state
                if d_warn:
                    warnings.append(d_warn)
                if norm_d != raw_val:
                    cell_changes.append(
                        {"source_row": src_idx + 1, "column": col, "before": raw_val, "after": norm_d, "rule": "date_normalize", "state": d_state}
                    )
            elif col in meas_specs:
                ms = meas_specs[col]
                parsed = parse_five_state_measurement(
                    raw_val,
                    default_unit=str(ms.get("source_unit", "")),
                    target_unit=str(ms.get("target_unit", "")),
                    sentinel_codes=ms.get("missing_codes", missing_codes),
                    allow_zero_as_missing=bool(ms.get("allow_zero_as_missing", allow_zero)),
                )
                out[col] = parsed["value"]
                st_col = f"{col}_state"
                _add_extra_col(st_col)
                out[st_col] = parsed["state"]
                for w in parsed.get("warnings", []):
                    warnings.append(w)

                if parsed["state"] in ("censored_lt", "censored_gt"):
                    b_col = f"{col}_bound"
                    _add_extra_col(b_col)
                    out[b_col] = parsed.get("bound", "")
                elif parsed["state"] == "valid_pm":
                    e_col = f"{col}_err"
                    _add_extra_col(e_col)
                    out[e_col] = parsed.get("err", "")
                elif parsed["state"] == "interval":
                    lo_c, hi_c = f"{col}_low", f"{col}_high"
                    _add_extra_col(lo_c)
                    _add_extra_col(hi_c)
                    out[lo_c] = parsed.get("low", "")
                    out[hi_c] = parsed.get("high", "")

                # Soft out-of-range check (non-blocking warning only!)
                if col in soft_bounds and parsed["value"] != "":
                    try:
                        dv = Decimal(parsed["value"])
                        lo = soft_bounds[col].get("min")
                        hi = soft_bounds[col].get("max")
                        if (lo is not None and dv < Decimal(str(lo))) or (hi is not None and dv > Decimal(str(hi))):
                            warnings.append(f"soft_out_of_range:row{src_idx + 1}:{col}={parsed['value']}")
                    except InvalidOperation:
                        pass

                if parsed["value"] != raw_val or parsed["hygiene_fixes"]:
                    rule_lbl = "five_state_unit_clean"
                    if parsed["hygiene_fixes"]:
                        rule_lbl += "+" + ",".join(parsed["hygiene_fixes"])
                    cell_changes.append(
                        {"source_row": src_idx + 1, "column": col, "before": raw_val, "after": parsed["value"], "rule": rule_lbl, "state": parsed["state"]}
                    )
            else:
                hy_val, hy_fixes = repair_text_hygiene(raw_val)
                out[col] = hy_val
                if hy_fixes:
                    cell_changes.append(
                        {"source_row": src_idx + 1, "column": col, "before": raw_val, "after": hy_val, "rule": ",".join(hy_fixes), "state": "text_hygiene"}
                    )

        rkey = "|".join(str(out.get(k, "")) for k in key_cols) if key_cols else f"row_{src_idx + 1}"
        out["_record_key"] = rkey
        transformed.append(out)

    # Ensure every row has all extra_cols populated (empty string default)
    all_output_cols = list(columns) + extra_cols
    for row in transformed:
        for ec in extra_cols:
            row.setdefault(ec, "")

    # Group by record key for explicit 4-mode deduplication
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for row in transformed:
        groups.setdefault(row["_record_key"], []).append(row)

    kept_rows: List[Dict[str, Any]] = []
    lineage: List[Dict[str, Any]] = []
    auth_col = str(dedup_cfg.get("authority_col", ""))
    auth_order = [str(x) for x in (dedup_cfg.get("authority_order") or [])]

    def _auth_rank(row: Dict[str, Any]) -> int:
        if not auth_col:
            return 10**6
        val = str(row.get(auth_col, ""))
        return auth_order.index(val) if val in auth_order else len(auth_order) + 1

    # Process groups in deterministic sorted key order (or stable by canonical content)
    for rkey in sorted(groups.keys()):
        grp = groups[rkey]
        if len(grp) == 1:
            r = grp[0]
            kept_rows.append({c: r[c] for c in all_output_cols})
            lineage.append({"source_row": r["_src_idx"], "record_key": rkey, "disposition": "kept_unique", "strategy": strategy, "note": ""})
            continue

        # Check exact content identity across group
        digests = [_canonical_row_digest(r, ("_src_idx", "_record_key")) for r in grp]
        unique_digests = set(digests)

        if len(unique_digests) == 1:
            # Exact duplicates: keep single deterministic canonical copy
            winner = min(grp, key=lambda r: _canonical_row_digest(r, ("_src_idx", "_record_key")))
            kept_rows.append({c: winner[c] for c in all_output_cols})
            winner_emitted = False
            for r in grp:
                if not winner_emitted and r is winner:
                    lineage.append({"source_row": r["_src_idx"], "record_key": rkey, "disposition": "kept_exact_dedup", "strategy": strategy, "note": f"collapsed_{len(grp)}_exact_dups"})
                    winner_emitted = True
                else:
                    lineage.append({"source_row": r["_src_idx"], "record_key": rkey, "disposition": "dropped_exact_dup", "strategy": strategy, "note": f"exact_match_of_row_{winner['_src_idx']}"})
            continue

        # Conflicting duplicates on same key
        if strategy in ("exact", "hold"):
            # NEVER concatenate conflicting values; retain all conflicting rows and emit soft warning
            warnings.append(f"held_duplicate_conflict:{rkey}:count={len(grp)}")
            for r in sorted(grp, key=lambda x: _canonical_row_digest(x, ("_src_idx", "_record_key"))):
                row_copy = {c: r[c] for c in all_output_cols}
                kept_rows.append(row_copy)
                lineage.append({"source_row": r["_src_idx"], "record_key": rkey, "disposition": "held_conflict", "strategy": strategy, "note": "conflicting_values_retained_unmerged"})
        elif strategy == "most_complete":
            # 100% row-order-invariant deterministic tie-breaking by (-completeness, canonical_digest)
            winner = min(
                grp,
                key=lambda r: (
                    -_completeness_score(r, columns),
                    _canonical_row_digest(r, ("_src_idx", "_record_key")),
                ),
            )
            kept_rows.append({c: winner[c] for c in all_output_cols})
            for r in grp:
                disp = "kept_most_complete" if r is winner else "dropped_less_complete"
                lineage.append({"source_row": r["_src_idx"], "record_key": rkey, "disposition": disp, "strategy": strategy, "note": f"score={_completeness_score(r, columns)}"})
        elif strategy == "authority":
            winner = min(
                grp,
                key=lambda r: (
                    _auth_rank(r),
                    -_completeness_score(r, columns),
                    _canonical_row_digest(r, ("_src_idx", "_record_key")),
                ),
            )
            kept_rows.append({c: winner[c] for c in all_output_cols})
            for r in grp:
                disp = "kept_authority" if r is winner else "dropped_lower_authority"
                lineage.append({"source_row": r["_src_idx"], "record_key": rkey, "disposition": disp, "strategy": strategy, "note": f"auth={r.get(auth_col, '')}"})

    return {
        "columns": all_output_cols,
        "rows": kept_rows,
        "lineage": lineage,
        "cell_changes": cell_changes,
        "summary": {
            "raw_rows": len(raw_rows),
            "output_rows": len(kept_rows),
            "dropped_rows": sum(1 for x in lineage if x["disposition"].startswith("dropped_")),
            "held_conflict_rows": sum(1 for x in lineage if x["disposition"] == "held_conflict"),
            "cell_changes_count": len(cell_changes),
            "dedup_strategy": strategy,
        },
        "warnings": list(dict.fromkeys(warnings)),
    }

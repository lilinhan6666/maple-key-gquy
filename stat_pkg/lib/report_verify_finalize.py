"""5 official verifiable CSV tables (raw_snapshot, cleaned, row_quality, descriptives, posthoc), assumptions.json, analysis_evidence.json, figures/*.svg, raw-recompute verify & atomic finalize."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lib.inference_and_svg import (
    _describe_col,
    _holm,
    compute_svg_fingerprint,
    run_auto_exploratory,
    run_confirmatory_test,
    write_editable_diagnostic_svg,
)
from lib.ingest_and_quality import (
    apply_ast_derivations,
    audit_raw_table_quality,
    discover_all_tables,
    filter_rows_by_where,
    load_table_any,
    parse_float,
)


def _write_csv(path: Path, fieldnames: Sequence[str], rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(fieldnames), extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _roles_for_table(plan: Optional[Dict[str, Any]], tname: str) -> Dict[str, str]:
    cr = (plan or {}).get("column_roles")
    if not isinstance(cr, dict):
        return {}
    if tname in cr and isinstance(cr[tname], dict):
        return {str(k): str(v) for k, v in cr[tname].items()}
    return {str(k): str(v) for k, v in cr.items() if isinstance(v, str)}


def resolve_effective_plan(
    input_dir: Path,
    plan: Optional[Dict[str, Any]],
    case_data: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Use explicit --plan if supplied; otherwise auto-compile embedded analysis_plan / derive / tests from case.json."""
    if plan is not None:
        return plan
    if case_data is None:
        cp = input_dir / "case.json"
        if cp.is_file():
            try:
                case_data = json.loads(cp.read_text(encoding="utf-8"))
            except Exception:
                case_data = None
    if not isinstance(case_data, dict):
        return None
    if isinstance(case_data.get("analysis_plan"), dict) and case_data["analysis_plan"]:
        return dict(case_data["analysis_plan"])
    if (isinstance(case_data.get("tests"), list) and case_data["tests"]) or (
        isinstance(case_data.get("derive"), list) and case_data["derive"]
    ):
        built: Dict[str, Any] = {}
        for k in ("sources", "column_roles", "derive", "tests", "where", "filter"):
            if k in case_data:
                built[k] = case_data[k]
        return built
    return None


def _resolve_table_name(
    requested: Optional[str],
    available_tables: Sequence[str],
    primary_tname: str,
) -> Tuple[str, Optional[str]]:
    """Resolve table key by exact match -> stem/basename/SQLite-table match -> unique-table fallback (never raw KeyError)."""
    if not requested:
        return primary_tname, None
    req = str(requested).strip()
    if req in available_tables:
        return req, None
    req_low = req.lower()
    req_stem = Path(req.replace("::", "_")).stem.lower()
    for t in available_tables:
        t_low = t.lower()
        t_tail = t.split("::", 1)[-1].lower()
        t_stem = Path(t.split("::", 1)[0]).stem.lower()
        t_base = Path(t.split("::", 1)[0]).name.lower()
        if req_low in (t_low, t_tail, t_stem, t_base) or req_stem in (t_tail, t_stem):
            return t, f"table_alias_resolved:{req}->{t}"
    if len(available_tables) == 1:
        return available_tables[0], f"table_unique_fallback:{req}->{available_tables[0]}"
    raise ValueError(f"table_not_found:{req}")


def execute_analysis_core(
    input_dir: Path,
    plan: Optional[Dict[str, Any]],
    case_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute raw quality audit BEFORE derive, emit 5 table datasets, then run auto_exploratory or confirmatory plan + dedup sensitivity."""
    warnings: List[str] = []
    eff_plan = resolve_effective_plan(input_dir, plan, case_data=case_data)
    tables: Dict[str, Dict[str, Any]] = {}

    if eff_plan and eff_plan.get("sources"):
        for name, scfg in eff_plan["sources"].items():
            p = Path(str(scfg["path"]))
            if not p.is_absolute():
                p = input_dir / p
            tables[str(name)] = load_table_any(p, table=scfg.get("table"), query=scfg.get("query"))
    else:
        tables = discover_all_tables(input_dir)

    if not tables:
        raise ValueError("no_input_tables_found")

    quality_by_table: Dict[str, Dict[str, Any]] = {}
    all_missing, all_invalid, all_dups, all_outliers, all_low_int, all_row_quality = [], [], [], [], [], []
    for tname, tbl in tables.items():
        q = audit_raw_table_quality(tname, tbl["columns"], tbl["rows"], explicit_roles=_roles_for_table(eff_plan, tname))
        quality_by_table[tname] = q
        all_missing.extend(q["ledgers"]["missing"])
        all_invalid.extend(q["ledgers"]["invalid_numeric"])
        all_dups.extend(q["ledgers"]["exact_duplicates"])
        all_outliers.extend(q["ledgers"]["outliers"])
        all_low_int.extend(q["low_cardinality_integer_cols"])
        all_row_quality.extend(q["row_quality_rows"])

    if all_low_int:
        warnings.append(f"low_cardinality_integer_group_detected:{len(all_low_int)}")
    if all_dups:
        warnings.append(f"exact_duplicates_retained_with_dedup_sensitivity:{len(all_dups)}")

    table_names = list(tables.keys())
    primary_tname = table_names[0]
    raw_snapshot_cols = list(tables[primary_tname]["columns"])
    raw_snapshot_rows = [dict(r) for r in tables[primary_tname]["rows"]]
    cleaned_rows_primary = [dict(r) for r in quality_by_table[primary_tname]["cleaned_rows"]]

    if eff_plan is None:
        exp = run_auto_exploratory(tables, quality_by_table)
        warnings.append("auto_exploratory_mode_no_confirmatory_plan")
        assumptions_auto = {str(r["id"]): r.get("assumptions", {}) for r in exp["results"]}
        posthoc_auto = [ph for r in exp["results"] for ph in r.get("posthoc_holm", [])]
        return {
            "mode": "auto_exploratory",
            "primary_table": primary_tname,
            "tables": table_names,
            "raw_snapshot": {"columns": raw_snapshot_cols, "rows": raw_snapshot_rows},
            "cleaned_snapshot": {"columns": raw_snapshot_cols, "rows": cleaned_rows_primary},
            "row_quality": all_row_quality,
            "quality_ledgers": {"missing": all_missing, "invalid_numeric": all_invalid, "exact_duplicates": all_dups, "outliers": all_outliers},
            "low_cardinality_integer_cols": all_low_int,
            "descriptives": exp["descriptives"],
            "results": exp["results"],
            "dedup_sensitivity": [],
            "posthoc": posthoc_auto,
            "assumptions": assumptions_auto,
            "warnings": list(dict.fromkeys(warnings)),
        }

    work_rows_by_table: Dict[str, List[Dict[str, Any]]] = {t: [dict(r) for r in quality_by_table[t]["cleaned_rows"]] for t in tables}
    dedup_rows_by_table: Dict[str, List[Dict[str, Any]]] = {t: [dict(r) for r in quality_by_table[t]["deduplicated_rows"]] for t in tables}

    for drv in eff_plan.get("derive", []):
        tname, twarn = _resolve_table_name(drv.get("table"), table_names, primary_tname)
        if twarn:
            warnings.append(twarn)
        apply_ast_derivations(work_rows_by_table[tname], [drv])
        apply_ast_derivations(dedup_rows_by_table[tname], [drv])

    plan_where = eff_plan.get("where") if eff_plan.get("where") is not None else eff_plan.get("filter")
    if plan_where:
        for t in table_names:
            work_rows_by_table[t] = filter_rows_by_where(work_rows_by_table[t], plan_where)
            dedup_rows_by_table[t] = filter_rows_by_where(dedup_rows_by_table[t], plan_where)

    cleaned_cols_primary = list(work_rows_by_table[primary_tname][0].keys()) if work_rows_by_table[primary_tname] else raw_snapshot_cols

    descriptives: List[Dict[str, Any]] = []
    for tname, rlist in work_rows_by_table.items():
        cols = list(rlist[0].keys()) if rlist else []
        strict_cols = set(quality_by_table[tname]["strict_categorical_cols"])
        roles = quality_by_table[tname]["column_roles"]
        for c in cols:
            if c in strict_cols or roles.get(c) in ("categorical", "identifier", "low_cardinality_integer_group") or c.lower().endswith("_id") or c.lower() == "id":
                continue
            vals = [v for r in rlist if (v := parse_float(r.get(c))) is not None]
            if len(vals) >= max(2, len(rlist) // 2):
                d = _describe_col(vals)
                d.update({"table": tname, "column": c})
                descriptives.append(d)

    results: List[Dict[str, Any]] = []
    dedup_sensitivity: List[Dict[str, Any]] = []
    all_posthoc: List[Dict[str, Any]] = []
    assumptions_map: Dict[str, Any] = {}

    for tspec in eff_plan.get("tests", []):
        tid = str(tspec.get("id", f"test_{len(results) + 1}"))
        method_s = str(tspec.get("method", "unknown")).lower()
        try:
            tname, twarn = _resolve_table_name(tspec.get("table"), table_names, primary_tname)
            if twarn:
                warnings.append(twarn)
            strict_cols = list(quality_by_table[tname]["strict_categorical_cols"])
            adv_cols = list(quality_by_table[tname]["advisory_low_card_int_cols"])
            t_roles = _roles_for_table(eff_plan, tname)
            t_where = tspec.get("where") if tspec.get("where") is not None else tspec.get("filter")
            target_rows = filter_rows_by_where(work_rows_by_table[tname], t_where) if t_where else work_rows_by_table[tname]
            res = run_confirmatory_test(target_rows, tspec, strict_cols, column_roles=t_roles, advisory_int_cols=adv_cols)
            res["table"] = tname
            for rw in res.get("warnings") or []:
                warnings.append(f"{tid}:{rw}")
        except Exception as exc:
            tname = str(tspec.get("table") or primary_tname)
            res = {
                "id": tid, "method": method_s, "table": tname, "n": 0,
                "estimation_stopped": True, "estimation_stopped_reason": str(exc),
                "assumptions": {}, "posthoc_holm": [], "warnings": [str(exc)],
            }
            warnings.append(f"test_stopped:{tid}:{exc}")

        results.append(res)
        if res.get("posthoc_holm"):
            all_posthoc.extend(res["posthoc_holm"])
        assumptions_map[tid] = res.get("assumptions", {})

        if not res.get("estimation_stopped") and tname in quality_by_table and quality_by_table[tname]["exact_duplicate_extra_rows"] > 0:
            try:
                t_where = tspec.get("where") if tspec.get("where") is not None else tspec.get("filter")
                d_target = filter_rows_by_where(dedup_rows_by_table[tname], t_where) if t_where else dedup_rows_by_table[tname]
                d_res = run_confirmatory_test(
                    d_target, tspec,
                    list(quality_by_table[tname]["strict_categorical_cols"]),
                    column_roles=_roles_for_table(eff_plan, tname),
                    advisory_int_cols=list(quality_by_table[tname]["advisory_low_card_int_cols"]),
                )
                dedup_sensitivity.append({
                    "id": tid, "table": tname,
                    "primary_n": res.get("n"), "dedup_n": d_res.get("n"),
                    "primary_estimate": res.get("estimate"), "dedup_estimate": d_res.get("estimate"),
                    "primary_p": res.get("p_value"), "dedup_p": d_res.get("p_value"),
                })
            except Exception as exc:
                warnings.append(f"dedup_sensitivity_skipped:{tid}:{exc}")

    valid_p_idx = [i for i, r in enumerate(results) if isinstance(r.get("p_value"), (int, float))]
    if valid_p_idx:
        adj = _holm([results[i]["p_value"] for i in valid_p_idx])
        for i, p_adj in zip(valid_p_idx, adj):
            results[i]["p_holm_family"] = round(p_adj, 8)

    return {
        "mode": "confirmatory",
        "primary_table": primary_tname,
        "tables": table_names,
        "raw_snapshot": {"columns": raw_snapshot_cols, "rows": raw_snapshot_rows},
        "cleaned_snapshot": {"columns": cleaned_cols_primary, "rows": work_rows_by_table[primary_tname]},
        "row_quality": all_row_quality,
        "quality_ledgers": {"missing": all_missing, "invalid_numeric": all_invalid, "exact_duplicates": all_dups, "outliers": all_outliers},
        "low_cardinality_integer_cols": all_low_int,
        "descriptives": descriptives,
        "results": results,
        "dedup_sensitivity": dedup_sensitivity,
        "posthoc": all_posthoc,
        "assumptions": assumptions_map,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _parse_output_contract(case_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Parse nested {key:{type,required,value}} path & non-path items + classic required_files/required_fields/allowed_files."""
    contract = (case_data or {}).get("output_contract") or {}
    skip = {"required_files", "files", "deliverables", "allowed_files", "required_fields", "top_level_fields"}
    path_key_map: Dict[str, str] = {}
    required_files: List[str] = []
    required_non_path_fields: List[str] = []

    for k, v in contract.items():
        if k in skip:
            continue
        if isinstance(v, dict) and ("type" in v or "value" in v or "required" in v):
            vtype = str(v.get("type", "")).strip().lower()
            is_req = bool(v.get("required", True))
            val = v.get("value")
            if vtype == "path" or (isinstance(val, str) and ("." in val or "/" in val)):
                fname = str(val or f"{k}.json").replace("\\", "/")
                path_key_map[str(k)] = fname
                if is_req and fname not in required_files:
                    required_files.append(fname)
            elif is_req and str(k) not in required_non_path_fields:
                required_non_path_fields.append(str(k))

    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables")
    if isinstance(req_raw, list) and req_raw:
        for item in req_raw:
            rel = item if isinstance(item, str) else (item.get("path") or item.get("file") or item.get("name") if isinstance(item, dict) else None)
            if rel and str(rel).replace("\\", "/") not in required_files:
                required_files.append(str(rel).replace("\\", "/"))

    if not required_files:
        required_files = [
            "raw_snapshot.csv", "cleaned.csv", "row_quality.csv", "descriptives.csv", "posthoc.csv",
            "assumptions.json", "analysis_evidence.json", "report.md", "result.json",
        ]
    if "result.json" not in required_files:
        required_files.append("result.json")

    for f in (contract.get("required_fields") or []):
        if str(f) not in required_non_path_fields:
            required_non_path_fields.append(str(f))

    allowed_raw = contract.get("allowed_files")
    allowed_set = (
        set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"}
        if (isinstance(allowed_raw, list) and len(allowed_raw) > 0)
        else None
    )

    return {
        "required_files": required_files,
        "path_key_map": path_key_map,
        "required_non_path_fields": required_non_path_fields,
        "allowed_set": allowed_set,
    }


def build_stat_report(case_id: Optional[str], analysis: Dict[str, Any], svg_records: Sequence[Dict[str, Any]], status: str) -> str:
    mode_label = "自动探索模式（`auto_exploratory`，非确认性检验）" if analysis["mode"] == "auto_exploratory" else "确认性计划模式（`confirmatory`）"
    lines = [
        f"# 光伏表征统计分析与质量审计报告 ({case_id or 'pv-stat-audit'})",
        "",
        f"本次分析运行于 **{mode_label}**，接入 **{len(analysis['tables'])}** 张数据表，完整落盘 5 份可核验数据表（`raw_snapshot.csv`、`cleaned.csv` 缺测留空不填零、`row_quality.csv`、`descriptives.csv`、`posthoc.csv`），"
        f"在派生前审计 4 类独立质量台账（缺失 {len(analysis['quality_ledgers']['missing'])} 列、非法数字 {len(analysis['quality_ledgers']['invalid_numeric'])} 处、"
        f"精确重复组 {len(analysis['quality_ledgers']['exact_duplicates'])} 组、Tukey/Modified-Z 离群点 {len(analysis['quality_ledgers']['outliers'])} 处），"
        f"共完成 **{len(analysis['results'])}** 项分析，最终状态 **{status}**。",
        "",
        "## 一、主要统计推断结果",
        "",
        "| 分析 ID | 方法 | n | 原单位估计与 95% CI | 效应量与方向 | 统计量 / df | 原始 p | 校正 p | 状态 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in analysis["results"]:
        est = r.get("estimate")
        unit = f" {r['unit']}" if r.get("unit") else ""
        ci = r.get("ci_95")
        ci_s = f" [{ci[0]:.4f}, {ci[1]:.4f}]" if isinstance(ci, list) and len(ci) == 2 else ""
        est_txt = f"{est:.4f}{unit}{ci_s}" if isinstance(est, (int, float)) else "-"
        eff_txt = f"{r.get('effect_size_name', '-')}: {r['effect_size']:.4f} ({r.get('direction', '-')})" if isinstance(r.get("effect_size"), (int, float)) else "-"
        stat_txt = f"{r['stat']:.4f} / {r.get('df', '-')}" if isinstance(r.get("stat"), (int, float)) else "-"
        p_raw = f"{r['p_value']:.4g}" if isinstance(r.get("p_value"), (int, float)) else "-"
        p_adj = f"{r['p_holm_family']:.4g}" if isinstance(r.get("p_holm_family"), (int, float)) else "-"
        m_lbl = f"`{r['method']}`" + (f" (auto:{r['selection_rationale']})" if r.get("requested_method") == "auto" else "")
        st = f"停估: {r.get('estimation_stopped_reason')}" if r.get("estimation_stopped") else "完成"
        lines.append(f"| `{r['id']}` | {m_lbl} | {r.get('n', 0)} | {est_txt} | {eff_txt} | {stat_txt} | {p_raw} | {p_adj} | {st} |")

    if analysis["dedup_sensitivity"]:
        lines.extend(["", "## 二、精确重复保留 vs 去重敏感性对照", "", "| 分析 ID | 含重复 n | 去重后 n | 含重复估计 | 去重估计 | 含重复 p | 去重 p |", "| --- | --- | --- | --- | --- | --- | --- |"])
        for ds in analysis["dedup_sensitivity"]:
            pe = f"{ds['primary_estimate']:.4f}" if isinstance(ds.get("primary_estimate"), (int, float)) else "-"
            de = f"{ds['dedup_estimate']:.4f}" if isinstance(ds.get("dedup_estimate"), (int, float)) else "-"
            pp = f"{ds['primary_p']:.4g}" if isinstance(ds.get("primary_p"), (int, float)) else "-"
            dp = f"{ds['dedup_p']:.4g}" if isinstance(ds.get("dedup_p"), (int, float)) else "-"
            lines.append(f"| `{ds['id']}` | {ds['primary_n']} | {ds['dedup_n']} | {pe} | {de} | {pp} | {dp} |")

    if analysis["low_cardinality_integer_cols"]:
        lines.extend(["", "## 三、低基数整数列侦测", ""])
        for lc in analysis["low_cardinality_integer_cols"]:
            if lc.get("strict_block", True):
                lines.append(f"- `{lc['table']}.{lc['column']}`（取值 `{lc['unique_values']}`）：显式分类/类别码列，禁止误作连续自变量回归。")
            else:
                lines.append(f"- `{lc['table']}.{lc['column']}`（取值 `{lc['unique_values']}`）：低基数整数数值列，已放行数值建模并附 `low_cardinality_integer_predictor_advisory` 提示核对语义。")

    lines.extend(["", "## 四、诊断图、假设与局限声明", ""])
    for sr in svg_records:
        lines.append(f"- 可编辑诊断图 `{sr['rel_path']}`（数据指纹 `{sr['fingerprint']}`）。")
    for w in analysis.get("warnings", []):
        lines.append(f"- 软告警：`{w}`")
    lines.append("- 未验证前提与局限：统计显著不等于因果关系；`p >= 0.05` 仅表示未检出差异而非证明“无差异”；样本独立性与未测混杂无法仅凭静态表完全证实。")
    lines.append("")
    return "\n".join(lines)


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-stat-audit."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/stat_audit_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/stat_audit_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def deliver_analysis_outputs(
    output_dir: Path,
    work_dir: Path,
    case_data: Optional[Dict[str, Any]],
    analysis: Dict[str, Any],
    reproduce_args: Sequence[str],
    finalize_values: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Emit all 5 official verifiable CSV tables, 4 quality ledgers, assumptions.json, analysis_evidence.json, figures/*.svg, report.md & honest contract_valid/needs_agent_mapping result.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    cinfo = _parse_output_contract(case_data)
    allowed_set = cinfo["allowed_set"]

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    # 5 official verifiable tables
    _write_csv(_dest("raw_snapshot.csv"), analysis["raw_snapshot"]["columns"], analysis["raw_snapshot"]["rows"])
    _write_csv(_dest("cleaned.csv"), analysis["cleaned_snapshot"]["columns"], analysis["cleaned_snapshot"]["rows"])
    _write_csv(
        _dest("row_quality.csv"),
        ["table", "row_index", "has_missing", "missing_cols", "has_invalid_numeric", "invalid_numeric_cols", "is_exact_duplicate", "dup_group_id", "is_tukey_outlier", "is_modified_z_outlier", "outlier_cols"],
        analysis["row_quality"],
    )
    _write_csv(_dest("descriptives.csv"), ["table", "column", "n", "mean", "sd", "median", "q1", "q3", "iqr", "min", "max"], analysis["descriptives"])
    _write_csv(_dest("posthoc.csv"), ["analysis_id", "group_a", "group_b", "method", "estimate", "p_raw", "p_holm", "significant"], analysis["posthoc"])

    # 4 independent quality summary ledgers
    _write_csv(_dest("quality_missing.csv"), ["table", "column", "missing_count", "total_rows", "missing_pct", "sample_rows"], analysis["quality_ledgers"]["missing"])
    _write_csv(_dest("quality_invalid_numeric.csv"), ["table", "column", "row", "raw_value"], analysis["quality_ledgers"]["invalid_numeric"])
    _write_csv(_dest("quality_exact_duplicates.csv"), ["table", "dup_group_id", "count", "rows", "sample_first_col"], analysis["quality_ledgers"]["exact_duplicates"])
    _write_csv(_dest("quality_outliers.csv"), ["table", "column", "row", "value", "tukey_iqr", "modified_z", "modified_z_flag"], analysis["quality_ledgers"]["outliers"])

    _dest("assumptions.json").write_text(json.dumps(analysis["assumptions"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    fig_dir = output_dir / "figures" if (allowed_set is None or any(a.startswith("figures/") for a in allowed_set)) else work_dir / "figures"
    svg_records: List[Dict[str, Any]] = []
    clean_results: List[Dict[str, Any]] = []
    for r in analysis["results"]:
        sr = write_editable_diagnostic_svg(r, fig_dir / f"{r['id']}.svg")
        if sr:
            svg_records.append(sr)
        clean_results.append({k: v for k, v in r.items() if k != "plot_data"})

    evidence_payload = {
        "case_id": (case_data or {}).get("case_id"),
        "mode": analysis["mode"],
        "tables": analysis["tables"],
        "quality_summary": {k: len(v) for k, v in analysis["quality_ledgers"].items()},
        "low_cardinality_integer_cols": analysis["low_cardinality_integer_cols"],
        "results": clean_results,
        "dedup_sensitivity": analysis["dedup_sensitivity"],
        "svg_diagnostics": svg_records,
        "warnings": analysis["warnings"],
    }
    ev_txt = json.dumps(evidence_payload, ensure_ascii=False, indent=2) + "\n"
    _dest("analysis_evidence.json").write_text(ev_txt, encoding="utf-8", newline="\n")
    _dest("metrics.json").write_text(ev_txt, encoding="utf-8", newline="\n")
    _dest("report.md").write_text(build_stat_report((case_data or {}).get("case_id"), analysis, svg_records, "completed"), encoding="utf-8", newline="\n")
    write_reproduce_script(_dest("reproduce.py"), reproduce_args)

    required_files = cinfo["required_files"]
    present, missing = [], []
    for rf in required_files:
        if rf == "result.json":
            present.append(rf)
        elif (output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0:
            present.append(rf)
        else:
            missing.append(rf)

    hard_errors = [f"missing_required_deliverables:{','.join(missing)}"] if missing else []
    out_warnings = list(analysis["warnings"])
    res_payload: Dict[str, Any] = {
        "case_id": (case_data or {}).get("case_id"),
        "status": "completed",
        "mode": analysis["mode"],
        "analyses_count": len(clean_results),
        "all_present": len(missing) == 0,
        "contract_valid": False,  # computed truthfully below regardless of --finalize-values
        "needs_agent_mapping": [],
        "svg_diagnostics": svg_records,
        "deliverables": {
            "required_files": required_files,
            "present_files": present,
            "missing_files": missing,
            "all_present": len(missing) == 0,
            "allowed_files": sorted(allowed_set) if allowed_set is not None else None,
        },
        "warnings": out_warnings,
        "hard_errors": hard_errors,
    }
    # Auto-map nested {key: {type: "path", value: "..."}} entries onto top level
    for pk, pv in cinfo["path_key_map"].items():
        res_payload.setdefault(pk, pv)

    if isinstance(finalize_values, dict):
        for k, v in finalize_values.items():
            res_payload[k] = v

    # ALWAYS evaluate open-contract required top-level fields whether or not --finalize-values was supplied!
    req_fields = cinfo["required_non_path_fields"]
    needs_mapping = [f for f in req_fields if f not in res_payload or res_payload[f] is None]
    res_payload["needs_agent_mapping"] = needs_mapping
    res_payload["contract_valid"] = (len(needs_mapping) == 0) and (len(missing) == 0)

    if needs_mapping:
        if isinstance(finalize_values, dict):
            hard_errors.append(f"missing_contract_fields:{','.join(needs_mapping)}")
        else:
            out_warnings.append(f"needs_agent_mapping:{','.join(needs_mapping)}")

    res_payload["warnings"] = list(dict.fromkeys(out_warnings))
    res_payload["hard_errors"] = list(dict.fromkeys(hard_errors))
    res_payload["status"] = "completed" if (not res_payload["hard_errors"] and len(missing) == 0) else "partial"

    tmp_p = output_dir / ".result.json.tmp"
    tmp_p.write_text(json.dumps(res_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_p.replace(output_dir / "result.json")
    return res_payload


def verify_analysis_against_raw(input_dir: Path, output_dir: Path, work_dir: Path, plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Independent verify: recompute all key statistics AND figures/*.svg data-fingerprints directly from /input."""
    hard_errors: List[str] = []
    ev_p = next(
        (p for p in (output_dir / "analysis_evidence.json", output_dir / "metrics.json", work_dir / "analysis_evidence.json", work_dir / "metrics.json") if p.is_file()),
        None,
    )
    if ev_p is None:
        return {"status": "partial", "passed": False, "hard_errors": ["missing_analysis_evidence_json"]}
    reported = json.loads(ev_p.read_text(encoding="utf-8"))
    recomp = execute_analysis_core(input_dir, plan)

    # Also verify cleaned.csv never filled missing cells with 0
    cleaned_p = output_dir / "cleaned.csv" if (output_dir / "cleaned.csv").is_file() else work_dir / "cleaned.csv"
    if cleaned_p.is_file() and recomp["quality_ledgers"]["missing"]:
        with cleaned_p.open("r", encoding="utf-8", newline="") as f:
            c_rows = list(csv.DictReader(f))
        for m_item in recomp["quality_ledgers"]["missing"]:
            if m_item["table"] != recomp["primary_table"]:
                continue
            col = m_item["column"]
            for ridx_s in str(m_item["sample_rows"]).split(","):
                if ridx_s.isdigit():
                    ri = int(ridx_s) - 1
                    if 0 <= ri < len(c_rows) and str(c_rows[ri].get(col, "")).strip() != "":
                        hard_errors.append(f"missing_imputed_in_cleaned:{col}:row_{ridx_s}")

    rep_by_id = {str(r["id"]): r for r in reported.get("results", [])}
    for rec in recomp["results"]:
        rid = str(rec["id"])
        rep = rep_by_id.get(rid)
        if rep is None:
            hard_errors.append(f"missing_reported_test:{rid}")
            continue
        if rep.get("n") != rec.get("n"):
            hard_errors.append(f"n_mismatch:{rid}:{rep.get('n')}!={rec.get('n')}")
        for fld in ("estimate", "stat", "p_value", "r2"):
            rv, pv = rec.get(fld), rep.get(fld)
            if isinstance(rv, (int, float)):
                if not isinstance(pv, (int, float)) or abs(float(pv) - float(rv)) > max(1e-4, 1e-4 * abs(float(rv))):
                    hard_errors.append(f"metric_drift:{rid}:{fld}:rep={pv},rec={rv}")

        pdata = rec.get("plot_data")
        if pdata:
            svg_p = next(
                (p for p in (output_dir / "figures" / f"{rid}.svg", work_dir / "figures" / f"{rid}.svg", output_dir / "diagnostics" / f"{rid}.svg") if p.is_file()),
                None,
            )
            if svg_p is None:
                hard_errors.append(f"missing_diagnostic_svg:{rid}.svg")
            else:
                root = ET.parse(svg_p).getroot()
                got_fp = root.get("data-fingerprint")
                if "yhat" in pdata and "resid" in pdata:
                    fp_payload = {"kind": "resid_vs_fitted", "yhat": [round(v, 5) for v in pdata["yhat"]], "resid": [round(v, 5) for v in pdata["resid"]]}
                elif "x" in pdata and "y" in pdata:
                    fp_payload = {"kind": "scatter", "x": [round(v, 5) for v in pdata["x"]], "y": [round(v, 5) for v in pdata["y"]]}
                else:
                    fp_payload = {"kind": "group_means", "means": {k: round(sum(vs) / len(vs), 5) for k, vs in pdata.items() if vs}}
                exp_fp = compute_svg_fingerprint(fp_payload)
                if got_fp != exp_fp:
                    hard_errors.append(f"svg_fingerprint_mismatch:{rid}:got={got_fp},expected={exp_fp}")

    passed = len(hard_errors) == 0
    return {"status": "completed" if passed else "partial", "passed": passed, "verified_tests": len(recomp["results"]), "hard_errors": hard_errors}


def finalize_result_contract(
    output_dir: Path,
    case_data: Optional[Dict[str, Any]],
    custom_fields: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Atomically overlay --finalize-values onto result.json top-level and strictly validate open-contract required fields & contract_valid."""
    res_p = output_dir / "result.json"
    if not res_p.is_file():
        return {"status": "partial", "passed": False, "contract_valid": False, "hard_errors": ["missing_result_json"]}
    payload = json.loads(res_p.read_text(encoding="utf-8"))

    contract = (case_data or {}).get("output_contract") or {}
    cinfo = _parse_output_contract(case_data)
    overlay: Dict[str, Any] = {}
    for pk, pv in cinfo["path_key_map"].items():
        overlay.setdefault(pk, pv)
    if isinstance(contract.get("top_level_fields"), dict):
        overlay.update(contract["top_level_fields"])
    if isinstance(custom_fields, dict):
        overlay.update(custom_fields)
    for k, v in overlay.items():
        payload[k] = v

    req_fields = cinfo["required_non_path_fields"]
    missing_fields = [f for f in req_fields if f not in payload or payload[f] is None]
    req_files = (payload.get("deliverables") or {}).get("required_files") or cinfo["required_files"]
    missing_files = [rf for rf in req_files if rf != "result.json" and not ((output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0)]

    # Clear stale finalize-level errors/warnings before re-evaluating cleanly (supports safe overwrite rerun!)
    prior_errs = [e for e in (payload.get("hard_errors") or []) if not str(e).startswith(("missing_contract_fields:", "missing_required_deliverables:"))]
    prior_warns = [w for w in (payload.get("warnings") or []) if not str(w).startswith("needs_agent_mapping:")]
    if missing_fields:
        prior_errs.append(f"missing_contract_fields:{','.join(missing_fields)}")
    if missing_files:
        prior_errs.append(f"missing_required_deliverables:{','.join(missing_files)}")

    if "deliverables" in payload and isinstance(payload["deliverables"], dict):
        payload["deliverables"]["missing_files"] = missing_files
        payload["deliverables"]["all_present"] = len(missing_files) == 0
    payload["all_present"] = len(missing_files) == 0
    payload["needs_agent_mapping"] = missing_fields
    payload["contract_valid"] = (len(missing_fields) == 0) and (len(missing_files) == 0)
    payload["warnings"] = list(dict.fromkeys(prior_warns))
    payload["hard_errors"] = list(dict.fromkeys(prior_errs))
    payload["status"] = "completed" if (not payload["hard_errors"] and len(missing_files) == 0) else "partial"

    tmp_p = output_dir / ".result.json.tmp"
    tmp_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_p.replace(res_p)
    return payload

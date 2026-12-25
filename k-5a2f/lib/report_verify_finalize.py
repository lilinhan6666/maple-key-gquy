"""5 official verifiable CSV tables (raw_snapshot, cleaned, row_quality, descriptives, posthoc), assumptions.json, analysis_evidence.json, figures/*.svg, raw-recompute verify & atomic finalize."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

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


def execute_analysis_core(input_dir: Path, plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Execute raw quality audit BEFORE derive, emit 5 table datasets, then run auto_exploratory or confirmatory plan + dedup sensitivity."""
    warnings: List[str] = []
    tables: Dict[str, Dict[str, Any]] = {}

    if plan and plan.get("sources"):
        for name, scfg in plan["sources"].items():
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
        q = audit_raw_table_quality(tname, tbl["columns"], tbl["rows"], explicit_roles=_roles_for_table(plan, tname))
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

    primary_tname = next(iter(tables.keys()))
    raw_snapshot_cols = list(tables[primary_tname]["columns"])
    raw_snapshot_rows = [dict(r) for r in tables[primary_tname]["rows"]]
    cleaned_rows_primary = [dict(r) for r in quality_by_table[primary_tname]["cleaned_rows"]]

    if plan is None:
        exp = run_auto_exploratory(tables, quality_by_table)
        warnings.append("auto_exploratory_mode_no_confirmatory_plan")
        assumptions_auto = {str(r["id"]): r.get("assumptions", {}) for r in exp["results"]}
        posthoc_auto = [ph for r in exp["results"] for ph in r.get("posthoc_holm", [])]
        return {
            "mode": "auto_exploratory",
            "primary_table": primary_tname,
            "tables": list(tables.keys()),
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

    for drv in plan.get("derive", []):
        tname = str(drv.get("table") or primary_tname)
        apply_ast_derivations(work_rows_by_table[tname], [drv])
        apply_ast_derivations(dedup_rows_by_table[tname], [drv])

    cleaned_cols_primary = list(work_rows_by_table[primary_tname][0].keys()) if work_rows_by_table[primary_tname] else raw_snapshot_cols

    descriptives: List[Dict[str, Any]] = []
    for tname, rlist in work_rows_by_table.items():
        cols = list(rlist[0].keys()) if rlist else []
        low_cols = {x["column"] for x in quality_by_table[tname]["low_cardinality_integer_cols"]}
        roles = quality_by_table[tname]["column_roles"]
        for c in cols:
            if c in low_cols or roles.get(c) in ("categorical", "identifier") or c.lower().endswith("_id") or c.lower() == "id":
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

    for tspec in plan.get("tests", []):
        tname = str(tspec.get("table") or primary_tname)
        low_cols = [x["column"] for x in quality_by_table[tname]["low_cardinality_integer_cols"]]
        res = run_confirmatory_test(work_rows_by_table[tname], tspec, low_cols)
        res["table"] = tname
        results.append(res)
        if res.get("posthoc_holm"):
            all_posthoc.extend(res["posthoc_holm"])
        assumptions_map[str(tspec["id"])] = res.get("assumptions", {})

        if quality_by_table[tname]["exact_duplicate_extra_rows"] > 0:
            d_res = run_confirmatory_test(dedup_rows_by_table[tname], tspec, low_cols)
            dedup_sensitivity.append({
                "id": tspec["id"], "table": tname,
                "primary_n": res.get("n"), "dedup_n": d_res.get("n"),
                "primary_estimate": res.get("estimate"), "dedup_estimate": d_res.get("estimate"),
                "primary_p": res.get("p_value"), "dedup_p": d_res.get("p_value"),
            })

    valid_p_idx = [i for i, r in enumerate(results) if isinstance(r.get("p_value"), (int, float))]
    if valid_p_idx:
        adj = _holm([results[i]["p_value"] for i in valid_p_idx])
        for i, p_adj in zip(valid_p_idx, adj):
            results[i]["p_holm_family"] = round(p_adj, 8)

    return {
        "mode": "confirmatory",
        "primary_table": primary_tname,
        "tables": list(tables.keys()),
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


def _collect_required_non_path_fields(case_data: Optional[Dict[str, Any]]) -> List[str]:
    contract = (case_data or {}).get("output_contract") or {}
    req_fields: List[str] = [str(f) for f in (contract.get("required_fields") or [])]
    skip = {"required_files", "files", "deliverables", "allowed_files", "required_fields", "top_level_fields"}
    for k, v in contract.items():
        if k in skip:
            continue
        if isinstance(v, dict) and bool(v.get("required", True)):
            if str(v.get("type", "")).lower() != "path" and str(k) not in req_fields:
                req_fields.append(str(k))
    return req_fields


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
        lines.extend(["", "## 三、低基数整数编码分组列侦测", ""])
        for lc in analysis["low_cardinality_integer_cols"]:
            lines.append(f"- `{lc['table']}.{lc['column']}`（取值 `{lc['unique_values']}`）：按分类分组列处理，禁止误作连续自变量回归。")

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
    """Emit all 5 official verifiable CSV tables, 4 quality ledgers, assumptions.json, analysis_evidence.json, figures/*.svg, report.md & result.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    contract = (case_data or {}).get("output_contract") or {}
    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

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

    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables") or [
        "raw_snapshot.csv", "cleaned.csv", "row_quality.csv", "descriptives.csv", "posthoc.csv",
        "assumptions.json", "analysis_evidence.json", "report.md", "result.json",
    ]
    required_files = [str(x if isinstance(x, str) else (x.get("path") or x.get("file") or x.get("name"))).replace("\\", "/") for x in req_raw]
    if "result.json" not in required_files:
        required_files.append("result.json")

    present, missing = [], []
    for rf in required_files:
        if rf == "result.json":
            present.append(rf)
        elif (output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0:
            present.append(rf)
        else:
            missing.append(rf)

    hard_errors = [f"missing_required_deliverables:{','.join(missing)}"] if missing else []
    res_payload: Dict[str, Any] = {
        "case_id": (case_data or {}).get("case_id"),
        "status": "completed",
        "mode": analysis["mode"],
        "analyses_count": len(clean_results),
        "all_present": len(missing) == 0,
        "svg_diagnostics": svg_records,
        "deliverables": {
            "required_files": required_files,
            "present_files": present,
            "missing_files": missing,
            "all_present": len(missing) == 0,
            "allowed_files": sorted(allowed_set) if allowed_set is not None else None,
        },
        "warnings": analysis["warnings"],
        "hard_errors": hard_errors,
    }
    if isinstance(finalize_values, dict):
        for k, v in finalize_values.items():
            res_payload[k] = v
        # When finalize_values explicitly supplied at analyze time, enforce open-contract required fields now
        req_fields = _collect_required_non_path_fields(case_data)
        miss_f = [f for f in req_fields if f not in res_payload or res_payload[f] is None]
        if miss_f:
            hard_errors.append(f"missing_contract_fields:{','.join(miss_f)}")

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
    """Atomically overlay --finalize-values onto result.json top-level and strictly validate open-contract required fields."""
    res_p = output_dir / "result.json"
    if not res_p.is_file():
        return {"status": "partial", "passed": False, "hard_errors": ["missing_result_json"]}
    payload = json.loads(res_p.read_text(encoding="utf-8"))

    contract = (case_data or {}).get("output_contract") or {}
    overlay: Dict[str, Any] = {}
    if isinstance(contract.get("top_level_fields"), dict):
        overlay.update(contract["top_level_fields"])
    if isinstance(custom_fields, dict):
        overlay.update(custom_fields)
    for k, v in overlay.items():
        payload[k] = v

    req_fields = _collect_required_non_path_fields(case_data)
    missing_fields = [f for f in req_fields if f not in payload or payload[f] is None]
    req_files = (payload.get("deliverables") or {}).get("required_files") or []
    missing_files = [rf for rf in req_files if rf != "result.json" and not ((output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0)]

    # Clear stale finalize-level errors before re-evaluating cleanly (supports safe overwrite rerun!)
    prior_errs = [e for e in (payload.get("hard_errors") or []) if not str(e).startswith(("missing_contract_fields:", "missing_required_deliverables:"))]
    if missing_fields:
        prior_errs.append(f"missing_contract_fields:{','.join(missing_fields)}")
    if missing_files:
        prior_errs.append(f"missing_required_deliverables:{','.join(missing_files)}")

    if "deliverables" in payload and isinstance(payload["deliverables"], dict):
        payload["deliverables"]["missing_files"] = missing_files
        payload["deliverables"]["all_present"] = len(missing_files) == 0
    payload["all_present"] = len(missing_files) == 0
    payload["hard_errors"] = list(dict.fromkeys(prior_errs))
    payload["status"] = "completed" if (not payload["hard_errors"] and len(missing_files) == 0) else "partial"

    tmp_p = output_dir / ".result.json.tmp"
    tmp_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_p.replace(res_p)
    return payload

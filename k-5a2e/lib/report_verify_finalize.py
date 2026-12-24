"""Single-source Markdown reporting, raw-recompute verify (metrics + SVG fingerprint), and atomic finalize."""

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


def execute_analysis_core(input_dir: Path, plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Execute raw quality audit BEFORE derive, then run auto_exploratory or confirmatory plan + dedup sensitivity."""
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

    # Step 1: Audit raw columns BEFORE any derivation
    quality_by_table: Dict[str, Dict[str, Any]] = {}
    all_missing, all_invalid, all_dups, all_outliers, all_low_int = [], [], [], [], []
    for tname, tbl in tables.items():
        q = audit_raw_table_quality(tname, tbl["columns"], tbl["rows"])
        quality_by_table[tname] = q
        all_missing.extend(q["ledgers"]["missing"])
        all_invalid.extend(q["ledgers"]["invalid_numeric"])
        all_dups.extend(q["ledgers"]["exact_duplicates"])
        all_outliers.extend(q["ledgers"]["outliers"])
        all_low_int.extend(q["low_cardinality_integer_cols"])

    if all_low_int:
        warnings.append(f"low_cardinality_integer_group_detected:{len(all_low_int)}")
    if all_dups:
        warnings.append(f"exact_duplicates_retained_with_dedup_sensitivity:{len(all_dups)}")

    # Step 2: Mode selection (auto_exploratory vs confirmatory)
    if plan is None:
        exp = run_auto_exploratory(tables, quality_by_table)
        warnings.append("auto_exploratory_mode_no_confirmatory_plan")
        return {
            "mode": "auto_exploratory",
            "tables": list(tables.keys()),
            "quality_ledgers": {"missing": all_missing, "invalid_numeric": all_invalid, "exact_duplicates": all_dups, "outliers": all_outliers},
            "low_cardinality_integer_cols": all_low_int,
            "descriptives": exp["descriptives"],
            "results": exp["results"],
            "dedup_sensitivity": [],
            "posthoc": [],
            "assumptions": {},
            "warnings": list(dict.fromkeys(warnings)),
        }

    # Confirmatory mode: apply AST-safe derivations on working copies (original raw rows untouched!)
    work_rows_by_table: Dict[str, List[Dict[str, Any]]] = {t: [dict(r) for r in tbl["rows"]] for t, tbl in tables.items()}
    dedup_rows_by_table: Dict[str, List[Dict[str, Any]]] = {t: [dict(r) for r in quality_by_table[t]["deduplicated_rows"]] for t in tables}

    for drv in plan.get("derive", []):
        tname = str(drv.get("table") or next(iter(tables.keys())))
        apply_ast_derivations(work_rows_by_table[tname], [drv])
        apply_ast_derivations(dedup_rows_by_table[tname], [drv])

    # Compute descriptives across all numeric columns of used tables
    descriptives: List[Dict[str, Any]] = []
    for tname, rlist in work_rows_by_table.items():
        cols = list(rlist[0].keys()) if rlist else []
        low_cols = {x["column"] for x in quality_by_table[tname]["low_cardinality_integer_cols"]}
        for c in cols:
            if c in low_cols or c.lower().endswith("_id") or c.lower() == "id":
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
        tname = str(tspec.get("table") or next(iter(tables.keys())))
        low_cols = [x["column"] for x in quality_by_table[tname]["low_cardinality_integer_cols"]]
        res = run_confirmatory_test(work_rows_by_table[tname], tspec, low_cols)
        res["table"] = tname
        results.append(res)
        if res.get("posthoc_holm"):
            all_posthoc.extend(res["posthoc_holm"])
        assumptions_map[str(tspec["id"])] = res.get("assumptions", {})

        # Automatic deduplicated sensitivity re-run when exact duplicates exist in this table
        if quality_by_table[tname]["exact_duplicate_extra_rows"] > 0:
            d_res = run_confirmatory_test(dedup_rows_by_table[tname], tspec, low_cols)
            dedup_sensitivity.append(
                {
                    "id": tspec["id"],
                    "table": tname,
                    "primary_n": res.get("n"),
                    "dedup_n": d_res.get("n"),
                    "primary_estimate": res.get("estimate"),
                    "dedup_estimate": d_res.get("estimate"),
                    "primary_p": res.get("p_value"),
                    "dedup_p": d_res.get("p_value"),
                }
            )

    # Family-wise Holm p-adjustment across primary tests with valid p-values
    valid_p_idx = [i for i, r in enumerate(results) if isinstance(r.get("p_value"), (int, float))]
    if valid_p_idx:
        adj = _holm([results[i]["p_value"] for i in valid_p_idx])
        for i, p_adj in zip(valid_p_idx, adj):
            results[i]["p_holm_family"] = round(p_adj, 8)

    return {
        "mode": "confirmatory",
        "tables": list(tables.keys()),
        "quality_ledgers": {"missing": all_missing, "invalid_numeric": all_invalid, "exact_duplicates": all_dups, "outliers": all_outliers},
        "low_cardinality_integer_cols": all_low_int,
        "descriptives": descriptives,
        "results": results,
        "dedup_sensitivity": dedup_sensitivity,
        "posthoc": all_posthoc,
        "assumptions": assumptions_map,
        "warnings": list(dict.fromkeys(warnings)),
    }


def build_stat_report(case_id: Optional[str], analysis: Dict[str, Any], svg_records: Sequence[Dict[str, Any]], status: str) -> str:
    """Natural-language + Markdown table report (zero raw Python dict dumps)."""
    mode_label = "自动探索模式（`auto_exploratory`，非确认性检验）" if analysis["mode"] == "auto_exploratory" else "确认性计划模式（`confirmatory`）"
    lines = [
        f"# 光伏表征统计分析与质量审计报告 ({case_id or 'pv-stat-audit'})",
        "",
        f"本次分析运行于 **{mode_label}**，共接入 **{len(analysis['tables'])}** 张数据表，在任何派生列之前完成 4 项原始数据质量账本审计"
        f"（缺失 {len(analysis['quality_ledgers']['missing'])} 列、非法数字 {len(analysis['quality_ledgers']['invalid_numeric'])} 处、"
        f"精确重复组 {len(analysis['quality_ledgers']['exact_duplicates'])} 组、Tukey/Modified-Z 离群点 {len(analysis['quality_ledgers']['outliers'])} 处），"
        f"共执行 **{len(analysis['results'])}** 项统计分析，最终状态为 **{status}**。",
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
        st = f"停估: {r.get('estimation_stopped_reason')}" if r.get("estimation_stopped") else "完成"
        lines.append(f"| `{r['id']}` | `{r['method']}` | {r.get('n', 0)} | {est_txt} | {eff_txt} | {stat_txt} | {p_raw} | {p_adj} | {st} |")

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
            lines.append(f"- `{lc['table']}.{lc['column']}`（取值 `{lc['unique_values']}`）：已锁定为分类分组编码，禁止误当连续自变量做线性回归。")

    lines.extend(["", "## 四、前提假设、诊断图与局限声明", ""])
    for sr in svg_records:
        lines.append(f"- 可编辑诊断图 `diagnostics/{sr['file']}`（数据指纹 `{sr['fingerprint']}`）。")
    for w in analysis.get("warnings", []):
        lines.append(f"- 软告警：`{w}`")
    lines.append("- 未验证前提与局限：实验样本独立性、测量误差同质性与未观测批次混杂无法仅凭静态表完全证实；探索性结果须经独立确认性样本复现。")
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
) -> Dict[str, Any]:
    """Write 4 quality CSVs, descriptives/posthoc/assumptions, editable SVG diagnostics, report.md, and result.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    contract = (case_data or {}).get("output_contract") or {}
    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    # 4 independent quality ledgers
    _write_csv(_dest("quality_missing.csv"), ["table", "column", "missing_count", "total_rows", "missing_pct", "sample_rows"], analysis["quality_ledgers"]["missing"])
    _write_csv(_dest("quality_invalid_numeric.csv"), ["table", "column", "row", "raw_value"], analysis["quality_ledgers"]["invalid_numeric"])
    _write_csv(_dest("quality_exact_duplicates.csv"), ["table", "dup_group_id", "count", "rows", "sample_first_col"], analysis["quality_ledgers"]["exact_duplicates"])
    _write_csv(_dest("quality_outliers.csv"), ["table", "column", "row", "value", "tukey_iqr", "modified_z", "modified_z_flag"], analysis["quality_ledgers"]["outliers"])

    _write_csv(_dest("descriptives.csv"), ["table", "column", "n", "mean", "sd", "median", "q1", "q3", "iqr", "min", "max"], analysis["descriptives"])
    _write_csv(_dest("posthoc.csv"), ["analysis_id", "group_a", "group_b", "method", "estimate", "p_raw", "p_holm", "significant"], analysis["posthoc"])
    _dest("assumptions.json").write_text(json.dumps(analysis["assumptions"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    # Editable SVG diagnostic plots
    diag_dir = output_dir / "diagnostics" if (allowed_set is None or any(a.startswith("diagnostics/") for a in allowed_set)) else work_dir / "diagnostics"
    svg_records: List[Dict[str, Any]] = []
    clean_results: List[Dict[str, Any]] = []
    for r in analysis["results"]:
        sr = write_editable_diagnostic_svg(r, diag_dir / f"{r['id']}.svg")
        if sr:
            svg_records.append(sr)
        clean_results.append({k: v for k, v in r.items() if k != "plot_data"})

    metrics_payload = {
        "case_id": (case_data or {}).get("case_id"),
        "mode": analysis["mode"],
        "tables": analysis["tables"],
        "low_cardinality_integer_cols": analysis["low_cardinality_integer_cols"],
        "results": clean_results,
        "dedup_sensitivity": analysis["dedup_sensitivity"],
        "svg_diagnostics": svg_records,
        "warnings": analysis["warnings"],
    }
    _dest("metrics.json").write_text(json.dumps(metrics_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _dest("report.md").write_text(build_stat_report((case_data or {}).get("case_id"), analysis, svg_records, "completed"), encoding="utf-8", newline="\n")
    write_reproduce_script(_dest("reproduce.py"), reproduce_args)

    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables") or ["metrics.json", "report.md", "descriptives.csv", "result.json"]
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
    status = "completed" if not hard_errors else "partial"
    res_payload = {
        "case_id": (case_data or {}).get("case_id"),
        "status": status,
        "mode": analysis["mode"],
        "analyses_count": len(clean_results),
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
    (output_dir / "result.json").write_text(json.dumps(res_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return res_payload


def verify_analysis_against_raw(input_dir: Path, output_dir: Path, work_dir: Path, plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Independent verify: recompute all key statistics AND SVG data-fingerprints directly from /input."""
    hard_errors: List[str] = []
    metrics_p = output_dir / "metrics.json" if (output_dir / "metrics.json").is_file() else work_dir / "metrics.json"
    if not metrics_p.is_file():
        return {"status": "partial", "passed": False, "hard_errors": ["missing_metrics_json"]}
    reported = json.loads(metrics_p.read_text(encoding="utf-8"))
    recomp = execute_analysis_core(input_dir, plan)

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

        # Verify SVG diagnostic data-fingerprint matches recomputed plot_data!
        pdata = rec.get("plot_data")
        if pdata:
            svg_p = output_dir / "diagnostics" / f"{rid}.svg"
            if not svg_p.is_file():
                svg_p = work_dir / "diagnostics" / f"{rid}.svg"
            if not svg_p.is_file():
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
    """Atomically overlay custom output_contract top-level fields onto result.json and re-verify deliverables."""
    res_p = output_dir / "result.json"
    if not res_p.is_file():
        return {"status": "partial", "passed": False, "hard_errors": ["missing_result_json"]}
    payload = json.loads(res_p.read_text(encoding="utf-8"))

    # Overlay custom fields from case.json output_contract.top_level_fields or explicit --custom-fields
    contract = (case_data or {}).get("output_contract") or {}
    overlay: Dict[str, Any] = {}
    if isinstance(contract.get("top_level_fields"), dict):
        overlay.update(contract["top_level_fields"])
    if isinstance(custom_fields, dict):
        overlay.update(custom_fields)
    for k, v in overlay.items():
        payload[k] = v

    # Re-verify required_fields & required_files dynamically
    req_fields = contract.get("required_fields") or []
    missing_fields = [f for f in req_fields if f not in payload or payload[f] is None]
    req_files = (payload.get("deliverables") or {}).get("required_files") or []
    missing_files = [rf for rf in req_files if rf != "result.json" and not ((output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0)]

    hard_errors = list(payload.get("hard_errors") or [])
    if missing_fields:
        hard_errors.append(f"missing_contract_fields:{','.join(missing_fields)}")
    if missing_files:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing_files)}")

    if "deliverables" in payload and isinstance(payload["deliverables"], dict):
        payload["deliverables"]["missing_files"] = missing_files
        payload["deliverables"]["all_present"] = len(missing_files) == 0

    payload["hard_errors"] = list(dict.fromkeys(hard_errors))
    payload["status"] = "completed" if (not payload["hard_errors"] and len(missing_files) == 0) else "partial"

    tmp_p = output_dir / ".result.json.tmp"
    tmp_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_p.replace(res_p)
    return payload

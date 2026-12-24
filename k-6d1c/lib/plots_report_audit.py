"""Member-bound plotting, single-source Markdown report, contract packager, and tamper-resistant raw-data audit."""

import sys

sys.dont_write_bytecode = True

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import matplotlib  # type: ignore

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore
except ImportError:
    matplotlib = None
    plt = None

from lib.ingest_clean import (
    clean_and_prepare_cohort,
    load_source,
    parse_number,
    reconcile_mirror_sources,
    safe_join_tables,
)
from lib.stats_engine import run_all_analyses


def generate_member_bound_plots(
    rows: Sequence[Dict[str, Any]],
    analyses_output: Dict[str, Any],
    plot_specs: Sequence[Dict[str, Any]],
    plots_dir: Path,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Generate plots strictly bound to analysis_id included_keys (or annotated descriptive cohort)."""
    warnings: List[str] = []
    manifest: List[Dict[str, Any]] = []
    rows_by_key = {str(r["_row_key"]): r for r in rows}
    prim_by_id = {str(a["analysis_id"]): a for a in analyses_output.get("primary", [])}

    for spec in plot_specs:
        pid = str(spec["id"])
        kind = str(spec.get("kind", "box")).lower()
        filename = str(spec.get("filename", f"{pid}.png"))
        analysis_id = spec.get("analysis_id")

        if analysis_id:
            if str(analysis_id) not in prim_by_id:
                raise ValueError(f"plot_unknown_analysis_id:{pid}:{analysis_id}")
            analysis = prim_by_id[str(analysis_id)]
            target_keys = list(analysis["included_keys"])
            population = f"analysis:{analysis_id}"
        else:
            # Descriptive plot explicitly declares full analytic cohort
            target_keys = [str(r["_row_key"]) for r in rows]
            population = str(spec.get("population", "analytic_cohort"))

        sub_rows = [rows_by_key[k] for k in target_keys if k in rows_by_key]
        plotted_keys = [str(r["_row_key"]) for r in sub_rows]
        out_path = plots_dir / filename
        rendered = False

        if plt is None:
            warnings.append(f"matplotlib_unavailable_plot_skipped:{filename}")
        else:
            plots_dir.mkdir(parents=True, exist_ok=True)
            fig, ax = plt.subplots(figsize=(6.4, 4.2), dpi=140)
            title = str(spec.get("title", pid))

            if kind in ("box", "violin"):
                grp_c, val_c = str(spec["group_col"]), str(spec["value_col"])
                gmap: Dict[str, List[float]] = {}
                for r in sub_rows:
                    v = parse_number(r.get(val_c))
                    if v is not None and r.get(grp_c) is not None:
                        gmap.setdefault(str(r[grp_c]), []).append(v)
                labels = sorted(gmap.keys())
                data = [gmap[g] for g in labels]
                if data:
                    if kind == "violin" and all(len(d) >= 2 for d in data):
                        ax.violinplot(data, showmeans=True, showmedians=True)
                        ax.set_xticks(range(1, len(labels) + 1))
                        ax.set_xticklabels(labels)
                    else:
                        ax.boxplot(data, tick_labels=labels)
                ax.set_ylabel(val_c)
            elif kind == "paired_slope":
                id_c = str(spec.get("id_col", "_row_key"))
                if spec.get("pre_col") and spec.get("post_col"):
                    pre_c, post_c = str(spec["pre_col"]), str(spec["post_col"])
                    for r in sub_rows:
                        a, b = parse_number(r.get(pre_c)), parse_number(r.get(post_c))
                        if a is not None and b is not None:
                            ax.plot([0, 1], [a, b], marker="o", alpha=0.75, color="#1B4F72")
                    ax.set_xticks([0, 1])
                    ax.set_xticklabels([pre_c, post_c])
                else:
                    val_c, time_c = str(spec["value_col"]), str(spec["time_col"])
                    pre_lv, post_lv = str(spec["pre_level"]), str(spec["post_level"])
                    pre_m, post_m = {}, {}
                    for r in sub_rows:
                        sid = str(r.get(id_c, ""))
                        v = parse_number(r.get(val_c))
                        if v is None:
                            continue
                        if str(r.get(time_c)) == pre_lv:
                            pre_m[sid] = v
                        elif str(r.get(time_c)) == post_lv:
                            post_m[sid] = v
                    for sid in sorted(set(pre_m) & set(post_m)):
                        ax.plot([0, 1], [pre_m[sid], post_m[sid]], marker="o", alpha=0.75, color="#1B4F72")
                    ax.set_xticks([0, 1])
                    ax.set_xticklabels([pre_lv, post_lv])
                ax.set_ylabel(str(spec.get("ylabel", spec.get("value_col", "Value"))))
            elif kind == "scatter_reg":
                xc, yc = str(spec["x"]), str(spec["y"])
                xs = [parse_number(r.get(xc)) for r in sub_rows]
                ys = [parse_number(r.get(yc)) for r in sub_rows]
                pts = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
                if pts:
                    ax.scatter([p[0] for p in pts], [p[1] for p in pts], color="#2E86AB", alpha=0.85)
                ax.set_xlabel(xc)
                ax.set_ylabel(yc)
            else:
                # Histogram / descriptive distribution
                vc = str(spec.get("value_col", spec.get("column", "")))
                vals = [v for r in sub_rows if (v := parse_number(r.get(vc))) is not None]
                if vals:
                    ax.hist(vals, bins=min(12, max(4, len(vals) // 2)), color="#2E86AB", edgecolor="#FFFFFF")
                ax.set_xlabel(vc)
                ax.set_ylabel("Count")

            ax.set_title(f"{title}\n[{population}, n={len(plotted_keys)}]", fontsize=10)
            ax.grid(alpha=0.25, linestyle="--")
            fig.tight_layout()
            fig.savefig(out_path, dpi=140)
            plt.close(fig)
            rendered = True

        manifest.append(
            {
                "plot_id": pid,
                "kind": kind,
                "file": filename,
                "analysis_id": analysis_id,
                "population": population,
                "plotted_n": len(plotted_keys),
                "plotted_keys": plotted_keys,
                "rendered": rendered,
            }
        )
    return manifest, list(dict.fromkeys(warnings))


def build_study_report(
    study_cfg: Dict[str, Any],
    cohort_flow: Dict[str, Any],
    mirror_info: Optional[Dict[str, Any]],
    analyses_output: Dict[str, Any],
    plots_manifest: Sequence[Dict[str, Any]],
    warnings: Sequence[str],
    status: str,
) -> str:
    """Single-source-of-truth Markdown report directly populated from computed metrics (0 raw dicts)."""
    title = str(study_cfg.get("title", "光伏薄膜与光电材料多步骤统计分析报告"))
    question = str(study_cfg.get("research_question", "评估工艺条件对光伏薄膜器件光电性能（PCE/Voc/Jsc/FF）的影响。"))
    prim_list = analyses_output.get("primary", [])
    sens_by_id = {str(s["analysis_id"]): s for s in analyses_output.get("sensitivity_iqr", [])}

    # Lead paragraph directly answering the research question with headline estimates
    headline_parts: List[str] = []
    for a in prim_list[:3]:
        aid = a["analysis_id"]
        if a["preset"] == "group_compare":
            p_str = f"p = {a['p_value']:.4g}" if a.get("p_value") is not None else "p = N/A"
            headline_parts.append(f"`{aid}`（{a['method']}，n = {a['n']}，{p_str}）")
        elif a["preset"] == "paired_compare":
            headline_parts.append(
                f"`{aid}`（完整配对 n = {a['n_pairs']}，配对均值差 = {a['paired_mean_diff']:.4f}，p = {a['p_value']:.4g}）"
            )
        elif a["preset"] == "ols":
            headline_parts.append(f"`{aid}`（OLS R² = {a['r2']:.4f}，主斜率 = {a['estimate']:.4f}，HC3 p = {a['p_value_hc3']:.4g}）")
        elif a["preset"] == "correlation":
            headline_parts.append(f"`{aid}`（{a['method']} r = {a['r']:.4f}，p = {a['p_value']:.4g}）")

    lines = [
        f"# {title}",
        "",
        f"**核心结论**：针对“{question}”，原始入库 **{cohort_flow['raw_n']}** 条记录经逐笔清洗排除 **{cohort_flow['excluded_n']}** 条后，"
        f"纳入最终分析队列 **n = {cohort_flow['analytic_n']}**。"
        + (f"关键推断结果：{'；'.join(headline_parts)}。" if headline_parts else "")
        + f"本次流水线最终状态为 **{status}**。",
        "",
        "## 一、样本队列流转表",
        "",
        "| 阶段 / 原因 | 记录数 | 说明 |",
        "| --- | --- | --- |",
        f"| 原始导入 (`raw_n`) | {cohort_flow['raw_n']} | 只读加载，保留前导零 ID 与真零值 `0` |",
    ]
    for reason_key, cnt in sorted(cohort_flow.get("excluded_by_reason", {}).items()):
        lines.append(f"| 排除 · `{reason_key}` | -{cnt} | 逐笔记录见 `exclusions.json` |")
    lines.append(f"| 最终分析队列 (`analytic_n`) | {cohort_flow['analytic_n']} | 守恒核验：{'通过' if cohort_flow.get('consistent') else '异常'} |")

    lines.extend(
        [
            "",
            "## 二、主分析（留极值）vs 敏感性分析（1.5×IQR 围栏）对照表",
            "",
            "| 分析 ID | 预设方法 | 主分析 n | 主估计值 | 主分析 p 值 | 95% 置信区间 | 1.5×IQR 敏感性 n | 敏感性 p 值 | 结论稳健性 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for a in prim_list:
        aid = str(a["analysis_id"])
        method = str(a.get("method") or a["preset"])
        est = a.get("estimate")
        if est is None and a["preset"] == "describe":
            est = a["overall"].get("mean")
        est_s = f"{est:.4f}" if isinstance(est, (int, float)) else "-"
        p_s = f"{a['p_value']:.4g}" if isinstance(a.get("p_value"), (int, float)) else "-"
        ci = a.get("ci_95")
        ci_s = f"[{ci[0]:.4f}, {ci[1]:.4f}]" if isinstance(ci, list) and len(ci) == 2 else "-"
        sens = sens_by_id.get(aid)
        if sens and "n" in sens:
            sn = str(sens["n"])
            sp = f"{sens['p_value']:.4g}" if isinstance(sens.get("p_value"), (int, float)) else "-"
            stable = "一致" if sens.get("conclusion_stable", True) else "方向/显著性变化"
        else:
            sn, sp, stable = "-", "-", "N/A"
        lines.append(f"| `{aid}` | `{method}` | {a['n']} | {est_s} | {p_s} | {ci_s} | {sn} | {sp} | {stable} |")

    # Highlight paired vs marginal & OLS diagnostics if present
    paired_notes = [a for a in prim_list if a["preset"] == "paired_compare"]
    if paired_notes:
        lines.extend(["", "### 配对分析（完整配对差 vs 两时点边缘均值差）", ""])
        for pa in paired_notes:
            lines.append(
                f"- `{pa['analysis_id']}`：完整配对 **n = {pa['n_pairs']}**（前均值 `{pa['paired_pre_mean']:.4f}` → 后均值 `{pa['paired_post_mean']:.4f}`，"
                f"配对均值差 `{pa['paired_mean_diff']:.4f}`）；全样本边缘均值（前 n={pa['marginal_pre_n']} 均值 `{pa['marginal_pre_mean']:.4f}`，"
                f"后 n={pa['marginal_post_n']} 均值 `{pa['marginal_post_mean']:.4f}`，边缘均值差 `{pa['marginal_mean_diff']:.4f}`）。"
            )

    ols_notes = [a for a in prim_list if a["preset"] == "ols"]
    if ols_notes:
        lines.extend(["", "### 回归稳健性诊断（HC3 / Cook's D / Ramsey RESET-2）", ""])
        for oa in ols_notes:
            rf = oa.get("cooks_d_refit")
            rf_txt = f"剔除 {len(oa['influential_keys'])} 个高影响点后重拟合 R² = `{rf['r2']:.4f}`" if rf else "无超出 `4/n` 阈值的高影响点"
            lines.append(
                f"- `{oa['analysis_id']}`：R² = `{oa['r2']:.4f}`，HC3 稳健 p = `{oa['p_value_hc3']:.4g}`，"
                f"RESET-2 p = `{oa['ramsey_reset2']['p_value']:.4g}`；{rf_txt}。"
            )

    lines.extend(["", "## 三、图表成员同源绑定与双源镜像核对", ""])
    if plots_manifest:
        lines.extend(["| 图表 ID | 文件 | 绑定对象 / 总体 | 绘制样本数 |", "| --- | --- | --- | --- |"])
        for pm in plots_manifest:
            lines.append(f"| `{pm['plot_id']}` | `{pm['file']}` | `{pm['population']}` | {pm['plotted_n']} |")
    else:
        lines.append("- 本次配置未声明输出图表。")

    if mirror_info is not None:
        lines.append("")
        lines.append(
            f"- **双源镜像核对（严禁拼接翻倍样本）**：主表 `{mirror_info['primary_n']}` 行 vs 镜像表 `{mirror_info['mirror_n']}` 行，"
            f"共同主键 `{mirror_info['common_keys']}`，仅主表 `{len(mirror_info['only_in_primary'])}`，仅镜像 `{len(mirror_info['only_in_mirror'])}`，"
            f"单元格差异 `{mirror_info['cell_diff_count']}` 处。"
        )

    lines.extend(["", "## 四、局限与软告警", ""])
    if warnings:
        for w in warnings:
            lines.append(f"- 软告警：`{w}`")
    else:
        lines.append("- 本次分析未触发任何软告警。")
    lines.append("- 局限说明：观察性/小样本工艺对比受批次与封装条件约束，主分析保留真实极值，敏感性分析以 1.5×IQR 围栏与 Cook's D > 4/n 交叉验证。")
    lines.append("")
    return "\n".join(lines)


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-study-flow."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/study_flow_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/study_flow_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def execute_pipeline_from_raw(input_dir: Path, study_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Reproducible raw-to-metrics execution used by both `run` and independent `audit`."""
    primary_tbl = load_source(study_cfg["primary_source"], input_dir)
    rows = primary_tbl["rows"]
    join_info = None

    for jspec in study_cfg.get("joins", []):
        right_tbl = load_source(jspec["source"], input_dir)
        rows, join_info = safe_join_tables(
            rows,
            right_tbl["rows"],
            jspec["on"] if isinstance(jspec["on"], list) else [jspec["on"]],
            how=str(jspec.get("how", "left")),
            allow_many_to_many=bool(jspec.get("allow_many_to_many", False)),
        )

    mirror_info = None
    mirror_warnings: List[str] = []
    if study_cfg.get("mirror_source"):
        mirror_tbl = load_source(study_cfg["mirror_source"], input_dir)
        mirror_info = reconcile_mirror_sources(
            primary_tbl["rows"],
            mirror_tbl["rows"],
            key_col=str(study_cfg.get("id_col", "device_id")),
            numeric_cols=study_cfg.get("numeric_cols") or [],
        )
        if not mirror_info["exact_match"]:
            mirror_warnings.append(
                f"mirror_discrepancy:only_primary={len(mirror_info['only_in_primary'])},only_mirror={len(mirror_info['only_in_mirror'])},cell_diffs={mirror_info['cell_diff_count']}"
            )

    cleaned = clean_and_prepare_cohort(rows, study_cfg)
    analyses_output = run_all_analyses(cleaned["rows"], study_cfg.get("analyses", []))
    return {
        "rows": cleaned["rows"],
        "cohort_flow": cleaned["cohort_flow"],
        "exclusions": cleaned["exclusions"],
        "join_info": join_info,
        "mirror_info": mirror_info,
        "analyses": analyses_output,
        "warnings": list(dict.fromkeys(cleaned["warnings"] + mirror_warnings)),
    }


def _close(a: Any, b: Any, tol: float = 1e-4) -> bool:
    if a is None and b is None:
        return True
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return False
    return abs(float(a) - float(b)) <= max(tol, tol * abs(float(b)))


def audit_outputs_against_raw(
    input_dir: Path,
    output_dir: Path,
    work_dir: Path,
    study_cfg: Dict[str, Any],
    case_data: Optional[Dict[str, Any]] = None,
    verify_hashes: bool = True,
) -> Dict[str, Any]:
    """Independent tamper-resistant auditor: recomputes metrics directly from raw /input even with verify_hashes=False."""
    hard_errors: List[str] = []
    warnings: List[str] = []

    if not verify_hashes:
        warnings.append("hash_check_disabled_running_full_raw_recomputation")

    # Locate metrics.json & plots_manifest.json in output_dir or work_dir
    metrics_p = output_dir / "metrics.json" if (output_dir / "metrics.json").is_file() else work_dir / "metrics.json"
    if not metrics_p.is_file():
        return {"status": "partial", "passed": False, "hard_errors": ["missing_metrics_json"], "warnings": warnings}
    reported_metrics = json.loads(metrics_p.read_text(encoding="utf-8"))

    # Independent full recomputation straight from read-only /input
    try:
        recomp = execute_pipeline_from_raw(input_dir, study_cfg)
    except Exception as exc:
        return {"status": "partial", "passed": False, "hard_errors": [f"raw_recompute_failed:{exc}"], "warnings": warnings}

    # 1. Verify cohort flow denominators
    rep_flow = reported_metrics.get("cohort_flow") or {}
    rec_flow = recomp["cohort_flow"]
    for field in ("raw_n", "excluded_n", "analytic_n"):
        if rep_flow.get(field) != rec_flow.get(field):
            hard_errors.append(f"cohort_denominator_mismatch:{field}:reported={rep_flow.get(field)},recomputed={rec_flow.get(field)}")

    # 2. Verify every primary analysis: n, estimate, stat, p_value, CI half-width, included_keys
    rep_prim = {str(a["analysis_id"]): a for a in reported_metrics.get("analyses", {}).get("primary", [])}
    rec_prim = {str(a["analysis_id"]): a for a in recomp["analyses"]["primary"]}

    for aid, rec in rec_prim.items():
        rep = rep_prim.get(aid)
        if rep is None:
            hard_errors.append(f"missing_reported_analysis:{aid}")
            continue
        if rep.get("n") != rec.get("n"):
            hard_errors.append(f"analysis_n_mismatch:{aid}:reported={rep.get('n')},recomputed={rec.get('n')}")
        if set(rep.get("included_keys", [])) != set(rec.get("included_keys", [])):
            hard_errors.append(f"analysis_members_mismatch:{aid}")
        for num_field in ("estimate", "stat", "p_value", "p_value_hc3", "r2", "paired_mean_diff", "marginal_mean_diff"):
            if num_field in rec and rec[num_field] is not None:
                if not _close(rep.get(num_field), rec[num_field], tol=1e-4):
                    hard_errors.append(
                        f"metric_tamper_or_drift:{aid}:{num_field}:reported={rep.get(num_field)},recomputed={rec[num_field]}"
                    )
        # Explicit CI half-width & endpoint check
        for ci_field in ("ci_95", "ci_95_hc3", "or_ci_95", "rd_ci_95"):
            rec_ci = rec.get(ci_field)
            if isinstance(rec_ci, list) and len(rec_ci) == 2:
                rep_ci = rep.get(ci_field)
                if not (isinstance(rep_ci, list) and len(rep_ci) == 2):
                    hard_errors.append(f"ci_missing:{aid}:{ci_field}")
                else:
                    rec_hw = (rec_ci[1] - rec_ci[0]) / 2.0
                    rep_hw = (rep_ci[1] - rep_ci[0]) / 2.0
                    if not (_close(rep_ci[0], rec_ci[0], 1e-4) and _close(rep_ci[1], rec_ci[1], 1e-4) and _close(rep_hw, rec_hw, 1e-4)):
                        hard_errors.append(
                            f"ci_halfwidth_mismatch:{aid}:{ci_field}:reported={rep_ci},recomputed={rec_ci}"
                        )

    # 3. Verify inferential plots match analysis included_keys strictly
    pm_p = output_dir / "plots_manifest.json" if (output_dir / "plots_manifest.json").is_file() else work_dir / "plots_manifest.json"
    if pm_p.is_file():
        plots_manifest = json.loads(pm_p.read_text(encoding="utf-8"))
        for pm in plots_manifest:
            aid = pm.get("analysis_id")
            if aid and str(aid) in rec_prim:
                expected_keys = set(rec_prim[str(aid)]["included_keys"])
                plotted_keys = set(pm.get("plotted_keys", []))
                if plotted_keys != expected_keys or pm.get("plotted_n") != len(expected_keys):
                    hard_errors.append(
                        f"plot_test_member_mismatch:{pm.get('plot_id')}:plotted={len(plotted_keys)},expected={len(expected_keys)}"
                    )

    # 4. Cross-check report.md contains analytic_n and has no raw Python dict dumps
    rep_md_p = output_dir / "report.md" if (output_dir / "report.md").is_file() else work_dir / "report.md"
    if rep_md_p.is_file():
        md_text = rep_md_p.read_text(encoding="utf-8")
        if f"n = {rec_flow['analytic_n']}" not in md_text and f"| {rec_flow['analytic_n']} |" not in md_text:
            hard_errors.append("report_analytic_n_mismatch")
        if "{'analysis_id':" in md_text or "{'raw_n':" in md_text:
            hard_errors.append("report_contains_raw_python_dict")

    # 5. Dynamic output_contract required_files real check
    contract = (case_data or {}).get("output_contract") or {}
    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables") or []
    missing_req = []
    for item in req_raw:
        rel = item if isinstance(item, str) else (item.get("path") or item.get("file") or item.get("name"))
        if rel and rel != "result.json":
            fp = output_dir / str(rel)
            if not (fp.is_file() and fp.stat().st_size > 0):
                missing_req.append(str(rel))
    if missing_req:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing_req)}")

    passed = len(hard_errors) == 0
    return {
        "status": "completed" if passed else "partial",
        "passed": passed,
        "verified_analyses": len(rec_prim),
        "raw_recomputation_performed": True,
        "hash_check_enabled": verify_hashes,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


def package_study_outputs(
    output_dir: Path,
    work_dir: Path,
    case_data: Optional[Dict[str, Any]],
    study_cfg: Dict[str, Any],
    exec_result: Dict[str, Any],
    plots_manifest: Sequence[Dict[str, Any]],
    extra_warnings: Sequence[str],
    reproduce_args: Sequence[str],
) -> Dict[str, Any]:
    """Write single-source metrics, exclusions, report, reproduce.py, and result.json honoring allowed_files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    contract = (case_data or {}).get("output_contract") or {}
    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables")
    required_files: List[str] = []
    if isinstance(req_raw, list) and req_raw:
        for item in req_raw:
            rel = item if isinstance(item, str) else (item.get("path") or item.get("file") or item.get("name") if isinstance(item, dict) else None)
            if rel:
                required_files.append(str(rel).replace("\\", "/"))
    else:
        required_files = ["metrics.json", "exclusions.json", "report.md", "reproduce.py", "result.json"]
    if "result.json" not in required_files:
        required_files.append("result.json")

    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    warnings = list(dict.fromkeys(list(exec_result.get("warnings", [])) + list(extra_warnings)))
    hard_errors: List[str] = []
    if exec_result["cohort_flow"]["analytic_n"] == 0:
        hard_errors.append("zero_analytic_rows")

    metrics_payload = {
        "case_id": (case_data or {}).get("case_id"),
        "cohort_flow": exec_result["cohort_flow"],
        "join_info": exec_result["join_info"],
        "mirror_reconciliation": exec_result["mirror_info"],
        "analyses": exec_result["analyses"],
        "warnings": warnings,
    }
    _dest("metrics.json").write_text(json.dumps(metrics_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _dest("exclusions.json").write_text(json.dumps({"cohort_flow": exec_result["cohort_flow"], "exclusions": exec_result["exclusions"]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _dest("analysis_members.json").write_text(json.dumps(exec_result["analyses"]["member_keys"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _dest("plots_manifest.json").write_text(json.dumps(list(plots_manifest), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    tentative_status = "completed" if not hard_errors else "partial"
    report_md = build_study_report(
        study_cfg, exec_result["cohort_flow"], exec_result["mirror_info"], exec_result["analyses"], plots_manifest, warnings, tentative_status
    )
    _dest("report.md").write_text(report_md, encoding="utf-8", newline="\n")
    write_reproduce_script(_dest("reproduce.py"), reproduce_args)

    # Real dynamic all_present check
    present_files: List[str] = []
    missing_files: List[str] = []
    for rf in required_files:
        if rf == "result.json":
            present_files.append(rf)
            continue
        fp = output_dir / rf
        if fp.is_file() and fp.stat().st_size > 0:
            present_files.append(rf)
        else:
            missing_files.append(rf)
    if missing_files:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing_files)}")

    all_present = len(missing_files) == 0
    final_status = "completed" if (len(hard_errors) == 0 and all_present) else "partial"

    result_payload = {
        "case_id": (case_data or {}).get("case_id"),
        "status": final_status,
        "cohort_flow": exec_result["cohort_flow"],
        "analyses_count": len(exec_result["analyses"]["primary"]),
        "plots_count": len(plots_manifest),
        "deliverables": {
            "required_files": required_files,
            "present_files": present_files,
            "missing_files": missing_files,
            "all_present": all_present,
            "allowed_files": sorted(allowed_set) if allowed_set is not None else None,
        },
        "warnings": warnings,
        "hard_errors": hard_errors,
    }
    (output_dir / "result.json").write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return result_payload

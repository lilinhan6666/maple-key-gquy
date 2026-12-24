"""Scientific text equivalence, labels_check.json verification, dynamic contract IO, and clean delivery."""

import sys

sys.dont_write_bytecode = True

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Safe Unicode equivalence folds (visually identical characters ONLY).
# STRICTLY NEVER fold subscripts/superscripts (CO₂ != CO2, mA/cm² != mA/cm2, cm⁻² != cm-2).
SAFE_CHAR_FOLDS = {
    "\u00b5": "\u03bc",  # MICRO SIGN µ -> GREEK SMALL LETTER MU μ
    "\u2103": "\u00b0C",  # DEGREE CELSIUS ℃ -> °C
    "\u2212": "-",  # MINUS SIGN − -> ASCII hyphen -
    "\u2013": "-",  # EN DASH – -> ASCII hyphen -
    "\u2014": "-",  # EM DASH — -> ASCII hyphen -
    "\u00a0": " ",  # NBSP -> space
    "\u2009": " ",  # THIN SPACE -> space
}

SUB_SUPER_CHARS = set("₀₁₂₃₄₅₆₇₈₉₊₋⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")


def normalize_scientific_text(text: str) -> str:
    """Fold visually equivalent symbols while strictly preserving subscripts/superscripts."""
    out = text or ""
    for src, dst in SAFE_CHAR_FOLDS.items():
        out = out.replace(src, dst)
    lines = [" ".join(line.split()) for line in out.strip().splitlines() if line.strip()]
    return "\n".join(lines)


def scientific_text_equal(expected: str, observed: str) -> Tuple[bool, str]:
    """Compare expected vs observed text with strict subscript/superscript enforcement."""
    exp_n = normalize_scientific_text(expected)
    obs_n = normalize_scientific_text(observed)
    if exp_n == obs_n:
        return True, "exact_or_safe_fold_match"
    # Allow single-line vs multi-line whitespace difference ONLY if expected has no forced break
    if "\n" not in exp_n and " ".join(exp_n.split()) == " ".join(obs_n.split()):
        return True, "whitespace_normalized_match"
    # Diagnose flattened sub/superscript mismatch explicitly
    exp_subs = [c for c in exp_n if c in SUB_SUPER_CHARS]
    obs_subs = [c for c in obs_n if c in SUB_SUPER_CHARS]
    if exp_subs and exp_subs != obs_subs:
        return False, "sub_superscript_mismatch"
    return False, "text_content_mismatch"


def verify_label_observations(
    plan: Dict[str, Any],
    observations: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Validate independent observed_text / erased flags against compiled edit plan."""
    obs_by_id: Dict[str, Dict[str, Any]] = {}
    for item in observations:
        if isinstance(item, dict) and item.get("id") is not None:
            obs_by_id[str(item["id"])] = item

    checks: List[Dict[str, Any]] = []
    hard_errors: List[str] = []
    warnings: List[str] = []

    for edit in plan.get("edits", []):
        eid = str(edit["id"])
        action = str(edit["action"])
        expected = "" if action == "erase" else str(edit.get("target_text", edit.get("source_text", "")))
        obs = obs_by_id.get(eid)
        if obs is None:
            checks.append(
                {
                    "id": eid,
                    "action": action,
                    "expected_text": expected,
                    "observed_text": None,
                    "erased": False,
                    "status": "unverified",
                    "reason": "missing_observation",
                }
            )
            hard_errors.append(f"unverified_label:{eid}")
            continue

        obs_text = str(obs.get("observed_text") or "")
        erased_flag = bool(obs.get("erased", False))

        if action == "erase":
            ok = erased_flag and (obs_text.strip() == "")
            reason = "cleanly_erased" if ok else "erasure_incomplete"
        else:
            ok, reason = scientific_text_equal(expected, obs_text)

        checks.append(
            {
                "id": eid,
                "action": action,
                "scenario": edit.get("scenario"),
                "expected_text": expected,
                "observed_text": obs_text,
                "erased": erased_flag,
                "status": "verified" if ok else "failed",
                "reason": reason,
            }
        )
        if not ok:
            hard_errors.append(f"label_mismatch:{eid}:{reason}")

    verified_count = sum(1 for c in checks if c["status"] == "verified")
    failed_count = sum(1 for c in checks if c["status"] == "failed")
    unverified_count = sum(1 for c in checks if c["status"] == "unverified")

    return {
        "passed": len(hard_errors) == 0 and len(checks) > 0,
        "total_labels": len(checks),
        "verified_count": verified_count,
        "failed_count": failed_count,
        "unverified_count": unverified_count,
        "checks": checks,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


def extract_contract_requirements(case_data: Optional[Dict[str, Any]], default_figure_name: str) -> Dict[str, Any]:
    """Dynamically parse /input/case.json output_contract and aliases."""
    contract = (case_data or {}).get("output_contract") or {}
    req_raw = (
        contract.get("required_files")
        or contract.get("files")
        or contract.get("deliverables")
        or [default_figure_name, "labels_check.json", "result.json"]
    )
    required_files: List[str] = []
    for item in req_raw:
        if isinstance(item, str):
            required_files.append(item)
        elif isinstance(item, dict):
            path = item.get("path") or item.get("file") or item.get("name")
            if path:
                required_files.append(str(path))
    if "result.json" not in required_files:
        required_files.append("result.json")

    allowed_raw = contract.get("allowed_files")
    allowed_files: Optional[List[str]] = None
    if isinstance(allowed_raw, list) and allowed_raw:
        allowed_files = [str(x) for x in allowed_raw]
        if "result.json" not in allowed_files:
            allowed_files.append("result.json")

    figure_target = default_figure_name
    for rf in required_files:
        if rf.lower().endswith((".png", ".svg", ".jpg", ".jpeg")):
            figure_target = rf
            break

    return {
        "case_id": (case_data or {}).get("case_id"),
        "required_files": required_files,
        "allowed_files": allowed_files,
        "figure_target": figure_target,
    }


def build_markdown_report(
    case_id: Optional[str],
    plan: Dict[str, Any],
    struct_audit: Dict[str, Any],
    labels_check: Dict[str, Any],
    warnings: Sequence[str],
    status: str,
) -> str:
    """Render natural-language + Markdown table summary (zero raw Python dict dumps)."""
    lines = [
        f"# 光伏科研图文字修正与双语排版核验报告 ({case_id or 'pv-label-refine'})",
        "",
        f"本次任务采用 `{plan.get('channel', 'native_image_edit')}` 通道完成图像文字修正，"
        f"目标语言锁定为 **{str(plan.get('target_language', 'en')).upper()}**"
        f"（判定依据：`{plan.get('language_lock_reason', 'locked')}`），"
        f"共核验 **{labels_check.get('total_labels', 0)}** 项标签，"
        f"通过 **{labels_check.get('verified_count', 0)}** 项，最终状态为 **{status}**。",
        "",
        "## 结构保真与画布审计",
        "",
        "| 指标 | 实测值 | 阈值 / 规则 | 结论 |",
        "| --- | --- | --- | --- |",
    ]
    if "grid_corr" in struct_audit:
        lines.append(
            f"| 64×64 非编辑区灰度相关 (`grid_corr`) | {struct_audit['grid_corr']:.4f} | >= {struct_audit['grid_corr_threshold']:.2f} | "
            f"{'通过' if struct_audit['grid_corr'] >= struct_audit['grid_corr_threshold'] else '未通过'} |"
        )
        lines.append(
            f"| 64×64 全局色彩余弦 (`color_cos`) | {struct_audit['color_cos']:.4f} | >= {struct_audit['color_cos_threshold']:.2f} | "
            f"{'通过' if struct_audit['color_cos'] >= struct_audit['color_cos_threshold'] else '未通过'} |"
        )
        lines.append(
            f"| 宽高比漂移 (`aspect_ratio_drift`) | {struct_audit['aspect_ratio_drift']:.4f} | <= 0.0500 | "
            f"{'通过' if struct_audit['aspect_ratio_drift'] <= 0.05 else '越界'} |"
        )
    else:
        lines.append("| 通道类型 | 纯矢量 SVG `<text>` 原位改字 | 零栅格重采样失真 | 通过 |")

    lines.extend(
        [
            "",
            "## 标签逐项实读核验明细",
            "",
            "| 标签 ID | 动作 | 预期文本 | 实读文本 | 状态 | 判定说明 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for chk in labels_check.get("checks", []):
        exp = str(chk.get("expected_text") or "").replace("\n", " / ").replace("|", "\\|")
        obs = ("已擦除" if chk.get("erased") else str(chk.get("observed_text") or "")).replace("\n", " / ").replace("|", "\\|")
        lines.append(
            f"| `{chk['id']}` | `{chk['action']}` | {exp or '-'} | {obs or '-'} | `{chk['status']}` | `{chk['reason']}` |"
        )

    lines.append("")
    lines.append("## 软告警与注意事项")
    lines.append("")
    if warnings:
        for w in warnings:
            lines.append(f"- `{w}`")
    else:
        lines.append("- 本次核验未触发任何软告警。")
    lines.append("")
    return "\n".join(lines)


def write_reproduce_script(dest: Path, cli_rel: str, command_args: Sequence[str]) -> None:
    """Write standalone reproducible runner script."""
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible verification script for pv-label-refine."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "{cli_rel}").is_file()), Path("."))
    cli = pkg / "{cli_rel}"
    cmd = [sys.executable, "-B", str(cli)] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def deliver_outputs(
    output_dir: Path,
    work_dir: Path,
    candidate_figure: Path,
    case_data: Optional[Dict[str, Any]],
    plan: Dict[str, Any],
    struct_audit: Dict[str, Any],
    labels_check: Dict[str, Any],
    extra_warnings: Sequence[str],
    extra_hard_errors: Sequence[str],
    reproduce_args: Sequence[str],
) -> Dict[str, Any]:
    """Assemble clean /app/output artifacts, compute real all_present, and emit result.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    default_fig = f"refined{candidate_figure.suffix.lower() or '.png'}"
    req_info = extract_contract_requirements(case_data, default_fig)
    allowed_set = set(req_info["allowed_files"]) if req_info["allowed_files"] is not None else None

    warnings: List[str] = []
    for src_w in (
        plan.get("warnings", []),
        struct_audit.get("warnings", []),
        labels_check.get("warnings", []),
        extra_warnings,
    ):
        for w in src_w:
            if w not in warnings:
                warnings.append(str(w))

    hard_errors: List[str] = []
    for src_e in (
        plan.get("hard_errors", []),
        struct_audit.get("hard_errors", []),
        labels_check.get("hard_errors", []),
        extra_hard_errors,
    ):
        for e in src_e:
            if e not in hard_errors:
                hard_errors.append(str(e))

    # 1. Copy final figure into output_dir (respecting contract figure filename)
    fig_rel = req_info["figure_target"]
    fig_dest = output_dir / fig_rel
    fig_dest.parent.mkdir(parents=True, exist_ok=True)
    if candidate_figure.is_file():
        if candidate_figure.resolve() != fig_dest.resolve():
            shutil.copy2(candidate_figure, fig_dest)
    else:
        hard_errors.append(f"missing_candidate_figure:{candidate_figure}")

    # 2. Write labels_check.json (into output if allowed/default, else work)
    labels_dest = output_dir / "labels_check.json" if (allowed_set is None or "labels_check.json" in allowed_set) else work_dir / "labels_check.json"
    labels_dest.write_text(json.dumps(labels_check, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    # 3. Write report.md and reproduce.py (into output when allowed_files is absent or lists them; else /app/work)
    tentative_status = "completed" if len(hard_errors) == 0 else "partial"
    report_md = build_markdown_report(req_info["case_id"], plan, struct_audit, labels_check, warnings, tentative_status)
    report_dest = output_dir / "report.md" if (allowed_set is None or "report.md" in allowed_set) else work_dir / "report.md"
    report_dest.write_text(report_md, encoding="utf-8", newline="\n")

    repro_dest = output_dir / "reproduce.py" if (allowed_set is None or "reproduce.py" in allowed_set) else work_dir / "reproduce.py"
    write_reproduce_script(repro_dest, "scripts/label_refine_cli.py", reproduce_args)

    # 4. Dynamically compute real all_present against output_contract (never hardcode True)
    result_path = output_dir / "result.json"
    missing_required: List[str] = []
    present_files: List[str] = []
    for rel in req_info["required_files"]:
        if rel == "result.json":
            present_files.append(rel)
            continue
        fp = output_dir / rel
        if fp.is_file() and fp.stat().st_size > 0:
            present_files.append(rel)
        else:
            missing_required.append(rel)

    if missing_required:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing_required)}")

    all_present = len(missing_required) == 0
    final_status = "completed" if (len(hard_errors) == 0 and all_present) else "partial"

    result_payload = {
        "case_id": req_info["case_id"],
        "status": final_status,
        "channel": plan.get("channel"),
        "target_language": plan.get("target_language"),
        "deliverables": {
            "required_files": req_info["required_files"],
            "present_files": present_files,
            "missing_files": missing_required,
            "all_present": all_present,
            "allowed_files": req_info["allowed_files"],
        },
        "structural_audit": {
            "passed": bool(struct_audit.get("passed", False)),
            "grid_corr": struct_audit.get("grid_corr"),
            "color_cos": struct_audit.get("color_cos"),
            "aspect_ratio_drift": struct_audit.get("aspect_ratio_drift"),
            "crops_count": len(struct_audit.get("crops", [])),
        },
        "labels_summary": {
            "total": labels_check.get("total_labels", 0),
            "verified": labels_check.get("verified_count", 0),
            "failed": labels_check.get("failed_count", 0),
            "unverified": labels_check.get("unverified_count", 0),
        },
        "warnings": warnings,
        "hard_errors": hard_errors,
    }
    result_path.write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return result_payload

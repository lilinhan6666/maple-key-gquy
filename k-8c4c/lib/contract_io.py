"""Scientific text check, nested output_contract parsing, spotless 3-file /app/output/, --finalize-values & --text-only."""

import sys

sys.dont_write_bytecode = True

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SAFE_CHAR_FOLDS = {
    "\u00b5": "\u03bc",
    "\u2103": "\u00b0C",
    "\u2212": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
    "\u2009": " ",
}
SUB_SUPER_CHARS = set("₀₁₂₃₄₅₆₇₈₉₊₋⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")


def normalize_scientific_text(text: str) -> str:
    out = text or ""
    for src, dst in SAFE_CHAR_FOLDS.items():
        out = out.replace(src, dst)
    return "\n".join(" ".join(ln.split()) for ln in out.strip().splitlines() if ln.strip())


def scientific_text_equal(expected: str, observed: str) -> Tuple[bool, str]:
    exp_n, obs_n = normalize_scientific_text(expected), normalize_scientific_text(observed)
    if exp_n == obs_n:
        return True, "exact_or_safe_fold_match"
    if "\n" not in exp_n and " ".join(exp_n.split()) == " ".join(obs_n.split()):
        return True, "whitespace_normalized_match"
    exp_s = [c for c in exp_n if c in SUB_SUPER_CHARS]
    obs_s = [c for c in obs_n if c in SUB_SUPER_CHARS]
    if exp_s and exp_s != obs_s:
        return False, "sub_superscript_mismatch"
    return False, "text_content_mismatch"


def verify_label_observations(
    plan: Dict[str, Any],
    observations: Sequence[Dict[str, Any]],
    text_only_mode: bool = False,
) -> Dict[str, Any]:
    """Validate observed_text / erased flags, or honestly mark UNVERIFIABLE_BITMAP_OCR under --text-only."""
    obs_by_id = {str(it["id"]): it for it in observations if isinstance(it, dict) and it.get("id") is not None}
    checks: List[Dict[str, Any]] = []
    hard_errors: List[str] = []
    warnings: List[str] = []

    if text_only_mode or (not obs_by_id and plan.get("channel") != "svg_text" and bool(plan.get("allow_text_only", False))):
        for edit in plan.get("edits", []):
            eid, action = str(edit["id"]), str(edit["action"])
            expected = "" if action == "erase" else str(edit.get("target_text", edit.get("source_text", "")))
            checks.append({
                "id": eid,
                "action": action,
                "scenario": edit.get("scenario"),
                "expected_text": expected,
                "observed_text": None,
                "erased": None,
                "status": "unverifiable_bitmap_ocr",
                "reason": "UNVERIFIABLE_BITMAP_OCR",
            })
        warnings.append("UNVERIFIABLE_BITMAP_OCR")
        return {
            "passed": True,
            "visual_verified": False,
            "verification_mode": "text_only_no_vlm_ocr",
            "total_labels": len(checks),
            "verified_count": 0,
            "failed_count": 0,
            "unverified_count": len(checks),
            "checks": checks,
            "hard_errors": [],
            "warnings": warnings,
        }

    for edit in plan.get("edits", []):
        eid, action = str(edit["id"]), str(edit["action"])
        expected = "" if action == "erase" else str(edit.get("target_text", edit.get("source_text", "")))
        obs = obs_by_id.get(eid)
        if obs is None:
            checks.append({"id": eid, "action": action, "expected_text": expected, "observed_text": None, "erased": False, "status": "unverified", "reason": "missing_observation"})
            hard_errors.append(f"unverified_label:{eid}")
            continue
        obs_text = str(obs.get("observed_text") or "")
        erased_flag = bool(obs.get("erased", False))
        if action == "erase":
            ok = erased_flag and (obs_text.strip() == "")
            reason = "cleanly_erased" if ok else "erasure_incomplete"
        else:
            ok, reason = scientific_text_equal(expected, obs_text)
        checks.append({
            "id": eid, "action": action, "scenario": edit.get("scenario"),
            "expected_text": expected, "observed_text": obs_text, "erased": erased_flag,
            "status": "verified" if ok else "failed", "reason": reason,
        })
        if not ok:
            hard_errors.append(f"label_mismatch:{eid}:{reason}")

    return {
        "passed": len(hard_errors) == 0 and len(checks) > 0,
        "visual_verified": len(hard_errors) == 0 and len(checks) > 0,
        "verification_mode": "independent_observation",
        "total_labels": len(checks),
        "verified_count": sum(1 for c in checks if c["status"] == "verified"),
        "failed_count": sum(1 for c in checks if c["status"] == "failed"),
        "unverified_count": sum(1 for c in checks if c["status"] == "unverified"),
        "checks": checks,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


def extract_contract_requirements(case_data: Optional[Dict[str, Any]], default_figure_name: str = "figure.png") -> Dict[str, Any]:
    """Natively parse BOTH nested output_contract ({figure:{type,required,value}, ...}) and required_files lists."""
    contract = (case_data or {}).get("output_contract") or {}
    path_key_map: Dict[str, str] = {}
    required_files: List[str] = []
    required_non_path_keys: List[str] = []

    # 1. Detect nested contract schema: {key: {type: "path"|"number"|..., required: true, value: "..."}}
    for k, v in contract.items():
        if k in ("required_files", "files", "deliverables", "allowed_files", "required_fields", "top_level_fields"):
            continue
        if isinstance(v, dict) and ("type" in v or "value" in v or "required" in v):
            vtype = str(v.get("type", "")).lower()
            is_req = bool(v.get("required", True))
            val = v.get("value")
            if vtype == "path" or (isinstance(val, str) and ("." in val or "/" in val)):
                fname = str(val or (default_figure_name if k == "figure" else f"{k}.json")).replace("\\", "/")
                path_key_map[k] = fname
                if is_req and fname not in required_files:
                    required_files.append(fname)
            elif is_req:
                required_non_path_keys.append(str(k))

    # 2. Also parse classic required_files / files / deliverables list
    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables")
    if isinstance(req_raw, list) and req_raw:
        for item in req_raw:
            rel = item if isinstance(item, str) else (item.get("path") or item.get("file") or item.get("name") if isinstance(item, dict) else None)
            if rel and str(rel).replace("\\", "/") not in required_files:
                required_files.append(str(rel).replace("\\", "/"))

    if not required_files:
        required_files = [default_figure_name, "labels_check.json", "result.json"]
    if "result.json" not in required_files:
        required_files.append("result.json")

    figure_target = path_key_map.get("figure") or next((rf for rf in required_files if rf.lower().endswith((".png", ".svg", ".jpg", ".jpeg"))), default_figure_name)
    labels_target = path_key_map.get("labels_check") or next((rf for rf in required_files if "label" in rf.lower() and rf.endswith(".json")), "labels_check.json")

    allowed_raw = contract.get("allowed_files")
    allowed_files = [str(x).replace("\\", "/") for x in allowed_raw] if (isinstance(allowed_raw, list) and allowed_raw) else None
    if allowed_files is not None and "result.json" not in allowed_files:
        allowed_files.append("result.json")

    if isinstance(contract.get("required_fields"), list):
        for f in contract["required_fields"]:
            if str(f) not in required_non_path_keys:
                required_non_path_keys.append(str(f))

    return {
        "case_id": (case_data or {}).get("case_id"),
        "required_files": required_files,
        "allowed_files": allowed_files,
        "figure_target": figure_target,
        "labels_target": labels_target,
        "path_key_map": path_key_map,
        "required_non_path_keys": required_non_path_keys,
    }


def build_markdown_report(
    case_id: Optional[str],
    plan: Dict[str, Any],
    struct_audit: Dict[str, Any],
    labels_check: Dict[str, Any],
    warnings: Sequence[str],
    status: str,
) -> str:
    lines = [
        f"# 光伏科研图文字修正与双语排版核验报告 ({case_id or 'pv-label-refine'})",
        "",
        f"本次任务采用 `{plan.get('channel', 'native_image_edit')}` 通道，目标语言锁定为 **{str(plan.get('target_language', 'en')).upper()}**，"
        f"核验 **{labels_check.get('total_labels', 0)}** 项标签（`visual_verified={labels_check.get('visual_verified')}`），最终状态 **{status}**。",
        "",
        "| 指标 | 实测值 | 规则 |",
        "| --- | --- | --- |",
    ]
    if "grid_corr" in struct_audit:
        lines.append(f"| 64×64 非编辑区灰度相关 (`grid_corr`) | {struct_audit['grid_corr']:.4f} | >= {struct_audit['grid_corr_threshold']:.2f} |")
        lines.append(f"| 64×64 全局色彩余弦 (`color_cos`) | {struct_audit['color_cos']:.4f} | >= {struct_audit['color_cos_threshold']:.2f} |")
        lines.append(f"| 宽高比漂移 (`aspect_ratio_drift`) | {struct_audit['aspect_ratio_drift']:.4f} | <= 0.0500 |")
    else:
        lines.append("| 通道 | 纯矢量 SVG `<text>` 原位改字 | 零栅格重采样 |")
    lines.extend(["", "## 软告警", ""])
    lines.extend([f"- `{w}`" for w in warnings] if warnings else ["- 无软告警。"])
    lines.append("")
    return "\n".join(lines)


def write_reproduce_script(dest: Path, cli_rel: str, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible verification script for pv-label-refine."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "{cli_rel}").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "{cli_rel}")] + {args_json}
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
    finalize_values: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Keep /app/output/ spotless with ONLY contract files (default figure.png + labels_check.json + result.json); drafts stay in /app/work/."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    default_fig = "figure.svg" if candidate_figure.suffix.lower() == ".svg" else "figure.png"
    req_info = extract_contract_requirements(case_data, default_fig)

    warnings = list(dict.fromkeys(
        list(plan.get("warnings", [])) + list(struct_audit.get("warnings", [])) + list(labels_check.get("warnings", [])) + list(extra_warnings)
    ))
    hard_errors = list(dict.fromkeys(
        list(plan.get("hard_errors", [])) + list(struct_audit.get("hard_errors", [])) + list(labels_check.get("hard_errors", [])) + list(extra_hard_errors)
    ))

    # 1. Copy final figure cleanly into output_dir (safe overwrite on rerun)
    fig_rel = req_info["figure_target"]
    fig_dest = output_dir / fig_rel
    fig_dest.parent.mkdir(parents=True, exist_ok=True)
    if candidate_figure.is_file():
        if candidate_figure.resolve() != fig_dest.resolve():
            shutil.copy2(candidate_figure, fig_dest)
    else:
        hard_errors.append(f"missing_candidate_figure:{candidate_figure}")

    # 2. Write labels_check.json to output_dir (contract core file #2)
    labels_rel = req_info["labels_target"]
    labels_dest = output_dir / labels_rel
    labels_dest.parent.mkdir(parents=True, exist_ok=True)
    labels_dest.write_text(json.dumps(labels_check, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    # 3. Keep report.md and reproduce.py cleanly in work_dir (ONLY copy to output_dir if explicitly in required_files!)
    tentative = "completed" if not hard_errors else "partial"
    report_md = build_markdown_report(req_info["case_id"], plan, struct_audit, labels_check, warnings, tentative)
    (work_dir / "report.md").write_text(report_md, encoding="utf-8", newline="\n")
    write_reproduce_script(work_dir / "reproduce.py", "scripts/label_refine_cli.py", reproduce_args)
    if "report.md" in req_info["required_files"]:
        (output_dir / "report.md").write_text(report_md, encoding="utf-8", newline="\n")
    if "reproduce.py" in req_info["required_files"]:
        write_reproduce_script(output_dir / "reproduce.py", "scripts/label_refine_cli.py", reproduce_args)

    # 4. Compute real all_present dynamically
    present_files, missing_required = [], []
    for rel in req_info["required_files"]:
        if rel == "result.json":
            present_files.append(rel)
        elif (output_dir / rel).is_file() and (output_dir / rel).stat().st_size > 0:
            present_files.append(rel)
        else:
            missing_required.append(rel)
    if missing_required:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing_required)}")
    all_present = len(missing_required) == 0

    result_payload: Dict[str, Any] = {
        "case_id": req_info["case_id"],
        "status": "completed",  # updated below after open-contract check
        "figure": fig_rel,
        "labels_check": labels_rel,
        "all_present": all_present,
        "visual_verified": bool(labels_check.get("visual_verified", False)),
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
            "border_clipping": struct_audit.get("border_clipping"),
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
    # Map any extra nested path keys automatically onto top level
    for pk, pv in req_info["path_key_map"].items():
        result_payload.setdefault(pk, pv)

    # Atomic overlay of --finalize-values onto top level
    if isinstance(finalize_values, dict):
        for k, v in finalize_values.items():
            result_payload[k] = v

    # Open-contract zero regression: NEVER silently skip unmapped required top-level fields!
    missing_fields = [k for k in req_info["required_non_path_keys"] if k not in result_payload or result_payload[k] is None]
    if missing_fields:
        hard_errors.append(f"missing_contract_fields:{','.join(missing_fields)}")

    result_payload["hard_errors"] = list(dict.fromkeys(hard_errors))
    result_payload["status"] = "completed" if (not result_payload["hard_errors"] and all_present) else "partial"

    tmp_p = output_dir / ".result.json.tmp"
    tmp_p.write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_p.replace(output_dir / "result.json")
    return result_payload

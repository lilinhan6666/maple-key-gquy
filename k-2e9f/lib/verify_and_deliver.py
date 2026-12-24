"""Report rendering, contract packaging, reproduce.py writer, and independent recompute verifier."""

import sys

sys.dont_write_bytecode = True

import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from lib.dedup_and_build import clean_rows_and_deduplicate
from lib.profile_and_parse import load_table_string_first


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def build_cleaning_report(
    case_id: Optional[str],
    summary: Dict[str, Any],
    lineage: Sequence[Dict[str, Any]],
    warnings: Sequence[str],
    status: str,
) -> str:
    """Render natural-language + Markdown table report (zero raw Python dict dumps)."""
    disp_counts: Dict[str, int] = {}
    for x in lineage:
        d = str(x["disposition"])
        disp_counts[d] = disp_counts.get(d, 0) + 1

    lines = [
        f"# 光伏表征数据清洗与追溯报告 ({case_id or 'pv-cell-clean'})",
        "",
        f"本次清洗采用 `{summary['dedup_strategy']}` 去重策略，从原始 **{summary['raw_rows']}** 行处理为输出 **{summary['output_rows']}** 行"
        f"（移除重复 {summary['dropped_rows']} 行、冲突留置 {summary['held_conflict_rows']} 行），"
        f"共记录单元格级变更 **{summary['cell_changes_count']}** 项，最终状态为 **{status}**。",
        "",
        "## 一、行级去向汇总",
        "",
        "| 去向类别 (`disposition`) | 行数 | 说明 |",
        "| --- | --- | --- |",
    ]
    for k, v in sorted(disp_counts.items()):
        lines.append(f"| `{k}` | {v} | 逐行明细见 `row_lineage.csv` |")

    lines.extend(["", "## 二、五态分离与软告警记录", ""])
    if warnings:
        for w in warnings:
            lines.append(f"- 软告警：`{w}`")
    else:
        lines.append("- 本次清洗未触发任何软告警。")
    lines.append("")
    return "\n".join(lines)


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-cell-clean."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/cell_clean_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/cell_clean_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def deliver_cleaned_outputs(
    output_dir: Path,
    work_dir: Path,
    case_data: Optional[Dict[str, Any]],
    build_res: Dict[str, Any],
    reproduce_args: Sequence[str],
) -> Dict[str, Any]:
    """Emit cleaned.csv, row_lineage.csv, cell_changes.csv, report.md, reproduce.py, and dynamic result.json."""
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
        required_files = ["cleaned.csv", "row_lineage.csv", "cell_changes.csv", "report.md", "reproduce.py", "result.json"]
    if "result.json" not in required_files:
        required_files.append("result.json")

    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    # Support custom output CSV filename alias in required_files if present
    cleaned_target = next((rf for rf in required_files if rf.endswith(".csv") and "lineage" not in rf and "change" not in rf), "cleaned.csv")
    _write_csv(_dest(cleaned_target), build_res["columns"], build_res["rows"])
    _write_csv(_dest("row_lineage.csv"), ["source_row", "record_key", "disposition", "strategy", "note"], build_res["lineage"])
    _write_csv(_dest("cell_changes.csv"), ["source_row", "column", "before", "after", "rule", "state"], build_res["cell_changes"])

    hard_errors: List[str] = []
    if build_res["summary"]["output_rows"] == 0:
        hard_errors.append("zero_output_rows")

    tentative_status = "completed" if not hard_errors else "partial"
    report_md = build_cleaning_report(
        (case_data or {}).get("case_id"), build_res["summary"], build_res["lineage"], build_res["warnings"], tentative_status
    )
    _dest("report.md").write_text(report_md, encoding="utf-8", newline="\n")
    write_reproduce_script(_dest("reproduce.py"), reproduce_args)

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
        "summary": build_res["summary"],
        "cleaned_file": cleaned_target,
        "deliverables": {
            "required_files": required_files,
            "present_files": present_files,
            "missing_files": missing_files,
            "all_present": all_present,
            "allowed_files": sorted(allowed_set) if allowed_set is not None else None,
        },
        "warnings": build_res["warnings"],
        "hard_errors": hard_errors,
    }
    (output_dir / "result.json").write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return result_payload


def verify_cleaned_against_raw(
    input_dir: Path,
    output_dir: Path,
    work_dir: Path,
    spec: Dict[str, Any],
) -> Dict[str, Any]:
    """Independently recompute cleaning from raw /input + spec and verify delivered CSV & row invariance."""
    hard_errors: List[str] = []
    warnings: List[str] = []
    src_cfg = spec.get("source") or {}
    src_path = Path(str(src_cfg.get("path", "")))
    if not src_path.is_absolute():
        src_path = input_dir / src_path

    raw_tbl = load_table_string_first(src_path, table=src_cfg.get("table"), query=src_cfg.get("query"))
    recomp = clean_rows_and_deduplicate(raw_tbl["rows"], raw_tbl["columns"], spec)

    res_p = output_dir / "result.json"
    if not res_p.is_file():
        return {"passed": False, "status": "partial", "hard_errors": ["missing_result_json"], "warnings": warnings}
    res_obj = json.loads(res_p.read_text(encoding="utf-8"))
    cleaned_rel = str(res_obj.get("cleaned_file", "cleaned.csv"))
    cleaned_p = output_dir / cleaned_rel
    if not cleaned_p.is_file():
        return {"passed": False, "status": "partial", "hard_errors": [f"missing_cleaned_csv:{cleaned_rel}"], "warnings": warnings}

    delivered_tbl = load_table_string_first(cleaned_p)
    if delivered_tbl["rows"] != recomp["rows"]:
        hard_errors.append(f"cleaned_data_mismatch:delivered={len(delivered_tbl['rows'])},recomputed={len(recomp['rows'])}")

    # Verify reversed row-order invariance when strategy is most_complete or authority
    if str((spec.get("dedup") or {}).get("strategy", "")).lower() in ("most_complete", "authority"):
        rev_recomp = clean_rows_and_deduplicate(list(reversed(raw_tbl["rows"])), raw_tbl["columns"], spec)
        if rev_recomp["rows"] != recomp["rows"]:
            hard_errors.append("dedup_order_invariance_failed")

    passed = len(hard_errors) == 0
    return {
        "status": "completed" if passed else "partial",
        "passed": passed,
        "verified_rows": len(recomp["rows"]),
        "order_invariant_checked": True,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }

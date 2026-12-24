"""Thin CLI entry point for pv-study-flow (scan, run, audit)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.ingest_clean import inspect_sqlite_schema, load_delimited_table
from lib.plots_report_audit import (
    audit_outputs_against_raw,
    execute_pipeline_from_raw,
    generate_member_bound_plots,
    package_study_outputs,
)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json_if(path: Path) -> Optional[Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def cmd_scan(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    sources: List[Dict[str, Any]] = []
    hard_errors: List[str] = []

    for f in sorted(input_dir.rglob("*")):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        rel = f.relative_to(input_dir).as_posix()
        if ext in (".csv", ".tsv"):
            tbl = load_delimited_table(f)
            sources.append(
                {
                    "kind": "delimited",
                    "path": rel,
                    "encoding": tbl["encoding"],
                    "delimiter": tbl["delimiter"],
                    "columns": tbl["columns"],
                    "row_count": len(tbl["rows"]),
                }
            )
        elif ext in (".sqlite", ".db", ".sqlite3"):
            try:
                sch = inspect_sqlite_schema(f)
                sources.append({"kind": "sqlite", "path": rel, **sch})
            except Exception as exc:
                hard_errors.append(f"sqlite_scan_error:{rel}:{exc}")

    case_data = _load_json_if(input_dir / "case.json")
    report = {
        "status": "completed" if not hard_errors else "partial",
        "case_id": case_data.get("case_id") if isinstance(case_data, dict) else None,
        "input_dir": str(input_dir),
        "sources": sources,
        "output_contract": case_data.get("output_contract") if isinstance(case_data, dict) else None,
        "hard_errors": hard_errors,
    }
    _write_json(work_dir / "scan.json", report)
    print(json.dumps({"status": report["status"], "sources_count": len(sources), "hard_errors": hard_errors}, ensure_ascii=False))
    return 0 if not hard_errors else 2


def cmd_run(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    study_cfg = _load_json_if(Path(args.config))
    if not isinstance(study_cfg, dict):
        print(json.dumps({"status": "partial", "error": "invalid_study_config"}, ensure_ascii=False))
        return 2
    case_data = _load_json_if(input_dir / "case.json")

    try:
        exec_res = execute_pipeline_from_raw(input_dir, study_cfg)
    except Exception as exc:
        err_payload = {"status": "partial", "hard_errors": [str(exc)]}
        _write_json(output_dir / "result.json", err_payload)
        print(json.dumps(err_payload, ensure_ascii=False))
        return 2

    # Route plots to output_dir unless restricted by allowed_files
    contract = (case_data or {}).get("output_contract") or {}
    allowed_raw = contract.get("allowed_files")
    plots_dir = output_dir / "plots"
    if isinstance(allowed_raw, list) and allowed_raw:
        allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw)
        if not any(a.startswith("plots/") or a.endswith(".png") for a in allowed_set):
            plots_dir = work_dir / "plots"

    plots_manifest, plot_warnings = generate_member_bound_plots(
        exec_res["rows"], exec_res["analyses"], study_cfg.get("plots", []), plots_dir
    )

    repro_args = [
        "run",
        "--input-dir", str(input_dir),
        "--work-dir", str(work_dir),
        "--output-dir", str(output_dir),
        "--config", str(args.config),
    ]
    result = package_study_outputs(
        output_dir=output_dir,
        work_dir=work_dir,
        case_data=case_data,
        study_cfg=study_cfg,
        exec_result=exec_res,
        plots_manifest=plots_manifest,
        extra_warnings=plot_warnings,
        reproduce_args=repro_args,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "completed" else 2


def cmd_audit(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    study_cfg = _load_json_if(Path(args.config))
    if not isinstance(study_cfg, dict):
        print(json.dumps({"status": "partial", "error": "invalid_study_config"}, ensure_ascii=False))
        return 2
    case_data = _load_json_if(input_dir / "case.json")
    audit_res = audit_outputs_against_raw(
        input_dir=input_dir,
        output_dir=output_dir,
        work_dir=work_dir,
        study_cfg=study_cfg,
        case_data=case_data,
        verify_hashes=not args.no_hash_check,
    )
    _write_json(work_dir / "audit_report.json", audit_res)
    print(json.dumps(audit_res, ensure_ascii=False))
    return 0 if audit_res["passed"] else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="study_flow_cli.py",
        description="Multi-step scientific data analysis pipeline with frozen SQLite, 6 statistical presets, member-bound plots, and raw-recompute auditing.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("scan", help="Read-only scan of CSV/TSV encodings, frozen SQLite schemas, and output_contract.")
    ps.add_argument("--input-dir", required=True)
    ps.add_argument("--work-dir", default="/app/work")
    ps.set_defaults(func=cmd_scan)

    pr = sub.add_parser("run", help="Execute cleaning, AST derives, primary+1.5xIQR analyses, member-bound plots, and report.")
    pr.add_argument("--input-dir", required=True)
    pr.add_argument("--work-dir", default="/app/work")
    pr.add_argument("--output-dir", default="/app/output")
    pr.add_argument("--config", required=True)
    pr.set_defaults(func=cmd_run)

    pa = sub.add_parser("audit", help="Independently recompute all metrics from raw /input to detect tampering or plot-test desync.")
    pa.add_argument("--input-dir", required=True)
    pa.add_argument("--work-dir", default="/app/work")
    pa.add_argument("--output-dir", default="/app/output")
    pa.add_argument("--config", required=True)
    pa.add_argument("--no-hash-check", action="store_true", help="Disable hash shortcut and verify purely via raw recomputation.")
    pa.set_defaults(func=cmd_audit)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

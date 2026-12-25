"""Thin CLI entry point for pv-stat-audit (inspect, analyze, verify, finalize)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from typing import Any, List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.ingest_and_quality import (
    audit_raw_table_quality,
    discover_all_tables,
    write_inspect_digest_and_starter,
)
from lib.report_verify_finalize import (
    deliver_analysis_outputs,
    execute_analysis_core,
    finalize_result_contract,
    verify_analysis_against_raw,
)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json_if(path: Optional[Path]) -> Optional[Any]:
    return json.loads(path.read_text(encoding="utf-8")) if (path and path.is_file()) else None


def cmd_inspect(args: argparse.Namespace) -> int:
    """Read-only probe: ALWAYS exits 0 and writes inspect.json + inspect_digest.md + plan.starter.json."""
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    warnings: List[str] = []
    try:
        tables = discover_all_tables(input_dir)
    except Exception as exc:
        tables = {}
        warnings.append(f"inspect_discovery_warning:{exc}")
    if not tables:
        warnings.append("no_data_tables_found_in_input")
    summary = {}
    for tname, tbl in tables.items():
        q = audit_raw_table_quality(tname, tbl["columns"], tbl["rows"])
        summary[tname] = {
            "raw_n": q["raw_n"],
            "columns": tbl["columns"],
            "column_roles": q["column_roles"],
            "low_cardinality_integer_cols": q["low_cardinality_integer_cols"],
            "exact_duplicate_groups": q["exact_duplicate_group_count"],
        }
    case_data = _load_json_if(input_dir / "case.json")
    cid = (case_data or {}).get("case_id")
    out = {"status": "completed", "case_id": cid, "tables": summary, "warnings": warnings}
    _write_json(work_dir / "inspect.json", out)
    write_inspect_digest_and_starter(work_dir, cid, tables, summary)
    print(json.dumps({
        "status": "completed",
        "tables_count": len(summary),
        "digest": str(work_dir / "inspect_digest.md"),
        "starter": str(work_dir / "plan.starter.json"),
        "warnings": warnings,
    }, ensure_ascii=False))
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    plan = _load_json_if(Path(args.plan)) if args.plan else None
    case_data = _load_json_if(input_dir / "case.json")
    fin_vals = _load_json_if(Path(args.finalize_values)) if args.finalize_values else None
    try:
        analysis = execute_analysis_core(input_dir, plan, case_data=case_data)
    except Exception as exc:
        err = {"status": "partial", "contract_valid": False, "hard_errors": [str(exc)]}
        _write_json(output_dir / "result.json", err)
        print(json.dumps(err, ensure_ascii=False))
        return 2

    repro_args = ["analyze", "--input-dir", str(input_dir), "--work-dir", str(work_dir), "--output-dir", str(output_dir)]
    if args.plan:
        repro_args.extend(["--plan", str(args.plan)])
    res = deliver_analysis_outputs(output_dir, work_dir, case_data, analysis, repro_args, finalize_values=fin_vals)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "completed" else 2


def cmd_verify(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    plan = _load_json_if(Path(args.plan)) if args.plan else None
    v = verify_analysis_against_raw(input_dir, output_dir, work_dir, plan)
    _write_json(work_dir / "verify_report.json", v)
    print(json.dumps(v, ensure_ascii=False))
    return 0 if v["passed"] else 2


def cmd_finalize(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    output_dir = Path(args.output_dir)
    case_data = _load_json_if(input_dir / "case.json")
    fp = args.finalize_values or args.custom_fields
    custom = _load_json_if(Path(fp)) if fp else None
    res = finalize_result_contract(output_dir, case_data, custom)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("status") == "completed" else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="stat_audit_cli.py",
        description="Evidence-first PV statistical analysis (5 verifiable CSV tables, 13+ methods + auto/describe/OLS, editable figures/*.svg, verify & finalize).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("inspect", help="Read-only multi-table CSV/TSV/JSON/SQLite inspection -> digest + plan.starter.json (exit 0).")
    pi.add_argument("--input-dir", required=True)
    pi.add_argument("--work-dir", default="/app/work")
    pi.set_defaults(func=cmd_inspect)

    pa = sub.add_parser("analyze", help="Run auto_exploratory (without --plan) or confirmatory (--plan) 13+ method statistical audit.")
    pa.add_argument("--input-dir", required=True)
    pa.add_argument("--work-dir", default="/app/work")
    pa.add_argument("--output-dir", default="/app/output")
    pa.add_argument("--plan", default=None)
    pa.add_argument("--finalize-values", default=None)
    pa.set_defaults(func=cmd_analyze)

    pv = sub.add_parser("verify", help="Recompute statistics, blank-missing integrity & figures/*.svg fingerprints from raw /input.")
    pv.add_argument("--input-dir", required=True)
    pv.add_argument("--work-dir", default="/app/work")
    pv.add_argument("--output-dir", default="/app/output")
    pv.add_argument("--plan", default=None)
    pv.set_defaults(func=cmd_verify)

    pf = sub.add_parser("finalize", help="Atomically overlay --finalize-values onto result.json top level and enforce open contract.")
    pf.add_argument("--input-dir", required=True)
    pf.add_argument("--output-dir", default="/app/output")
    pf.add_argument("--finalize-values", default=None)
    pf.add_argument("--custom-fields", default=None)
    pf.set_defaults(func=cmd_finalize)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

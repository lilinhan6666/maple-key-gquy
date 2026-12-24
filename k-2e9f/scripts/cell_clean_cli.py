"""Thin CLI entry point for pv-cell-clean (init, spec, build, verify)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from typing import Any, List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.dedup_and_build import clean_rows_and_deduplicate
from lib.profile_and_parse import load_table_string_first, profile_source_dataset
from lib.verify_and_deliver import deliver_cleaned_outputs, verify_cleaned_against_raw


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json_if(path: Path) -> Optional[Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _locate_primary_data_file(input_dir: Path) -> Optional[Path]:
    for ext in (".csv", ".tsv", ".sqlite", ".db", ".sqlite3"):
        found = sorted(p for p in input_dir.rglob(f"*{ext}") if p.is_file())
        if found:
            return found[0]
    return None


def cmd_init(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    src_path = Path(args.source) if args.source else _locate_primary_data_file(input_dir)
    if src_path is None or not src_path.is_file():
        print(json.dumps({"status": "partial", "error": "missing_input_data_file"}, ensure_ascii=False))
        return 2
    try:
        tbl = load_table_string_first(src_path, table=args.table, query=args.query)
    except Exception as exc:
        print(json.dumps({"status": "partial", "error": str(exc)}, ensure_ascii=False))
        return 2

    prof = profile_source_dataset(tbl)
    _write_json(work_dir / "profile.json", prof)
    _write_json(work_dir / "starter_spec.json", prof["starter_spec"])
    # Early partial checkpoint until reviewed spec + build complete
    _write_json(work_dir / "checkpoint.json", {"status": "partial", "stage": "init_profiled", "source": str(src_path), "row_count": prof["row_count"]})
    print(json.dumps({"status": "completed", "source": str(src_path), "row_count": prof["row_count"], "columns": len(prof["columns"]), "starter_spec": str(work_dir / "starter_spec.json")}, ensure_ascii=False))
    return 0


def cmd_spec(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    spec = _load_json_if(spec_path)
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_spec_json"}, ensure_ascii=False))
        return 2
    errors: List[str] = []
    if spec.get("review_required") is True:
        errors.append("unreviewed_starter_spec_forbidden")
    if not spec.get("source") or not spec["source"].get("path"):
        errors.append("missing_source_path")
    strat = str((spec.get("dedup") or {}).get("strategy", "exact")).lower()
    if strat not in ("exact", "most_complete", "authority", "hold"):
        errors.append(f"unsupported_dedup_strategy:{strat}")
    ok = len(errors) == 0
    print(json.dumps({"status": "completed" if ok else "partial", "valid": ok, "errors": errors}, ensure_ascii=False))
    return 0 if ok else 2


def cmd_build(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    spec = _load_json_if(Path(args.spec))
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_spec_json"}, ensure_ascii=False))
        return 2
    if spec.get("review_required") is True:
        print(json.dumps({"status": "partial", "error": "unreviewed_starter_spec_forbidden"}, ensure_ascii=False))
        return 2

    src_cfg = spec.get("source") or {}
    src_path = Path(str(src_cfg.get("path", "")))
    if not src_path.is_absolute():
        src_path = input_dir / src_path

    try:
        raw_tbl = load_table_string_first(src_path, table=src_cfg.get("table"), query=src_cfg.get("query"))
        build_res = clean_rows_and_deduplicate(raw_tbl["rows"], raw_tbl["columns"], spec)
    except Exception as exc:
        err_obj = {"status": "partial", "hard_errors": [str(exc)]}
        _write_json(output_dir / "result.json", err_obj)
        print(json.dumps(err_obj, ensure_ascii=False))
        return 2

    case_data = _load_json_if(input_dir / "case.json")
    repro_args = [
        "build",
        "--input-dir", str(input_dir),
        "--work-dir", str(work_dir),
        "--output-dir", str(output_dir),
        "--spec", str(args.spec),
    ]
    res = deliver_cleaned_outputs(output_dir, work_dir, case_data, build_res, repro_args)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "completed" else 2


def cmd_verify(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    spec = _load_json_if(Path(args.spec))
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_spec_json"}, ensure_ascii=False))
        return 2
    v = verify_cleaned_against_raw(input_dir, output_dir, work_dir, spec)
    _write_json(work_dir / "verify_report.json", v)
    print(json.dumps(v, ensure_ascii=False))
    return 0 if v["passed"] else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cell_clean_cli.py",
        description="Declarative PV scientific data cleaning (five-state, true-zero guard, Decimal SI units, 4 dedup modes, verify).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("init", help="Read-only profile CSV/TSV/SQLite and emit draft starter_spec.json + early checkpoint.")
    pi.add_argument("--input-dir", required=True)
    pi.add_argument("--work-dir", default="/app/work")
    pi.add_argument("--source", default=None)
    pi.add_argument("--table", default=None)
    pi.add_argument("--query", default=None)
    pi.set_defaults(func=cmd_init)

    ps = sub.add_parser("spec", help="Validate reviewed cleaning Spec JSON before build.")
    ps.add_argument("--spec", required=True)
    ps.set_defaults(func=cmd_spec)

    pb = sub.add_parser("build", help="Execute cleaning, Decimal SI conversion, deduplication, and traceable delivery.")
    pb.add_argument("--input-dir", required=True)
    pb.add_argument("--work-dir", default="/app/work")
    pb.add_argument("--output-dir", default="/app/output")
    pb.add_argument("--spec", required=True)
    pb.set_defaults(func=cmd_build)

    pv = sub.add_parser("verify", help="Independently recompute and verify cleaned outputs & dedup order invariance.")
    pv.add_argument("--input-dir", required=True)
    pv.add_argument("--work-dir", default="/app/work")
    pv.add_argument("--output-dir", default="/app/output")
    pv.add_argument("--spec", required=True)
    pv.set_defaults(func=cmd_verify)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

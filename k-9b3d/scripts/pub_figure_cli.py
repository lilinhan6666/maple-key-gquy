"""Thin CLI entry point for pv-pub-figure (advise, render, audit)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from typing import Any, List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.chart_advisor import advise_charts, load_data_dictionary, load_source_table
from lib.pub_renderer import render_publication_figure
from lib.reopen_auditor import audit_reopen_deliverables, deliver_render_outputs


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json_if(path: Optional[Path]) -> Optional[Any]:
    return json.loads(path.read_text(encoding="utf-8")) if (path and path.is_file()) else None


def _find_first_table(input_dir: Path) -> Optional[Path]:
    for ext in (".csv", ".tsv", ".sqlite", ".db", ".sqlite3"):
        found = sorted(p for p in input_dir.rglob(f"*{ext}") if p.is_file() and "dictionary" not in p.name.lower())
        if found:
            return found[0]
    return None


def cmd_advise(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    src_p = Path(args.source) if args.source else _find_first_table(input_dir)
    if src_p is None or not src_p.is_file():
        print(json.dumps({"status": "partial", "error": "missing_source_table"}, ensure_ascii=False))
        return 2
    try:
        tbl = load_source_table(src_p, table=args.table, query=args.query)
        ddict = load_data_dictionary(input_dir, Path(args.dictionary) if args.dictionary else None)
        advice = advise_charts(tbl, ddict)
    except Exception as exc:
        print(json.dumps({"status": "partial", "error": str(exc)}, ensure_ascii=False))
        return 2

    _write_json(work_dir / "advice.json", advice)
    print(json.dumps({"status": "completed", "columns": len(advice["columns"]), "recommendations": len(advice["recommendations"]), "rejected_alternatives": len(advice["rejected_alternatives"])}, ensure_ascii=False))
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    spec = _load_json_if(Path(args.spec))
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_figure_spec"}, ensure_ascii=False))
        return 2

    src_cfg = spec.get("source") or {}
    src_p = Path(str(src_cfg.get("path", "")))
    if not src_p.is_absolute():
        src_p = input_dir / src_p

    layout_path = Path(args.layout) if args.layout else (input_dir / "layout.json")
    layout_override = _load_json_if(layout_path)

    try:
        tbl = load_source_table(src_p, table=src_cfg.get("table"), query=src_cfg.get("query"))
        rinfo = render_publication_figure(tbl["rows"], spec, output_dir, work_dir, layout_override=layout_override)
    except Exception as exc:
        err = {"status": "partial", "hard_errors": [str(exc)]}
        _write_json(output_dir / "result.json", err)
        print(json.dumps(err, ensure_ascii=False))
        return 2

    case_data = _load_json_if(input_dir / "case.json")
    repro_args = ["render", "--input-dir", str(input_dir), "--work-dir", str(work_dir), "--output-dir", str(output_dir), "--spec", str(args.spec)]
    if args.layout:
        repro_args.extend(["--layout", str(args.layout)])
    res = deliver_render_outputs(output_dir, work_dir, case_data, rinfo, repro_args)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "completed" else 2


def cmd_audit(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    spec = _load_json_if(Path(args.spec))
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_figure_spec"}, ensure_ascii=False))
        return 2
    aud = audit_reopen_deliverables(input_dir, output_dir, work_dir, spec)
    _write_json(work_dir / "audit_report.json", aud)
    print(json.dumps(aud, ensure_ascii=False))
    return 0 if aud["passed"] else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pub_figure_cli.py",
        description="Publication-grade PV scientific visualization (chart advisor, 9-chart renderer with stats, independent reopen audit).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pa = sub.add_parser("advise", help="Profile source table & data dictionary, recommend chart types with explicit rejection rationales.")
    pa.add_argument("--input-dir", required=True)
    pa.add_argument("--work-dir", default="/app/work")
    pa.add_argument("--source", default=None)
    pa.add_argument("--table", default=None)
    pa.add_argument("--query", default=None)
    pa.add_argument("--dictionary", default=None)
    pa.set_defaults(func=cmd_advise)

    pr = sub.add_parser("render", help="Render 9 publication chart types to SVG+PDF+>=300DPI PNG with assumption-based stats & bilingual captions.")
    pr.add_argument("--input-dir", required=True)
    pr.add_argument("--work-dir", default="/app/work")
    pr.add_argument("--output-dir", default="/app/output")
    pr.add_argument("--spec", required=True)
    pr.add_argument("--layout", default=None)
    pr.set_defaults(func=cmd_render)

    pu = sub.add_parser("audit", help="Independently reopen delivered PNG/SVG/PDF/captions without redrawing and verify against raw /input.")
    pu.add_argument("--input-dir", required=True)
    pu.add_argument("--work-dir", default="/app/work")
    pu.add_argument("--output-dir", default="/app/output")
    pu.add_argument("--spec", required=True)
    pu.set_defaults(func=cmd_audit)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

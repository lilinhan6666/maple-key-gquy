"""Thin CLI entry point for pv-deck-surgeon (inspect, extract, edit, build, render, check, verify, diff)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
import shutil
from pathlib import Path
from typing import Any, List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.chart_and_slides import apply_surgical_edits, build_new_from_template
from lib.ooxml_scalpel import extract_deck_structure, snapshot_pptx_parts
from lib.verify_diff_render import (
    build_content_map,
    compute_slide_diff,
    render_deck_preview,
    verify_deck_invariants,
    write_change_log_md,
    write_reproduce_script,
)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json_if(path: Optional[Path]) -> Optional[Any]:
    return json.loads(path.read_text(encoding="utf-8")) if (path and path.is_file()) else None


def _next_version_path(versions_dir: Path) -> Path:
    versions_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(versions_dir.glob("v*.pptx"))
    return versions_dir / f"v{len(existing)}.pptx"


def cmd_inspect(args: argparse.Namespace) -> int:
    info = extract_deck_structure(Path(args.pptx))
    if args.work_dir:
        _write_json(Path(args.work_dir) / "inspect.json", info)
    print(json.dumps({"status": "completed", "slide_count": info["slide_count"], "frozen_parts": len(info["frozen_hashes"])}, ensure_ascii=False))
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    src_txt = Path(args.source_text).read_text(encoding="utf-8") if args.source_text else None
    cmap = build_content_map(Path(args.pptx), source_text=src_txt)
    out_p = Path(args.out or (Path(args.work_dir) / "content_map.json"))
    _write_json(out_p, cmap)
    print(json.dumps({"status": "completed", "slides": cmap["slide_count"], "unmatched_numeric_tokens": len(cmap["unmatched_numeric_tokens"])}, ensure_ascii=False))
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    src_p = Path(args.pptx).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    ops_spec = _load_json_if(Path(args.ops))
    if not isinstance(ops_spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_ops_json"}, ensure_ascii=False))
        return 2

    case_data = _load_json_if(Path(args.input_dir) / "case.json") if args.input_dir else None
    contract = (case_data or {}).get("output_contract") or {}
    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    # Save v0 snapshot before any edit
    ver_dir = work_dir / "versions"
    ver_dir.mkdir(parents=True, exist_ok=True)
    v0 = ver_dir / "v0.pptx"
    if not v0.is_file():
        shutil.copy2(src_p, v0)
    backup_bytes = src_p.read_bytes()

    deck_name = str(args.out_name or src_p.name)
    for item in (contract.get("required_files") or contract.get("files") or []):
        nm = item if isinstance(item, str) else (item.get("path") or item.get("file") or "")
        if str(nm).lower().endswith(".pptx"):
            deck_name = str(nm)
            break
    dst_p = output_dir / deck_name

    try:
        res = apply_surgical_edits(src_p, dst_p, ops_spec, base_dir=Path(args.input_dir) if args.input_dir else src_p.parent)
    except Exception as exc:
        err = {"status": "partial", "hard_errors": [str(exc)]}
        _write_json(output_dir / "result.json", err)
        print(json.dumps(err, ensure_ascii=False))
        return 2

    # Save version snapshot vK
    vk = _next_version_path(ver_dir)
    shutil.copy2(dst_p, vk)

    # Reopen & verify immediately; rollback byte-for-byte if verification fails!
    ver = verify_deck_invariants(dst_p, res["frozen_hashes"], res["untouched_slide_hashes"], case_id=(case_data or {}).get("case_id"))
    rolled_back = False
    if not ver["passed"]:
        dst_p.write_bytes(backup_bytes)
        rolled_back = True

    diff_obj = compute_slide_diff(v0, dst_p)
    cmap = build_content_map(dst_p)
    _write_json(_dest("slide_diff.json"), diff_obj)
    _write_json(_dest("content_map.json"), cmap)
    _write_json(work_dir / "edit_state.json", {**res, "deck_file": deck_name, "v0": str(v0), "v_latest": str(vk)})
    final_status = res["status"] if (ver["passed"] and res["status"] == "unchanged_verified") else ("completed" if ver["passed"] else "partial")
    write_change_log_md(_dest("change_log.md"), res["change_log"], final_status)
    write_reproduce_script(_dest("reproduce.py"), ["edit", "--pptx", str(src_p), "--ops", str(args.ops), "--work-dir", str(work_dir), "--output-dir", str(output_dir)])

    req_raw = contract.get("required_files") or contract.get("files") or [deck_name, "change_log.md", "slide_diff.json", "content_map.json", "reproduce.py", "result.json"]
    req_files = [str(x if isinstance(x, str) else (x.get("path") or x.get("file"))).replace("\\", "/") for x in req_raw]
    if "result.json" not in req_files:
        req_files.append("result.json")
    missing = [rf for rf in req_files if rf != "result.json" and not ((output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0)]

    hard_errors = list(ver.get("hard_errors", []))
    if missing:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing)}")
        final_status = "partial"

    out_res = {
        "case_id": (case_data or {}).get("case_id"),
        "status": final_status,
        "deck_file": deck_name,
        "applied_ops": res["applied_ops"],
        "rolled_back": rolled_back,
        "version_saved": str(vk),
        "deliverables": {"required_files": req_files, "missing_files": missing, "all_present": len(missing) == 0},
        "warnings": ver.get("warnings", []),
        "hard_errors": hard_errors,
    }
    _write_json(output_dir / "result.json", out_res)
    print(json.dumps(out_res, ensure_ascii=False))
    return 0 if final_status in ("completed", "unchanged_verified") else 2


def cmd_build(args: argparse.Namespace) -> int:
    spec = _load_json_if(Path(args.spec))
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_build_spec"}, ensure_ascii=False))
        return 2
    tmpl = Path(args.template) if args.template else None
    dst = Path(args.out)
    res = build_new_from_template(tmpl, dst, spec)
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    res = render_deck_preview(Path(args.pptx), Path(args.work_dir))
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["passed"] else 2


def cmd_check(args: argparse.Namespace) -> int:
    p = Path(args.pptx)
    snap = snapshot_pptx_parts(p)
    state = _load_json_if(Path(args.work_dir) / "edit_state.json") if args.work_dir else None
    untouched = state.get("untouched_slide_hashes", {}) if isinstance(state, dict) else {}
    ver = verify_deck_invariants(p, snap["frozen_hashes"], untouched, case_id=args.case_id)
    print(json.dumps(ver, ensure_ascii=False))
    return 0 if ver["passed"] else 2


def cmd_verify(args: argparse.Namespace) -> int:
    state = _load_json_if(Path(args.work_dir) / "edit_state.json") or {}
    ver = verify_deck_invariants(
        Path(args.pptx),
        state.get("frozen_hashes", {}),
        state.get("untouched_slide_hashes", {}),
        case_id=args.case_id,
    )
    print(json.dumps(ver, ensure_ascii=False))
    return 0 if ver["passed"] else 2


def cmd_diff(args: argparse.Namespace) -> int:
    d = compute_slide_diff(Path(args.before), Path(args.after))
    if args.out:
        _write_json(Path(args.out), d)
    print(json.dumps({"before_slides": d["before_slides"], "after_slides": d["after_slides"], "modified": sum(1 for s in d["slides"] if s["status"] != "unchanged_xml_locked")}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="deck_surgeon_cli.py",
        description="Surgical OOXML PPTX toolbox (inspect, extract, edit, build, render, check, verify, diff).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("inspect", help="Inspect slide texts, tables, charts, pictures, and frozen template hashes.")
    pi.add_argument("--pptx", required=True)
    pi.add_argument("--work-dir", default="/app/work")
    pi.set_defaults(func=cmd_inspect)

    px = sub.add_parser("extract", help="Extract content_map.json and cross-check slide numbers against source text.")
    px.add_argument("--pptx", required=True)
    px.add_argument("--work-dir", default="/app/work")
    px.add_argument("--source-text", default=None)
    px.add_argument("--out", default=None)
    px.set_defaults(func=cmd_extract)

    pe = sub.add_parser("edit", help="Perform surgical in-place OOXML edits with version snapshots and untouched-slide locking.")
    pe.add_argument("--pptx", required=True)
    pe.add_argument("--ops", required=True)
    pe.add_argument("--input-dir", default=None)
    pe.add_argument("--work-dir", default="/app/work")
    pe.add_argument("--output-dir", default="/app/output")
    pe.add_argument("--out-name", default=None)
    pe.set_defaults(func=cmd_edit)

    pb = sub.add_parser("build", help="Create a new deck from template while preserving master/layout/theme SHA-256.")
    pb.add_argument("--spec", required=True)
    pb.add_argument("--out", required=True)
    pb.add_argument("--template", default=None)
    pb.set_defaults(func=cmd_build)

    pr = sub.add_parser("render", help="Render PPTX to PDF/PNG via LibreOffice+PyMuPDF (degrades cleanly if absent).")
    pr.add_argument("--pptx", required=True)
    pr.add_argument("--work-dir", default="/app/work")
    pr.set_defaults(func=cmd_render)

    pc = sub.add_parser("check", help="Quick OOXML invariant check (zero slide AutoFit, cover case_id).")
    pc.add_argument("--pptx", required=True)
    pc.add_argument("--work-dir", default=None)
    pc.add_argument("--case-id", default=None)
    pc.set_defaults(func=cmd_check)

    pv = sub.add_parser("verify", help="Reopen edited PPTX and verify frozen template & untouched-slide XML SHA-256 locks.")
    pv.add_argument("--pptx", required=True)
    pv.add_argument("--work-dir", default="/app/work")
    pv.add_argument("--case-id", default=None)
    pv.set_defaults(func=cmd_verify)

    pd = sub.add_parser("diff", help="Compute slide-by-slide XML SHA-256 & text diff between two PPTX versions.")
    pd.add_argument("--before", required=True)
    pd.add_argument("--after", required=True)
    pd.add_argument("--out", default=None)
    pd.set_defaults(func=cmd_diff)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

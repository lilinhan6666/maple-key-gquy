"""Thin CLI entry point for pv-template-adapt (prepare, build, review)."""

import sys

sys.dont_write_bytecode = True

import argparse
import contextlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.dual_mode_builder import (
    build_mode_a_migration,
    build_mode_b_native_components,
    verify_scientific_source_binding,
)
from lib.review_and_deliver import deliver_adapt_outputs, independent_review_deck
from lib.template_geometry import profile_target_template


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json_if(path: Optional[Path]) -> Optional[Any]:
    return json.loads(path.read_text(encoding="utf-8")) if (path and path.is_file()) else None


def _extract_source_texts(input_dir: Path, source_path: Optional[Path] = None) -> Dict[int, str]:
    p = source_path
    if p is None:
        for ext in (".pdf", ".md", ".txt"):
            cands = sorted(f for f in input_dir.rglob(f"*{ext}") if f.is_file())
            if cands:
                p = cands[0]
                break
    if p is None or not p.is_file():
        return {}
    if p.suffix.lower() == ".pdf" and pymupdf is not None:
        doc = pymupdf.open(str(p))
        try:
            return {i + 1: " ".join((doc[i].get_text("text") or "").split()) for i in range(doc.page_count)}
        finally:
            doc.close()
    raw = p.read_text(encoding="utf-8", errors="replace")
    return {1: " ".join(raw.split())}


def cmd_prepare(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    tmpl_p = Path(args.template)
    if not tmpl_p.is_file():
        print(json.dumps({"status": "partial", "error": "missing_target_template"}, ensure_ascii=False))
        return 2
    prof = profile_target_template(tmpl_p)
    src_texts = _extract_source_texts(input_dir, Path(args.source) if args.source else None)
    prep = {
        "status": "completed",
        "template_profile": prof,
        "source_pages": len(src_texts),
        "starting_deck": str(args.starting_deck) if args.starting_deck else None,
        "source_texts": {str(k): v for k, v in src_texts.items()},
    }
    _write_json(work_dir / "prepare.json", prep)
    print(json.dumps({"status": "completed", "dark_background": prof["dark_background"], "frozen_parts": len(prof["frozen_hashes"]), "deco_zones": len(prof["decorative_zones"])}, ensure_ascii=False))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    plan = _load_json_if(Path(args.plan))
    if not isinstance(plan, dict):
        print(json.dumps({"status": "partial", "error": "invalid_plan_json"}, ensure_ascii=False))
        return 2

    prep = _load_json_if(work_dir / "prepare.json") or {}
    tmpl_p = Path(args.template or prep.get("template_profile", {}).get("template_path", ""))
    prof = prep.get("template_profile") or profile_target_template(tmpl_p)
    case_data = _load_json_if(input_dir / "case.json")

    deck_name = str(plan.get("output_filename") or "adapted.pptx")
    contract = (case_data or {}).get("output_contract") or {}
    for item in (contract.get("required_files") or contract.get("files") or []):
        nm = item if isinstance(item, str) else (item.get("path") or item.get("file") or "")
        if str(nm).lower().endswith(".pptx"):
            deck_name = str(nm)
            break
    out_pptx = output_dir / deck_name
    backup = out_pptx.read_bytes() if out_pptx.is_file() else None
    if backup is not None:
        (work_dir / "prev_backup.pptx").write_bytes(backup)

    mode = str(plan.get("mode", "mode_b")).lower()
    src_texts = {int(k): v for k, v in (prep.get("source_texts") or {}).items()}
    if not src_texts:
        src_texts = _extract_source_texts(input_dir)

    if mode in ("mode_a", "migrate"):
        starting_p = Path(args.starting_deck or plan.get("starting_deck") or prep.get("starting_deck") or "")
        if not starting_p.is_absolute():
            starting_p = input_dir / starting_p
        source_audit = {"passed": True, "hard_errors": [], "warnings": []}
        bmeta = build_mode_a_migration(starting_p, tmpl_p, out_pptx, plan, prof)
        bmeta["starting_deck"] = str(starting_p)
    else:
        source_audit = verify_scientific_source_binding(plan.get("slides", []), src_texts, (case_data or {}).get("case_id"))
        paper_pdf = next((f for f in sorted(input_dir.rglob("*.pdf")) if f.is_file()), None)
        bmeta = build_mode_b_native_components(tmpl_p, out_pptx, plan, prof, work_dir, paper_pdf=paper_pdf)

    bmeta["deck_filename"] = deck_name
    bmeta["template_path"] = str(tmpl_p)
    _write_json(work_dir / "build_meta.json", bmeta)
    _write_json(work_dir / "source_audit.json", source_audit)
    print(json.dumps({"status": "completed" if source_audit["passed"] else "partial", "mode": bmeta["mode"], "slides": bmeta["slide_count"], "source_audit_passed": source_audit["passed"], "hard_errors": source_audit["hard_errors"]}, ensure_ascii=False))
    return 0 if source_audit["passed"] else 2


def cmd_review(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    bmeta = _load_json_if(work_dir / "build_meta.json") or {}
    source_audit = _load_json_if(work_dir / "source_audit.json") or {"passed": True, "hard_errors": [], "warnings": []}
    case_data = _load_json_if(input_dir / "case.json")

    deck_name = str(args.deck or bmeta.get("deck_filename") or "adapted.pptx")
    tmpl_p = Path(args.template or bmeta.get("template_path") or "")
    start_p = Path(bmeta["starting_deck"]) if bmeta.get("starting_deck") else None
    out_pptx = output_dir / deck_name

    rev = independent_review_deck(out_pptx, tmpl_p, work_dir, bmeta, (case_data or {}).get("case_id"), starting_pptx=start_p)
    # Roll back byte-for-byte if review failed and previous backup exists
    backup_p = work_dir / "prev_backup.pptx"
    rolled_back = False
    if not rev["passed"] and backup_p.is_file():
        out_pptx.write_bytes(backup_p.read_bytes())
        rolled_back = True

    repro_args = ["build", "--input-dir", str(input_dir), "--work-dir", str(work_dir), "--output-dir", str(output_dir), "--template", str(tmpl_p), "--plan", str(args.plan or (work_dir / "plan.json"))]
    res = deliver_adapt_outputs(
        output_dir=output_dir,
        work_dir=work_dir,
        case_data=case_data,
        deck_filename=deck_name,
        build_meta=bmeta,
        source_audit=source_audit,
        review_res=rev,
        reproduce_args=repro_args,
        extra_warnings=["rolled_back_to_previous_bytes"] if rolled_back else [],
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "completed" else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="template_adapt_cli.py",
        description="Source-bound dual-mode academic PPTX template adaptation (prepare, build, review).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pp = sub.add_parser("prepare", help="Profile target template (bg, WCAG polarity, decorative zones, frozen SHA-256) and index sources.")
    pp.add_argument("--input-dir", required=True)
    pp.add_argument("--work-dir", default="/app/work")
    pp.add_argument("--template", required=True)
    pp.add_argument("--source", default=None)
    pp.add_argument("--starting-deck", default=None)
    pp.set_defaults(func=cmd_prepare)

    pb = sub.add_parser("build", help="Run Mode A (preserve/revise + 4:3<->16:9) or Mode B (7 native components + WCAG>=4.5 + 4x1pt nudge).")
    pb.add_argument("--input-dir", required=True)
    pb.add_argument("--work-dir", default="/app/work")
    pb.add_argument("--output-dir", default="/app/output")
    pb.add_argument("--template", default=None)
    pb.add_argument("--starting-deck", default=None)
    pb.add_argument("--plan", required=True)
    pb.set_defaults(func=cmd_build)

    pr = sub.add_parser("review", help="Independently re-verify master/media hashes, WCAG, AR <= 2 pct, and exported PDF consistency.")
    pr.add_argument("--input-dir", required=True)
    pr.add_argument("--work-dir", default="/app/work")
    pr.add_argument("--output-dir", default="/app/output")
    pr.add_argument("--template", default=None)
    pr.add_argument("--deck", default=None)
    pr.add_argument("--plan", default=None)
    pr.set_defaults(func=cmd_review)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

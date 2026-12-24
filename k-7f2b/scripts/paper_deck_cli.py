"""Thin CLI entry point for pv-paper-deck (ingest, profile, build, render-audit)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from typing import Any, List, Optional, Tuple

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.deck_builder import build_paper_deck_pptx, verify_slide_evidence_and_metrics
from lib.ingest_and_profile import (
    ingest_paper_source,
    profile_template_or_starting_deck,
    resolve_slide_count_and_duration,
)
from lib.render_and_audit import (
    audit_pptx_ooxml_invariants,
    deliver_deck_bundle,
    render_and_inspect_deck,
    rollback_if_degraded,
)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json_if(path: Optional[Path]) -> Optional[Any]:
    return json.loads(path.read_text(encoding="utf-8")) if (path and path.is_file()) else None


def _find_paper(input_dir: Path) -> Optional[Path]:
    for ext in (".pdf", ".md", ".txt"):
        found = sorted(p for p in input_dir.rglob(f"*{ext}") if p.is_file())
        if found:
            return found[0]
    return None


def _find_template(input_dir: Path) -> Tuple[Optional[Path], Optional[Path]]:
    tmpl = None
    starting = None
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file():
            continue
        low = p.name.lower()
        if low.endswith(".potx") or ("template" in low and low.endswith(".pptx")):
            tmpl = p
        elif ("starting" in low or "draft" in low or "base" in low) and low.endswith(".pptx"):
            starting = p
        elif low.endswith(".pptx") and tmpl is None:
            tmpl = p
    return tmpl, starting


def cmd_ingest(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    paper = Path(args.paper) if args.paper else _find_paper(input_dir)
    if paper is None:
        print(json.dumps({"status": "partial", "error": "missing_paper_source"}, ensure_ascii=False))
        return 2
    idx = ingest_paper_source(paper)
    case_data = _load_json_if(input_dir / "case.json")
    idx["constraints_resolved"] = resolve_slide_count_and_duration(case_data)
    _write_json(work_dir / "ingest.json", idx)
    print(json.dumps({"status": idx["status"], "pages": idx.get("page_count", 0), "figures": len(idx.get("figures", [])), "constraints": idx["constraints_resolved"]}, ensure_ascii=False))
    return 0 if idx["status"] == "completed" else 2


def cmd_profile(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    auto_t, auto_s = _find_template(input_dir)
    tmpl = Path(args.template) if args.template else auto_t
    starting = Path(args.starting_deck) if args.starting_deck else auto_s
    prof = profile_template_or_starting_deck(tmpl, starting)
    _write_json(work_dir / "profile.json", prof)
    print(json.dumps({"status": prof["status"], "mode": prof["mode"], "dark_background": prof["dark_background"], "frozen_parts": len(prof["frozen_hashes"]), "warnings": prof["warnings"]}, ensure_ascii=False))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    plan = _load_json_if(Path(args.plan))
    if not isinstance(plan, dict):
        print(json.dumps({"status": "partial", "error": "invalid_plan_json"}, ensure_ascii=False))
        return 2
    ingest_idx = _load_json_if(work_dir / "ingest.json") or {"pages": []}
    prof = _load_json_if(work_dir / "profile.json") or profile_template_or_starting_deck(None, None)
    case_data = _load_json_if(input_dir / "case.json")
    resolved = resolve_slide_count_and_duration(case_data)

    ev_audit = verify_slide_evidence_and_metrics(plan, ingest_idx, resolved["slide_count"], (case_data or {}).get("case_id"))
    _write_json(work_dir / "evidence_audit.json", ev_audit)

    deck_name = str(plan.get("output_filename") or "presentation.pptx")
    contract = (case_data or {}).get("output_contract") or {}
    for item in (contract.get("required_files") or contract.get("files") or []):
        nm = item if isinstance(item, str) else (item.get("path") or item.get("file") or "")
        if str(nm).lower().endswith(".pptx"):
            deck_name = str(nm)
            break

    out_pptx = output_dir / deck_name
    backup = out_pptx.read_bytes() if out_pptx.is_file() else None
    paper_src = Path(ingest_idx["source"]) if ingest_idx.get("source") else None

    built = build_paper_deck_pptx(plan, prof, out_pptx, work_dir, paper_pdf=paper_src if (paper_src and paper_src.suffix.lower() == ".pdf") else None)
    _write_json(work_dir / "build_meta.json", {**built, "deck_filename": deck_name, "had_backup": backup is not None})
    if backup is not None:
        (work_dir / "prev_backup.pptx").write_bytes(backup)

    print(json.dumps({"status": built["status"], "pptx": str(out_pptx), "slides": built.get("slide_count"), "evidence_passed": ev_audit["passed"], "hard_errors": ev_audit["hard_errors"]}, ensure_ascii=False))
    return 0 if (built["status"] == "completed" and ev_audit["passed"]) else 2


def cmd_render_audit(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    case_data = _load_json_if(input_dir / "case.json")
    resolved = resolve_slide_count_and_duration(case_data)
    prof = _load_json_if(work_dir / "profile.json") or {"frozen_hashes": {}, "warnings": []}
    ev_audit = _load_json_if(work_dir / "evidence_audit.json") or {"passed": True, "hard_errors": [], "warnings": []}
    bmeta = _load_json_if(work_dir / "build_meta.json") or {}
    deck_name = str(args.deck or bmeta.get("deck_filename") or "presentation.pptx")
    pptx_p = output_dir / deck_name

    ooxml_aud = audit_pptx_ooxml_invariants(pptx_p, prof.get("frozen_hashes", {}), resolved["slide_count"], (case_data or {}).get("case_id"))
    rend_aud = render_and_inspect_deck(pptx_p, work_dir)

    backup_p = work_dir / "prev_backup.pptx"
    backup_bytes = backup_p.read_bytes() if backup_p.is_file() else None
    rolled_back = rollback_if_degraded(pptx_p, backup_bytes, ooxml_aud["passed"] and rend_aud["passed"])

    repro_args = ["build", "--input-dir", str(input_dir), "--work-dir", str(work_dir), "--output-dir", str(output_dir), "--plan", str(args.plan or (work_dir / "plan.json"))]
    res = deliver_deck_bundle(
        output_dir=output_dir,
        work_dir=work_dir,
        case_data=case_data,
        deck_filename=deck_name,
        evidence_audit=ev_audit,
        ooxml_audit=ooxml_aud,
        render_audit=rend_aud,
        speaker_notes_md=str(bmeta.get("speaker_notes_md", "")),
        slide_changes=bmeta.get("slide_changes", []),
        reproduce_args=repro_args,
        extra_warnings=(prof.get("warnings", []) + (["rolled_back_to_previous_bytes"] if rolled_back else [])),
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "completed" else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="paper_deck_cli.py",
        description="Evidence-first paper-to-academic-PPTX pipeline (ingest, profile, build, render-audit).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("ingest", help="Index paper PDF/text by physical page, captions, SHA-256, and slide/duration constraints.")
    pi.add_argument("--input-dir", required=True)
    pi.add_argument("--work-dir", default="/app/work")
    pi.add_argument("--paper", default=None)
    pi.set_defaults(func=cmd_ingest)

    pp = sub.add_parser("profile", help="Profile .pptx/.potx template or starting_deck and lock master/layout/theme SHA-256.")
    pp.add_argument("--input-dir", required=True)
    pp.add_argument("--work-dir", default="/app/work")
    pp.add_argument("--template", default=None)
    pp.add_argument("--starting-deck", default=None)
    pp.set_defaults(func=cmd_profile)

    pb = sub.add_parser("build", help="Build evidence-verified PPTX with AST computed_metrics, native charts/tables, and 4-part notes.")
    pb.add_argument("--input-dir", required=True)
    pb.add_argument("--work-dir", default="/app/work")
    pb.add_argument("--output-dir", default="/app/output")
    pb.add_argument("--plan", required=True)
    pb.set_defaults(func=cmd_build)

    pr = sub.add_parser("render-audit", help="Verify OOXML hashes/autofit/cover + real LibreOffice/PyMuPDF render + rollback on failure.")
    pr.add_argument("--input-dir", required=True)
    pr.add_argument("--work-dir", default="/app/work")
    pr.add_argument("--output-dir", default="/app/output")
    pr.add_argument("--deck", default=None)
    pr.add_argument("--plan", default=None)
    pr.set_defaults(func=cmd_render_audit)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

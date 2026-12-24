"""Thin CLI entry point for pv-label-refine (inspect, plan, svg-edit, audit)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from typing import List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.contract_io import deliver_outputs, verify_label_observations
from lib.image_audit import apply_svg_text_edits, audit_raster_candidate
from lib.probe_and_plan import compile_edit_plan, inspect_workspace, load_json_if_exists


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def cmd_inspect(args: argparse.Namespace) -> int:
    report = inspect_workspace(Path(args.input_dir))
    work_dir = Path(args.work_dir)
    _write_json(work_dir / "inspect.json", report)
    print(json.dumps({"status": report["status"], "figure": report.get("original_figure"), "channel": report.get("recommended_channel"), "terms_count": report.get("terms_count", 0), "warnings": report.get("warnings", [])}, ensure_ascii=False))
    return 0 if report["status"] == "completed" else 2


def cmd_plan(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    work_dir = Path(args.work_dir)
    inspect_path = work_dir / "inspect.json"
    inspect_data = load_json_if_exists(inspect_path) or inspect_workspace(input_dir)
    if inspect_data.get("status") != "completed":
        print(json.dumps(inspect_data, ensure_ascii=False))
        return 2
    spec = load_json_if_exists(Path(args.spec))
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_spec_json"}, ensure_ascii=False))
        return 2
    plan = compile_edit_plan(inspect_data, spec)
    _write_json(work_dir / "plan.json", plan)
    (work_dir / "edit_prompt.txt").write_text(plan["prompt_text"], encoding="utf-8", newline="\n")
    print(json.dumps({"status": plan["status"], "target_language": plan["target_language"], "edits": len(plan["edits"]), "hard_errors": plan["hard_errors"], "warnings": plan["warnings"]}, ensure_ascii=False))
    return 0 if plan["status"] == "completed" else 2


def cmd_svg_edit(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    plan = load_json_if_exists(Path(args.plan))
    if not isinstance(plan, dict):
        print(json.dumps({"status": "partial", "error": "missing_plan_json"}, ensure_ascii=False))
        return 2
    orig_svg = Path(args.original or plan.get("original_figure", ""))
    out_svg = Path(args.out_svg or (work_dir / "candidate.svg"))
    res = apply_svg_text_edits(orig_svg, out_svg, plan.get("edits", []))
    _write_json(work_dir / "svg_observations.json", {"observations": res["observations"]})
    print(json.dumps({"passed": res["passed"], "output_svg": res["output_svg"], "hard_errors": res["hard_errors"]}, ensure_ascii=False))
    return 0 if res["passed"] else 2


def cmd_audit(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    plan = load_json_if_exists(Path(args.plan))
    if not isinstance(plan, dict):
        print(json.dumps({"status": "partial", "error": "missing_plan_json"}, ensure_ascii=False))
        return 2

    orig_path = Path(args.original or plan.get("original_figure", ""))
    cand_path = Path(args.candidate)
    case_data = load_json_if_exists(input_dir / "case.json")

    if cand_path.suffix.lower() == ".svg":
        struct_audit = {
            "passed": cand_path.is_file() and cand_path.stat().st_size > 0,
            "channel": "svg_text",
            "crops": [],
            "hard_errors": [] if cand_path.is_file() else ["missing_candidate_svg"],
            "warnings": [],
        }
    else:
        struct_audit = audit_raster_candidate(
            original_path=orig_path,
            candidate_path=cand_path,
            edits=plan.get("edits", []),
            crops_dir=work_dir / "crops",
            grid_corr_min=args.grid_corr_min,
            color_cos_min=args.color_cos_min,
            pad_px=args.pad_px,
        )

    obs_raw = load_json_if_exists(Path(args.observations)) if args.observations else None
    obs_list = obs_raw.get("observations", obs_raw) if isinstance(obs_raw, dict) else (obs_raw or [])
    labels_check = verify_label_observations(plan, obs_list if isinstance(obs_list, list) else [])

    repro_args = [
        "audit",
        "--input-dir", str(input_dir),
        "--work-dir", str(work_dir),
        "--output-dir", str(output_dir),
        "--plan", str(args.plan),
        "--candidate", str(cand_path),
    ]
    if args.observations:
        repro_args.extend(["--observations", str(args.observations)])

    result = deliver_outputs(
        output_dir=output_dir,
        work_dir=work_dir,
        candidate_figure=cand_path,
        case_data=case_data,
        plan=plan,
        struct_audit=struct_audit,
        labels_check=labels_check,
        extra_warnings=[],
        extra_hard_errors=[],
        reproduce_args=repro_args,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "completed" else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="label_refine_cli.py",
        description="PV scientific figure text refinement, bilingual layout planning, and 64x64 structural auditing.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("inspect", help="Inspect original figure, palette, font rules, glossary, and environment.")
    pi.add_argument("--input-dir", required=True)
    pi.add_argument("--work-dir", default="/app/work")
    pi.set_defaults(func=cmd_inspect)

    pp = sub.add_parser("plan", help="Compile target-language-locked 4-scenario edit plan and prompt.")
    pp.add_argument("--input-dir", required=True)
    pp.add_argument("--work-dir", default="/app/work")
    pp.add_argument("--spec", required=True)
    pp.set_defaults(func=cmd_plan)

    ps = sub.add_parser("svg-edit", help="Apply precision vector SVG <text> edits without rasterizing.")
    ps.add_argument("--plan", required=True)
    ps.add_argument("--work-dir", default="/app/work")
    ps.add_argument("--original", default=None)
    ps.add_argument("--out-svg", default=None)
    ps.set_defaults(func=cmd_svg_edit)

    pa = sub.add_parser("audit", help="Run 64x64 structural audit, 3x crop export, label check, and clean delivery.")
    pa.add_argument("--input-dir", required=True)
    pa.add_argument("--work-dir", default="/app/work")
    pa.add_argument("--output-dir", default="/app/output")
    pa.add_argument("--plan", required=True)
    pa.add_argument("--candidate", required=True)
    pa.add_argument("--original", default=None)
    pa.add_argument("--observations", default=None)
    pa.add_argument("--grid-corr-min", type=float, default=0.88)
    pa.add_argument("--color-cos-min", type=float, default=0.95)
    pa.add_argument("--pad-px", type=int, default=20)
    pa.set_defaults(func=cmd_audit)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

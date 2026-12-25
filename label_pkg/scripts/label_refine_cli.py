"""Thin CLI entry point for pv-label-refine (inspect, plan, grid, crop, composite, svg-edit, audit-only, repair-prompt, patch, audit)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from typing import Any, List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.contract_io import deliver_outputs, normalize_observations_payload, verify_label_observations
from lib.image_audit import (
    apply_svg_text_edits,
    audit_raster_candidate,
    composite_feathered_crop,
    export_highres_local_crop,
    infer_audit_scenario,
    render_coordinate_grid_0_1000,
)
from lib.pil_patch import apply_micro_patches
from lib.probe_and_plan import (
    compile_edit_plan,
    compile_repair_prompt,
    inspect_workspace,
    load_json_if_exists,
    write_inspect_digest,
)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def cmd_inspect(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    report = inspect_workspace(Path(args.input_dir))
    _write_json(work_dir / "inspect.json", report)
    write_inspect_digest(work_dir / "inspect_digest.md", report)
    if report.get("starter_spec"):
        _write_json(work_dir / "plan.starter.json", report["starter_spec"])
        starter_plan = compile_edit_plan(report, report["starter_spec"])
        (work_dir / "locked_prompt.txt").write_text(starter_plan["prompt_text"], encoding="utf-8", newline="\n")
    print(json.dumps({
        "status": "completed",
        "figure": report.get("original_figure"),
        "channel": report.get("recommended_channel"),
        "is_wide_landscape": report.get("is_wide_landscape", False),
        "vlm_ocr_detected": report.get("vlm_ocr_detected", False),
        "allow_text_only": report.get("allow_text_only", False),
        "terms_count": report.get("terms_count", 0),
        "digest": str(work_dir / "inspect_digest.md"),
        "starter": str(work_dir / "plan.starter.json"),
        "warnings": report.get("warnings", []),
    }, ensure_ascii=False))
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    input_dir, work_dir = Path(args.input_dir), Path(args.work_dir)
    inspect_data = load_json_if_exists(work_dir / "inspect.json") or inspect_workspace(input_dir)
    spec = load_json_if_exists(Path(args.spec))
    if not isinstance(spec, dict):
        print(json.dumps({"status": "partial", "error": "invalid_spec_json"}, ensure_ascii=False))
        return 2
    plan = compile_edit_plan(inspect_data, spec)
    _write_json(work_dir / "plan.json", plan)
    (work_dir / "locked_prompt.txt").write_text(plan["prompt_text"], encoding="utf-8", newline="\n")
    (work_dir / "edit_prompt.txt").write_text(plan["prompt_text"], encoding="utf-8", newline="\n")
    print(json.dumps({"status": plan["status"], "target_language": plan["target_language"], "edits": len(plan["edits"]), "hard_errors": plan["hard_errors"], "warnings": plan["warnings"]}, ensure_ascii=False))
    return 0 if plan["status"] == "completed" else 2


def cmd_grid(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    out_p = Path(args.out or (work_dir / "grid_0_1000.png"))
    res = render_coordinate_grid_0_1000(Path(args.image), out_p, step=args.step)
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_crop(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    bbox = [float(x) for x in args.bbox.split(",")]
    out_p = Path(args.out or (work_dir / "local_crops" / f"{args.id}_crop.png"))
    res = export_highres_local_crop(Path(args.image), bbox, args.bbox_unit, out_p, pad_px=args.pad_px)
    _write_json(out_p.with_suffix(".meta.json"), res)
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_composite(args: argparse.Namespace) -> int:
    if args.meta:
        meta = load_json_if_exists(Path(args.meta))
        box = meta["crop_box_px"]
    else:
        box = [int(x) for x in args.box_px.split(",")]
    res = composite_feathered_crop(Path(args.base), Path(args.edited_crop), box, Path(args.out), feather_px=args.feather_px)
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_patch(args: argparse.Namespace) -> int:
    patches_raw = load_json_if_exists(Path(args.patches))
    plist = patches_raw.get("patches", patches_raw) if isinstance(patches_raw, dict) else (patches_raw or [])
    res = apply_micro_patches(Path(args.candidate), Path(args.out), plist)
    print(json.dumps(res, ensure_ascii=False))
    return 0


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


def cmd_audit_only(args: argparse.Namespace) -> int:
    """Side-effect-free audit: writes heatmap/2x2 tiles/3x strips ONLY into work_dir, NEVER touches /app/output/."""
    work_dir = Path(args.work_dir)
    plan = load_json_if_exists(Path(args.plan)) if args.plan else {"edits": []}
    orig_path = Path(args.original or (plan or {}).get("original_figure", ""))
    cand_path = Path(args.candidate)
    eff_scenario = infer_audit_scenario(plan=plan, edits=(plan or {}).get("edits", []), explicit_scenario=args.scenario)
    res = audit_raster_candidate(
        orig_path,
        cand_path,
        (plan or {}).get("edits", []),
        work_dir / "crops",
        grid_corr_min=args.grid_corr_min,
        color_cos_min=args.color_cos_min,
        pad_px=args.pad_px,
        scenario=eff_scenario,
    )
    _write_json(work_dir / "audit_only_report.json", res)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["passed"] else 2


def cmd_repair_prompt(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    plan = load_json_if_exists(Path(args.plan)) or {}
    lchk = load_json_if_exists(Path(args.labels_check)) or {}
    saud = load_json_if_exists(Path(args.audit_report)) if args.audit_report else {}
    failed = [c for c in lchk.get("checks", []) if c.get("status") != "verified"]
    rep = compile_repair_prompt(plan, failed, (saud or {}).get("hard_errors", []), round_num=args.round)
    out_p = work_dir / f"repair_prompt_r{args.round}.txt"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(rep["prompt_text"], encoding="utf-8", newline="\n")
    print(json.dumps({"round": rep["round"], "failed_count": rep["failed_count"], "prompt_path": str(out_p)}, ensure_ascii=False))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    input_dir, work_dir, output_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
    plan = load_json_if_exists(Path(args.plan)) if args.plan else None
    if not isinstance(plan, dict):
        inspect_d = load_json_if_exists(work_dir / "inspect.json") or inspect_workspace(input_dir)
        plan = compile_edit_plan(inspect_d, inspect_d["starter_spec"])
        _write_json(work_dir / "plan.json", plan)

    cand_raw = args.native_edit or args.candidate
    if not cand_raw:
        print(json.dumps({"status": "partial", "error": "missing_candidate_or_native_edit"}, ensure_ascii=False))
        return 2
    cand_path = Path(cand_raw)
    orig_path = Path(args.original or plan.get("original_figure", ""))
    case_data = load_json_if_exists(input_dir / "case.json")

    if cand_path.suffix.lower() == ".svg":
        struct_audit = {"passed": cand_path.is_file() and cand_path.stat().st_size > 0, "channel": "svg_text", "crops": [], "hard_errors": [] if cand_path.is_file() else ["missing_candidate_svg"], "warnings": []}
    else:
        eff_scenario = infer_audit_scenario(plan=plan, edits=plan.get("edits", []), explicit_scenario=args.scenario)
        struct_audit = audit_raster_candidate(
            orig_path,
            cand_path,
            plan.get("edits", []),
            work_dir / "crops",
            grid_corr_min=args.grid_corr_min,
            color_cos_min=args.color_cos_min,
            pad_px=args.pad_px,
            scenario=eff_scenario,
        )

    obs_raw = load_json_if_exists(Path(args.observations)) if args.observations else None
    obs_list = normalize_observations_payload(obs_raw)
    labels_check = verify_label_observations(plan, obs_list, text_only_mode=bool(args.text_only))
    fin_vals = load_json_if_exists(Path(args.finalize_values)) if args.finalize_values else None

    repro_args = ["audit", "--input-dir", str(input_dir), "--work-dir", str(work_dir), "--output-dir", str(output_dir), "--plan", str(args.plan or (work_dir / "plan.json")), "--native-edit", str(cand_path)]
    if args.observations:
        repro_args.extend(["--observations", str(args.observations)])
    if args.text_only:
        repro_args.append("--text-only")

    result = deliver_outputs(output_dir, work_dir, cand_path, case_data, plan, struct_audit, labels_check, [], [], repro_args, finalize_values=fin_vals)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "completed" else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="label_refine_cli.py", description="Dual-route PV figure label refinement, coordinate grid, crop+composite, audit-only, micro-patch & spotless delivery.")
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("inspect", help="Read-only probe of figure, resources.yaml, task.md & glossary -> digest + starter.json (exit 0).")
    pi.add_argument("--input-dir", required=True)
    pi.add_argument("--work-dir", default="/app/work")
    pi.set_defaults(func=cmd_inspect)

    pp = sub.add_parser("plan", help="Compile 4-scenario language-locked plan & locked_prompt.txt (zero-bbox friendly).")
    pp.add_argument("--input-dir", required=True)
    pp.add_argument("--work-dir", default="/app/work")
    pp.add_argument("--spec", required=True)
    pp.set_defaults(func=cmd_plan)

    pg = sub.add_parser("grid", help="Render 0-1000 coordinate grid overlay PNG for visual bounding-box selection.")
    pg.add_argument("--image", required=True)
    pg.add_argument("--work-dir", default="/app/work")
    pg.add_argument("--out", default=None)
    pg.add_argument("--step", type=int, default=100)
    pg.set_defaults(func=cmd_grid)

    pc = sub.add_parser("crop", help="Export high-resolution local padded crop for wide/localized formula editing.")
    pc.add_argument("--image", required=True)
    pc.add_argument("--id", required=True)
    pc.add_argument("--bbox", required=True, help="x0,y0,x1,y1")
    pc.add_argument("--bbox-unit", default="grid_1000")
    pc.add_argument("--pad-px", type=int, default=24)
    pc.add_argument("--work-dir", default="/app/work")
    pc.add_argument("--out", default=None)
    pc.set_defaults(func=cmd_crop)

    pm = sub.add_parser("composite", help="Feather-blend edited local crop back onto original image.")
    pm.add_argument("--base", required=True)
    pm.add_argument("--edited-crop", required=True)
    pm.add_argument("--meta", default=None)
    pm.add_argument("--box-px", default=None)
    pm.add_argument("--feather-px", type=int, default=8)
    pm.add_argument("--out", required=True)
    pm.set_defaults(func=cmd_composite)

    pt = sub.add_parser("patch", help="Surgical Pillow micro-patch on final candidate (ghost removal / single-label reset).")
    pt.add_argument("--candidate", required=True)
    pt.add_argument("--patches", required=True)
    pt.add_argument("--out", required=True)
    pt.set_defaults(func=cmd_patch)

    ps = sub.add_parser("svg-edit", help="Precision vector SVG <text> in-place edit channel.")
    ps.add_argument("--plan", required=True)
    ps.add_argument("--work-dir", default="/app/work")
    ps.add_argument("--original", default=None)
    ps.add_argument("--out-svg", default=None)
    ps.set_defaults(func=cmd_svg_edit)

    pao = sub.add_parser("audit-only", help="Side-effect-free scenario-adaptive structural audit + heatmap + 2x2 tiles + 3x strips (never writes /app/output).")
    pao.add_argument("--candidate", required=True)
    pao.add_argument("--original", default=None)
    pao.add_argument("--plan", default=None)
    pao.add_argument("--work-dir", default="/app/work")
    pao.add_argument("--scenario", default=None)
    pao.add_argument("--grid-corr-min", type=float, default=None)
    pao.add_argument("--color-cos-min", type=float, default=None)
    pao.add_argument("--pad-px", type=int, default=20)
    pao.set_defaults(func=cmd_audit_only)

    prp = sub.add_parser("repair-prompt", help="Compile targeted repair prompt strictly for failed items (max 3 rounds).")
    prp.add_argument("--plan", required=True)
    prp.add_argument("--labels-check", required=True)
    prp.add_argument("--audit-report", default=None)
    prp.add_argument("--round", type=int, default=1)
    prp.add_argument("--work-dir", default="/app/work")
    prp.set_defaults(func=cmd_repair_prompt)

    pa = sub.add_parser("audit", help="Single-step scenario-adaptive audit + label check + spotless 3-file delivery (--native-edit, --text-only, --finalize-values).")
    pa.add_argument("--input-dir", required=True)
    pa.add_argument("--work-dir", default="/app/work")
    pa.add_argument("--output-dir", default="/app/output")
    pa.add_argument("--plan", default=None)
    pa.add_argument("--candidate", default=None)
    pa.add_argument("--native-edit", default=None)
    pa.add_argument("--original", default=None)
    pa.add_argument("--observations", default=None)
    pa.add_argument("--text-only", action="store_true")
    pa.add_argument("--finalize-values", default=None)
    pa.add_argument("--scenario", default=None)
    pa.add_argument("--grid-corr-min", type=float, default=None)
    pa.add_argument("--color-cos-min", type=float, default=None)
    pa.add_argument("--pad-px", type=int, default=20)
    pa.set_defaults(func=cmd_audit)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

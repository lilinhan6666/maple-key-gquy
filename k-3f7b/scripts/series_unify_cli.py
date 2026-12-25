"""Thin CLI entry point for pv-series-unify (inspect, draft, apply, verify)."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.svg_engine import (
    backfill_missing_figure_path_c,
    build_missing_figure_briefs,
    compose_svg_path_b,
    discover_input_assets,
    load_inherited_locks,
    merge_explicit_spec_over_defaults,
    unify_svg_path_a,
    write_series_digest_and_starter,
)
from lib.verify_and_report import verify_and_deliver_series


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _extract_svg_sci_tokens(svg_path: Path, terms_map: Dict[str, str]) -> List[str]:
    import re

    try:
        root = ET.parse(svg_path).getroot()
    except Exception:
        return []
    sorted_keys = sorted((k for k in terms_map.keys() if k), key=len, reverse=True)
    pat = re.compile("|".join(re.escape(k) for k in sorted_keys)) if sorted_keys else None
    tokens: List[str] = []
    for el in root.iter():
        if el.tag.endswith("}text") or el.tag == "text":
            txt = " ".join("".join(el.itertext()).split())
            if any(k in txt for k in ("PCE", "Voc", "Jsc", "FF", "PV-", "mA/cm", "K", "°C")):
                mapped = pat.sub(lambda m: terms_map[m.group(0)], txt) if pat else txt
                tokens.append(mapped)
    return tokens


def cmd_inspect(args: argparse.Namespace) -> int:
    """Read-only probe of /input & resources.yaml: ALWAYS exits 0 and writes series_digest.md + series.starter.json."""
    work_dir = Path(args.work_dir)
    info = discover_input_assets(Path(args.input_dir))
    _write_json(work_dir / "inspect.json", info)
    write_series_digest_and_starter(work_dir, info)
    print(json.dumps({
        "status": "completed",
        "series_svgs": len(info["series_svgs"]),
        "icon_svgs": len(info["icon_svgs"]),
        "missing_svg_targets": info["missing_svg_targets"],
        "terms_count": len(info["terms"]),
        "resources_yaml": info.get("environment_resources_path"),
        "digest": str(work_dir / "series_digest.md"),
        "starter": str(work_dir / "series.starter.json"),
    }, ensure_ascii=False))
    return 0


def cmd_draft(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    input_dir = Path(args.input_dir)
    inspect_p = work_dir / "inspect.json"
    info = _load_json(inspect_p) if inspect_p.is_file() else discover_input_assets(input_dir)

    style = info["style"]
    assets_registry = info["assets_registry"]
    terms = info.get("terms", {})
    inherited = False
    if args.inherit_from:
        try:
            style, assets_registry = load_inherited_locks(Path(args.inherit_from))
            inherited = True
        except Exception as exc:
            print(json.dumps({"status": "partial", "error": str(exc)}, ensure_ascii=False))
            return 2

    explicit_spec = None
    spec_arg = args.spec or args.plan
    if spec_arg:
        explicit_spec = _load_json(Path(spec_arg))
        if not inherited:
            style, assets_registry, terms = merge_explicit_spec_over_defaults(
                style, assets_registry, terms, explicit_spec, Path(spec_arg).parent
            )
        elif isinstance(explicit_spec, dict) and isinstance(explicit_spec.get("terms"), dict):
            terms = {**terms, **{str(k): str(v) for k, v in explicit_spec["terms"].items()}}

    compose_specs: List[Dict[str, Any]] = []
    if args.compose:
        c_raw = _load_json(Path(args.compose))
        compose_specs = c_raw if isinstance(c_raw, list) else c_raw.get("figures", [c_raw])
    elif isinstance(explicit_spec, dict) and explicit_spec.get("path_b_compose"):
        compose_specs = list(explicit_spec["path_b_compose"])
    elif info.get("compose_path"):
        c_raw = _load_json(Path(info["compose_path"]))
        compose_specs = c_raw if isinstance(c_raw, list) else c_raw.get("figures", [c_raw])

    path_a = explicit_spec["path_a_figures"] if (isinstance(explicit_spec, dict) and "path_a_figures" in explicit_spec) else info.get("series_svgs", [])
    compose_targets = {str(c.get("target_rel") or c.get("filename") or f"composed_{i+1}.svg").replace("\\", "/") for i, c in enumerate(compose_specs)}
    raw_missing = explicit_spec["missing_svg_targets"] if (isinstance(explicit_spec, dict) and "missing_svg_targets" in explicit_spec) else info.get("missing_svg_targets", [])
    still_missing = [t for t in raw_missing if t not in compose_targets]
    briefs = build_missing_figure_briefs(still_missing, style, assets_registry, info.get("case_data"))

    plan = {
        "status": "completed",
        "case_id": info.get("case_id"),
        "inherited_locks": inherited,
        "explicit_spec_applied": explicit_spec is not None,
        "style": style,
        "assets_registry": assets_registry,
        "terms": terms,
        "path_a_figures": path_a,
        "path_b_compose": compose_specs,
        "path_c_missing_briefs": briefs,
        "case_data": info.get("case_data"),
    }
    _write_json(work_dir / "plan.json", plan)
    if briefs:
        _write_json(work_dir / "missing_figure_briefs.json", {"briefs": briefs})
    print(json.dumps({
        "status": "completed",
        "inherited_locks": inherited,
        "explicit_spec_applied": explicit_spec is not None,
        "path_a": len(plan["path_a_figures"]),
        "path_b": len(plan["path_b_compose"]),
        "path_c_missing": len(briefs),
    }, ensure_ascii=False))
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    plan_path = Path(args.plan or args.spec)
    plan = _load_json(plan_path)
    style = plan["style"]
    assets_registry = plan["assets_registry"]
    terms_map = plan.get("terms", {})

    applied_records: List[Dict[str, Any]] = []
    required_labels_by_fig: Dict[str, List[str]] = {}
    extra_warnings: List[str] = []

    for fig in plan.get("path_a_figures", []):
        src = Path(fig["source"])
        t_rel = str(fig["target_rel"]).replace("\\", "/")
        required_labels_by_fig[t_rel] = _extract_svg_sci_tokens(src, terms_map)
        rec = unify_svg_path_a(src, output_dir / t_rel, style, assets_registry, terms_map)
        rec["target_rel"] = t_rel
        applied_records.append(rec)

    import re

    sorted_tkeys = sorted((k for k in terms_map.keys() if k), key=len, reverse=True)
    t_pat = re.compile("|".join(re.escape(k) for k in sorted_tkeys)) if sorted_tkeys else None

    for i, cspec in enumerate(plan.get("path_b_compose", [])):
        t_rel = str(cspec.get("target_rel") or cspec.get("filename") or f"composed_{i+1}.svg").replace("\\", "/")
        rec = compose_svg_path_b(cspec, output_dir / t_rel, style, assets_registry, terms_map)
        rec["target_rel"] = t_rel
        applied_records.append(rec)
        expected_labels = []
        for n in cspec.get("nodes", []):
            if n.get("label"):
                raw_lbl = str(n["label"])
                expected_labels.append(t_pat.sub(lambda m: terms_map[m.group(0)], raw_lbl) if t_pat else raw_lbl)
        required_labels_by_fig[t_rel] = expected_labels

    backfill_map: Dict[str, Any] = {}
    if args.backfill:
        bf_raw = _load_json(Path(args.backfill))
        backfill_map = bf_raw.get("backfills", bf_raw) if isinstance(bf_raw, dict) else {}

    missing_unfilled: List[str] = []
    for brief in plan.get("path_c_missing_briefs", []):
        t_rel = str(brief["target_rel"]).replace("\\", "/")
        entry = backfill_map.get(t_rel) or backfill_map.get(Path(t_rel).name)
        if entry is None:
            missing_unfilled.append(t_rel)
            continue
        rec = backfill_missing_figure_path_c(t_rel, entry, output_dir / t_rel, style, assets_registry, terms_map)
        rec["target_rel"] = t_rel
        applied_records.append(rec)
        if brief.get("required_labels"):
            required_labels_by_fig[t_rel] = [str(x) for x in brief["required_labels"]]

    manifest = {
        "applied_records": applied_records,
        "missing_unfilled": missing_unfilled,
        "required_labels_by_fig": required_labels_by_fig,
        "extra_warnings": extra_warnings,
    }
    _write_json(work_dir / "applied_manifest.json", manifest)
    print(json.dumps({"applied": len(applied_records), "missing_unfilled": missing_unfilled}, ensure_ascii=False))
    return 0 if not missing_unfilled else 2


def cmd_verify(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    output_dir = Path(args.output_dir)
    plan_p = Path(args.plan or args.spec)
    plan = _load_json(plan_p)
    manifest = _load_json(Path(args.manifest or (work_dir / "applied_manifest.json")))
    fin_vals = _load_json(Path(args.finalize_values)) if args.finalize_values else None

    repro_args = [
        "verify", "--work-dir", str(work_dir), "--output-dir", str(output_dir),
        "--plan", str(plan_p), "--manifest", str(args.manifest or (work_dir / "applied_manifest.json")),
    ]
    res = verify_and_deliver_series(
        output_dir=output_dir,
        work_dir=work_dir,
        case_data=plan.get("case_data"),
        style=plan["style"],
        assets_registry=plan["assets_registry"],
        applied_records=manifest.get("applied_records", []),
        missing_unfilled=manifest.get("missing_unfilled", []),
        required_labels_by_fig=manifest.get("required_labels_by_fig", {}),
        extra_warnings=manifest.get("extra_warnings", []),
        reproduce_args=repro_args,
        finalize_values=fin_vals,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "completed" else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="series_unify_cli.py",
        description="PV scientific SVG series asset reuse, CSS flattening, explicit --spec precedence, topology composition, and verification.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("inspect", help="Read-only scan of /input & resources.yaml -> series_digest.md + series.starter.json (exit 0).")
    pi.add_argument("--input-dir", required=True)
    pi.add_argument("--work-dir", default="/app/work")
    pi.set_defaults(func=cmd_inspect)

    pd = sub.add_parser("draft", help="Build unified plan across Path A/B/C; explicit --spec/--plan keys never overwritten by auto defaults.")
    pd.add_argument("--input-dir", required=True)
    pd.add_argument("--work-dir", default="/app/work")
    pd.add_argument("--spec", default=None)
    pd.add_argument("--plan", default=None)
    pd.add_argument("--compose", default=None)
    pd.add_argument("--inherit-from", default=None)
    pd.set_defaults(func=cmd_draft)

    pa = sub.add_parser("apply", help="Execute Path A unification, Path B composition, and Path C backfill.")
    pa.add_argument("--work-dir", default="/app/work")
    pa.add_argument("--output-dir", default="/app/output")
    pa.add_argument("--plan", default=None)
    pa.add_argument("--spec", default=None)
    pa.add_argument("--backfill", default=None)
    pa.set_defaults(func=cmd_apply)

    pv = sub.add_parser("verify", help="Audit unified SVGs (hard blockers vs soft warnings), apply --finalize-values & emit result.json.")
    pv.add_argument("--work-dir", default="/app/work")
    pv.add_argument("--output-dir", default="/app/output")
    pv.add_argument("--plan", default=None)
    pv.add_argument("--spec", default=None)
    pv.add_argument("--manifest", default=None)
    pv.add_argument("--finalize-values", default=None)
    pv.set_defaults(func=cmd_verify)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

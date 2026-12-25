"""Six offline adversarial fault-injection guardrail probes for pv-series-unify (synthetic, non-official)."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.svg_engine import normalize_assets_map, normalize_style_config
from lib.verify_and_report import audit_single_svg, verify_and_deliver_series


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_series_probe_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "series_unify_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def probe_1_inspect_resources_yaml_digest_starter_always_exit_0() -> None:
    """inspect discovers resources.yaml and writes series_digest.md + series.starter.json even with empty /input."""
    root = _mk_tmp("p1")
    try:
        in_d, work_d = root / "in", root / "work"
        (in_d / "environment").mkdir(parents=True)
        (in_d / "environment" / "resources.yaml").write_text("svg_tools:\n  enabled: true\n", encoding="utf-8")
        r = _run_cli(["inspect", "--input-dir", str(in_d), "--work-dir", str(work_d)])
        assert r.returncode == 0
        assert (work_d / "series_digest.md").is_file() and (work_d / "series.starter.json").is_file()
        ins = json.loads((work_d / "inspect.json").read_text(encoding="utf-8"))
        assert ins["environment_resources"]["svg_tools"]["enabled"] is True
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_2_explicit_spec_never_overwritten_by_auto_defaults() -> None:
    """Explicit --spec style & terms override auto-discovered input/style.json and terms.csv."""
    root = _mk_tmp("p2")
    try:
        in_d, work_d = root / "in", root / "work"
        in_d.mkdir()
        (in_d / "style.json").write_text(json.dumps({"stroke_width": 1.2, "corner_radius": 4}), encoding="utf-8")
        (in_d / "terms.csv").write_text("from,to\nPCE,OldPCE\n", encoding="utf-8")
        (in_d / "fig1.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><text x="10" y="30">PCE PV-007</text></svg>', encoding="utf-8")
        spec_p = root / "explicit_spec.json"
        spec_p.write_text(json.dumps({"style": {"stroke_width": 3.5, "corner_radius": 14}, "terms": {"PCE": "OverridePCE"}}), encoding="utf-8")
        assert _run_cli(["inspect", "--input-dir", str(in_d), "--work-dir", str(work_d)]).returncode == 0
        assert _run_cli(["draft", "--input-dir", str(in_d), "--work-dir", str(work_d), "--spec", str(spec_p)]).returncode == 0
        plan = json.loads((work_d / "plan.json").read_text(encoding="utf-8"))
        assert plan["style"]["stroke_width"] == 3.5 and plan["style"]["corner_radius"] == 14.0
        assert plan["terms"]["PCE"] == "OverridePCE"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_3_off_palette_broken_use_and_lost_label_hard_blocked() -> None:
    """Off-palette color, broken <use> ref, and lost scientific label are all caught as hard blockers."""
    root = _mk_tmp("p3")
    try:
        style = normalize_style_config({"palette": ["#1B4F72", "#2E86AB", "#FFFFFF", "#1E293B"]})
        bad = root / "bad.svg"
        bad.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120">'
            '<rect width="240" height="120" fill="#FF00AA"/>'
            '<use href="#sym_missing" x="10" y="10"/>'
            '<text x="20" y="50" fill="#1E293B">Unrelated</text></svg>',
            encoding="utf-8",
        )
        aud = audit_single_svg(bad, style, ["PCE (%)"], {}, {})
        assert aud["passed"] is False
        joined = "\n".join(aud["hard_errors"])
        assert "off_palette_color" in joined and "broken_use_ref" in joined and "lost_scientific_labels" in joined
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_4_asset_count_mismatch_and_unfilled_panel_blocked() -> None:
    """Asset required_counts mismatch and unfilled required panel trigger partial + hard_errors."""
    root = _mk_tmp("p4")
    try:
        out_d, work_d = root / "out", root / "work"
        out_d.mkdir()
        style = normalize_style_config({"palette": ["#1B4F72", "#FFFFFF", "#1E293B"]})
        assets = normalize_assets_map({"assets": {"heater": {"keywords": ["Annealing"]}}, "required_counts": {"heater": 3}}, root)
        (out_d / "fig1.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
            '<defs><symbol id="sym_heater" viewBox="0 0 10 10"><rect width="10" height="10" fill="#1B4F72"/></symbol></defs>'
            '<rect width="200" height="100" fill="#FFFFFF"/><use href="#sym_heater" x="5" y="5"/>'
            '<text x="30" y="50" fill="#1E293B">PV-007</text></svg>',
            encoding="utf-8",
        )
        res = verify_and_deliver_series(
            out_d, work_d, {"case_id": "P4", "output_contract": {"required_files": ["fig1.svg", "fig2.svg", "result.json"]}},
            style, assets, [{"target_rel": "fig1.svg"}], ["fig2.svg"], {"fig1.svg": ["PV-007"]}, [], ["--help"],
        )
        assert res["status"] == "partial"
        joined = "\n".join(res["hard_errors"])
        assert "asset_required_count_mismatch" in joined and "unfilled_required_figure" in joined
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_5_soft_multi_stroke_spacing_and_no_renderer_stay_completed() -> None:
    """Multi-stroke-width, tight spacing, and missing PNG renderer stay warnings[] ONLY -> completed + exit 0."""
    root = _mk_tmp("p5")
    try:
        out_d, work_d = root / "out", root / "work"
        out_d.mkdir()
        style = normalize_style_config({"palette": ["#1B4F72", "#2E86AB", "#FFFFFF", "#1E293B"]})
        (out_d / "fig1.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="220" height="120">'
            '<rect width="220" height="120" fill="#FFFFFF"/>'
            '<line x1="10" y1="20" x2="100" y2="20" stroke="#1B4F72" stroke-width="1.5"/>'
            '<line x1="10" y1="40" x2="100" y2="40" stroke="#2E86AB" stroke-width="3.0"/>'
            '<text x="20" y="80" fill="#1E293B">PV-007</text>'
            '<text x="22" y="82" fill="#1E293B">PCE = 24.6%</text></svg>',
            encoding="utf-8",
        )
        res = verify_and_deliver_series(
            out_d, work_d, {"case_id": "P5", "output_contract": {"required_files": ["fig1.svg", "result.json"]}},
            style, normalize_assets_map({}, root), [{"target_rel": "fig1.svg"}], [], {"fig1.svg": ["PV-007"]},
            ["optional_png_renderer_unavailable"], ["--help"],
        )
        assert res["status"] == "completed" and res["all_present"] is True
        w_join = "\n".join(res["warnings"])
        assert "soft_multi_stroke_width" in w_join and "soft_tight_text_spacing" in w_join and "optional_png_renderer_unavailable" in w_join
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_6_tampered_inherit_blocked_and_open_contract_finalize_values() -> None:
    """Tampered inherited lock fails draft with exit 2; --finalize-values satisfies open contract on overwrite rerun."""
    root = _mk_tmp("p6")
    try:
        in_d, work_d, out_d = root / "in", root / "work", root / "out"
        in_d.mkdir()
        (in_d / "fig1.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><text x="10" y="30">PV-007</text></svg>', encoding="utf-8")
        (in_d / "case.json").write_text(
            json.dumps({"case_id": "P6", "output_contract": {"required_files": ["fig1.svg", "result.json"], "required_fields": ["case_id", "status", "series_verdict"]}}),
            encoding="utf-8",
        )
        assert _run_cli(["inspect", "--input-dir", str(in_d), "--work-dir", str(work_d)]).returncode == 0
        assert _run_cli(["draft", "--input-dir", str(in_d), "--work-dir", str(work_d)]).returncode == 0
        assert _run_cli(["apply", "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(work_d / "plan.json")]).returncode == 0
        # Missing open-contract field -> exit 2
        assert _run_cli(["verify", "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(work_d / "plan.json")]).returncode == 2
        # Supply --finalize-values -> overwrite rerun succeeds!
        fv = work_d / "fv.json"
        fv.write_text(json.dumps({"series_verdict": "unified_3_panels"}), encoding="utf-8")
        r_ok = _run_cli(["verify", "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(work_d / "plan.json"), "--finalize-values", str(fv)])
        assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
        assert json.loads((out_d / "result.json").read_text(encoding="utf-8"))["series_verdict"] == "unified_3_panels"
        # Tamper locked_style.json and verify --inherit-from blocks with exit 2
        ls = json.loads((out_d / "locked_style.json").read_text(encoding="utf-8"))
        ls["stroke_width"] = 88.0
        (out_d / "locked_style.json").write_text(json.dumps(ls), encoding="utf-8")
        assert _run_cli(["draft", "--input-dir", str(in_d), "--work-dir", str(root / "w2"), "--inherit-from", str(out_d)]).returncode == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    probes = [
        ("inspect_resources_yaml_digest_starter_exit_0", probe_1_inspect_resources_yaml_digest_starter_always_exit_0),
        ("explicit_spec_precedence_over_auto_defaults", probe_2_explicit_spec_never_overwritten_by_auto_defaults),
        ("off_palette_broken_use_lost_label_hard_block", probe_3_off_palette_broken_use_and_lost_label_hard_blocked),
        ("asset_count_mismatch_and_unfilled_panel_block", probe_4_asset_count_mismatch_and_unfilled_panel_blocked),
        ("soft_multi_stroke_spacing_no_renderer_completed", probe_5_soft_multi_stroke_spacing_and_no_renderer_stay_completed),
        ("tampered_inherit_and_open_contract_finalize", probe_6_tampered_inherit_blocked_and_open_contract_finalize_values),
    ]
    passed = 0
    for name, fn in probes:
        fn()
        passed += 1
        print(f"  [PASS] {name}")
    print(f"ADVERSARIAL PROBES: {passed}/{len(probes)} passed")
    return 0 if passed == len(probes) else 2


if __name__ == "__main__":
    raise SystemExit(main())

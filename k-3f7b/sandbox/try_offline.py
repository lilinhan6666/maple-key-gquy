"""Pure offline end-to-end demo for pv-series-unify (inspect digest+starter, explicit --spec, Path A+B+C, inherit, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_series_demo_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "series_unify_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def main() -> int:
    sample_compose = PKG_ROOT / "sandbox" / "sample_compose.json"
    root = _mk_tmp("main")
    try:
        in_dir, work_dir, out_dir = root / "input", root / "work", root / "output"
        (in_dir / "assets").mkdir(parents=True)
        (in_dir / "figures").mkdir(parents=True)
        (in_dir / "environment").mkdir(parents=True)
        (in_dir / "environment" / "resources.yaml").write_text("svg_pipeline:\n  vector_first: true\n", encoding="utf-8")

        icon_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            '<rect x="2" y="4" width="20" height="6" fill="#2E86AB"/>'
            '<rect x="2" y="12" width="20" height="8" fill="#E07A5F"/></svg>'
        )
        for icon_name in ("film_stack.svg", "annealer.svg", "solar_sim.svg", "analyzer.svg"):
            (in_dir / "assets" / icon_name).write_text(icon_svg, encoding="utf-8")

        (in_dir / "style.json").write_text(
            json.dumps({
                "palette": {"primary": "#1B4F72", "secondary": "#2E86AB", "accent": "#E07A5F", "surface": "#F8FAFC", "text": "#1E293B", "background": "#FFFFFF"},
                "font_family": "Arial, Helvetica, sans-serif",
                "font_sizes": {"title": 18, "section": 14, "label": 12, "caption": 10},
                "stroke_width": 1.8, "corner_radius": 8,
            }, indent=2),
            encoding="utf-8",
        )
        (in_dir / "assets_map.json").write_text(
            json.dumps({
                "assets": {
                    "film_stack": {"file": "assets/film_stack.svg", "keywords": ["Perovskite", "Thin Film"]},
                    "annealer": {"file": "assets/annealer.svg", "keywords": ["Annealing", "380 K"]},
                    "solar_sim": {"file": "assets/solar_sim.svg", "keywords": ["Solar Simulator", "J-V"]},
                    "analyzer": {"file": "assets/analyzer.svg", "keywords": ["PCE", "Efficiency"]},
                },
                "required_counts": {"film_stack": 2, "annealer": 2, "solar_sim": 1, "analyzer": 1},
            }, indent=2),
            encoding="utf-8",
        )
        (in_dir / "terms.csv").write_text("from,to\nPerovskite Solar Cell,PSC\nPerovskite,PVK\nEffciency,Efficiency\n", encoding="utf-8")
        (in_dir / "case.json").write_text(
            json.dumps({
                "case_id": "PV-SERIES-DEMO-01",
                "output_contract": {
                    "required_files": [
                        "figures/fig1_device_stack.svg",
                        "figures/fig2_pv_characterization_flow.svg",
                        "figures/fig3_stability_backfill.svg",
                        "locked_style.json", "locked_assets.json", "result.json",
                    ]
                },
            }, indent=2),
            encoding="utf-8",
        )

        fig1_svg = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="320">\n'
            '  <defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
            '<path d="M 0 1 L 10 5 L 0 9 z" fill="crimson"/></marker></defs>\n'
            '  <style>:root { --card-border: hsl(204, 62%, 28%); --accent-old: tomato; } '
            '.card { fill: whitesmoke; stroke: var(--card-border, #000000); } '
            'text { font-family: Comic Sans MS; font-size: 13px; fill: darkslategray; }</style>\n'
            '  <g opacity="0.95"><rect class="card" x="30" y="70" width="230" height="110"/>'
            '<text x="64" y="110"><tspan>Perovskite </tspan><tspan>Solar Cell</tspan><tspan> PV-007</tspan></text>'
            '<text x="64" y="142" font-size="11px">PCE (%) Effciency = 24.6%</text></g>\n'
            '  <g><rect class="card" x="360" y="70" width="230" height="110"/>'
            '<text x="394" y="110">Thermal Annealing at 380 K</text>'
            '<text x="394" y="142" font-size="11px">Voc = 1.18 V, Jsc = 25.4 mA/cm²</text></g>\n'
            '  <line x1="260" y1="125" x2="356" y2="125" stroke="var(--accent-old, crimson)" marker-end="url(#arrow)"/>\n'
            "</svg>\n"
        )
        (in_dir / "figures" / "fig1_device_stack.svg").write_text(fig1_svg, encoding="utf-8")

        assert _run_cli(["inspect", "--input-dir", str(in_dir), "--work-dir", str(work_dir)]).returncode == 0
        assert (work_dir / "series_digest.md").is_file()
        assert (work_dir / "series.starter.json").is_file()

        assert _run_cli(["draft", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--compose", str(sample_compose)]).returncode == 0
        assert (work_dir / "missing_figure_briefs.json").is_file()

        bf_svg = work_dir / "gen_fig3.svg"
        bf_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="520" height="240">'
            '<rect x="20" y="20" width="480" height="200" fill="aliceblue" stroke="steelblue"/>'
            '<text x="260" y="120" text-anchor="middle" fill="navy">PV-007 T80 Stability (1000 h)</text></svg>',
            encoding="utf-8",
        )
        bf_json = work_dir / "backfill.json"
        bf_json.write_text(json.dumps({"figures/fig3_stability_backfill.svg": {"generated_svg": str(bf_svg)}}), encoding="utf-8")

        assert _run_cli(["apply", "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(work_dir / "plan.json"), "--backfill", str(bf_json)]).returncode == 0
        r4 = _run_cli(["verify", "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(work_dir / "plan.json")])
        assert r4.returncode == 0, r4.stdout + r4.stderr
        res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed" and res["all_present"] is True

        work2 = root / "work2"
        assert _run_cli(["draft", "--input-dir", str(in_dir), "--work-dir", str(work2), "--inherit-from", str(out_dir)]).returncode == 0
        plan2 = json.loads((work2 / "plan.json").read_text(encoding="utf-8"))
        assert plan2["inherited_locks"] is True

        print(json.dumps({
            "demo": "pv-series-unify",
            "status": res["status"],
            "figures_processed": res["figures_processed"],
            "total_asset_counts": res["total_asset_counts"],
            "inherited_lock_verified": plan2["inherited_locks"],
            "warnings": res["warnings"],
        }, ensure_ascii=False))
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

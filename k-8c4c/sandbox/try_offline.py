"""Pure offline end-to-end demo for pv-label-refine (dual-route, nested contract, spotless 3-file output, zero residue)."""

import sys

sys.dont_write_bytecode = True

import json
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:
    Image = None
    ImageDraw = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.image_audit import _write_png_stdlib


def _make_temp_root(prefix: str) -> Path:
    root = Path(tempfile.gettempdir()) / f"{prefix}_{secrets.token_hex(6)}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _make_synthetic_jv_png(path: Path, edited: bool = False, slight_resize: bool = False, ghost_spot: bool = False) -> None:
    w, h = 640, 440
    if Image is not None and ImageDraw is not None:
        img = Image.new("RGBA", (w, h), (255, 255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([70, 80, 595, 365], outline=(35, 50, 70, 255), width=2)
        pts = [(int(80 + (i / 60.0) * 490), int(350 - (1.0 - (i / 60.0) ** 5) * 240)) for i in range(61)]
        draw.line(pts, fill=(22, 95, 165, 255), width=4)
        draw.rectangle([365, 102, 575, 138], fill=(242, 247, 252, 255), outline=(22, 95, 165, 255))
        if not edited:
            draw.rectangle([50, 18, 590, 56], fill=(235, 238, 245, 255))
            draw.rectangle([12, 136, 48, 330], fill=(235, 238, 245, 255))
            draw.rectangle([448, 386, 602, 414], fill=(210, 80, 80, 255))
        else:
            draw.rectangle([50, 18, 590, 56], fill=(240, 244, 250, 255))
            draw.rectangle([12, 136, 48, 330], fill=(240, 244, 250, 255))
            if ghost_spot:
                draw.rectangle([470, 392, 510, 408], fill=(205, 120, 120, 255))
        if slight_resize:
            resample = getattr(Image, "Resampling", Image).BILINEAR
            img = img.resize((652, 444), resample)
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, format="PNG")
    else:
        px = [(255, 255, 255)] * (w * h)
        for y in range(80, 366):
            for x in (70, 71, 594, 595):
                px[y * w + x] = (35, 50, 70)
        for x in range(70, 596):
            for y in (80, 81, 364, 365):
                px[y * w + x] = (35, 50, 70)
        if not edited:
            for y in range(386, 414):
                for x in range(448, 602):
                    px[y * w + x] = (210, 80, 80)
        elif ghost_spot:
            for y in range(392, 408):
                for x in range(470, 510):
                    px[y * w + x] = (205, 120, 120)
        _write_png_stdlib(path, w, h, px)


def _make_synthetic_svg(path: Path) -> None:
    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="440" viewBox="0 0 640 440">\n'
        '  <rect width="640" height="440" fill="#FFFFFF"/>\n'
        '  <rect x="70" y="80" width="525" height="285" fill="none" stroke="#1F3A5F" stroke-width="2"/>\n'
        '  <text x="320" y="38" font-family="Arial" font-size="16" fill="#1A1A1A">'
        "Pervoskite Thin-Film J-V Characteristics of PV-007 at 380 K (n = 12)</text>\n"
        '  <text x="24" y="220" font-family="Arial" font-size="13" fill="#1A1A1A">Jsc (mA/cm2), d = 0.5 um</text>\n'
        '  <text x="380" y="124" font-family="Arial" font-size="13" fill="#165FA5">PCE = 24.6 ± 0.4% (AM 1.5G)</text>\n'
        '  <text x="460" y="405" font-family="Arial" font-size="12" fill="#CC3333">DRAFT-UNCHECKED</text>\n'
        "</svg>\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg, encoding="utf-8", newline="\n")


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "label_refine_cli.py"
    return subprocess.run(
        [sys.executable, "-B", str(cli)] + args,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    sample_plan = PKG_ROOT / "sandbox" / "sample_plan.json"
    root = _make_temp_root("pv_label_demo")
    try:
        # --- Channel 1: Dual-route raster PNG + nested output_contract + audit-only + patch + single-step --native-edit ---
        in_dir = root / "raster_case" / "input"
        work_dir = root / "raster_case" / "work"
        out_dir = root / "raster_case" / "output"
        in_dir.mkdir(parents=True)
        _make_synthetic_jv_png(in_dir / "original.png", edited=False)
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-LABEL-DEMO-01",
                    "output_contract": {
                        "figure": {"type": "path", "required": True, "value": "figure.png"},
                        "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (in_dir / "task.md").write_text(
            "Fix spelling typo Pervoskite -> Perovskite, unit mA/cm2 -> mA/cm², erase DRAFT-UNCHECKED.\n",
            encoding="utf-8",
        )
        (in_dir / "font_rules.json").write_text(json.dumps({"font_family": "Arial, Noto Sans CJK", "min_pt": 9}), encoding="utf-8")
        (in_dir / "environment").mkdir()
        (in_dir / "environment" / "resources.yaml").write_text("image_editor:\n  native_edit: true\n  dpi: 300\n", encoding="utf-8")

        r1 = _run_cli(["inspect", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r1.returncode == 0, r1.stdout + r1.stderr
        assert (work_dir / "inspect_digest.md").is_file()
        assert (work_dir / "plan.starter.json").is_file()
        assert (work_dir / "locked_prompt.txt").is_file()

        r2 = _run_cli(["plan", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--spec", str(sample_plan)])
        assert r2.returncode == 0, r2.stdout + r2.stderr

        # Grid overlay + audit-only (side-effect-free: output_dir must NOT exist yet!)
        assert _run_cli(["grid", "--image", str(in_dir / "original.png"), "--work-dir", str(work_dir)]).returncode == 0
        cand_raw = work_dir / "candidate_r1.png"
        _make_synthetic_jv_png(cand_raw, edited=True, slight_resize=False, ghost_spot=True)
        r_ao = _run_cli(["audit-only", "--plan", str(work_dir / "plan.json"), "--candidate", str(cand_raw), "--work-dir", str(work_dir)])
        assert r_ao.returncode == 0, r_ao.stdout + r_ao.stderr
        assert not out_dir.exists(), "audit-only must never touch output_dir"
        assert (work_dir / "diff_heatmap.png").is_file()
        assert (work_dir / "tiles_2x2").is_dir()

        # Micro-patch ghost spot cleanly without touching other edits
        patches_file = work_dir / "patches.json"
        patches_file.write_text(json.dumps({"patches": [{"op": "erase_spot", "bbox": [468, 390, 514, 410], "bbox_unit": "px"}]}), encoding="utf-8")
        cand_final = work_dir / "candidate_final.png"
        assert _run_cli(["patch", "--candidate", str(cand_raw), "--patches", str(patches_file), "--out", str(cand_final)]).returncode == 0

        plan_obj = json.loads((work_dir / "plan.json").read_text(encoding="utf-8"))
        obs = {
            "observations": [
                {"id": "main_title", "observed_text": plan_obj["edits"][0]["target_text"], "erased": False},
                {"id": "y_axis", "observed_text": "Jsc (mA/cm²), d = 0.5 µm", "erased": False},
                {"id": "pce_badge", "observed_text": "PCE = 24.6 ± 0.4% (AM 1.5G)", "erased": False},
                {"id": "draft_stamp", "observed_text": "", "erased": True},
            ]
        }
        obs_path = work_dir / "observations.json"
        obs_path.write_text(json.dumps(obs, ensure_ascii=False, indent=2), encoding="utf-8")

        r3 = _run_cli([
            "audit",
            "--input-dir", str(in_dir),
            "--work-dir", str(work_dir),
            "--output-dir", str(out_dir),
            "--plan", str(work_dir / "plan.json"),
            "--native-edit", str(cand_final),
            "--observations", str(obs_path),
        ])
        assert r3.returncode == 0, r3.stdout + r3.stderr
        res_raster = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res_raster["status"] == "completed", res_raster
        assert res_raster["all_present"] is True
        assert res_raster["figure"] == "figure.png"
        assert sorted(p.name for p in out_dir.iterdir()) == ["figure.png", "labels_check.json", "result.json"]
        assert (work_dir / "report.md").is_file()
        assert (work_dir / "reproduce.py").is_file()

        # --- Channel 2: Pure Vector SVG precision edit ---
        svg_in, svg_work, svg_out = root / "svg_case" / "input", root / "svg_case" / "work", root / "svg_case" / "output"
        svg_in.mkdir(parents=True)
        _make_synthetic_svg(svg_in / "original.svg")
        (svg_in / "case.json").write_text(
            json.dumps({
                "case_id": "PV-LABEL-SVG-02",
                "output_contract": {"required_files": ["figure.svg", "labels_check.json", "result.json"]},
            }),
            encoding="utf-8",
        )
        assert _run_cli(["inspect", "--input-dir", str(svg_in), "--work-dir", str(svg_work)]).returncode == 0
        assert _run_cli(["plan", "--input-dir", str(svg_in), "--work-dir", str(svg_work), "--spec", str(sample_plan)]).returncode == 0
        assert _run_cli(["svg-edit", "--plan", str(svg_work / "plan.json"), "--work-dir", str(svg_work)]).returncode == 0
        r_svg = _run_cli([
            "audit",
            "--input-dir", str(svg_in),
            "--work-dir", str(svg_work),
            "--output-dir", str(svg_out),
            "--plan", str(svg_work / "plan.json"),
            "--native-edit", str(svg_work / "candidate.svg"),
            "--observations", str(svg_work / "svg_observations.json"),
        ])
        assert r_svg.returncode == 0, r_svg.stdout + r_svg.stderr
        res_svg = json.loads((svg_out / "result.json").read_text(encoding="utf-8"))
        assert res_svg["status"] == "completed", res_svg

        print(json.dumps({
            "demo": "pv-label-refine",
            "raster_status": res_raster["status"],
            "raster_output_files": sorted(p.name for p in out_dir.iterdir()),
            "raster_grid_corr": res_raster["structural_audit"]["grid_corr"],
            "svg_status": res_svg["status"],
            "svg_verified": res_svg["labels_summary"]["verified"],
        }, ensure_ascii=False))
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

"""Pure offline end-to-end demo for pv-label-refine (zero residue inside package)."""

import sys

sys.dont_write_bytecode = True

import json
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


def _make_synthetic_jv_png(path: Path, edited: bool = False, slight_resize: bool = False) -> None:
    w, h = 640, 440
    if Image is not None and ImageDraw is not None:
        img = Image.new("RGBA", (w, h), (255, 255, 255, 255))
        draw = ImageDraw.Draw(img)
        # Plot frame and synthetic perovskite J-V curve
        draw.rectangle([70, 80, 595, 365], outline=(35, 50, 70, 255), width=2)
        pts = []
        for i in range(0, 61):
            vx = i / 60.0
            jy = 1.0 - (vx ** 5)
            px = int(80 + vx * 490)
            py = int(350 - jy * 240)
            pts.append((px, py))
        draw.line(pts, fill=(22, 95, 165, 255), width=4)
        # Keep-box inset
        draw.rectangle([365, 102, 575, 138], fill=(242, 247, 252, 255), outline=(22, 95, 165, 255))
        if not edited:
            # Title box (source text band)
            draw.rectangle([50, 18, 590, 56], fill=(235, 238, 245, 255))
            # Y-axis band
            draw.rectangle([12, 136, 48, 330], fill=(235, 238, 245, 255))
            # Draft watermark to be erased
            draw.rectangle([448, 386, 602, 414], fill=(210, 80, 80, 255))
        else:
            # Edited title & y-axis inside edit bboxes; draft stamp cleanly erased to white
            draw.rectangle([50, 18, 590, 56], fill=(240, 244, 250, 255))
            draw.rectangle([12, 136, 48, 330], fill=(240, 244, 250, 255))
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
        _write_png_stdlib(path, w, h, px)


def _make_synthetic_svg(path: Path) -> None:
    svg = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="640" height="440" viewBox="0 0 640 440">
  <rect width="640" height="440" fill="#FFFFFF"/>
  <rect x="70" y="80" width="525" height="285" fill="none" stroke="#1F3A5F" stroke-width="2"/>
  <text x="320" y="38" font-family="Arial" font-size="16" fill="#1A1A1A">Pervoskite Thin-Film J-V Characteristics of PV-007 at 380 K (n = 12)</text>
  <text x="24" y="220" font-family="Arial" font-size="13" fill="#1A1A1A">Jsc (mA/cm2), d = 0.5 um</text>
  <text x="380" y="124" font-family="Arial" font-size="13" fill="#165FA5">PCE = 24.6 ± 0.4% (AM 1.5G)</text>
  <text x="460" y="405" font-family="Arial" font-size="12" fill="#CC3333">DRAFT-UNCHECKED</text>
</svg>
"""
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
    with tempfile.TemporaryDirectory(prefix="pv_label_demo_") as tmp:
        root = Path(tmp)
        # --- Channel 1: Raster RGBA PNG with slight 1.8% size drift ---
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
                        "required_files": ["refined.png", "labels_check.json", "result.json"]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (in_dir / "font_rules.json").write_text(
            json.dumps({"font_family": "Arial, Noto Sans CJK", "min_pt": 9}),
            encoding="utf-8",
        )
        (in_dir / "environment").mkdir()
        (in_dir / "environment" / "resources.yaml").write_text(
            "image_editor:\n  native_edit: true\n  dpi: 300\n", encoding="utf-8"
        )

        r1 = _run_cli(["inspect", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r1.returncode == 0, r1.stdout + r1.stderr
        r2 = _run_cli(
            ["plan", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--spec", str(sample_plan)]
        )
        assert r2.returncode == 0, r2.stdout + r2.stderr

        cand_png = work_dir / "candidate.png"
        _make_synthetic_jv_png(cand_png, edited=True, slight_resize=(Image is not None))
        plan_obj = json.loads((work_dir / "plan.json").read_text(encoding="utf-8"))
        obs = {
            "observations": [
                {
                    "id": "main_title",
                    "observed_text": plan_obj["edits"][0]["target_text"],
                    "erased": False,
                },
                {
                    "id": "y_axis",
                    "observed_text": "Jsc (mA/cm²), d = 0.5 µm",  # test safe µ≡μ folding
                    "erased": False,
                },
                {
                    "id": "pce_badge",
                    "observed_text": "PCE = 24.6 ± 0.4% (AM 1.5G)",
                    "erased": False,
                },
                {"id": "draft_stamp", "observed_text": "", "erased": True},
            ]
        }
        obs_path = work_dir / "observations.json"
        obs_path.write_text(json.dumps(obs, ensure_ascii=False, indent=2), encoding="utf-8")

        r3 = _run_cli(
            [
                "audit",
                "--input-dir", str(in_dir),
                "--work-dir", str(work_dir),
                "--output-dir", str(out_dir),
                "--plan", str(work_dir / "plan.json"),
                "--candidate", str(cand_png),
                "--observations", str(obs_path),
            ]
        )
        assert r3.returncode == 0, r3.stdout + r3.stderr
        res_raster = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res_raster["status"] == "completed", res_raster
        assert res_raster["deliverables"]["all_present"] is True
        assert (work_dir / "crops" / "main_title_3x.png").is_file()

        # --- Channel 2: Pure Vector SVG precision edit ---
        svg_in = root / "svg_case" / "input"
        svg_work = root / "svg_case" / "work"
        svg_out = root / "svg_case" / "output"
        svg_in.mkdir(parents=True)
        _make_synthetic_svg(svg_in / "original.svg")
        (svg_in / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-LABEL-SVG-02",
                    "output_contract": {
                        "required_files": ["refined.svg", "labels_check.json", "result.json"],
                        "allowed_files": ["refined.svg", "labels_check.json", "result.json"],
                    },
                }
            ),
            encoding="utf-8",
        )
        assert _run_cli(["inspect", "--input-dir", str(svg_in), "--work-dir", str(svg_work)]).returncode == 0
        assert (
            _run_cli(
                ["plan", "--input-dir", str(svg_in), "--work-dir", str(svg_work), "--spec", str(sample_plan)]
            ).returncode
            == 0
        )
        assert (
            _run_cli(["svg-edit", "--plan", str(svg_work / "plan.json"), "--work-dir", str(svg_work)]).returncode
            == 0
        )
        r_svg = _run_cli(
            [
                "audit",
                "--input-dir", str(svg_in),
                "--work-dir", str(svg_work),
                "--output-dir", str(svg_out),
                "--plan", str(svg_work / "plan.json"),
                "--candidate", str(svg_work / "candidate.svg"),
                "--observations", str(svg_work / "svg_observations.json"),
            ]
        )
        assert r_svg.returncode == 0, r_svg.stdout + r_svg.stderr
        res_svg = json.loads((svg_out / "result.json").read_text(encoding="utf-8"))
        assert res_svg["status"] == "completed", res_svg
        assert not (svg_out / "report.md").exists(), "allowed_files should keep report.md in work_dir"
        assert (svg_work / "report.md").is_file()

        print(
            json.dumps(
                {
                    "demo": "pv-label-refine",
                    "raster_status": res_raster["status"],
                    "raster_grid_corr": res_raster["structural_audit"]["grid_corr"],
                    "raster_warnings": res_raster["warnings"],
                    "svg_status": res_svg["status"],
                    "svg_verified": res_svg["labels_summary"]["verified"],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

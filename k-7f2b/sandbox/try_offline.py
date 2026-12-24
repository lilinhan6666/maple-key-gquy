"""Pure offline end-to-end demo for pv-paper-deck (dynamically creates PDF + template PPTX in TemporaryDirectory, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import contextlib
import json
import subprocess
import tempfile
from pathlib import Path

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

try:
    import pptx  # type: ignore
    from pptx.util import Inches  # type: ignore
except ImportError:
    pptx = None

PKG_ROOT = Path(__file__).resolve().parent.parent


def _build_synthetic_paper_pdf(path: Path) -> None:
    if pymupdf is None:
        path.with_suffix(".txt").write_text(
            "Device PV-007 annealed at 380 K achieved PCE of 24.6% with Voc of 1.18 V and Jsc of 25.4 mA/cm2.\n"
            "--- PAGE 2 ---\n"
            "Table 1 summarizes the photovoltaic parameters across 300 K, 350 K, and 380 K.\n"
            "Fig. 1: J-V curve of perovskite solar cell PV-007.\n",
            encoding="utf-8",
        )
        return
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((50, 80), "380 K Thermal Annealing of Perovskite Photovoltaic Thin Films", fontsize=14)
    p1.insert_text(
        (50, 120),
        "Abstract: Device PV-007 annealed at 380 K achieved PCE of 24.6% with Voc of 1.18 V and Jsc of 25.4 mA/cm2.",
        fontsize=10,
    )
    p2 = doc.new_page(width=595, height=842)
    # Draw synthetic figure box in left column above caption
    p2.draw_rect(pymupdf.Rect(50, 90, 270, 240), color=(0.1, 0.3, 0.5), width=2)
    p2.insert_text((50, 260), "Fig. 1: J-V curve of PV-007 thin film.", fontsize=10)
    p2.insert_text(
        (50, 310),
        "Table 1 summarizes the photovoltaic parameters across 300 K, 350 K, and 380 K.",
        fontsize=10,
    )
    doc.save(str(path))
    doc.close()


def _build_synthetic_template_pptx(path: Path) -> None:
    if pptx is None:
        return
    prs = pptx.Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    prs.save(str(path))


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "paper_deck_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def main() -> int:
    sample_plan = PKG_ROOT / "sandbox" / "sample_deck_plan.json"
    with tempfile.TemporaryDirectory(prefix="pv_paper_deck_demo_") as tmp:
        root = Path(tmp)
        in_dir, work_dir, out_dir = root / "input", root / "work", root / "output"
        in_dir.mkdir()
        _build_synthetic_paper_pdf(in_dir / "pv_paper.pdf")
        _build_synthetic_template_pptx(in_dir / "lab_template.pptx")
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-PAPER-CASE-88",
                    "constraints": {"slide_count": 3, "duration_minutes": 5},
                    "output_contract": {
                        "required_files": ["presentation.pptx", "speaker_notes.md", "report.md", "reproduce.py", "result.json"]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        r1 = _run_cli(["ingest", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r1.returncode == 0, r1.stdout + r1.stderr

        r2 = _run_cli(["profile", "--input-dir", str(in_dir), "--work-dir", str(work_dir)])
        assert r2.returncode == 0, r2.stdout + r2.stderr

        r3 = _run_cli(
            ["build", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(sample_plan)]
        )
        assert r3.returncode == 0, r3.stdout + r3.stderr

        r4 = _run_cli(
            ["render-audit", "--input-dir", str(in_dir), "--work-dir", str(work_dir), "--output-dir", str(out_dir), "--plan", str(sample_plan)]
        )
        assert r4.returncode == 0, r4.stdout + r4.stderr
        res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed", res
        assert res["slide_count"] == 3
        assert res["deliverables"]["all_present"] is True

        print(
            json.dumps(
                {
                    "demo": "pv-paper-deck",
                    "status": res["status"],
                    "slide_count": res["slide_count"],
                    "evidence_passed": res["evidence_passed"],
                    "ooxml_passed": res["ooxml_passed"],
                    "render_executed": res["render_executed"],
                    "warnings": res["warnings"],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

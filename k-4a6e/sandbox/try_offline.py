"""Pure offline end-to-end demo for pv-template-adapt (Mode A 4:3->16:9 + Mode B dark-bg 7 components, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import contextlib
import json
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

try:
    import pptx  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.shapes import MSO_SHAPE  # type: ignore
    from pptx.util import Inches  # type: ignore
except ImportError:
    pptx = None

PKG_ROOT = Path(__file__).resolve().parent.parent


def _write_png(path: Path, w: int, h: int, rgb: bytes) -> None:
    raw = b"".join(b"\x00" + rgb * w for _ in range(h))
    def ch(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", ihdr) + ch(b"IDAT", zlib.compress(raw, 6)) + ch(b"IEND", b""))


def _make_dark_target_template(path: Path) -> None:
    prs = pptx.Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    # Set dark navy background on slideMaster (triggers dark_background=True & white tray on light figures)
    bg = prs.slide_masters[0].background
    bg.fill.solid()
    bg.fill.fore_color.rgb = RGBColor(15, 23, 42)
    prs.save(str(path))


def _make_4_3_starting_deck(path: Path, img_path: Path) -> None:
    prs = pptx.Presentation()
    prs.slide_width = Inches(10.0)
    prs.slide_height = Inches(7.5)
    blank = next((ly for ly in prs.slide_layouts if "blank" in (ly.name or "").lower()), prs.slide_layouts[-1])
    s1 = prs.slides.add_slide(blank)
    s1.shapes.add_textbox(Inches(0.6), Inches(0.5), Inches(8.8), Inches(1.0)).text_frame.text = "PV-007 Preserved Slide (24.6%)"
    s1.shapes.add_picture(str(img_path), Inches(1.0), Inches(2.0), width=Inches(4.0))
    s1.notes_slide.notes_text_frame.text = "Preserve this original scientific note verbatim."

    s2 = prs.slides.add_slide(blank)
    s2.shapes.add_textbox(Inches(0.6), Inches(0.5), Inches(8.8), Inches(1.0)).text_frame.text = "Draft Title v1 for PV-007"
    prs.save(str(path))


def _make_paper_pdf(path: Path) -> None:
    if pymupdf is None:
        path.with_suffix(".txt").write_text(
            "Device PV-007 at 380 K reached PCE 24.6%, Voc 1.18 V, Jsc 25.4 mA/cm2, gaining 5.0% over 19.6% at 300 K.\n"
            "Fig. 1 shows dense perovskite grain morphology after 380 K annealing.\n"
            "Table 1 lists 300 K (1.09 V, 23.5 mA/cm2, 19.6%), 350 K (1.14 V, 24.6 mA/cm2, 22.0%), and 380 K (1.18 V, 25.4 mA/cm2, 24.6%).\n",
            encoding="utf-8",
        )
        return
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((40, 80), "Device PV-007 at 380 K reached PCE 24.6%, Voc 1.18 V, Jsc 25.4 mA/cm2, gaining 5.0% over 19.6% at 300 K.", fontsize=10)
    p2 = doc.new_page(width=595, height=842)
    # Wide light-background figure box in top band of page 2 (AR ~ 2.4 -> triggers wide-top + white tray!)
    p2.draw_rect(pymupdf.Rect(48, 84, 535, 300), fill=(0.98, 0.98, 0.99), color=(0.1, 0.3, 0.5), width=2)
    p2.insert_text((60, 190), "Wide PV-007 SEM / EQE Band", fontsize=12)
    p2.insert_text((48, 340), "Fig. 1 shows dense perovskite grain morphology after 380 K annealing.", fontsize=10)
    p2.insert_text((48, 380), "Table 1 lists 300 K (1.09 V, 23.5 mA/cm2, 19.6%), 350 K (1.14 V, 24.6 mA/cm2, 22.0%), and 380 K (1.18 V, 25.4 mA/cm2, 24.6%).", fontsize=9)
    doc.save(str(path))
    doc.close()


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "template_adapt_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def main() -> int:
    if pptx is None:
        print(json.dumps({"demo": "pv-template-adapt", "skipped": "python-pptx_missing"}))
        return 0
    sample_b = PKG_ROOT / "sandbox" / "sample_plan_mode_b.json"
    with tempfile.TemporaryDirectory(prefix="pv_adapt_demo_") as tmp:
        root = Path(tmp)
        in_dir, work_b, out_b = root / "input", root / "work_b", root / "out_b"
        in_dir.mkdir()
        tmpl_p = in_dir / "dark_target_template.pptx"
        _make_dark_target_template(tmpl_p)
        _make_paper_pdf(in_dir / "pv_paper.pdf")
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-ADAPT-CASE-10",
                    "output_contract": {
                        "required_files": ["adapted.pptx", "review_report.json", "report.md", "reproduce.py", "result.json"]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        # --- Mode B full loop (dark template + 300-DPI wide figure + white tray + review) ---
        assert _run_cli(["prepare", "--input-dir", str(in_dir), "--work-dir", str(work_b), "--template", str(tmpl_p)]).returncode == 0
        r_b = _run_cli(["build", "--input-dir", str(in_dir), "--work-dir", str(work_b), "--output-dir", str(out_b), "--template", str(tmpl_p), "--plan", str(sample_b)])
        assert r_b.returncode == 0, r_b.stdout + r_b.stderr
        r_rev_b = _run_cli(["review", "--input-dir", str(in_dir), "--work-dir", str(work_b), "--output-dir", str(out_b), "--template", str(tmpl_p), "--plan", str(sample_b)])
        assert r_rev_b.returncode == 0, r_rev_b.stdout + r_rev_b.stderr
        res_b = json.loads((out_b / "result.json").read_text(encoding="utf-8"))
        assert res_b["status"] == "completed", res_b

        # --- Mode A full loop (4:3 starting deck -> 16:9 dark target with preserve + revise) ---
        img_p = root / "orig_fig.png"
        _write_png(img_p, 80, 60, b"\x1b\x4f\x72")
        start_p = in_dir / "starting_4_3.pptx"
        _make_4_3_starting_deck(start_p, img_p)
        plan_a = root / "plan_a.json"
        plan_a.write_text(
            json.dumps(
                {
                    "mode": "mode_a",
                    "starting_deck": "starting_4_3.pptx",
                    "output_filename": "adapted.pptx",
                    "slide_modes": [
                        {"slide": 1, "slide_mode": "preserve"},
                        {"slide": 2, "slide_mode": "revise", "replacements": {"Draft Title v1": "Finalized 380 K Title"}},
                    ],
                }
            ),
            encoding="utf-8",
        )
        work_a, out_a = root / "work_a", root / "out_a"
        assert _run_cli(["prepare", "--input-dir", str(in_dir), "--work-dir", str(work_a), "--template", str(tmpl_p), "--starting-deck", str(start_p)]).returncode == 0
        assert _run_cli(["build", "--input-dir", str(in_dir), "--work-dir", str(work_a), "--output-dir", str(out_a), "--template", str(tmpl_p), "--plan", str(plan_a)]).returncode == 0
        r_rev_a = _run_cli(["review", "--input-dir", str(in_dir), "--work-dir", str(work_a), "--output-dir", str(out_a), "--template", str(tmpl_p), "--plan", str(plan_a)])
        assert r_rev_a.returncode == 0, r_rev_a.stdout + r_rev_a.stderr
        res_a = json.loads((out_a / "result.json").read_text(encoding="utf-8"))
        assert res_a["status"] == "completed", res_a

        print(
            json.dumps(
                {
                    "demo": "pv-template-adapt",
                    "mode_b_status": res_b["status"],
                    "mode_b_slides": res_b["slide_count"],
                    "mode_a_status": res_a["status"],
                    "mode_a_slides": res_a["slide_count"],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

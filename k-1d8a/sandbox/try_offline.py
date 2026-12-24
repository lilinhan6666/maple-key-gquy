"""Pure offline end-to-end demo for pv-deck-surgeon (cross-run edit, table, chart+xlsx 3-way sync, untouched lock, 0 residue)."""

import sys

sys.dont_write_bytecode = True

import json
import subprocess
import tempfile
from pathlib import Path

try:
    import pptx  # type: ignore
    from pptx.chart.data import CategoryChartData  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.chart import XL_CHART_TYPE  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore
except ImportError:
    pptx = None

PKG_ROOT = Path(__file__).resolve().parent.parent


def _make_existing_deck(path: Path) -> None:
    prs = pptx.Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = next((ly for ly in prs.slide_layouts if "blank" in (ly.name or "").lower()), prs.slide_layouts[-1])

    # Slide 1: split across two runs with bold+color styling!
    s1 = prs.slides.add_slide(blank)
    tb1 = s1.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(11.0), Inches(1.2))
    p = tb1.text_frame.paragraphs[0]
    r1 = p.add_run()
    r1.text = "Pervoskite "
    r1.font.bold = True
    r1.font.size = Pt(28)
    r1.font.color.rgb = RGBColor(27, 79, 114)
    r2 = p.add_run()
    r2.text = "PV-007 Thin-Film Review"
    r2.font.size = Pt(28)

    # Slide 2: native table + native column chart
    s2 = prs.slides.add_slide(blank)
    tbl = s2.shapes.add_table(2, 2, Inches(0.8), Inches(1.2), Inches(5.0), Inches(1.8)).table
    tbl.cell(0, 0).text = "Device"
    tbl.cell(0, 1).text = "PCE"
    tbl.cell(1, 0).text = "PV-007"
    tbl.cell(1, 1).text = "21.0%"

    cd = CategoryChartData()
    cd.categories = ["300K", "350K", "380K"]
    cd.add_series("PCE (%)", [19.0, 21.0, 22.0])
    s2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(6.2), Inches(1.2), Inches(6.0), Inches(4.2), cd)

    # Slide 3: untouched slide (must keep 100% identical raw XML SHA-256!)
    s3 = prs.slides.add_slide(blank)
    tb3 = s3.shapes.add_textbox(Inches(0.8), Inches(1.5), Inches(10.0), Inches(1.0))
    tb3.text_frame.text = "Untouched Appendix: AM 1.5G Measurement Protocol"

    prs.save(str(path))


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "deck_surgeon_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def main() -> int:
    if pptx is None:
        print(json.dumps({"demo": "pv-deck-surgeon", "skipped": "python-pptx_missing"}))
        return 0
    sample_ops = PKG_ROOT / "sandbox" / "sample_ops.json"
    with tempfile.TemporaryDirectory(prefix="pv_surgeon_demo_") as tmp:
        root = Path(tmp)
        in_dir, work_dir, out_dir = root / "input", root / "work", root / "output"
        in_dir.mkdir()
        src_pptx = in_dir / "draft.pptx"
        _make_existing_deck(src_pptx)
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "PV-SURGEON-01",
                    "output_contract": {
                        "required_files": ["draft.pptx", "change_log.md", "slide_diff.json", "content_map.json", "reproduce.py", "result.json"]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        assert _run_cli(["inspect", "--pptx", str(src_pptx), "--work-dir", str(work_dir)]).returncode == 0
        r_ed = _run_cli(
            [
                "edit",
                "--pptx", str(src_pptx),
                "--ops", str(sample_ops),
                "--input-dir", str(in_dir),
                "--work-dir", str(work_dir),
                "--output-dir", str(out_dir),
            ]
        )
        assert r_ed.returncode == 0, r_ed.stdout + r_ed.stderr
        out_pptx = out_dir / "draft.pptx"
        assert _run_cli(["verify", "--pptx", str(out_pptx), "--work-dir", str(work_dir)]).returncode == 0
        assert _run_cli(["check", "--pptx", str(out_pptx), "--work-dir", str(work_dir), "--case-id", "PV-SURGEON-01"]).returncode == 0
        assert _run_cli(["diff", "--before", str(work_dir / "versions" / "v0.pptx"), "--after", str(out_pptx)]).returncode == 0

        diff_obj = json.loads((out_dir / "slide_diff.json").read_text(encoding="utf-8"))
        assert diff_obj["slides"][2]["status"] == "unchanged_xml_locked"
        res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed" and res["deliverables"]["all_present"] is True

        print(
            json.dumps(
                {
                    "demo": "pv-deck-surgeon",
                    "status": res["status"],
                    "applied_ops": res["applied_ops"],
                    "slide3_status": diff_obj["slides"][2]["status"],
                    "versions_present": (work_dir / "versions" / "v0.pptx").is_file(),
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

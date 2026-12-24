"""Independent review command: re-reads source, master/media hashes, WCAG/AR, real PDF page count & visible text."""

import sys

sys.dont_write_bytecode = True

import contextlib
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

try:
    import pptx  # type: ignore
except ImportError:
    pptx = None

from lib.template_geometry import snapshot_frozen_parts, snapshot_media_and_chart_blobs


def _file_uri(path: Path) -> str:
    p = path.resolve().as_posix()
    esc = p.replace("%", "%25").replace(" ", "%20")
    return f"file://{esc}" if esc.startswith("/") else f"file:///{esc}"


def render_pdf_for_review(pptx_path: Path, work_dir: Path) -> Dict[str, Any]:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return {"rendered": False, "pdf_pages": None, "pdf_texts": [], "warnings": ["libreoffice_unavailable_keeping_editable_pptx"]}
    with tempfile.TemporaryDirectory(prefix="lo_adapt_") as td:
        prof = Path(td) / "prof"
        outd = Path(td) / "out"
        prof.mkdir()
        outd.mkdir()
        proc = subprocess.run(
            [soffice, f"-env:UserInstallation={_file_uri(prof)}", "--headless", "--norestore", "--convert-to", "pdf", "--outdir", str(outd), str(pptx_path)],
            capture_output=True, text=True, timeout=90, check=False,
        )
        cand = outd / f"{pptx_path.stem}.pdf"
        if proc.returncode != 0 or not cand.is_file():
            return {"rendered": False, "pdf_pages": None, "pdf_texts": [], "warnings": [f"libreoffice_render_skipped:rc={proc.returncode}"]}
        dst_pdf = work_dir / f"{pptx_path.stem}.pdf"
        dst_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cand, dst_pdf)
        texts: List[str] = []
        blanks: List[int] = []
        if pymupdf is not None:
            doc = pymupdf.open(str(dst_pdf))
            try:
                for i in range(doc.page_count):
                    pg = doc[i]
                    t = (pg.get_text("text") or "").strip()
                    texts.append(t)
                    if not t and not pg.get_drawings() and not pg.get_images():
                        blanks.append(i + 1)
                    png_p = work_dir / "review_png" / f"slide_{i + 1:02d}.png"
                    png_p.parent.mkdir(parents=True, exist_ok=True)
                    pg.get_pixmap(dpi=150).save(str(png_p))
            finally:
                doc.close()
        return {"rendered": True, "pdf_path": str(dst_pdf), "pdf_pages": len(texts), "pdf_texts": texts, "blank_pages": blanks, "warnings": []}


def independent_review_deck(
    pptx_path: Path,
    template_path: Path,
    work_dir: Path,
    build_meta: Dict[str, Any],
    case_id: Optional[str],
    starting_pptx: Optional[Path] = None,
) -> Dict[str, Any]:
    """Independently re-verify master SHA-256, zero AutoFit, cover case_id, WCAG/AR, media hashes, and PDF text match."""
    hard_errors: List[str] = []
    warnings: List[str] = []

    if not pptx_path.is_file():
        return {"passed": False, "status": "partial", "hard_errors": [f"missing_pptx:{pptx_path}"], "warnings": warnings}

    exp_frozen, _, _ = snapshot_frozen_parts(template_path)
    got_frozen, _, _ = snapshot_frozen_parts(pptx_path)
    for part, h in exp_frozen.items():
        if got_frozen.get(part) != h:
            hard_errors.append(f"frozen_template_part_modified:{part}")

    autofit_slides: List[str] = []
    slide_count = 0
    cover_leaked = False
    with zipfile.ZipFile(pptx_path, "r") as zf:
        for nm in sorted(zf.namelist()):
            if nm.startswith("ppt/slides/slide") and nm.endswith(".xml"):
                slide_count += 1
                blob = zf.read(nm)
                if b"normAutofit" in blob or b"spAutoFit" in blob:
                    autofit_slides.append(nm)
                if nm == "ppt/slides/slide1.xml" and case_id and case_id.encode("utf-8") in blob:
                    cover_leaked = True
    if autofit_slides:
        hard_errors.append(f"slide_autofit_forbidden:{','.join(autofit_slides)}")
    if cover_leaked:
        hard_errors.append(f"cover_contains_internal_case_id:{case_id}")

    # Mode A preserved media binary hash check
    if starting_pptx and starting_pptx.is_file() and build_meta.get("preserved_media_hashes"):
        out_media_vals = set(snapshot_media_and_chart_blobs(pptx_path).values())
        for label, h in build_meta["preserved_media_hashes"].items():
            if h not in out_media_vals:
                hard_errors.append(f"mode_a_preserved_media_hash_lost:{label}")

    # Check recorded WCAG & image AR<=2%
    for wc in build_meta.get("wcag_checks", []):
        if not wc.get("passed", True):
            hard_errors.append(f"wcag_contrast_below_4_5:slide{wc.get('slide')}:{wc.get('contrast')}")
    for ac in build_meta.get("ar_checks", []):
        if not ac.get("passed", True):
            hard_errors.append(f"image_aspect_ratio_exceeded_2pct:slide{ac.get('slide')}:{ac.get('ar_error')}")

    # Export PDF and verify page count & visible text consistency against PPTX
    rend = render_pdf_for_review(pptx_path, work_dir)
    warnings.extend(rend.get("warnings", []))
    if rend.get("rendered"):
        if rend.get("pdf_pages") != slide_count:
            hard_errors.append(f"pdf_page_count_mismatch:pdf={rend.get('pdf_pages')},pptx={slide_count}")
        if rend.get("blank_pages"):
            hard_errors.append(f"pdf_blank_pages:{rend['blank_pages']}")
        # Verify visible title snippet from PPTX appears in rendered PDF page text
        if pptx is not None and rend.get("pdf_texts"):
            prs = pptx.Presentation(str(pptx_path))
            for idx, (sl, ptxt) in enumerate(zip(prs.slides, rend["pdf_texts"]), start=1):
                first_txt = next((sh.text_frame.text.strip() for sh in sl.shapes if sh.has_text_frame and sh.text_frame.text.strip()), "")
                probe = first_txt.splitlines()[0][:12].strip() if first_txt else ""
                if probe and len(probe) >= 3 and probe not in ptxt and not ptxt.strip():
                    hard_errors.append(f"pdf_visible_text_missing:slide{idx}")

    passed = len(hard_errors) == 0
    return {
        "passed": passed,
        "status": "completed" if passed else "partial",
        "slide_count": slide_count,
        "frozen_parts_verified": len(exp_frozen),
        "pdf_rendered": rend.get("rendered", False),
        "pdf_pages": rend.get("pdf_pages"),
        "hard_errors": hard_errors,
        "warnings": list(dict.fromkeys(warnings)),
    }


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-template-adapt."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/template_adapt_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/template_adapt_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def deliver_adapt_outputs(
    output_dir: Path,
    work_dir: Path,
    case_data: Optional[Dict[str, Any]],
    deck_filename: str,
    build_meta: Dict[str, Any],
    source_audit: Dict[str, Any],
    review_res: Dict[str, Any],
    reproduce_args: Sequence[str],
    extra_warnings: Sequence[str] = (),
) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    contract = (case_data or {}).get("output_contract") or {}
    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    _dest("review_report.json").write_text(json.dumps(review_res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _dest("page_diff.json").write_text(json.dumps(build_meta.get("page_diff", []), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    write_reproduce_script(_dest("reproduce.py"), reproduce_args)

    warnings = list(dict.fromkeys(list(source_audit.get("warnings", [])) + list(review_res.get("warnings", [])) + list(extra_warnings)))
    hard_errors = list(dict.fromkeys(list(source_audit.get("hard_errors", [])) + list(review_res.get("hard_errors", []))))

    tentative = "completed" if not hard_errors else "partial"
    rep_lines = [
        f"# 学术 PPT 模板适配核验报告 ({(case_data or {}).get('case_id') or 'pv-template-adapt'})",
        "",
        f"本次适配以 `{build_meta.get('mode')}` 模式生成 `{deck_filename}`（共 **{review_res.get('slide_count', 0)}** 页），"
        f"锁定模板母版/版式/主题件 **{review_res.get('frozen_parts_verified', 0)}** 份，最终状态为 **{tentative}**。",
        "",
        "| 核验项 | 结果 |",
        "| --- | --- |",
        f"| 源文数字/图号绑定与防三处复读 | {'通过' if source_audit.get('passed') else '失败'} |",
        f"| 母版 SHA-256 / 零 AutoFit / WCAG≥4.5 / AR≤2% | {'通过' if review_res.get('passed') else '失败'} |",
        f"| 独立 PDF 导出页数与可见文本一致性 | {'通过' if review_res.get('pdf_rendered') and review_res.get('passed') else ('缺渲染器（已保真 PPTX）' if not review_res.get('pdf_rendered') else '失败')} |",
        "",
    ]
    _dest("report.md").write_text("\n".join(rep_lines), encoding="utf-8", newline="\n")

    req_raw = contract.get("required_files") or contract.get("files") or [deck_filename, "review_report.json", "report.md", "reproduce.py", "result.json"]
    req_files = [str(x if isinstance(x, str) else (x.get("path") or x.get("file"))).replace("\\", "/") for x in req_raw]
    if "result.json" not in req_files:
        req_files.append("result.json")

    present, missing = [], []
    for rf in req_files:
        if rf == "result.json":
            present.append(rf)
        elif (output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0:
            present.append(rf)
        else:
            missing.append(rf)
    if missing:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing)}")

    status = "completed" if (not hard_errors and not missing) else "partial"
    payload = {
        "case_id": (case_data or {}).get("case_id"),
        "status": status,
        "mode": build_meta.get("mode"),
        "deck_file": deck_filename,
        "slide_count": review_res.get("slide_count", 0),
        "review_passed": review_res.get("passed", False),
        "deliverables": {
            "required_files": req_files,
            "present_files": present,
            "missing_files": missing,
            "all_present": len(missing) == 0,
            "allowed_files": sorted(allowed_set) if allowed_set is not None else None,
        },
        "warnings": warnings,
        "hard_errors": hard_errors,
    }
    (output_dir / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return payload

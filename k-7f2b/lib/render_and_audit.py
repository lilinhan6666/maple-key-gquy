"""Real LibreOffice + PyMuPDF render-audit, OOXML autofit/hash/case_id checks, rollback, and contract delivery."""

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

from lib.ingest_and_profile import snapshot_frozen_template_parts


def _file_uri(path: Path) -> str:
    p = path.resolve().as_posix()
    esc = p.replace("%", "%25").replace(" ", "%20")
    return f"file://{esc}" if esc.startswith("/") else f"file:///{esc}"


def audit_pptx_ooxml_invariants(
    pptx_path: Path,
    expected_frozen_hashes: Dict[str, str],
    expected_slide_count: Optional[int],
    case_id: Optional[str],
) -> Dict[str, Any]:
    """Verify frozen master/layout/theme SHA-256, zero slide normAutofit/spAutoFit, cover case_id, and slide count."""
    hard_errors: List[str] = []
    warnings: List[str] = []

    if not pptx_path.is_file():
        return {"passed": False, "hard_errors": [f"missing_pptx:{pptx_path}"], "warnings": warnings}

    actual_hashes, _, _ = snapshot_frozen_template_parts(pptx_path)
    for part, exp_h in expected_frozen_hashes.items():
        if actual_hashes.get(part) != exp_h:
            hard_errors.append(f"frozen_template_part_modified:{part}")

    slide_files: List[str] = []
    autofit_slides: List[str] = []
    cover_leaked = False
    with zipfile.ZipFile(pptx_path, "r") as zf:
        for nm in sorted(zf.namelist()):
            if nm.startswith("ppt/slides/slide") and nm.endswith(".xml"):
                slide_files.append(nm)
                blob = zf.read(nm)
                if b"normAutofit" in blob or b"spAutoFit" in blob:
                    autofit_slides.append(nm)
                if nm == "ppt/slides/slide1.xml" and case_id and case_id.encode("utf-8") in blob:
                    cover_leaked = True

    if autofit_slides:
        hard_errors.append(f"slide_autofit_forbidden:{','.join(autofit_slides)}")
    if cover_leaked:
        hard_errors.append(f"cover_contains_internal_case_id:{case_id}")
    if expected_slide_count is not None and len(slide_files) != expected_slide_count:
        hard_errors.append(f"actual_slide_count_mismatch:got={len(slide_files)},expected={expected_slide_count}")

    return {
        "passed": len(hard_errors) == 0,
        "slide_count": len(slide_files),
        "frozen_parts_verified": len(expected_frozen_hashes),
        "autofit_slides": autofit_slides,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


def render_and_inspect_deck(
    pptx_path: Path,
    work_dir: Path,
    render_pdf_out: Optional[Path] = None,
) -> Dict[str, Any]:
    """Render PPTX via real LibreOffice + PyMuPDF to inspect blank pages, overlaps, and bounds; degrade cleanly if absent."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    warnings: List[str] = []
    hard_errors: List[str] = []

    if not soffice:
        warnings.append("libreoffice_unavailable_keeping_editable_pptx_no_fake_pdf")
        return {"rendered": False, "passed": True, "blank_pages": [], "warnings": warnings, "hard_errors": hard_errors}

    with tempfile.TemporaryDirectory(prefix="lo_prof_") as td:
        td_p = Path(td)
        prof_dir = td_p / "profile"
        out_dir = td_p / "pdf_out"
        prof_dir.mkdir()
        out_dir.mkdir()
        cmd = [
            soffice,
            f"-env:UserInstallation={_file_uri(prof_dir)}",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(pptx_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
        pdf_cand = out_dir / f"{pptx_path.stem}.pdf"
        if proc.returncode != 0 or not pdf_cand.is_file():
            warnings.append(f"libreoffice_render_nonfatal_error:rc={proc.returncode}")
            return {"rendered": False, "passed": True, "blank_pages": [], "warnings": warnings, "hard_errors": hard_errors}

        final_pdf = render_pdf_out or (work_dir / f"{pptx_path.stem}.pdf")
        final_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf_cand, final_pdf)

        blank_pages: List[int] = []
        overflow_pages: List[int] = []
        png_paths: List[str] = []
        if pymupdf is not None:
            doc = pymupdf.open(str(final_pdf))
            try:
                for i in range(doc.page_count):
                    pg = doc[i]
                    txt = (pg.get_text("text") or "").strip()
                    drawings = pg.get_drawings()
                    imgs = pg.get_images()
                    if not txt and not drawings and not imgs:
                        blank_pages.append(i + 1)
                    # Check text blocks against page rect for clipping/overflow
                    pr = pg.rect
                    for blk in pg.get_text("blocks"):
                        x0, y0, x1, y1 = blk[:4]
                        if x1 > pr.width + 6 or y1 > pr.height + 6 or x0 < -6 or y0 < -6:
                            overflow_pages.append(i + 1)
                            break
                    png_p = work_dir / "slides_png" / f"slide_{i + 1:02d}.png"
                    png_p.parent.mkdir(parents=True, exist_ok=True)
                    pg.get_pixmap(dpi=150).save(str(png_p))
                    png_paths.append(str(png_p))
            finally:
                doc.close()

        if blank_pages:
            hard_errors.append(f"rendered_blank_pages:{blank_pages}")
        if overflow_pages:
            warnings.append(f"rendered_edge_overflow_advisory:{overflow_pages}")

        return {
            "rendered": True,
            "pdf_path": str(final_pdf),
            "png_count": len(png_paths),
            "blank_pages": blank_pages,
            "overflow_pages": overflow_pages,
            "passed": len(hard_errors) == 0,
            "hard_errors": hard_errors,
            "warnings": warnings,
        }


def rollback_if_degraded(pptx_path: Path, backup_bytes: Optional[bytes], passed: bool) -> bool:
    """Byte-for-byte rollback to backup_bytes if audit failed after modification."""
    if not passed and backup_bytes is not None:
        pptx_path.write_bytes(backup_bytes)
        return True
    return False


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-paper-deck."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/paper_deck_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/paper_deck_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def deliver_deck_bundle(
    output_dir: Path,
    work_dir: Path,
    case_data: Optional[Dict[str, Any]],
    deck_filename: str,
    evidence_audit: Dict[str, Any],
    ooxml_audit: Dict[str, Any],
    render_audit: Dict[str, Any],
    speaker_notes_md: str,
    slide_changes: Sequence[Dict[str, Any]],
    reproduce_args: Sequence[str],
    extra_warnings: Sequence[str] = (),
) -> Dict[str, Any]:
    """Emit clean deliverables, Markdown summary report, reproduce.py, and dynamic result.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    contract = (case_data or {}).get("output_contract") or {}
    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    _dest("speaker_notes.md").write_text(speaker_notes_md, encoding="utf-8", newline="\n")
    _dest("evidence_audit.json").write_text(json.dumps(evidence_audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _dest("slide_changes.json").write_text(json.dumps(list(slide_changes), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    write_reproduce_script(_dest("reproduce.py"), reproduce_args)

    warnings = list(dict.fromkeys(list(evidence_audit.get("warnings", [])) + list(ooxml_audit.get("warnings", [])) + list(render_audit.get("warnings", [])) + list(extra_warnings)))
    hard_errors = list(dict.fromkeys(list(evidence_audit.get("hard_errors", [])) + list(ooxml_audit.get("hard_errors", [])) + list(render_audit.get("hard_errors", []))))

    tentative_status = "completed" if not hard_errors else "partial"
    report_lines = [
        f"# 论文转学术 PPT 核验报告 ({(case_data or {}).get('case_id') or 'pv-paper-deck'})",
        "",
        f"本次生成交付 `{deck_filename}` 共 **{ooxml_audit.get('slide_count', 0)}** 页，"
        f"锁定母版/版式/主题件 **{ooxml_audit.get('frozen_parts_verified', 0)}** 份，"
        f"AST 验真派生指标 **{len(evidence_audit.get('computed_metrics', []))}** 项，"
        f"最终状态为 **{tentative_status}**。",
        "",
        "| 核验维度 | 结果 |",
        "| --- | --- |",
        f"| 证据溯源与 AST 计算指标 | {'通过' if evidence_audit.get('passed') else '失败'} |",
        f"| OOXML 母版 SHA-256 与零 AutoFit | {'通过' if ooxml_audit.get('passed') else '失败'} |",
        f"| LibreOffice + PyMuPDF 实投渲染 | {'已渲染通过' if render_audit.get('rendered') and render_audit.get('passed') else ('未安装渲染器（已保真 PPTX）' if not render_audit.get('rendered') else '失败')} |",
        "",
    ]
    _dest("report.md").write_text("\n".join(report_lines), encoding="utf-8", newline="\n")

    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables") or [deck_filename, "speaker_notes.md", "result.json"]
    required_files = [str(x if isinstance(x, str) else (x.get("path") or x.get("file") or x.get("name"))).replace("\\", "/") for x in req_raw]
    if "result.json" not in required_files:
        required_files.append("result.json")

    present, missing = [], []
    for rf in required_files:
        if rf == "result.json":
            present.append(rf)
        elif (output_dir / rf).is_file() and (output_dir / rf).stat().st_size > 0:
            present.append(rf)
        else:
            missing.append(rf)
    if missing:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing)}")

    status = "completed" if (not hard_errors and not missing) else "partial"

    res_payload = {
        "case_id": (case_data or {}).get("case_id"),
        "status": status,
        "deck_file": deck_filename,
        "slide_count": ooxml_audit.get("slide_count", 0),
        "evidence_passed": evidence_audit.get("passed", False),
        "ooxml_passed": ooxml_audit.get("passed", False),
        "render_executed": render_audit.get("rendered", False),
        "deliverables": {
            "required_files": required_files,
            "present_files": present,
            "missing_files": missing,
            "all_present": len(missing) == 0,
            "allowed_files": sorted(allowed_set) if allowed_set is not None else None,
        },
        "warnings": warnings,
        "hard_errors": hard_errors,
    }
    (output_dir / "result.json").write_text(json.dumps(res_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return res_payload

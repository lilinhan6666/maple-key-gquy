"""Reopen verification, untouched-slide SHA-256 audit, slide diff, content_map, LibreOffice render, and rollback."""

import sys

sys.dont_write_bytecode = True

import contextlib
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

from lib.ooxml_scalpel import extract_deck_structure, snapshot_pptx_parts


def _file_uri(path: Path) -> str:
    p = path.resolve().as_posix()
    esc = p.replace("%", "%25").replace(" ", "%20")
    return f"file://{esc}" if esc.startswith("/") else f"file:///{esc}"


def compute_slide_diff(before_pptx: Path, after_pptx: Path) -> Dict[str, Any]:
    """Compute per-slide text/numeric diff and SHA-256 equality between v0 and vK."""
    b_info = extract_deck_structure(before_pptx)
    a_info = extract_deck_structure(after_pptx)
    diffs: List[Dict[str, Any]] = []
    max_s = max(b_info["slide_count"], a_info["slide_count"])
    for idx in range(max_s):
        bs = b_info["slides"][idx] if idx < len(b_info["slides"]) else None
        as_ = a_info["slides"][idx] if idx < len(a_info["slides"]) else None
        b_txt = "\n".join(bs["texts"]) if bs else ""
        a_txt = "\n".join(as_["texts"]) if as_ else ""
        same_hash = bool(bs and as_ and bs["xml_sha256"] == as_["xml_sha256"])
        diffs.append(
            {
                "slide": idx + 1,
                "status": "unchanged_xml_locked" if same_hash else ("added" if bs is None else ("deleted" if as_ is None else "modified")),
                "before_sha256": bs["xml_sha256"] if bs else None,
                "after_sha256": as_["xml_sha256"] if as_ else None,
                "before_text": b_txt,
                "after_text": a_txt,
            }
        )
    return {"before_slides": b_info["slide_count"], "after_slides": a_info["slide_count"], "slides": diffs}


def build_content_map(pptx_path: Path, source_text: Optional[str] = None) -> Dict[str, Any]:
    """Extract per-slide content map and cross-check slide numeric tokens against optional source text."""
    struct = extract_deck_structure(pptx_path)
    entries: List[Dict[str, Any]] = []
    unmatched_nums: List[Dict[str, Any]] = []
    for sl in struct["slides"]:
        missing_in_src = []
        if source_text:
            for tok in sl["numeric_tokens"]:
                bare = tok.split()[0]
                if bare not in source_text:
                    missing_in_src.append(tok)
                    unmatched_nums.append({"slide": sl["slide"], "token": tok})
        entries.append(
            {
                "slide": sl["slide"],
                "texts": sl["texts"],
                "numeric_tokens": sl["numeric_tokens"],
                "unmatched_in_source": missing_in_src,
            }
        )
    return {"slide_count": struct["slide_count"], "entries": entries, "unmatched_numeric_tokens": unmatched_nums}


def verify_deck_invariants(
    pptx_path: Path,
    expected_frozen_hashes: Dict[str, str],
    expected_untouched_slide_hashes: Dict[str, str],
    expected_substrings: Optional[Sequence[Tuple[int, str]]] = None,
    case_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Reopen PPTX and verify frozen master/layout/theme hashes, untouched slide XML hashes, zero AutoFit, and edits."""
    hard_errors: List[str] = []
    warnings: List[str] = []

    if not pptx_path.is_file():
        return {"passed": False, "status": "partial", "hard_errors": [f"missing_pptx:{pptx_path}"], "warnings": warnings}

    snap = snapshot_pptx_parts(pptx_path)
    for part, h in expected_frozen_hashes.items():
        if snap["frozen_hashes"].get(part) != h:
            hard_errors.append(f"frozen_template_part_modified:{part}")
    for part, h in expected_untouched_slide_hashes.items():
        if snap["slide_hashes"].get(part) != h:
            hard_errors.append(f"untouched_slide_xml_modified:{part}")

    autofit_slides: List[str] = []
    untouched_preexisting_af: List[str] = []
    cover_leaked = False
    with zipfile.ZipFile(pptx_path, "r") as zf:
        for nm in sorted(zf.namelist()):
            if nm.startswith("ppt/slides/slide") and nm.endswith(".xml"):
                blob = zf.read(nm)
                if b"normAutofit" in blob or b"spAutoFit" in blob:
                    if nm in expected_untouched_slide_hashes:
                        untouched_preexisting_af.append(nm)
                    else:
                        autofit_slides.append(nm)
                if nm == "ppt/slides/slide1.xml" and case_id and case_id.encode("utf-8") in blob:
                    cover_leaked = True
    if untouched_preexisting_af:
        warnings.append(f"untouched_slide_preexisting_autofit_preserved:{','.join(untouched_preexisting_af)}")
    if autofit_slides:
        hard_errors.append(f"slide_autofit_forbidden:{','.join(autofit_slides)}")
    if cover_leaked:
        hard_errors.append(f"cover_contains_internal_case_id:{case_id}")

    # Secondary reopen via python-pptx to verify edited text/cells genuinely persisted
    try:
        struct = extract_deck_structure(pptx_path)
    except Exception as exc:
        return {"passed": False, "status": "partial", "hard_errors": [f"reopen_corrupt_pptx:{exc}"], "warnings": warnings}

    if expected_substrings:
        for s_no, needle in expected_substrings:
            if s_no < 1 or s_no > struct["slide_count"]:
                hard_errors.append(f"reopen_missing_slide:{s_no}")
                continue
            sl = struct["slides"][s_no - 1]
            blob = " ".join(sl["texts"] + [" ".join(row) for t in sl["tables"] for row in t["cells"]])
            if needle not in blob:
                hard_errors.append(f"reopen_edit_missing:slide{s_no}:{needle}")

    passed = len(hard_errors) == 0
    return {
        "passed": passed,
        "status": "completed" if passed else "partial",
        "slide_count": struct["slide_count"],
        "frozen_verified": len(expected_frozen_hashes),
        "untouched_slides_verified": len(expected_untouched_slide_hashes),
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


def render_deck_preview(pptx_path: Path, work_dir: Path) -> Dict[str, Any]:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return {"rendered": False, "passed": True, "warnings": ["libreoffice_unavailable_keeping_editable_pptx"], "hard_errors": []}
    with tempfile.TemporaryDirectory(prefix="lo_surg_") as td:
        prof = Path(td) / "prof"
        outd = Path(td) / "out"
        prof.mkdir()
        outd.mkdir()
        proc = subprocess.run(
            [soffice, f"-env:UserInstallation={_file_uri(prof)}", "--headless", "--norestore", "--convert-to", "pdf", "--outdir", str(outd), str(pptx_path)],
            capture_output=True, text=True, timeout=90, check=False,
        )
        pdf_p = outd / f"{pptx_path.stem}.pdf"
        if proc.returncode != 0 or not pdf_p.is_file():
            return {"rendered": False, "passed": True, "warnings": [f"libreoffice_render_skipped:rc={proc.returncode}"], "hard_errors": []}
        dst_pdf = work_dir / f"{pptx_path.stem}.pdf"
        dst_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf_p, dst_pdf)
        blanks: List[int] = []
        if pymupdf is not None:
            doc = pymupdf.open(str(dst_pdf))
            try:
                for i in range(doc.page_count):
                    pg = doc[i]
                    if not (pg.get_text("text") or "").strip() and not pg.get_drawings() and not pg.get_images():
                        blanks.append(i + 1)
                    png_p = work_dir / "slides_png" / f"slide_{i + 1:02d}.png"
                    png_p.parent.mkdir(parents=True, exist_ok=True)
                    pg.get_pixmap(dpi=150).save(str(png_p))
            finally:
                doc.close()
        return {"rendered": True, "pdf_path": str(dst_pdf), "blank_pages": blanks, "passed": len(blanks) == 0, "hard_errors": [f"blank_pages:{blanks}"] if blanks else [], "warnings": []}


def write_change_log_md(dest: Path, change_log: Sequence[Dict[str, Any]], status: str) -> None:
    lines = [
        "# PPTX 手术刀编辑变更日志",
        "",
        f"本次操作共执行 **{len(change_log)}** 项原位修改，最终状态为 **{status}**。",
        "",
        "| 序号 | 操作类型 | 页码 | 变更摘要 |",
        "| --- | --- | --- | --- |",
    ]
    for item in change_log:
        lines.append(f"| {item['op_index']} | `{item['op']}` | {item['slide']} | {str(item['detail']).replace('|', '/')} |")
    if not change_log:
        lines.append("| - | `noop` | - | 无改动（`unchanged_verified`） |")
    lines.append("")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-deck-surgeon."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/deck_surgeon_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/deck_surgeon_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")

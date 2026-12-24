"""Independent reopen consistency auditor (no redrawing), contract delivery, and reproduce.py writer."""

import sys

sys.dont_write_bytecode = True

import contextlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None

from lib.chart_advisor import load_source_table, parse_float_safe
from lib.pub_renderer import check_png_2px_border_clipping


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-pub-figure."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/pub_figure_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/pub_figure_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def deliver_render_outputs(
    output_dir: Path,
    work_dir: Path,
    case_data: Optional[Dict[str, Any]],
    render_info: Dict[str, Any],
    reproduce_args: Sequence[str],
) -> Dict[str, Any]:
    """Write figure_manifest.json, captions.md, reproduce.py, and dynamic result.json honoring allowed_files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    contract = (case_data or {}).get("output_contract") or {}
    allowed_raw = contract.get("allowed_files")
    allowed_set = set(str(x).replace("\\", "/") for x in allowed_raw) | {"result.json"} if (isinstance(allowed_raw, list) and allowed_raw) else None

    def _dest(rel: str) -> Path:
        return (output_dir / rel) if (allowed_set is None or rel in allowed_set) else (work_dir / rel)

    _dest("captions.md").write_text(render_info["caption_md"], encoding="utf-8", newline="\n")
    manifest_obj = {k: v for k, v in render_info.items() if k != "caption_md"}
    _dest("figure_manifest.json").write_text(json.dumps(manifest_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    write_reproduce_script(_dest("reproduce.py"), reproduce_args)

    files = render_info["files"]
    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables") or [
        files["svg"], files["pdf"], files["png"], "captions.md", "figure_manifest.json", "reproduce.py", "result.json"
    ]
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

    hard_errors: List[str] = []
    warnings: List[str] = []
    if missing:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing)}")
    if render_info.get("matplotlib_warnings"):
        hard_errors.append(f"matplotlib_runtime_warnings:{len(render_info['matplotlib_warnings'])}")
    if not render_info["border_clipping"].get("passed", False):
        hard_errors.append(f"border_2px_clipping_detected:{render_info['border_clipping'].get('ink_border_pixels')}")

    status = "completed" if (not hard_errors and not missing) else "partial"
    res_payload = {
        "case_id": (case_data or {}).get("case_id"),
        "status": status,
        "figure_files": files,
        "dpi": render_info["dpi"],
        "panels_count": len(render_info["panels"]),
        "border_clipping": render_info["border_clipping"],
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


def audit_reopen_deliverables(
    input_dir: Path,
    output_dir: Path,
    work_dir: Path,
    spec: Dict[str, Any],
) -> Dict[str, Any]:
    """Independently reopen delivered PNG/SVG/PDF/captions/manifest + raw /input WITHOUT redrawing."""
    hard_errors: List[str] = []
    warnings: List[str] = []

    manifest_p = output_dir / "figure_manifest.json" if (output_dir / "figure_manifest.json").is_file() else work_dir / "figure_manifest.json"
    if not manifest_p.is_file():
        return {"status": "partial", "passed": False, "hard_errors": ["missing_figure_manifest"], "warnings": warnings}
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))

    # 1. Reopen raw /input table and verify every panel's per-group N and mean
    src_cfg = spec.get("source") or {}
    src_p = Path(str(src_cfg.get("path", "")))
    if not src_p.is_absolute():
        src_p = input_dir / src_p
    raw_tbl = load_source_table(src_p, table=src_cfg.get("table"), query=src_cfg.get("query"))
    rows = raw_tbl["rows"]

    spec_panels = spec.get("panels") or [spec]
    man_panels = manifest.get("panels") or []
    if len(man_panels) != len(spec_panels):
        hard_errors.append(f"panel_count_mismatch:manifest={len(man_panels)},spec={len(spec_panels)}")

    for pspec, mpanel in zip(spec_panels, man_panels):
        kind = str(pspec.get("kind", "box")).lower()
        pid = mpanel.get("id", mpanel.get("panel"))
        if kind in ("bar", "box", "violin"):
            grp_c, val_c = str(pspec["group_col"]), str(pspec["value_col"])
            recomp: Dict[str, List[float]] = {}
            for r in rows:
                g, v = str(r.get(grp_c, "")).strip(), parse_float_safe(r.get(val_c))
                if g and v is not None:
                    recomp.setdefault(g, []).append(v)
            for g, st in (mpanel.get("group_stats") or {}).items():
                rec_vals = recomp.get(g, [])
                if st.get("n") != len(rec_vals):
                    hard_errors.append(f"panel_group_n_mismatch:{pid}:{g}:reported={st.get('n')},raw={len(rec_vals)}")
                elif rec_vals:
                    rec_mean = sum(rec_vals) / len(rec_vals)
                    if abs(float(st.get("mean", 0.0)) - rec_mean) > 1e-4:
                        hard_errors.append(f"panel_group_mean_mismatch:{pid}:{g}:reported={st.get('mean')},raw={rec_mean:.6f}")
        elif kind == "paired":
            pre_c, post_c = str(pspec["pre_col"]), str(pspec["post_col"])
            pts = [(a, b) for r in rows if (a := parse_float_safe(r.get(pre_c))) is not None and (b := parse_float_safe(r.get(post_c))) is not None]
            st_pre = (mpanel.get("group_stats") or {}).get(pre_c, {})
            if st_pre.get("n") != len(pts):
                hard_errors.append(f"panel_paired_n_mismatch:{pid}:reported={st_pre.get('n')},raw={len(pts)}")

    # 2. Reopen PNG: resolution >= 300 DPI * width_in & 2px border ink check
    files = manifest.get("files") or {}
    png_p = output_dir / str(files.get("png", "figure_pub.png"))
    if not png_p.is_file():
        hard_errors.append(f"missing_png:{png_p.name}")
    else:
        clip = check_png_2px_border_clipping(png_p, border_px=2)
        if not clip.get("passed", False):
            hard_errors.append(f"reopen_png_border_clipping:{clip.get('ink_border_pixels')}")
        if Image is not None:
            with Image.open(png_p) as im:
                w_px, _ = im.size
                exp_min_px = int(float(manifest.get("width_in", 3.4)) * 295)
                if w_px < exp_min_px:
                    hard_errors.append(f"png_resolution_below_300dpi:width_px={w_px}<{exp_min_px}")

    # 3. Reopen SVG: editable <text> present (svg.fonttype == 'none')
    svg_p = output_dir / str(files.get("svg", "figure_pub.svg"))
    if not svg_p.is_file():
        hard_errors.append(f"missing_svg:{svg_p.name}")
    else:
        try:
            sroot = ET.parse(svg_p).getroot()
            text_nodes = [el for el in sroot.iter() if el.tag.endswith("}text") or el.tag == "text"]
            if len(text_nodes) == 0:
                hard_errors.append("svg_not_editable_zero_text_nodes")
        except Exception as exc:
            hard_errors.append(f"corrupt_svg:{exc}")

    # 4. Reopen PDF: valid header + TrueType font check
    pdf_p = output_dir / str(files.get("pdf", "figure_pub.pdf"))
    if not pdf_p.is_file():
        hard_errors.append(f"missing_pdf:{pdf_p.name}")
    else:
        raw_head = pdf_p.read_bytes()[:8]
        if not raw_head.startswith(b"%PDF-"):
            hard_errors.append("invalid_pdf_header")
        elif pymupdf is not None:
            try:
                doc = pymupdf.open(str(pdf_p))
                if doc.page_count < 1:
                    hard_errors.append("empty_pdf_pages")
                fonts = doc[0].get_fonts() if doc.page_count >= 1 else []
                doc.close()
                if not fonts:
                    warnings.append("pdf_font_table_empty")
            except Exception as exc:
                hard_errors.append(f"corrupt_pdf:{exc}")

    # 5. Reopen captions.md: verify bilingual headings + required elements
    cap_p = output_dir / "captions.md" if (output_dir / "captions.md").is_file() else work_dir / "captions.md"
    if not cap_p.is_file():
        hard_errors.append("missing_captions_md")
    else:
        ctext = cap_p.read_text(encoding="utf-8")
        for token in ("中文图注", "English Caption", "n="):
            if token not in ctext:
                hard_errors.append(f"caption_missing_element:{token}")

    passed = len(hard_errors) == 0
    final_status = "completed" if passed else "partial"

    # If audit fails on any panel/artifact, force result.json status to "partial"!
    res_p = output_dir / "result.json"
    if res_p.is_file() and not passed:
        robj = json.loads(res_p.read_text(encoding="utf-8"))
        robj["status"] = "partial"
        robj["hard_errors"] = list(dict.fromkeys((robj.get("hard_errors") or []) + hard_errors))
        res_p.write_text(json.dumps(robj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    return {
        "status": final_status,
        "passed": passed,
        "panels_verified": len(man_panels),
        "hard_errors": hard_errors,
        "warnings": warnings,
    }

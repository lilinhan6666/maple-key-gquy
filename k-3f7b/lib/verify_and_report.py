"""Strict hard-vs-soft SVG series verifier, optional preview renderer, Markdown report, and contract delivery."""

import sys

sys.dont_write_bytecode = True

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    import cairosvg  # type: ignore
except ImportError:
    cairosvg = None

try:
    import resvg_py  # type: ignore
except ImportError:
    resvg_py = None

from lib.css_and_colors import parse_color_to_hex
from lib.svg_engine import NEUTRAL_ALLOWLIST, XLINK_NS


def _local_tag(elem: ET.Element) -> str:
    return elem.tag.split("}", 1)[-1] if "}" in elem.tag else elem.tag


def audit_single_svg(
    svg_path: Path,
    style: Dict[str, Any],
    required_labels: Sequence[str],
    required_counts: Dict[str, int],
    symbol_to_asset: Dict[str, str],
) -> Dict[str, Any]:
    """Audit unified SVG for broken <use>, off-palette colors, required_counts, and lost scientific labels."""
    hard_errors: List[str] = []
    warnings: List[str] = []

    if not svg_path.is_file():
        return {"passed": False, "hard_errors": [f"missing_svg:{svg_path}"], "warnings": []}

    tree = ET.parse(svg_path)
    root = tree.getroot()
    defined_ids: Set[str] = {el.get("id") for el in root.iter() if el.get("id")}
    defs_el = next((c for c in root if _local_tag(c) == "defs"), None)
    defs_nodes: Set[int] = {id(el) for el in defs_el.iter()} if defs_el is not None else set()

    # 1. Check <style> fully stripped
    if any(_local_tag(el) == "style" for el in root.iter()):
        hard_errors.append(f"unstripped_style_block:{svg_path.name}")

    # 2. Check broken <use href="#..."> references and count asset usage
    broken_uses: List[str] = []
    used_asset_counts: Dict[str, int] = {aid: 0 for aid in symbol_to_asset.values()}
    for el in root.iter():
        if _local_tag(el) == "use":
            href = el.get("href") or el.get(f"{{{XLINK_NS}}}href") or ""
            if href.startswith("#"):
                ref_id = href[1:]
                if ref_id not in defined_ids:
                    broken_uses.append(ref_id)
                elif ref_id in symbol_to_asset:
                    used_asset_counts[symbol_to_asset[ref_id]] += 1
    if broken_uses:
        hard_errors.append(f"broken_use_ref:{svg_path.name}:{','.join(broken_uses)}")

    # 3. Check off-palette color leaks outside <defs> multi-color symbols
    allowed_hex = {c.upper() for c in style.get("palette", [])} | NEUTRAL_ALLOWLIST
    for k in ("background", "surface", "text_color", "border_color"):
        if style.get(k):
            allowed_hex.add(str(style[k]).upper())

    off_palette: Set[str] = set()
    for el in root.iter():
        if id(el) in defs_nodes:
            continue
        for attr in ("fill", "stroke"):
            raw_c = el.get(attr)
            if not raw_c:
                continue
            hx, _ = parse_color_to_hex(raw_c)
            if hx and hx.upper() not in allowed_hex:
                off_palette.add(hx.upper())
    if off_palette:
        hard_errors.append(f"off_palette_color:{svg_path.name}:{','.join(sorted(off_palette))}")

    # 4. Verify scientific label preservation
    all_text = " ".join(" ".join("".join(el.itertext()).split()) for el in root.iter() if _local_tag(el) == "text")
    missing_labels = [lbl for lbl in required_labels if lbl and lbl not in all_text]
    if missing_labels:
        hard_errors.append(f"lost_scientific_labels:{svg_path.name}:{','.join(missing_labels)}")

    # 5. Soft geometry & multi-stroke-width advisories (NEVER trigger partial)
    text_coords: List[Tuple[float, float]] = []
    stroke_widths: Set[str] = set()
    for el in root.iter():
        if id(el) in defs_nodes:
            continue
        sw = el.get("stroke-width")
        if sw and str(sw).strip():
            stroke_widths.add(str(sw).strip())
        if _local_tag(el) == "text":
            try:
                tx = float(re.match(r"[-0-9.]+", el.get("x", "0") or "0").group(0))
                ty = float(re.match(r"[-0-9.]+", el.get("y", "0") or "0").group(0))
                for ox, oy in text_coords:
                    if abs(tx - ox) < 8 and abs(ty - oy) < 8:
                        warnings.append(f"soft_tight_text_spacing:{svg_path.name}")
                        break
                text_coords.append((tx, ty))
            except Exception:
                pass
    if len(stroke_widths) > 1:
        warnings.append(f"soft_multi_stroke_width:{svg_path.name}:{','.join(sorted(stroke_widths))}")

    return {
        "file": svg_path.name,
        "passed": len(hard_errors) == 0,
        "used_asset_counts": used_asset_counts,
        "broken_uses": broken_uses,
        "off_palette": sorted(off_palette),
        "missing_labels": missing_labels,
        "hard_errors": hard_errors,
        "warnings": list(dict.fromkeys(warnings)),
    }


def try_render_png_preview(svg_path: Path, png_path: Path) -> Tuple[bool, Optional[str]]:
    """Render optional PNG preview via resvg_py or cairosvg; degrade gracefully if absent."""
    if resvg_py is not None:
        try:
            png_bytes = resvg_py.svg_to_bytes(svg_string=svg_path.read_text(encoding="utf-8"))
            png_path.parent.mkdir(parents=True, exist_ok=True)
            png_path.write_bytes(png_bytes)
            return True, None
        except Exception as exc:
            return False, f"resvg_render_skipped:{exc}"
    if cairosvg is not None:
        try:
            png_path.parent.mkdir(parents=True, exist_ok=True)
            cairosvg.svg2png(url=str(svg_path), write_to=str(png_path))
            return True, None
        except Exception as exc:
            return False, f"cairosvg_render_skipped:{exc}"
    return False, "optional_png_renderer_unavailable"


def build_series_report(
    case_id: Optional[str],
    status: str,
    style: Dict[str, Any],
    figure_audits: Sequence[Dict[str, Any]],
    total_asset_counts: Dict[str, int],
    required_counts: Dict[str, int],
    warnings: Sequence[str],
    hard_errors: Sequence[str],
) -> str:
    """Render concise natural-language + Markdown table summary (zero raw Python dict dumps)."""
    lines = [
        f"# 光伏系列科研图素材复用与风格统一报告 ({case_id or 'pv-series-unify'})",
        "",
        f"本次系列图统一任务共处理 **{len(figure_audits)}** 幅矢量图，锁定字体 `{style.get('font_family')}`、"
        f"线宽 `{style.get('stroke_width')}px` 与卡片圆角 `{style.get('corner_radius')}px`，"
        f"最终验收状态为 **{status}**（硬阻塞 {len(hard_errors)} 项，软告警 {len(warnings)} 项）。",
        "",
        "## 系列图逐幅核验结果",
        "",
        "| 目标图件 | 通道 | 断链 `<use>` | 跑色数量 | 缺失标签 | 结论 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for fa in figure_audits:
        lines.append(
            f"| `{fa.get('target_rel', fa.get('file'))}` | `{fa.get('channel', 'path_a')}` | "
            f"{len(fa.get('broken_uses', []))} | {len(fa.get('off_palette', []))} | "
            f"{len(fa.get('missing_labels', []))} | {'通过' if fa.get('passed') else '失败'} |"
        )

    if required_counts or total_asset_counts:
        lines.extend(
            [
                "",
                "## 素材 `<defs><symbol>` 复用计数核验",
                "",
                "| 素材 ID | 实测复用次数 | 合同要求次数 | 状态 |",
                "| --- | --- | --- | --- |",
            ]
        )
        all_aids = sorted(set(total_asset_counts.keys()) | set(required_counts.keys()))
        for aid in all_aids:
            got = total_asset_counts.get(aid, 0)
            req = required_counts.get(aid)
            st = "通过" if (req is None or got == req) else "不匹配"
            lines.append(f"| `{aid}` | {got} | {req if req is not None else '-'} | {st} |")

    lines.append("")
    lines.append("## 软告警与可编辑性说明")
    lines.append("")
    if warnings:
        for w in warnings:
            lines.append(f"- `{w}`")
    else:
        lines.append("- 本次系列图统一未触发软告警。")
    lines.append("")
    return "\n".join(lines)


def write_reproduce_script(dest: Path, command_args: Sequence[str]) -> None:
    args_json = json.dumps(list(command_args), ensure_ascii=False)
    script = f'''"""Standalone reproducible runner for pv-series-unify."""

import sys

sys.dont_write_bytecode = True

import subprocess
from pathlib import Path

PKG_CANDIDATES = [Path("/skills/weekly-skill"), Path(__file__).resolve().parent.parent]


def main() -> int:
    pkg = next((p for p in PKG_CANDIDATES if (p / "scripts/series_unify_cli.py").is_file()), Path("."))
    cmd = [sys.executable, "-B", str(pkg / "scripts/series_unify_cli.py")] + {args_json}
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
'''
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(script, encoding="utf-8", newline="\n")


def parse_output_contract(case_data: Optional[Dict[str, Any]], produced_svgs: Sequence[str]) -> Dict[str, Any]:
    contract = (case_data or {}).get("output_contract") or {}
    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables")
    required_files: List[str] = []
    if isinstance(req_raw, list) and req_raw:
        for item in req_raw:
            if isinstance(item, str):
                required_files.append(item.replace("\\", "/"))
            elif isinstance(item, dict):
                p = item.get("path") or item.get("file") or item.get("name")
                if p:
                    required_files.append(str(p).replace("\\", "/"))
    else:
        required_files = list(produced_svgs) + ["locked_style.json", "locked_assets.json", "result.json"]
    if "result.json" not in required_files:
        required_files.append("result.json")

    allowed_raw = contract.get("allowed_files")
    allowed_files: Optional[List[str]] = None
    if isinstance(allowed_raw, list) and allowed_raw:
        allowed_files = [str(x).replace("\\", "/") for x in allowed_raw]
        if "result.json" not in allowed_files:
            allowed_files.append("result.json")

    req_fields: List[str] = [str(f) for f in (contract.get("required_fields") or [])]
    skip_k = {"required_files", "files", "deliverables", "allowed_files", "required_fields", "top_level_fields"}
    for k, v in contract.items():
        if k in skip_k:
            continue
        if isinstance(v, dict) and bool(v.get("required", True)):
            if str(v.get("type", "")).lower() != "path" and str(k) not in req_fields:
                req_fields.append(str(k))

    return {
        "case_id": (case_data or {}).get("case_id"),
        "required_files": required_files,
        "allowed_files": allowed_files,
        "required_fields": req_fields,
    }


def verify_and_deliver_series(
    output_dir: Path,
    work_dir: Path,
    case_data: Optional[Dict[str, Any]],
    style: Dict[str, Any],
    assets_registry: Dict[str, Any],
    applied_records: Sequence[Dict[str, Any]],
    missing_unfilled: Sequence[str],
    required_labels_by_fig: Dict[str, List[str]],
    extra_warnings: Sequence[str],
    reproduce_args: Sequence[str],
    finalize_values: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run hard-vs-soft verification across the entire series and build clean /app/output bundle."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    produced_rels = [str(r["target_rel"]).replace("\\", "/") for r in applied_records]
    contract = parse_output_contract(case_data, produced_rels)
    allowed_set = set(contract["allowed_files"]) if contract["allowed_files"] is not None else None

    symbol_to_asset = {info["symbol_id"]: aid for aid, info in assets_registry.get("assets", {}).items()}
    required_counts = assets_registry.get("required_counts") or {}

    hard_errors: List[str] = []
    warnings: List[str] = list(extra_warnings)

    for m_rel in missing_unfilled:
        hard_errors.append(f"unfilled_required_figure:{m_rel}")

    figure_audits: List[Dict[str, Any]] = []
    total_asset_counts: Dict[str, int] = {aid: 0 for aid in assets_registry.get("assets", {})}

    # Check if contract explicitly requires any PNG preview
    png_required = any(rf.lower().endswith(".png") for rf in contract["required_files"])

    for rec in applied_records:
        t_rel = str(rec["target_rel"]).replace("\\", "/")
        svg_path = output_dir / t_rel
        req_lbls = required_labels_by_fig.get(t_rel) or required_labels_by_fig.get(Path(t_rel).name) or []
        fa = audit_single_svg(svg_path, style, req_lbls, required_counts, symbol_to_asset)
        fa["target_rel"] = t_rel
        fa["channel"] = rec.get("channel", "path_a_unify")
        figure_audits.append(fa)
        hard_errors.extend(fa["hard_errors"])
        for w in fa["warnings"]:
            if w not in warnings:
                warnings.append(w)
        if rec.get("warning") and rec["warning"] not in warnings:
            warnings.append(rec["warning"])
        for aid, cnt in fa.get("used_asset_counts", {}).items():
            total_asset_counts[aid] = total_asset_counts.get(aid, 0) + cnt

        # Optional preview rendering into work_dir (or output_dir if contract requires PNG)
        png_rel = str(Path(t_rel).with_suffix(".png")).replace("\\", "/")
        if png_required and png_rel in contract["required_files"]:
            ok_png, w_png = try_render_png_preview(svg_path, output_dir / png_rel)
            if not ok_png:
                hard_errors.append(f"required_png_render_failed:{png_rel}:{w_png}")
        else:
            ok_png, w_png = try_render_png_preview(svg_path, work_dir / "previews" / Path(png_rel).name)
            if not ok_png and w_png and w_png not in warnings:
                warnings.append(w_png)

    # Verify required_counts across series
    for aid, req_n in required_counts.items():
        actual_n = total_asset_counts.get(aid, 0)
        if actual_n != req_n:
            hard_errors.append(f"asset_required_count_mismatch:{aid}:expected={req_n},actual={actual_n}")

    # Write reusable locked configs (into output unless restricted by allowed_files)
    def _route(filename: str) -> Path:
        if allowed_set is None or filename in allowed_set:
            return output_dir / filename
        return work_dir / filename

    _route("locked_style.json").write_text(json.dumps(style, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _route("locked_assets.json").write_text(json.dumps(assets_registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    # Check real all_present on required_files
    missing_req: List[str] = []
    present_req: List[str] = []
    for rf in contract["required_files"]:
        if rf == "result.json":
            present_req.append(rf)
            continue
        fp = output_dir / rf
        if fp.is_file() and fp.stat().st_size > 0:
            present_req.append(rf)
        else:
            missing_req.append(rf)
    if missing_req:
        hard_errors.append(f"missing_required_deliverables:{','.join(missing_req)}")

    all_present = len(missing_req) == 0
    status = "completed" if (len(hard_errors) == 0 and all_present) else "partial"

    report_md = build_series_report(
        contract["case_id"], status, style, figure_audits, total_asset_counts, required_counts, warnings, hard_errors
    )
    _route("report.md").write_text(report_md, encoding="utf-8", newline="\n")
    write_reproduce_script(_route("reproduce.py"), reproduce_args)

    result_payload: Dict[str, Any] = {
        "case_id": contract["case_id"],
        "status": status,
        "all_present": all_present,
        "deliverables": {
            "required_files": contract["required_files"],
            "present_files": present_req,
            "missing_files": missing_req,
            "all_present": all_present,
            "allowed_files": contract["allowed_files"],
        },
        "style_lock_sha256": style.get("lock_sha256"),
        "assets_lock_sha256": assets_registry.get("lock_sha256"),
        "figures_processed": len(figure_audits),
        "figure_audits": figure_audits,
        "total_asset_counts": total_asset_counts,
        "required_counts": required_counts,
        "warnings": warnings,
        "hard_errors": hard_errors,
    }
    if isinstance(finalize_values, dict):
        for k, v in finalize_values.items():
            result_payload[k] = v

    missing_fields = [f for f in contract.get("required_fields", []) if f not in result_payload or result_payload[f] is None]
    if missing_fields:
        hard_errors.append(f"missing_contract_fields:{','.join(missing_fields)}")
    result_payload["hard_errors"] = list(dict.fromkeys(hard_errors))
    result_payload["status"] = "completed" if (len(result_payload["hard_errors"]) == 0 and all_present) else "partial"

    tmp_p = output_dir / ".result.json.tmp"
    tmp_p.write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_p.replace(output_dir / "result.json")
    return result_payload

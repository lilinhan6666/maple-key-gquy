"""Three-channel SVG engine (Path A unify, Path B compose, Path C missing-figure backfill) + immutable inherit."""

import sys

sys.dont_write_bytecode = True

import base64
import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None

from lib.css_and_colors import (
    compute_effective_opacities,
    expand_and_strip_style_blocks,
    nearest_palette_color,
    parse_color_to_hex,
    replace_terms_single_pass_across_tspans,
)

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

NEUTRAL_ALLOWLIST = {"#FFFFFF", "#000000", "#F8FAFC", "#F1F5F9", "#E2E8F0", "#CBD5E1", "#64748B", "#334155", "#1E293B", "#0F172A"}
STROKE_TAGS = {"line", "polyline", "path", "rect", "circle", "ellipse", "polygon"}
ICON_DIR_HINTS = {"assets", "asset", "icons", "icon", "symbols", "symbol", "sprites"}


def _local_tag(elem: ET.Element) -> str:
    return elem.tag.split("}", 1)[-1] if "}" in elem.tag else elem.tag


def _read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _load_json(path: Optional[Path]) -> Optional[Any]:
    if path is None or not path.is_file():
        return None
    return json.loads(_read_text_auto(path))


def _canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def normalize_style_config(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalize flat or nested style.json into canonical locked style tokens."""
    data = raw or {}
    palette_raw = data.get("palette") or data.get("colors") or {}
    palette_list: List[str] = []
    palette_named: Dict[str, str] = {}

    def _add_color(name: str, val: Any) -> None:
        if isinstance(val, str):
            hx, _ = parse_color_to_hex(val)
            if hx:
                palette_named[name] = hx
                if hx not in palette_list:
                    palette_list.append(hx)
        elif isinstance(val, dict):
            for k2, v2 in val.items():
                _add_color(f"{name}.{k2}", v2)
        elif isinstance(val, list):
            for i, v2 in enumerate(val):
                _add_color(f"{name}_{i}", v2)

    if isinstance(palette_raw, dict):
        for k, v in palette_raw.items():
            _add_color(str(k), v)
    elif isinstance(palette_raw, list):
        for i, v in enumerate(palette_raw):
            _add_color(f"color_{i}", v)

    # Also inspect top-level primary/secondary/accent/text/background keys
    for flat_key in ("primary", "secondary", "accent", "highlight", "text", "muted", "border", "background", "surface"):
        if flat_key in data and isinstance(data[flat_key], str):
            _add_color(flat_key, data[flat_key])

    bg_raw = data.get("background") or palette_named.get("background") or "#FFFFFF"
    bg_hex, _ = parse_color_to_hex(bg_raw)
    background = bg_hex or "#FFFFFF"
    if background not in palette_list:
        palette_list.append(background)

    if len(palette_list) < 2:
        for default_c in ("#1B4F72", "#2E86AB", "#E07A5F", "#2A9D8F", "#1E293B", "#F8FAFC"):
            if default_c not in palette_list:
                palette_list.append(default_c)

    typo = data.get("typography") if isinstance(data.get("typography"), dict) else {}
    font_family = str(data.get("font_family") or typo.get("font_family") or "Arial, Helvetica, sans-serif")

    fs_raw = data.get("font_sizes") or typo.get("font_sizes") or {}
    font_sizes = {
        "title": float(fs_raw.get("title", 18)),
        "section": float(fs_raw.get("section", 14)),
        "label": float(fs_raw.get("label", 12)),
        "caption": float(fs_raw.get("caption", 10)),
    }

    geom = data.get("geometry") if isinstance(data.get("geometry"), dict) else {}
    stroke_width = float(data.get("stroke_width", geom.get("stroke_width", 1.8)))
    corner_radius = float(data.get("corner_radius", geom.get("corner_radius", 8.0)))

    text_color = palette_named.get("text") or palette_named.get("ink") or "#1E293B"
    if text_color not in palette_list:
        palette_list.append(text_color)
    border_color = palette_named.get("border") or palette_named.get("primary") or palette_list[0]
    card_fill = palette_named.get("surface") or palette_named.get("card") or "#F8FAFC"
    if card_fill not in palette_list:
        palette_list.append(card_fill)

    canonical = {
        "palette": palette_list,
        "palette_named": palette_named,
        "background": background,
        "surface": card_fill,
        "text_color": text_color,
        "border_color": border_color,
        "font_family": font_family,
        "font_sizes": font_sizes,
        "stroke_width": stroke_width,
        "corner_radius": corner_radius,
    }
    canonical["lock_sha256"] = _canonical_sha256({k: v for k, v in canonical.items() if k != "lock_sha256"})
    return canonical


def normalize_assets_map(raw: Optional[Any], base_dir: Path) -> Dict[str, Any]:
    """Normalize flat, list, or required_counts-bearing assets_map.json."""
    assets: Dict[str, Dict[str, Any]] = {}
    required_counts: Dict[str, int] = {}

    def _register(aid: str, info: Any) -> None:
        aid = str(aid).strip()
        if not aid:
            return
        if isinstance(info, str):
            p = (base_dir / info) if not Path(info).is_absolute() else Path(info)
            assets[aid] = {
                "id": aid,
                "symbol_id": f"sym_{re.sub(r'[^A-Za-z0-9_-]+', '_', aid)}",
                "file": str(p) if p.is_file() else info,
                "keywords": [aid, aid.replace("_", " "), aid.replace("-", " ")],
            }
        elif isinstance(info, dict):
            f_raw = info.get("file") or info.get("path") or info.get("svg") or ""
            p = (base_dir / f_raw) if f_raw and not Path(f_raw).is_absolute() else Path(f_raw) if f_raw else None
            kws = info.get("keywords") or info.get("aliases") or info.get("labels") or []
            if isinstance(kws, str):
                kws = [kws]
            kw_list = [str(k) for k in kws]
            for base_kw in (aid, aid.replace("_", " "), aid.replace("-", " ")):
                if base_kw not in kw_list:
                    kw_list.append(base_kw)
            assets[aid] = {
                "id": aid,
                "symbol_id": str(info.get("symbol_id") or f"sym_{re.sub(r'[^A-Za-z0-9_-]+', '_', aid)}"),
                "file": str(p) if (p and p.is_file()) else f_raw,
                "keywords": kw_list,
            }
            if info.get("required_count") is not None:
                required_counts[aid] = int(info["required_count"])

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                aid = item.get("id") or item.get("name") or item.get("asset")
                if aid:
                    _register(str(aid), item)
    elif isinstance(raw, dict):
        if isinstance(raw.get("required_counts"), dict):
            for k, v in raw["required_counts"].items():
                required_counts[str(k)] = int(v)
        entries = raw.get("assets") or raw.get("icons") or raw.get("symbols")
        if isinstance(entries, dict):
            for k, v in entries.items():
                _register(str(k), v)
        elif isinstance(entries, list):
            for item in entries:
                if isinstance(item, dict):
                    aid = item.get("id") or item.get("name")
                    if aid:
                        _register(str(aid), item)
        else:
            for k, v in raw.items():
                if k in ("required_counts", "lock_sha256", "version"):
                    continue
                _register(str(k), v)

    payload = {"assets": assets, "required_counts": required_counts}
    payload["lock_sha256"] = _canonical_sha256(payload)
    return payload


def load_terms_csv(path: Optional[Path]) -> Dict[str, str]:
    if path is None or not path.is_file():
        return {}
    text = _read_text_auto(path)
    rows = list(csv.DictReader(text.splitlines()))
    mapping: Dict[str, str] = {}
    for row in rows:
        low = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
        src = low.get("from") or low.get("source") or low.get("old") or low.get("term") or low.get("en")
        dst = low.get("to") or low.get("target") or low.get("new") or low.get("replacement") or low.get("zh")
        if src and dst:
            mapping[src] = dst
    return mapping


def _extract_contract_svg_targets(case_data: Optional[Dict[str, Any]]) -> List[str]:
    contract = (case_data or {}).get("output_contract") or {}
    req_raw = contract.get("required_files") or contract.get("files") or contract.get("deliverables") or []
    targets: List[str] = []
    for item in req_raw:
        p = item if isinstance(item, str) else (item.get("path") or item.get("file") or item.get("name") if isinstance(item, dict) else None)
        if p and str(p).lower().endswith(".svg"):
            targets.append(str(p).replace("\\", "/"))
    return targets


def _load_simple_yaml(path: Path) -> Dict[str, Any]:
    txt = _read_text_auto(path)
    if yaml is not None:
        try:
            loaded = yaml.safe_load(txt)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    out: Dict[str, Any] = {}
    cur_sec: Optional[str] = None
    for raw_ln in txt.splitlines():
        ln = raw_ln.split("#", 1)[0].rstrip()
        if not ln.strip():
            continue
        indent = len(ln) - len(ln.lstrip(" "))
        if ":" in ln:
            k, v = ln.strip().split(":", 1)
            k, v = k.strip(), v.strip()
            if indent == 0 and v == "":
                cur_sec = k
                out[cur_sec] = {}
            elif indent > 0 and cur_sec is not None and isinstance(out.get(cur_sec), dict):
                out[cur_sec][k] = True if v.lower() == "true" else (False if v.lower() == "false" else v)
            else:
                cur_sec = None
                out[k] = True if v.lower() == "true" else (False if v.lower() == "false" else v)
    return out


def _scan_environment_resources(input_dir: Path) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    candidates = [
        Path("/app/environment/resources.yaml"),
        Path("/app/environment/resources.yml"),
        Path("/input/environment/resources.yaml"),
        input_dir / "environment" / "resources.yaml",
        input_dir / "environment" / "resources.yml",
        input_dir / "resources.yaml",
        input_dir / "inbox" / "environment" / "resources.yaml",
        input_dir.parent / "inbox" / "environment" / "resources.yaml",
        input_dir.parent / "environment" / "resources.yaml",
    ]
    for cand in candidates:
        try:
            if cand.is_file():
                return str(cand), _load_simple_yaml(cand)
        except OSError:
            continue
    return None, None


def discover_input_assets(input_dir: Path) -> Dict[str, Any]:
    """Recursively discover style, assets_map, terms, resources.yaml, and distinguish icon SVGs from series SVGs."""
    input_dir = input_dir.resolve()
    all_files = sorted(p for p in input_dir.rglob("*") if p.is_file()) if input_dir.is_dir() else []

    style_path = next((p for p in all_files if p.name.lower() in ("style.json", "style_spec.json", "theme.json")), None)
    assets_path = next((p for p in all_files if p.name.lower() in ("assets_map.json", "assets.json", "icons_map.json")), None)
    terms_path = next((p for p in all_files if p.name.lower() in ("terms.csv", "glossary.csv", "terminology.csv")), None)
    case_path = next((p for p in all_files if p.name.lower() == "case.json"), None)
    compose_path = next((p for p in all_files if p.name.lower() in ("compose.json", "topology.json")), None)
    env_yaml_path, env_resources = _scan_environment_resources(input_dir)

    case_data = _load_json(case_path)
    style_cfg = normalize_style_config(_load_json(style_path))
    assets_cfg = normalize_assets_map(_load_json(assets_path), assets_path.parent if assets_path else input_dir)
    terms_map = load_terms_csv(terms_path)
    contract_svgs = _extract_contract_svg_targets(case_data)
    contract_basenames = {Path(t).name.lower() for t in contract_svgs}

    # Resolve absolute paths of explicitly referenced icon/asset SVGs
    referenced_icon_paths = set()
    for a in assets_cfg["assets"].values():
        fp = a.get("file")
        if fp:
            p = Path(fp)
            if p.is_file():
                referenced_icon_paths.add(p.resolve())
            else:
                # Try searching by filename inside input_dir
                found = next((f for f in all_files if f.name == p.name), None)
                if found:
                    a["file"] = str(found.resolve())
                    referenced_icon_paths.add(found.resolve())

    icon_svgs: List[str] = []
    series_svgs: List[Dict[str, str]] = []

    for f in all_files:
        if f.suffix.lower() != ".svg":
            continue
        rel = f.relative_to(input_dir).as_posix()
        rel_parts_lower = {part.lower() for part in f.relative_to(input_dir).parts[:-1]}
        is_explicit_icon = f.resolve() in referenced_icon_paths
        is_in_icon_dir = bool(rel_parts_lower & ICON_DIR_HINTS)
        is_contract_fig = f.name.lower() in contract_basenames or rel in contract_svgs
        if (is_explicit_icon or is_in_icon_dir) and not is_contract_fig:
            icon_svgs.append(rel)
        else:
            # Map to target contract path if basename matches
            target_rel = next((t for t in contract_svgs if Path(t).name.lower() == f.name.lower()), rel)
            series_svgs.append({"source": str(f), "rel_source": rel, "target_rel": target_rel})

    existing_targets = {s["target_rel"] for s in series_svgs}
    missing_targets = [t for t in contract_svgs if t not in existing_targets]

    return {
        "status": "completed",
        "input_dir": str(input_dir),
        "case_id": case_data.get("case_id") if isinstance(case_data, dict) else None,
        "style_path": str(style_path) if style_path else None,
        "assets_map_path": str(assets_path) if assets_path else None,
        "terms_path": str(terms_path) if terms_path else None,
        "compose_path": str(compose_path) if compose_path else None,
        "style": style_cfg,
        "assets_registry": assets_cfg,
        "terms": terms_map,
        "icon_svgs": icon_svgs,
        "series_svgs": series_svgs,
        "contract_svg_targets": contract_svgs,
        "missing_svg_targets": missing_targets,
        "environment_resources_path": env_yaml_path,
        "environment_resources": env_resources,
        "case_data": case_data,
    }


def write_series_digest_and_starter(work_dir: Path, info: Dict[str, Any]) -> Dict[str, Any]:
    """Write read-only /app/work/series_digest.md and prefilled /app/work/series.starter.json."""
    work_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# 系列图输入画像摘要 (`{info.get('case_id') or 'pv-series-unify'}`)",
        "",
        f"- **系列主图（Path A）**：`{len(info.get('series_svgs', []))}` 幅",
        f"- **独立图标素材（`<defs><symbol>`）**：`{len(info.get('icon_svgs', []))}` 个（已注册 `{len((info.get('assets_registry') or {}).get('assets', {}))}` 项）",
        f"- **合同缺口图（Path B/C）**：`{len(info.get('missing_svg_targets', []))}` 幅（`{', '.join(info.get('missing_svg_targets', [])) or '无'}`）",
        f"- **术语表**：`{len(info.get('terms', {}))}` 条（`{info.get('terms_path') or '无'}`）",
        f"- **环境资源配置**：`{info.get('environment_resources_path') or '未发现 resources.yaml'}`",
        f"- **锁定色板**：`{', '.join((info.get('style') or {}).get('palette', [])[:6])}`",
        "",
    ]
    (work_dir / "series_digest.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    starter = {
        "style": info.get("style", {}),
        "assets_registry": info.get("assets_registry", {}),
        "terms": info.get("terms", {}),
        "path_a_figures": info.get("series_svgs", []),
        "path_b_compose": [],
        "missing_svg_targets": info.get("missing_svg_targets", []),
    }
    (work_dir / "series.starter.json").write_text(json.dumps(starter, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return starter


def merge_explicit_spec_over_defaults(
    auto_style: Dict[str, Any],
    auto_assets: Dict[str, Any],
    auto_terms: Dict[str, str],
    explicit_spec: Optional[Dict[str, Any]],
    base_dir: Path,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, str]]:
    """Explicit --spec / --plan keys ALWAYS win and are NEVER overwritten by auto-discovered defaults."""
    if not isinstance(explicit_spec, dict):
        return auto_style, auto_assets, auto_terms

    style = dict(auto_style)
    if isinstance(explicit_spec.get("style"), dict):
        raw_s = explicit_spec["style"]
        merged_raw = {
            "palette": raw_s.get("palette") if "palette" in raw_s else auto_style.get("palette"),
            "background": raw_s.get("background") if "background" in raw_s else auto_style.get("background"),
            "font_family": raw_s.get("font_family") if "font_family" in raw_s else auto_style.get("font_family"),
            "font_sizes": {**(auto_style.get("font_sizes") or {}), **(raw_s.get("font_sizes") or {})} if isinstance(raw_s.get("font_sizes"), dict) else auto_style.get("font_sizes"),
            "stroke_width": raw_s.get("stroke_width") if "stroke_width" in raw_s else auto_style.get("stroke_width"),
            "corner_radius": raw_s.get("corner_radius") if "corner_radius" in raw_s else auto_style.get("corner_radius"),
        }
        for fk in ("primary", "secondary", "accent", "text", "surface", "border"):
            if fk in raw_s:
                merged_raw[fk] = raw_s[fk]
        style = normalize_style_config(merged_raw)
        if "text_color" in raw_s:
            hx, _ = parse_color_to_hex(str(raw_s["text_color"]))
            if hx:
                style["text_color"] = hx
                if hx not in style["palette"]:
                    style["palette"].append(hx)
        style["lock_sha256"] = _canonical_sha256({k: v for k, v in style.items() if k != "lock_sha256"})

    assets = dict(auto_assets)
    raw_a = explicit_spec.get("assets_registry") or explicit_spec.get("assets_map")
    if isinstance(raw_a, (dict, list)):
        exp_assets = normalize_assets_map(raw_a, base_dir)
        merged_map = dict(auto_assets.get("assets") or {})
        merged_map.update(exp_assets.get("assets") or {})
        merged_counts = dict(auto_assets.get("required_counts") or {})
        merged_counts.update(exp_assets.get("required_counts") or {})
        assets = {"assets": merged_map, "required_counts": merged_counts}
        assets["lock_sha256"] = _canonical_sha256(assets)

    terms = dict(auto_terms)
    if isinstance(explicit_spec.get("terms"), dict):
        for k, v in explicit_spec["terms"].items():
            terms[str(k)] = str(v)

    return style, assets, terms


def load_inherited_locks(inherit_dir: Path) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Load immutable locked_style.json and locked_assets.json and verify SHA-256 lock digests."""
    style_p = inherit_dir / "locked_style.json"
    assets_p = inherit_dir / "locked_assets.json"
    if not style_p.is_file():
        raise ValueError(f"missing_inherited_style:{style_p}")
    style = json.loads(_read_text_auto(style_p))
    expected_s = _canonical_sha256({k: v for k, v in style.items() if k != "lock_sha256"})
    if style.get("lock_sha256") != expected_s:
        raise ValueError("inherited_style_tampered_sha256_mismatch")

    assets = {"assets": {}, "required_counts": {}, "lock_sha256": ""}
    if assets_p.is_file():
        assets = json.loads(_read_text_auto(assets_p))
        expected_a = _canonical_sha256({k: v for k, v in assets.items() if k != "lock_sha256"})
        if assets.get("lock_sha256") != expected_a:
            raise ValueError("inherited_assets_tampered_sha256_mismatch")
    return style, assets


def _parse_svg_dims(root: ET.Element) -> Tuple[float, float]:
    vb = root.get("viewBox")
    if vb:
        parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        if len(parts) == 4:
            return parts[2], parts[3]

    def _num(v: Optional[str], fallback: float) -> float:
        if not v:
            return fallback
        m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", v)
        return float(m.group(1)) if m else fallback

    return _num(root.get("width"), 800.0), _num(root.get("height"), 520.0)


def _ensure_defs(root: ET.Element) -> ET.Element:
    for child in list(root):
        if _local_tag(child) == "defs":
            return child
    defs = ET.Element(f"{{{SVG_NS}}}defs")
    root.insert(0, defs)
    return defs


def _embed_asset_symbols(root: ET.Element, assets_registry: Dict[str, Any]) -> Dict[str, str]:
    """Embed multi-color icon SVGs into <defs><symbol> while preserving internal colors."""
    defs = _ensure_defs(root)
    existing_ids = {el.get("id") for el in defs if el.get("id")}
    embedded: Dict[str, str] = {}
    for aid, info in assets_registry.get("assets", {}).items():
        sym_id = info["symbol_id"]
        embedded[aid] = sym_id
        if sym_id in existing_ids:
            continue
        fp = Path(info.get("file", ""))
        sym = ET.SubElement(defs, f"{{{SVG_NS}}}symbol", {"id": sym_id})
        if fp.is_file():
            try:
                icon_root = ET.parse(fp).getroot()
                vb = icon_root.get("viewBox")
                if not vb:
                    iw, ih = _parse_svg_dims(icon_root)
                    vb = f"0 0 {iw:g} {ih:g}"
                sym.set("viewBox", vb)
                # Copy all drawable children preserving multi-color details
                for ch in list(icon_root):
                    if _local_tag(ch) in ("defs", "metadata", "title", "desc"):
                        continue
                    sym.append(ch)
                existing_ids.add(sym_id)
                continue
            except Exception:
                pass
        # Fallback minimal geometric symbol preserving locked styling
        sym.set("viewBox", "0 0 24 24")
        ET.SubElement(sym, f"{{{SVG_NS}}}rect", {"x": "2", "y": "2", "width": "20", "height": "20", "rx": "4", "fill": "#2E86AB", "stroke": "#1B4F72", "stroke-width": "1.5"})
        ET.SubElement(sym, f"{{{SVG_NS}}}circle", {"cx": "12", "cy": "12", "r": "5", "fill": "#E07A5F"})
        existing_ids.add(sym_id)
    return embedded


def _ensure_color_synced_marker(defs: ET.Element, base_id: str, hex_color: str) -> str:
    clean_hex = hex_color.lstrip("#").upper()
    marker_id = f"{base_id}_{clean_hex}"
    for child in defs:
        if _local_tag(child) == "marker" and child.get("id") == marker_id:
            return marker_id
    marker = ET.SubElement(
        defs,
        f"{{{SVG_NS}}}marker",
        {
            "id": marker_id,
            "viewBox": "0 0 10 10",
            "refX": "8",
            "refY": "5",
            "markerWidth": "6",
            "markerHeight": "6",
            "orient": "auto-start-reverse",
        },
    )
    ET.SubElement(marker, f"{{{SVG_NS}}}path", {"d": "M 0 1 L 10 5 L 0 9 z", "fill": f"#{clean_hex}"})
    return marker_id


def _quantize_font_size(raw_size: Optional[str], font_sizes: Dict[str, float]) -> str:
    if not raw_size:
        return f"{font_sizes['label']:g}px"
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", raw_size)
    if not m:
        return f"{font_sizes['label']:g}px"
    val = float(m.group(1))
    tiers = [
        ("title", font_sizes["title"]),
        ("section", font_sizes["section"]),
        ("label", font_sizes["label"]),
        ("caption", font_sizes["caption"]),
    ]
    closest = min(tiers, key=lambda t: abs(t[1] - val))
    return f"{closest[1]:g}px"


def _bind_assets_via_text_backtracking(
    root: ET.Element,
    assets_registry: Dict[str, Any],
    symbol_map: Dict[str, str],
    pre_group_texts: Optional[Dict[int, str]] = None,
) -> Dict[str, int]:
    """Bind untagged <g> groups to asset <symbol>s by backtracking from child <text> labels."""
    parent_map = {child: parent for parent in root.iter() for child in parent}
    counts: Dict[str, int] = {aid: 0 for aid in symbol_map}

    # Count already existing <use> bindings first
    for el in root.iter():
        if _local_tag(el) == "use":
            href = el.get("href") or el.get(f"{{{XLINK_NS}}}href") or ""
            for aid, sym_id in symbol_map.items():
                if href == f"#{sym_id}":
                    counts[aid] += 1

    # Backtrack from <text> to nearest enclosing <g> (including untagged groups without id/class)
    bound_groups = set()
    for el in root.iter():
        if _local_tag(el) != "text":
            continue
        txt_low = " ".join("".join(el.itertext()).split()).lower()
        # Find nearest enclosing <g>
        cur = parent_map.get(el)
        target_g = None
        while cur is not None and cur is not root:
            if _local_tag(cur) == "g":
                target_g = cur
                break
            cur = parent_map.get(cur)
        if target_g is None or id(target_g) in bound_groups:
            continue
        # Combine pre-term-replacement text (if captured) and current text for robust keyword matching
        pre_txt = (pre_group_texts or {}).get(id(el), "")
        search_blob = f"{pre_txt} {txt_low}".strip().lower()
        if not search_blob:
            continue
        # Skip if this <g> already contains a <use>
        if any(_local_tag(c) == "use" for c in target_g):
            bound_groups.add(id(target_g))
            continue

        matched_aid = None
        for aid, info in assets_registry.get("assets", {}).items():
            for kw in info.get("keywords", []):
                if kw and kw.lower() in search_blob:
                    matched_aid = aid
                    break
            if matched_aid:
                break
        if matched_aid is None:
            continue

        # Anchor icon near first rect in group or near the text coordinate
        rect = next((c for c in target_g if _local_tag(c) == "rect"), None)
        ix = float(rect.get("x", "10")) + 8 if rect is not None else max(4.0, float(re.match(r"[-0-9.]+", el.get("x", "16") or "16").group(0)) - 26)
        iy = float(rect.get("y", "10")) + 8 if rect is not None else max(4.0, float(re.match(r"[-0-9.]+", el.get("y", "20") or "20").group(0)) - 14)
        sym_id = symbol_map[matched_aid]
        ET.SubElement(
            target_g,
            f"{{{SVG_NS}}}use",
            {
                "href": f"#{sym_id}",
                "x": f"{ix:g}",
                "y": f"{iy:g}",
                "width": "22",
                "height": "22",
                "data-asset-id": matched_aid,
            },
        )
        counts[matched_aid] += 1
        bound_groups.add(id(target_g))
    return counts


def unify_svg_path_a(
    src_svg: Path,
    dst_svg: Path,
    style: Dict[str, Any],
    assets_registry: Dict[str, Any],
    terms_map: Dict[str, str],
) -> Dict[str, Any]:
    """Path A: In-place lossless SVG unification."""
    tree = ET.parse(src_svg)
    root = tree.getroot()
    width, height = _parse_svg_dims(root)
    if not root.get("viewBox"):
        root.set("viewBox", f"0 0 {width:g} {height:g}")

    # 1. Parse, expand, and strip <style> blocks (including :root vars)
    css_info = expand_and_strip_style_blocks(root)
    css_vars = css_info["css_vars"]

    # 2. Compute hierarchical effective opacities (no double-multiplication)
    eff_opacities = compute_effective_opacities(root)

    # 3. Embed multi-color asset <symbol>s inside <defs>
    defs = _ensure_defs(root)
    symbol_map = _embed_asset_symbols(root, assets_registry)

    # Collect <defs> descendants so internal multi-color <symbol> paths are preserved intact
    defs_ids = {id(el) for el in defs.iter()}

    palette = style["palette"]
    allowed_colors = list(dict.fromkeys(palette + [style["background"], style["text_color"], style["surface"]]))
    font_family = style["font_family"]
    font_sizes = style["font_sizes"]
    stroke_w = f"{style['stroke_width']:g}"
    card_rx = f"{style['corner_radius']:g}"

    # 4. Ensure canvas background <rect> exists
    has_bg = False
    for child in list(root):
        if _local_tag(child) == "rect":
            rw = child.get("width", "")
            rh = child.get("height", "")
            if rw == "100%" or (re.match(r"^[0-9.]+", rw) and float(re.match(r"^[0-9.]+", rw).group(0)) >= width * 0.95):
                if rh == "100%" or (re.match(r"^[0-9.]+", rh) and float(re.match(r"^[0-9.]+", rh).group(0)) >= height * 0.95):
                    child.set("fill", style["background"])
                    child.set("data-role", "canvas-bg")
                    has_bg = True
                    break
    if not has_bg:
        bg_rect = ET.Element(
            f"{{{SVG_NS}}}rect",
            {"id": "canvas-bg", "x": "0", "y": "0", "width": f"{width:g}", "height": f"{height:g}", "fill": style["background"], "data-role": "canvas-bg"},
        )
        insert_idx = 1 if list(root) and _local_tag(list(root)[0]) == "defs" else 0
        root.insert(insert_idx, bg_rect)

    # 5. Unify colors, typography (<text> & nested <tspan>), implicit stroke-width, card rx/ry, and <marker> sync
    markers_synced = 0
    for el in root.iter():
        if id(el) in defs_ids or el is root:
            continue
        tag = _local_tag(el)
        if tag in ("metadata", "title", "desc"):
            continue

        # Normalize fill and stroke colors into locked palette
        for attr in ("fill", "stroke"):
            raw_c = el.get(attr)
            if raw_c is None:
                continue
            hx, alpha = parse_color_to_hex(raw_c, css_vars)
            if hx is not None:
                mapped = nearest_palette_color(hx, allowed_colors)
                el.set(attr, mapped)
                if alpha is not None and alpha < 0.999 and el.get(f"{attr}-opacity") is None:
                    el.set(f"{attr}-opacity", f"{alpha:g}")

        # Unify typography on untagged <text> and nested <tspan>
        if tag in ("text", "tspan"):
            el.set("font-family", font_family)
            if tag == "text" or el.get("font-size") is not None:
                el.set("font-size", _quantize_font_size(el.get("font-size"), font_sizes))
            if tag == "text" and el.get("fill") is None:
                el.set("fill", style["text_color"])

        # Normalize implicit & explicit stroke-width
        if tag in STROKE_TAGS and el.get("stroke") and el.get("stroke").lower() != "none":
            el.set("stroke-width", stroke_w)

        # Unify card/panel corner radius (exclude canvas bg and tiny legend swatches < 26px)
        if tag == "rect" and el.get("data-role") != "canvas-bg":
            mw = re.match(r"^\s*([0-9.]+)", el.get("width", "0"))
            mh = re.match(r"^\s*([0-9.]+)", el.get("height", "0"))
            rw = float(mw.group(1)) if mw else 0.0
            rh = float(mh.group(1)) if mh else 0.0
            if rw >= 48.0 and rh >= 28.0:
                el.set("rx", card_rx)
                el.set("ry", card_rx)

        # Sync <marker> color with edge stroke
        for m_attr in ("marker-end", "marker-start", "marker-mid"):
            m_val = el.get(m_attr)
            if m_val and m_val.startswith("url(#"):
                stroke_hex = el.get("stroke") or style["border_color"]
                hx, _ = parse_color_to_hex(stroke_hex, css_vars)
                if hx:
                    base_id = m_val[5:].rstrip(")")
                    synced_id = _ensure_color_synced_marker(defs, base_id.split("_")[0] or "arrow", hx)
                    el.set(m_attr, f"url(#{synced_id})")
                    markers_synced += 1

    # 6. Capture pre-replacement text for keyword backtracking, then run longest-first cross-<tspan> terms
    pre_texts = {
        id(el): " ".join("".join(el.itertext()).split())
        for el in root.iter()
        if _local_tag(el) == "text"
    }
    terms_replaced = replace_terms_single_pass_across_tspans(root, terms_map)

    # 7. Backtrack untagged <g> groups by text label (matching pre & post term text) to bind symbols
    asset_counts = _bind_assets_via_text_backtracking(root, assets_registry, symbol_map, pre_group_texts=pre_texts)

    dst_svg.parent.mkdir(parents=True, exist_ok=True)
    tree.write(dst_svg, encoding="utf-8", xml_declaration=True)
    return {
        "channel": "path_a_unify",
        "source": str(src_svg),
        "output": str(dst_svg),
        "style_blocks_removed": css_info["style_blocks_removed"],
        "rules_expanded": css_info["rules_expanded"],
        "terms_replaced": terms_replaced,
        "markers_synced": markers_synced,
        "asset_counts": asset_counts,
        "effective_opacity_nodes": len(eff_opacities),
    }


def compose_svg_path_b(
    spec: Dict[str, Any],
    dst_svg: Path,
    style: Dict[str, Any],
    assets_registry: Dict[str, Any],
    terms_map: Dict[str, str],
) -> Dict[str, Any]:
    """Path B: Compose brand-new fully editable vector SVG from topology (row/column/grid)."""
    layout = str(spec.get("layout", "row")).lower()
    if layout not in ("row", "column", "grid"):
        layout = "row"
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    title = str(spec.get("title", "Photovoltaic Series Workflow"))
    cols = int(spec.get("columns", 2 if layout == "grid" else (len(nodes) if layout == "row" else 1)))
    cols = max(1, cols)
    rows = max(1, (len(nodes) + cols - 1) // cols)

    card_w, card_h = 200, 92
    gap_x, gap_y = 64, 56
    pad_x, pad_y = 48, 72
    width = int(spec.get("width") or (pad_x * 2 + cols * card_w + max(0, cols - 1) * gap_x))
    height = int(spec.get("height") or (pad_y + 36 + rows * card_h + max(0, rows - 1) * gap_y))

    root = ET.Element(f"{{{SVG_NS}}}svg", {"width": str(width), "height": str(height), "viewBox": f"0 0 {width} {height}"})
    defs = _ensure_defs(root)
    symbol_map = _embed_asset_symbols(root, assets_registry)

    # Background & Title
    ET.SubElement(root, f"{{{SVG_NS}}}rect", {"id": "canvas-bg", "x": "0", "y": "0", "width": str(width), "height": str(height), "fill": style["background"], "data-role": "canvas-bg"})
    t_el = ET.SubElement(
        root,
        f"{{{SVG_NS}}}text",
        {
            "x": str(width // 2),
            "y": "38",
            "text-anchor": "middle",
            "font-family": style["font_family"],
            "font-size": f"{style['font_sizes']['title']:g}px",
            "font-weight": "bold",
            "fill": style["text_color"],
        },
    )
    t_el.text = title

    palette = style["palette"]
    positions: Dict[str, Tuple[float, float]] = {}
    asset_counts: Dict[str, int] = {aid: 0 for aid in symbol_map}

    for idx, node in enumerate(nodes):
        nid = str(node.get("id", f"n{idx + 1}"))
        r_idx = idx // cols if layout != "column" else idx
        c_idx = idx % cols if layout != "column" else 0
        x = pad_x + c_idx * (card_w + gap_x)
        y = pad_y + r_idx * (card_h + gap_y)
        positions[nid] = (x, y)

        accent = palette[idx % len(palette)]
        if node.get("color"):
            hx, _ = parse_color_to_hex(str(node["color"]))
            if hx:
                accent = nearest_palette_color(hx, palette)

        g = ET.SubElement(root, f"{{{SVG_NS}}}g", {"id": f"node_{nid}"})
        ET.SubElement(
            g,
            f"{{{SVG_NS}}}rect",
            {
                "x": f"{x:g}",
                "y": f"{y:g}",
                "width": str(card_w),
                "height": str(card_h),
                "rx": f"{style['corner_radius']:g}",
                "ry": f"{style['corner_radius']:g}",
                "fill": style["surface"],
                "stroke": accent,
                "stroke-width": f"{style['stroke_width']:g}",
            },
        )
        aid = node.get("asset") or node.get("icon")
        text_x = x + 16
        if aid and str(aid) in symbol_map:
            ET.SubElement(
                g,
                f"{{{SVG_NS}}}use",
                {"href": f"#{symbol_map[str(aid)]}", "x": f"{x + 12:g}", "y": f"{y + 16:g}", "width": "24", "height": "24", "data-asset-id": str(aid)},
            )
            asset_counts[str(aid)] += 1
            text_x = x + 44

        lbl = ET.SubElement(
            g,
            f"{{{SVG_NS}}}text",
            {
                "x": f"{text_x:g}",
                "y": f"{y + 34:g}",
                "font-family": style["font_family"],
                "font-size": f"{style['font_sizes']['label']:g}px",
                "font-weight": "bold",
                "fill": style["text_color"],
            },
        )
        lbl.text = str(node.get("label", nid))
        if node.get("sublabel"):
            sub = ET.SubElement(
                g,
                f"{{{SVG_NS}}}text",
                {
                    "x": f"{text_x:g}",
                    "y": f"{y + 58:g}",
                    "font-family": style["font_family"],
                    "font-size": f"{style['font_sizes']['caption']:g}px",
                    "fill": style["text_color"],
                },
            )
            sub.text = str(node["sublabel"])

    # Draw color-synced arrowed edges
    edge_color = style["border_color"]
    marker_id = _ensure_color_synced_marker(defs, "arrow", edge_color)
    for edge in edges:
        s_id, t_id = str(edge.get("source", "")), str(edge.get("target", ""))
        if s_id not in positions or t_id not in positions:
            continue
        sx, sy = positions[s_id]
        tx, ty = positions[t_id]
        if abs(sy - ty) < 1e-3:
            x1, y1 = sx + card_w, sy + card_h / 2
            x2, y2 = tx - 4, ty + card_h / 2
        elif abs(sx - tx) < 1e-3:
            x1, y1 = sx + card_w / 2, sy + card_h
            x2, y2 = tx + card_w / 2, ty - 4
        else:
            x1, y1 = sx + card_w, sy + card_h / 2
            x2, y2 = tx, ty + card_h / 2
        ET.SubElement(
            root,
            f"{{{SVG_NS}}}line",
            {
                "x1": f"{x1:g}",
                "y1": f"{y1:g}",
                "x2": f"{x2:g}",
                "y2": f"{y2:g}",
                "stroke": edge_color,
                "stroke-width": f"{style['stroke_width']:g}",
                "marker-end": f"url(#{marker_id})",
            },
        )
        if edge.get("label"):
            el_lbl = ET.SubElement(
                root,
                f"{{{SVG_NS}}}text",
                {
                    "x": f"{(x1 + x2) / 2:g}",
                    "y": f"{(y1 + y2) / 2 - 8:g}",
                    "text-anchor": "middle",
                    "font-family": style["font_family"],
                    "font-size": f"{style['font_sizes']['caption']:g}px",
                    "fill": style["text_color"],
                },
            )
            el_lbl.text = str(edge["label"])

    replace_terms_single_pass_across_tspans(root, terms_map)
    dst_svg.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(dst_svg, encoding="utf-8", xml_declaration=True)
    return {
        "channel": "path_b_compose",
        "layout": layout,
        "output": str(dst_svg),
        "nodes_count": len(nodes),
        "edges_count": len(edges),
        "asset_counts": asset_counts,
    }


def build_missing_figure_briefs(
    missing_targets: Sequence[str],
    style: Dict[str, Any],
    assets_registry: Dict[str, Any],
    case_data: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Path C: Generate structured briefs for required figures missing from /input."""
    briefs: List[Dict[str, Any]] = []
    fig_specs = (case_data or {}).get("figure_specs") or {}
    for target in missing_targets:
        meta = fig_specs.get(target) or fig_specs.get(Path(target).name) or {}
        briefs.append(
            {
                "target_rel": target,
                "locked_palette": style["palette"],
                "background": style["background"],
                "font_family": style["font_family"],
                "font_sizes": style["font_sizes"],
                "corner_radius": style["corner_radius"],
                "stroke_width": style["stroke_width"],
                "required_objects": meta.get("objects") or list(assets_registry.get("assets", {}).keys()),
                "required_labels": meta.get("labels") or [],
                "preferred_backfill": "generated_svg",
                "fallback_backfill": "generated_image",
            }
        )
    return briefs


def backfill_missing_figure_path_c(
    target_rel: str,
    entry: Dict[str, Any],
    dst_svg: Path,
    style: Dict[str, Any],
    assets_registry: Dict[str, Any],
    terms_map: Dict[str, str],
) -> Dict[str, Any]:
    """Path C backfill: route generated_svg through Path A, or wrap generated_image with editability note."""
    if entry.get("generated_svg"):
        src = Path(entry["generated_svg"])
        if not src.is_file():
            raise FileNotFoundError(f"missing_backfill_svg:{src}")
        res = unify_svg_path_a(src, dst_svg, style, assets_registry, terms_map)
        res["channel"] = "path_c_backfill_svg"
        return res

    if entry.get("generated_image"):
        img_p = Path(entry["generated_image"])
        if not img_p.is_file():
            raise FileNotFoundError(f"missing_backfill_image:{img_p}")
        raw = img_p.read_bytes()
        mime = "image/jpeg" if img_p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        b64 = base64.b64encode(raw).decode("ascii")
        w = int(entry.get("width", 800))
        h = int(entry.get("height", 520))
        root = ET.Element(f"{{{SVG_NS}}}svg", {"width": str(w), "height": str(h), "viewBox": f"0 0 {w} {h}"})
        ET.SubElement(root, f"{{{SVG_NS}}}rect", {"x": "0", "y": "0", "width": str(w), "height": str(h), "fill": style["background"], "data-role": "canvas-bg"})
        ET.SubElement(
            root,
            f"{{{SVG_NS}}}image",
            {"x": "20", "y": "50", "width": str(w - 40), "height": str(h - 70), "href": f"data:{mime};base64,{b64}", "preserveAspectRatio": "xMidYMid meet"},
        )
        if entry.get("title"):
            t = ET.SubElement(
                root,
                f"{{{SVG_NS}}}text",
                {"x": str(w // 2), "y": "32", "text-anchor": "middle", "font-family": style["font_family"], "font-size": f"{style['font_sizes']['title']:g}px", "fill": style["text_color"]},
            )
            t.text = str(entry["title"])
        dst_svg.parent.mkdir(parents=True, exist_ok=True)
        ET.ElementTree(root).write(dst_svg, encoding="utf-8", xml_declaration=True)
        return {
            "channel": "path_c_backfill_raster",
            "output": str(dst_svg),
            "editability_limitation": "raster_embedded_data_uri",
            "warning": f"path_c_raster_embedded_limited_editability:{target_rel}",
            "asset_counts": {},
        }

    raise ValueError(f"invalid_backfill_entry:{target_rel}")

"""Input probing, language locking, glossary enforcement, and 4-scenario prompt compilation."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None

from lib.image_audit import probe_image_or_svg

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
VECTOR_EXTS = (".svg",)

TERM_FILE_CANDIDATES = (
    "terms.json",
    "glossary.json",
    "terminology.json",
    "terms.csv",
    "glossary.csv",
)

QUALIFIER_PATTERNS = [
    re.compile(r"±\s*\d+(?:\.\d+)?\s*%?"),
    re.compile(r"\bn\s*=\s*\d+\b", re.IGNORECASE),
    re.compile(r"\bp\s*[<≤=>]\s*0?\.\d+\b", re.IGNORECASE),
    re.compile(r"\bAM\s*1\.5G?\b", re.IGNORECASE),
    re.compile(r"\b\d+(?:\.\d+)?\s*(?:K|°C|℃|mW/cm²|mA/cm²|nm|μm|µm|eV|V|h|min|s)\b"),
    re.compile(r"\b(?:reverse|forward)\s+scan\b", re.IGNORECASE),
    re.compile(r"\b(?:encapsulated|unencapsulated|annealed|as-cast|fresh|aged)\b", re.IGNORECASE),
    re.compile(r"\([a-zA-Z0-9]{1,3}\)"),
]

ATOMIC_TOKEN_RE = re.compile(
    r"(?:±\s*\d+(?:\.\d+)?\s*%?|\d+(?:\.\d+)?\s*(?:mA/cm²|mW/cm²|cm⁻²|°C|℃|μm|µm|nm|eV|K|V|%)|CO₂|H₂O|TiO₂|SnO₂|MAPbI₃|FAPbI₃|AM\s*1\.5G|\S+)"
)


def _read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_json_if_exists(path: Path) -> Optional[Any]:
    if not path.is_file():
        return None
    return json.loads(_read_text_auto(path))


def load_simple_yaml(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    text = _read_text_auto(path)
    if yaml is not None:
        try:
            loaded = yaml.safe_load(text)
            return loaded if isinstance(loaded, dict) else {"value": loaded}
        except Exception:
            pass
    result: Dict[str, Any] = {}
    stack: List[Tuple[int, Dict[str, Any]]] = [(-1, result)]
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        if ":" in stripped:
            key, val = stripped.split(":", 1)
            key = key.strip().strip("\"'")
            val = val.strip()
            if not val:
                child: Dict[str, Any] = {}
                stack[-1][1][key] = child
                stack.append((indent, child))
            else:
                low = val.lower()
                if low == "true":
                    parsed: Any = True
                elif low == "false":
                    parsed = False
                elif re.fullmatch(r"-?\d+", val):
                    parsed = int(val)
                elif re.fullmatch(r"-?\d+\.\d+", val):
                    parsed = float(val)
                else:
                    parsed = val.strip("\"'")
                stack[-1][1][key] = parsed
    return result


def load_terms_map(input_dir: Path) -> Tuple[Dict[str, str], Optional[str]]:
    """Load glossary/terms map from JSON or CSV in input_dir."""
    for name in TERM_FILE_CANDIDATES:
        candidate = input_dir / name
        if not candidate.is_file():
            continue
        if candidate.suffix.lower() == ".json":
            data = load_json_if_exists(candidate)
            mapping: Dict[str, str] = {}
            if isinstance(data, dict):
                if "terms" in data and isinstance(data["terms"], (dict, list)):
                    data = data["terms"]
                elif "glossary" in data and isinstance(data["glossary"], (dict, list)):
                    data = data["glossary"]
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, str):
                        mapping[str(k)] = v
                    elif isinstance(v, dict):
                        target = v.get("to") or v.get("target") or v.get("zh") or v.get("en")
                        if target is not None:
                            mapping[str(k)] = str(target)
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        src = item.get("from") or item.get("source") or item.get("en") or item.get("term")
                        dst = item.get("to") or item.get("target") or item.get("zh") or item.get("translation")
                        if src and dst is not None:
                            mapping[str(src)] = str(dst)
            return mapping, str(candidate)
        if candidate.suffix.lower() == ".csv":
            text = _read_text_auto(candidate)
            rows = list(csv.DictReader(text.splitlines()))
            mapping = {}
            for row in rows:
                low = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
                src = low.get("from") or low.get("source") or low.get("en") or low.get("term")
                dst = low.get("to") or low.get("target") or low.get("zh") or low.get("translation")
                if src and dst:
                    mapping[src] = dst
            return mapping, str(candidate)
    return {}, None


def locate_original_figure(input_dir: Path) -> Optional[Path]:
    """Find original.png / original.svg or first figure file in input_dir."""
    preferred = [
        "original.png",
        "original.svg",
        "original.jpg",
        "original.jpeg",
        "figure.png",
        "figure.svg",
        "input.png",
        "input.svg",
    ]
    for name in preferred:
        p = input_dir / name
        if p.is_file():
            return p
    all_files = sorted(p for p in input_dir.rglob("*") if p.is_file())
    for p in all_files:
        if p.suffix.lower() in IMAGE_EXTS + VECTOR_EXTS:
            return p
    return None


def inspect_workspace(input_dir: Path) -> Dict[str, Any]:
    """Probe input directory for figure geometry, palette, and policy/resource configs."""
    input_dir = input_dir.resolve()
    warnings: List[str] = []
    fig_path = locate_original_figure(input_dir)
    if fig_path is None:
        return {
            "status": "partial",
            "error": "missing_original_figure",
            "input_dir": str(input_dir),
            "warnings": warnings,
        }

    fig_info = probe_image_or_svg(fig_path)
    if fig_info.get("warnings"):
        warnings.extend(fig_info["warnings"])

    case_data = load_json_if_exists(input_dir / "case.json")
    cap_scope = load_json_if_exists(input_dir / "capability_scope.json")
    font_rules = load_json_if_exists(input_dir / "font_rules.json")
    terms_map, terms_path = load_terms_map(input_dir)

    env_yaml_path = None
    env_resources = None
    for rel in ("environment/resources.yaml", "environment/resources.yml", "resources.yaml"):
        cand = input_dir / rel
        if cand.is_file():
            env_yaml_path = str(cand)
            env_resources = load_simple_yaml(cand)
            break

    channel = "svg_text" if fig_path.suffix.lower() == ".svg" else "native_image_edit"
    if cap_scope and isinstance(cap_scope, dict):
        if cap_scope.get("native_image_edit") is False and channel == "native_image_edit":
            warnings.append("capability_scope_disables_native_edit")

    return {
        "status": "completed",
        "input_dir": str(input_dir),
        "case_id": case_data.get("case_id") if isinstance(case_data, dict) else None,
        "original_figure": str(fig_path),
        "figure_kind": fig_info["kind"],
        "recommended_channel": channel,
        "width": fig_info["width"],
        "height": fig_info["height"],
        "aspect_ratio": fig_info["aspect_ratio"],
        "color_mode": fig_info.get("mode", "SVG"),
        "dominant_palette": fig_info.get("palette", []),
        "svg_text_count": fig_info.get("svg_text_count", 0),
        "has_capability_scope": cap_scope is not None,
        "capability_scope": cap_scope,
        "has_font_rules": font_rules is not None,
        "font_rules": font_rules,
        "terms_path": terms_path,
        "terms_count": len(terms_map),
        "terms": terms_map,
        "environment_resources_path": env_yaml_path,
        "environment_resources": env_resources,
        "output_contract": case_data.get("output_contract") if isinstance(case_data, dict) else None,
        "warnings": warnings,
    }


def balanced_two_line_wrap(text: str, max_line_chars: Optional[int] = None) -> List[str]:
    """Split a long title into two balanced lines without breaking scientific units/formulas."""
    clean = " ".join(text.split())
    if not clean:
        return [""]
    limit = max_line_chars or 36
    if len(clean) <= limit:
        return [clean]
    tokens = ATOMIC_TOKEN_RE.findall(clean)
    if len(tokens) < 2:
        mid = len(clean) // 2
        return [clean[:mid].strip(), clean[mid:].strip()]

    best_split = 1
    best_score = 10**9
    for idx in range(1, len(tokens)):
        left = " ".join(tokens[:idx])
        right = " ".join(tokens[idx:])
        imbalance = abs(len(left) - len(right))
        overflow = max(0, len(left) - limit) * 3 + max(0, len(right) - limit) * 3
        trailing_penalty = 8 if tokens[idx - 1].lower() in {"of", "in", "at", "for", "with", "on", "to", "and", "by"} else 0
        score = imbalance + overflow + trailing_penalty
        if score < best_score:
            best_score = score
            best_split = idx
    return [" ".join(tokens[:best_split]), " ".join(tokens[best_split:])]


def extract_qualifiers(text: str) -> List[str]:
    found: List[str] = []
    for pat in QUALIFIER_PATTERNS:
        for m in pat.findall(text):
            norm = " ".join(m.split())
            if norm and norm not in found:
                found.append(norm)
    return found


def detect_target_language(
    explicit_target: Optional[str],
    source_language: str,
    task_instruction: str,
    translate_requested: bool,
) -> Tuple[str, str]:
    """Hard-lock target language so Chinese instructions never accidentally translate English figures."""
    if explicit_target in ("en", "zh", "bilingual"):
        return explicit_target, "explicit_config"
    if translate_requested:
        return "zh", "explicit_translation_flag"
    low = (task_instruction or "").lower()
    if any(k in low for k in ("bilingual", "中英双语", "双语标注", "中英文对照")):
        return "bilingual", "instruction_bilingual"
    if any(k in low for k in ("translate to chinese", "翻译成中文", "中文化", "全图翻译", "译为中文", "汉化")):
        return "zh", "instruction_translate_zh"
    if any(k in low for k in ("translate to english", "翻译成英文", "译为英文")):
        return "en", "instruction_translate_en"
    return source_language, "locked_to_source_language"


def compile_edit_plan(
    inspect_data: Dict[str, Any],
    spec: Dict[str, Any],
) -> Dict[str, Any]:
    """Compile locked 4-scenario edit plan and native image-editing prompt."""
    warnings: List[str] = []
    hard_errors: List[str] = []

    source_lang = str(spec.get("source_language", "en")).lower()
    task_instruction = str(spec.get("instruction", ""))
    translate_requested = bool(spec.get("translate_terms", False))
    target_lang, lang_reason = detect_target_language(
        spec.get("target_language"),
        source_lang,
        task_instruction,
        translate_requested,
    )

    terms_map: Dict[str, str] = dict(inspect_data.get("terms") or {})
    if isinstance(spec.get("terms"), dict):
        terms_map.update({str(k): str(v) for k, v in spec["terms"].items()})

    raw_edits = spec.get("edits")
    if not isinstance(raw_edits, list) or not raw_edits:
        hard_errors.append("empty_edits_list")
        raw_edits = []

    compiled_edits: List[Dict[str, Any]] = []
    scenarios_covered: List[str] = []
    all_target_texts: List[str] = []
    all_source_texts: List[str] = []

    for idx, item in enumerate(raw_edits):
        if not isinstance(item, dict):
            hard_errors.append(f"invalid_edit_entry_{idx}")
            continue
        edit_id = str(item.get("id") or f"label_{idx + 1:02d}")
        action = str(item.get("action", "edit")).lower()
        if action not in ("edit", "keep", "erase"):
            hard_errors.append(f"unsupported_action:{edit_id}:{action}")
            continue
        src_text = str(item.get("source_text", ""))
        tgt_text = "" if action == "erase" else str(item.get("target_text", src_text))
        scenario = str(item.get("scenario", ""))
        max_lines = int(item.get("max_lines", 1))
        max_line_chars = item.get("max_line_chars")
        wrapped_lines: List[str] = []

        if action == "edit" and max_lines == 2 and "\n" not in tgt_text:
            wrapped_lines = balanced_two_line_wrap(
                tgt_text,
                int(max_line_chars) if max_line_chars is not None else 36,
            )
            if len(wrapped_lines) == 2:
                tgt_text = "\n".join(wrapped_lines)
        elif "\n" in tgt_text:
            wrapped_lines = [line.strip() for line in tgt_text.splitlines()]
        else:
            wrapped_lines = [tgt_text] if tgt_text else []

        if not scenario:
            if action == "erase" or len(wrapped_lines) == 2:
                scenario = "multiline_erase"
            elif any(sym in tgt_text for sym in ("₂", "²", "³", "⁻", "μ", "µ", "±", "≤", "≥", "°C", "℃")):
                scenario = "symbol_fidelity"
            elif target_lang in ("zh", "bilingual") and src_text in terms_map:
                scenario = "translate_terms"
            else:
                scenario = "typo_fix"
        if scenario not in scenarios_covered:
            scenarios_covered.append(scenario)

        # Zero qualifier deletion check on non-erased edits
        dropped_qualifiers: List[str] = []
        if action == "edit" and not bool(item.get("allow_drop_qualifier", False)):
            src_quals = extract_qualifiers(src_text)
            for q in src_quals:
                q_norm = q.replace("℃", "°C").replace("µ", "μ").replace("−", "-")
                tgt_norm = tgt_text.replace("℃", "°C").replace("µ", "μ").replace("−", "-")
                if q_norm not in tgt_norm:
                    dropped_qualifiers.append(q)
            if dropped_qualifiers:
                hard_errors.append(f"qualifier_dropped:{edit_id}:{','.join(dropped_qualifiers)}")

        all_source_texts.append(src_text)
        all_target_texts.append(tgt_text)
        compiled_edits.append(
            {
                "id": edit_id,
                "action": action,
                "scenario": scenario,
                "region": str(item.get("region", "figure")),
                "source_text": src_text,
                "target_text": tgt_text,
                "lines": wrapped_lines,
                "bbox": item.get("bbox"),
                "bbox_unit": str(item.get("bbox_unit", "px")),
                "dropped_qualifiers": dropped_qualifiers,
                "notes": str(item.get("notes", "")),
            }
        )

    # 100% glossary translation enforcement when target_lang is zh or bilingual
    missing_terms: List[str] = []
    if target_lang in ("zh", "bilingual") and terms_map:
        combined_targets = "\n".join(all_target_texts)
        combined_sources = "\n".join(all_source_texts)
        for src_term, dst_term in terms_map.items():
            # Every glossary term must be translated into target edits with zero omissions
            if dst_term not in combined_targets:
                missing_terms.append(f"{src_term} -> {dst_term}")
            elif target_lang == "bilingual" and src_term not in combined_targets and src_term in combined_sources:
                warnings.append(f"bilingual_missing_source_echo:{src_term}")
        if missing_terms:
            hard_errors.append(f"glossary_translation_incomplete:{len(missing_terms)}")

    font_rules = inspect_data.get("font_rules") or {}
    font_family = font_rules.get("font_family", "Arial / Helvetica / Noto Sans CJK")
    palette = inspect_data.get("dominant_palette") or []

    prompt_lines = [
        "SYSTEM-LOCKED SCIENTIFIC FIGURE LABEL REFINEMENT BRIEF",
        f"- Target Language (HARD LOCK): {target_lang.upper()} ({lang_reason}). Do NOT change languages of unrequested labels.",
        f"- Canvas Geometry: Preserve original aspect ratio {inspect_data.get('width')}x{inspect_data.get('height')} (AR={inspect_data.get('aspect_ratio')}).",
        f"- Visual Preservation: Keep all plotted curves, axes ticks, data markers, legends, layout, and colors ({', '.join(palette[:5]) or 'original palette'}) untouched outside the specified edit boxes.",
        f"- Typography: Match original font hierarchy ({font_family}), weight, color, and alignment.",
        "- Scientific Symbols: Render exact Unicode subscripts/superscripts (CO₂, mA/cm², cm⁻², μm, ±, ≤, °C). Never flatten subscripts/superscripts to plain ASCII digits.",
        "- Qualifiers: Keep every numerical qualifier, sample size (n=...), uncertainty (±...), and experimental condition intact.",
        "",
        "EXACT REGION EDITS:",
    ]
    for e in compiled_edits:
        bbox_str = f" bbox={e['bbox']}({e['bbox_unit']})" if e.get("bbox") else ""
        if e["action"] == "erase":
            prompt_lines.append(
                f"  [{e['id']}] ERASE '{e['source_text']}' in {e['region']}{bbox_str}; cleanly inpaint background with zero ghost text."
            )
        elif e["action"] == "keep":
            prompt_lines.append(
                f"  [{e['id']}] KEEP '{e['source_text']}' unchanged in {e['region']}{bbox_str}."
            )
        else:
            rendered = " / ".join(e["lines"]) if len(e["lines"]) > 1 else e["target_text"]
            line_hint = f" (balanced {len(e['lines'])}-line wrap)" if len(e["lines"]) > 1 else ""
            prompt_lines.append(
                f"  [{e['id']}] REPLACE '{e['source_text']}' -> '{rendered}'{line_hint} in {e['region']}{bbox_str}."
            )

    if target_lang in ("zh", "bilingual") and terms_map:
        prompt_lines.append("")
        prompt_lines.append("MANDATORY GLOSSARY (100% COVERAGE):")
        for k, v in terms_map.items():
            prompt_lines.append(f"  - {k} => {v}")

    prompt_text = "\n".join(prompt_lines) + "\n"
    status = "partial" if hard_errors else "completed"
    return {
        "status": status,
        "case_id": inspect_data.get("case_id"),
        "original_figure": inspect_data.get("original_figure"),
        "channel": inspect_data.get("recommended_channel", "native_image_edit"),
        "source_language": source_lang,
        "target_language": target_lang,
        "language_lock_reason": lang_reason,
        "scenarios_covered": scenarios_covered,
        "edits": compiled_edits,
        "terms_total": len(terms_map),
        "missing_terms": missing_terms,
        "hard_errors": hard_errors,
        "warnings": warnings,
        "prompt_text": prompt_text,
    }

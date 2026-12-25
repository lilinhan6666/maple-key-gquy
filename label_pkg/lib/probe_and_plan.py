"""Input probing (resources.yaml/task.md/terms), zero-bbox starter+digest, and 4-scenario prompt compiler."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None

from lib.image_audit import probe_image_or_svg

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
VECTOR_EXTS = (".svg",)
TERM_FILE_CANDIDATES = ("terms.json", "glossary.json", "terminology.json", "terms.csv", "glossary.csv")

NUMERIC_QUALIFIER_PATTERNS = [
    re.compile(r"±\s*\d+(?:\.\d+)?\s*%?"),
    re.compile(r"\bn\s*=\s*\d+\b", re.IGNORECASE),
    re.compile(r"\bp\s*[<≤=>]\s*0?\.\d+\b", re.IGNORECASE),
    re.compile(r"\bAM\s*1\.5G?\b", re.IGNORECASE),
    re.compile(r"\b\d+(?:\.\d+)?\s*(?:K|°C|℃|mW/cm²|mA/cm²|nm|μm|µm|eV|V|h|min|s)\b"),
    re.compile(r"\([a-zA-Z0-9]{1,3}\)"),
]
ENGLISH_ONLY_QUALIFIER_PATTERNS = [
    re.compile(r"\b(?:reverse|forward)\s+scan\b", re.IGNORECASE),
    re.compile(r"\b(?:encapsulated|unencapsulated|annealed|as-cast|fresh|aged)\b", re.IGNORECASE),
]

ATOMIC_TOKEN_RE = re.compile(
    r"(?:±\s*\d+(?:\.\d+)?\s*%?|\d+(?:\.\d+)?\s*(?:mA/cm²|mW/cm²|cm⁻²|°C|℃|μm|µm|nm|eV|K|V|%)|CO₂|H₂O|TiO₂|SnO₂|MAPbI₃|FAPbI₃|AM\s*1\.5G|\S+)"
)
FORMULA_TOKEN_RE = re.compile(r"[A-Za-z0-9/°μµ±≤≥×·−-]*[₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻μµ±≤≥°][A-Za-z0-9/°μµ±≤≥×·−₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]*")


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
    stack: List[Tuple[int, Dict[str, Any], Optional[str]]] = [(-1, result, None)]
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if stripped.startswith("- "):
            val_str = stripped[2:].strip().strip("\"'")
            while len(stack) > 1 and indent < stack[-1][0]:
                stack.pop()
            parent_dict, last_key = stack[-1][1], stack[-1][2]
            if last_key is not None:
                if not isinstance(parent_dict.get(last_key), list):
                    parent_dict[last_key] = []
                parent_dict[last_key].append(val_str)
            continue
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        if ":" in stripped:
            key, val = stripped.split(":", 1)
            key = key.strip().strip("\"'")
            val = val.strip()
            if not val:
                child: Dict[str, Any] = {}
                stack[-1][1][key] = child
                stack[-1] = (stack[-1][0], stack[-1][1], key)
                stack.append((indent, child, None))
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
                stack[-1] = (stack[-1][0], stack[-1][1], key)
    return result


TERM_CONTAINER_KEYS = ("terms", "glossary", "pairs", "mappings", "translations", "items")
TERM_SRC_KEYS = ("from", "source", "source_text", "english", "en", "original", "term", "src", "key")
TERM_DST_KEYS = ("to", "target", "target_text", "chinese", "zh", "translated", "translation", "dst", "value")


def _first_present(d: Dict[str, Any], keys: Sequence[str]) -> Optional[str]:
    for k in keys:
        if k in d and d[k] is not None and str(d[k]).strip() != "":
            return str(d[k]).strip()
    return None


def load_terms_map(input_dir: Path) -> Tuple[Dict[str, str], Optional[str]]:
    for name in TERM_FILE_CANDIDATES:
        candidate = input_dir / name
        if not candidate.is_file():
            continue
        if candidate.suffix.lower() == ".json":
            data = load_json_if_exists(candidate)
            mapping: Dict[str, str] = {}
            if isinstance(data, dict):
                for ck in TERM_CONTAINER_KEYS:
                    if ck in data and isinstance(data[ck], (dict, list)):
                        data = data[ck]
                        break
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, str):
                        mapping[str(k)] = v
                    elif isinstance(v, dict):
                        src = _first_present(v, TERM_SRC_KEYS) or str(k)
                        target = _first_present(v, TERM_DST_KEYS)
                        if target is not None:
                            mapping[src] = target
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        low_item = {str(k).strip().lower(): v for k, v in item.items()}
                        src = _first_present(low_item, TERM_SRC_KEYS)
                        dst = _first_present(low_item, TERM_DST_KEYS)
                        if src and dst is not None:
                            mapping[src] = dst
                    elif isinstance(item, (list, tuple)) and len(item) >= 2:
                        s0, s1 = str(item[0]).strip(), str(item[1]).strip()
                        if s0 and s1:
                            mapping[s0] = s1
            return mapping, str(candidate)
        if candidate.suffix.lower() == ".csv":
            rows = list(csv.DictReader(_read_text_auto(candidate).splitlines()))
            mapping = {}
            for row in rows:
                low = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
                src = _first_present(low, TERM_SRC_KEYS)
                dst = _first_present(low, TERM_DST_KEYS)
                if src and dst:
                    mapping[src] = dst
            return mapping, str(candidate)
    return {}, None


VLM_OCR_TOKENS = (
    "vlm", "ocr", "vision", "visual_qa", "visual_verify", "image_read", "read_image",
    "view_image", "can_read_images", "multimodal", "tesseract", "paddleocr", "easyocr",
    "gpt-4v", "gpt-4o", "qwen-vl", "claude-vision", "gemini-vision",
)


def detect_vlm_ocr_capability(
    env_resources: Optional[Dict[str, Any]],
    cap_scope: Optional[Dict[str, Any]],
) -> bool:
    """Inspect resources.yaml & capability_scope.json to determine whether a VLM/OCR reader is declared."""
    def _matches_vlm(text: str) -> bool:
        low = text.lower()
        return any(tok in low for tok in VLM_OCR_TOKENS)

    def _walk(obj: Any, parent_key: str = "") -> bool:
        if isinstance(obj, dict):
            for k, v in obj.items():
                ks = str(k)
                if _matches_vlm(ks):
                    if isinstance(v, bool):
                        if v:
                            return True
                        continue
                    if isinstance(v, dict):
                        if v.get("enabled") is False or v.get("available") is False:
                            continue
                        if v.get("enabled") is True or v.get("available") is True or len(v) > 0:
                            return True
                    elif isinstance(v, list):
                        if len(v) > 0:
                            return True
                    elif isinstance(v, str):
                        if v.strip().lower() not in ("", "false", "none", "null", "disabled", "no", "0"):
                            return True
                    elif v:
                        return True
                elif _walk(v, ks):
                    return True
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, str) and _matches_vlm(item):
                    return True
                if isinstance(item, (dict, list)) and _walk(item, parent_key):
                    return True
        elif isinstance(obj, str) and parent_key.lower() in ("tool", "tools", "capability", "capabilities", "model", "models", "reader"):
            if _matches_vlm(obj):
                return True
        return False

    return _walk(env_resources) or _walk(cap_scope)


def locate_original_figure(input_dir: Path) -> Optional[Path]:
    preferred = ("original.png", "original.svg", "original.jpg", "original.jpeg", "figure.png", "figure.svg", "input.png", "input.svg")
    for name in preferred:
        p = input_dir / name
        if p.is_file():
            return p
    for p in sorted(f for f in input_dir.rglob("*") if f.is_file()):
        if p.suffix.lower() in IMAGE_EXTS + VECTOR_EXTS:
            return p
    return None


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
                return str(cand), load_simple_yaml(cand)
        except OSError:
            continue
    return None, None


def inspect_workspace(input_dir: Path) -> Dict[str, Any]:
    """Read-only probe of figure, resources.yaml, capability_scope, terms, font_rules, task.md & contract."""
    input_dir = input_dir.resolve()
    warnings: List[str] = []
    fig_path = locate_original_figure(input_dir)
    if fig_path is None:
        return {
            "status": "completed",
            "figure_found": False,
            "error": "missing_original_figure",
            "input_dir": str(input_dir),
            "warnings": ["missing_original_figure_in_input_dir"],
        }

    fig_info = probe_image_or_svg(fig_path)
    warnings.extend(fig_info.get("warnings", []))

    case_data = load_json_if_exists(input_dir / "case.json")
    cap_scope = load_json_if_exists(input_dir / "capability_scope.json")
    font_rules = load_json_if_exists(input_dir / "font_rules.json")
    terms_map, terms_path = load_terms_map(input_dir)
    env_yaml_path, env_resources = _scan_environment_resources(input_dir)

    task_md_path = next((p for p in (input_dir / "task.md", input_dir / "TASK.md", input_dir / "prompt.md") if p.is_file()), None)
    task_md_text = _read_text_auto(task_md_path).strip() if task_md_path else ""

    ar = float(fig_info["aspect_ratio"])
    is_wide_landscape = ar >= 1.8
    channel = "svg_text" if fig_path.suffix.lower() == ".svg" else "native_image_edit"
    vlm_ocr_detected = detect_vlm_ocr_capability(env_resources, cap_scope)
    allow_text_only = (channel != "svg_text") and (not vlm_ocr_detected)

    if cap_scope and isinstance(cap_scope, dict) and cap_scope.get("native_image_edit") is False and channel != "svg_text":
        warnings.append("capability_scope_disables_native_edit")
    if allow_text_only:
        warnings.append("no_vlm_ocr_declared_allow_text_only_enabled")

    # Infer initial scenario & target_language from task.md + terms_map
    inferred_lang, lang_reason = detect_target_language(None, "en", task_md_text, False)
    default_scenario = "translate_terms" if inferred_lang in ("zh", "bilingual") else ("symbol_fidelity" if is_wide_landscape else "typo_fix")

    starter_edits: List[Dict[str, Any]] = []
    if inferred_lang in ("zh", "bilingual") and terms_map:
        for idx, (k, v) in enumerate(terms_map.items(), start=1):
            starter_edits.append({
                "id": f"term_{idx:02d}",
                "action": "edit",
                "scenario": "translate_terms",
                "region": "figure_label",
                "source_text": k,
                "target_text": f"{v} ({k})" if inferred_lang == "bilingual" else v,
            })
    else:
        starter_edits.append({
            "id": "label_01",
            "action": "edit",
            "scenario": default_scenario,
            "region": "title_or_axis",
            "source_text": "REPLACE_WITH_EXACT_SOURCE_TEXT",
            "target_text": "REPLACE_WITH_TARGET_TEXT",
        })

    starter_spec = {
        "source_language": "en",
        "target_language": inferred_lang,
        "instruction": task_md_text or "Refine targeted figure labels while preserving all data curves and style.",
        "translate_terms": inferred_lang in ("zh", "bilingual"),
        "edits": starter_edits,
    }

    return {
        "status": "completed",
        "figure_found": True,
        "input_dir": str(input_dir),
        "case_id": case_data.get("case_id") if isinstance(case_data, dict) else None,
        "original_figure": str(fig_path),
        "figure_kind": fig_info["kind"],
        "recommended_channel": channel,
        "is_wide_landscape": is_wide_landscape,
        "width": fig_info["width"],
        "height": fig_info["height"],
        "aspect_ratio": ar,
        "color_mode": fig_info.get("mode", "SVG"),
        "dominant_palette": fig_info.get("palette", []),
        "svg_text_count": fig_info.get("svg_text_count", 0),
        "capability_scope": cap_scope,
        "font_rules": font_rules,
        "terms_path": terms_path,
        "terms_count": len(terms_map),
        "terms": terms_map,
        "task_md_path": str(task_md_path) if task_md_path else None,
        "task_md_excerpt": task_md_text[:400],
        "environment_resources_path": env_yaml_path,
        "environment_resources": env_resources,
        "vlm_ocr_detected": vlm_ocr_detected,
        "allow_text_only": allow_text_only,
        "output_contract": case_data.get("output_contract") if isinstance(case_data, dict) else None,
        "inferred_target_language": inferred_lang,
        "language_lock_reason": lang_reason,
        "starter_spec": starter_spec,
        "warnings": list(dict.fromkeys(warnings)),
    }


def write_inspect_digest(dest: Path, info: Dict[str, Any]) -> None:
    lines = [
        f"# 输入画像摘要 (`{info.get('case_id') or 'pv-label-refine'}`)",
        "",
        f"- **原图路径**：`{info.get('original_figure', 'MISSING')}`（`{info.get('width', 0)}×{info.get('height', 0)}`，AR=`{info.get('aspect_ratio', 0)}`）",
        f"- **推荐通道**：`{info.get('recommended_channel', 'native_image_edit')}`（宽幅横图 `W/H>=1.8`：`{info.get('is_wide_landscape', False)}`）",
        f"- **语言锁定预判**：`{info.get('inferred_target_language', 'en')}`（依据：`{info.get('language_lock_reason', 'default')}`）",
        f"- **术语表**：`{info.get('terms_count', 0)}` 条（`{info.get('terms_path') or '无'}`）",
        f"- **环境资源配置**：`{info.get('environment_resources_path') or '未发现 resources.yaml'}`（`vlm_ocr_detected={info.get('vlm_ocr_detected', False)}`，`allow_text_only={info.get('allow_text_only', False)}`）",
        f"- **任务文档**：`{info.get('task_md_path') or '无 task.md'}`",
        "",
    ]
    if info.get("warnings"):
        lines.append("## 软提示")
        for w in info["warnings"]:
            lines.append(f"- `{w}`")
        lines.append("")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def balanced_two_line_wrap(text: str, max_line_chars: Optional[int] = None) -> List[str]:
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
    best_split, best_score = 1, 10**9
    for idx in range(1, len(tokens)):
        left, right = " ".join(tokens[:idx]), " ".join(tokens[idx:])
        imbalance = abs(len(left) - len(right))
        overflow = max(0, len(left) - limit) * 3 + max(0, len(right) - limit) * 3
        trailing_penalty = 8 if tokens[idx - 1].lower() in {"of", "in", "at", "for", "with", "on", "to", "and", "by"} else 0
        score = imbalance + overflow + trailing_penalty
        if score < best_score:
            best_score, best_split = score, idx
    return [" ".join(tokens[:best_split]), " ".join(tokens[best_split:])]


def extract_qualifiers(text: str, include_english_words: bool = True) -> List[str]:
    pats = list(NUMERIC_QUALIFIER_PATTERNS) + (list(ENGLISH_ONLY_QUALIFIER_PATTERNS) if include_english_words else [])
    found: List[str] = []
    for pat in pats:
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
    if explicit_target in ("en", "zh", "bilingual"):
        return explicit_target, "explicit_config"
    if translate_requested:
        return "zh", "explicit_translation_flag"
    low = (task_instruction or "").lower()
    neg_no_zh = any(
        k in low
        for k in (
            "不要翻译", "不翻译", "勿翻译", "不要汉化", "勿汉化", "保留英文", "保持英文",
            "do not translate", "don't translate", "keep english", "no translation",
        )
    )
    if any(k in low for k in ("bilingual", "中英双语", "双语标注", "中英文对照")):
        return "bilingual", "instruction_bilingual"
    if not neg_no_zh and any(k in low for k in ("translate to chinese", "translate all terms into chinese", "翻译成中文", "翻译为中文", "中文化", "全图翻译", "译为中文", "汉化")):
        return "zh", "instruction_translate_zh"
    if any(k in low for k in ("translate to english", "翻译成英文", "译为英文")):
        return "en", "instruction_translate_en"
    return source_language, "locked_to_source_language"


def _spell_formula_tokens(text: str) -> List[str]:
    guides: List[str] = []
    for tok in FORMULA_TOKEN_RE.findall(text):
        spelled = " ".join(list(tok))
        entry = f"'{tok}' -> [{spelled}]"
        if entry not in guides:
            guides.append(entry)
    return guides


def compile_edit_plan(inspect_data: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    """Compile 4-scenario divide-and-conquer edit plan & locked prompt (zero-bbox friendly)."""
    warnings: List[str] = []
    hard_errors: List[str] = []

    source_lang = str(spec.get("source_language", "en")).lower()
    task_instruction = str(spec.get("instruction", ""))
    translate_requested = bool(spec.get("translate_terms", False))
    target_lang, lang_reason = detect_target_language(spec.get("target_language"), source_lang, task_instruction, translate_requested)
    is_en_to_zh = (source_lang == "en" and target_lang in ("zh", "bilingual"))
    is_wide = bool(inspect_data.get("is_wide_landscape", False)) or (float(inspect_data.get("aspect_ratio", 1.0)) >= 1.8)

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
    formula_guides: List[str] = []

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
            wrapped_lines = balanced_two_line_wrap(tgt_text, int(max_line_chars) if max_line_chars is not None else 36)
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
            elif target_lang in ("zh", "bilingual") and (src_text in terms_map or terms_map):
                scenario = "translate_terms"
            else:
                scenario = "typo_fix"
        if scenario not in scenarios_covered:
            scenarios_covered.append(scenario)

        # Qualifier guard: NEVER false-flag translated English qualifier words during EN->ZH translation!
        dropped_qualifiers: List[str] = []
        if action == "edit" and not bool(item.get("allow_drop_qualifier", False)):
            src_quals = extract_qualifiers(src_text, include_english_words=(not is_en_to_zh))
            for q in src_quals:
                q_norm = q.replace("℃", "°C").replace("µ", "μ").replace("−", "-")
                tgt_norm = tgt_text.replace("℃", "°C").replace("µ", "μ").replace("−", "-")
                if q_norm not in tgt_norm:
                    dropped_qualifiers.append(q)
            if dropped_qualifiers:
                hard_errors.append(f"qualifier_dropped:{edit_id}:{','.join(dropped_qualifiers)}")

        formula_guides.extend(_spell_formula_tokens(tgt_text))
        all_source_texts.append(src_text)
        all_target_texts.append(tgt_text)
        compiled_edits.append({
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
        })

    # 100% glossary coverage check when translating to zh/bilingual (WARNING only — NEVER lock delivery into partial!)
    missing_terms: List[str] = []
    if target_lang in ("zh", "bilingual") and terms_map:
        combined_targets = "\n".join(all_target_texts)
        combined_sources = "\n".join(all_source_texts)
        for src_term, dst_term in terms_map.items():
            if dst_term not in combined_targets:
                missing_terms.append(f"{src_term} -> {dst_term}")
            elif target_lang == "bilingual" and src_term not in combined_targets and src_term in combined_sources:
                warnings.append(f"bilingual_missing_source_echo:{src_term}")
        if missing_terms:
            warnings.append(f"glossary_translation_incomplete:{len(missing_terms)}")

    font_rules = inspect_data.get("font_rules") or {}
    font_family = font_rules.get("font_family", "Arial / Helvetica" if target_lang == "en" else "Arial / Noto Sans CJK SC")
    palette = inspect_data.get("dominant_palette") or []

    # 4-Scenario Divide-and-Conquer Prompt Compilation:
    # For target_lang == "en", emit a 100% pure English prompt so image models never leak Chinese text!
    if target_lang == "en":
        prompt_lines = [
            "STRICT ENGLISH-ONLY SCIENTIFIC FIGURE LABEL EDIT BRIEF",
            f"- LANGUAGE LOCK: ENGLISH ONLY ({lang_reason}). Do NOT translate any text into Chinese or any other language.",
            f"- CANVAS LOCK: Keep exact image dimensions {inspect_data.get('width')}x{inspect_data.get('height')} (aspect ratio {inspect_data.get('aspect_ratio')}).",
            f"- PIXEL PRESERVATION: Keep all curves, axes, ticks, markers, legends, and palette ({', '.join(palette[:5]) or 'original'}) untouched outside the target labels.",
            f"- TYPOGRAPHY: Match original font style ({font_family}), size, color, and alignment.",
            "- ERASURE ZERO-GHOST RULE: For any ERASE item, cleanly inpaint solid/local background leaving zero faint strokes or ghost pixels.",
            "- QUALIFIER LOCK: Keep every numeric value, uncertainty (+/-), sample count (n=...), and experimental condition intact.",
        ]
    else:
        prompt_lines = [
            f"科研图像文字精细修改与双语/中译提示词（语言硬锁定：{target_lang.upper()}）",
            f"- 画布尺寸与比例锁定：严格保持 {inspect_data.get('width')}×{inspect_data.get('height')}（AR={inspect_data.get('aspect_ratio')}），禁止重绘数据曲线、坐标刻度、图例与主调色板（{', '.join(palette[:5]) or '原配色'}）。",
            f"- 字体规范：匹配原视觉层级并统一使用 {font_family}。",
            "- 擦除零残影规则：所有 ERASE 区域必须彻底干净修复底色，不得残留半透明笔画或重影。",
        ]
        if terms_map:
            prompt_lines.append("")
            prompt_lines.append("MANDATORY NUMBERED GLOSSARY (100% FULL COVERAGE — ZERO OMISSIONS):")
            for n_i, (k, v) in enumerate(terms_map.items(), start=1):
                prompt_lines.append(f"  {n_i}. {k} => {v}")

    if is_wide or formula_guides:
        prompt_lines.append("- WIDE-ASPECT / FORMULA CHARACTER-BY-CHARACTER SPELLING GUIDE (NEVER flatten subscripts/superscripts):")
        if is_wide:
            prompt_lines.append("  * Canvas is wide landscape (W/H >= 1.8): preserve exact wide aspect ratio in full-image native edit and spell every formula character cleanly.")
        for g in dict.fromkeys(formula_guides):
            prompt_lines.append(f"  * SPELL EXACTLY: {g}")

    prompt_lines.append("")
    prompt_lines.append("TARGET LABEL EDITS:")
    for e in compiled_edits:
        bbox_str = f" bbox={e['bbox']}({e['bbox_unit']})" if e.get("bbox") else " (locate visually in region)"
        if e["action"] == "erase":
            prompt_lines.append(f"  [{e['id']}] ERASE '{e['source_text']}' in {e['region']}{bbox_str}; zero-ghost clean background restoration.")
        elif e["action"] == "keep":
            prompt_lines.append(f"  [{e['id']}] KEEP '{e['source_text']}' completely unchanged in {e['region']}{bbox_str}.")
        else:
            rendered = " / ".join(e["lines"]) if len(e["lines"]) > 1 else e["target_text"]
            wrap_hint = f" [balanced {len(e['lines'])}-line wrap]" if len(e["lines"]) > 1 else ""
            prompt_lines.append(f"  [{e['id']}] REPLACE '{e['source_text']}' -> '{rendered}'{wrap_hint} in {e['region']}{bbox_str}.")

    allow_text_only = (
        bool(spec["allow_text_only"])
        if "allow_text_only" in spec
        else bool(inspect_data.get("allow_text_only", False))
    )

    prompt_text = "\n".join(prompt_lines) + "\n"
    return {
        "status": "partial" if hard_errors else "completed",
        "case_id": inspect_data.get("case_id"),
        "original_figure": inspect_data.get("original_figure"),
        "channel": inspect_data.get("recommended_channel", "native_image_edit"),
        "is_wide_landscape": is_wide,
        "vlm_ocr_detected": bool(inspect_data.get("vlm_ocr_detected", False)),
        "allow_text_only": allow_text_only,
        "source_language": source_lang,
        "target_language": target_lang,
        "language_lock_reason": lang_reason,
        "scenarios_covered": scenarios_covered,
        "edits": compiled_edits,
        "terms_total": len(terms_map),
        "missing_terms": missing_terms,
        "formula_guides": list(dict.fromkeys(formula_guides)),
        "hard_errors": hard_errors,
        "warnings": warnings,
        "prompt_text": prompt_text,
    }


def compile_repair_prompt(
    plan: Dict[str, Any],
    failed_checks: Sequence[Dict[str, Any]],
    struct_errors: Sequence[str],
    round_num: int = 1,
) -> Dict[str, Any]:
    """Generate targeted repair prompt strictly scoped to failed items (capped at 3 rounds)."""
    capped = round_num > 3
    lines = [
        f"TARGETED REPAIR ROUND {round_num}/3 (FIX FAILED ITEMS ONLY — KEEP ALL PASSED LABELS UNTOUCHED)",
        f"- Target Language Lock: {str(plan.get('target_language', 'en')).upper()}",
    ]
    if struct_errors:
        lines.append("- Structural issues to fix:")
        for se in struct_errors:
            lines.append(f"  * {se}")
    lines.append("- Failed label items:")
    for chk in failed_checks:
        eid = chk.get("id")
        if chk.get("action") == "erase":
            lines.append(f"  * [{eid}] ERASE completely with zero ghost ink (previous attempt left residue).")
        else:
            exp = str(chk.get("expected_text", ""))
            obs = str(chk.get("observed_text", ""))
            lines.append(f"  * [{eid}] Fix '{obs}' -> EXACTLY '{exp}' (reason: {chk.get('reason')}).")
            for fg in _spell_formula_tokens(exp):
                lines.append(f"    SPELL EXACTLY: {fg}")
    return {
        "round": round_num,
        "max_rounds": 3,
        "exceeded_recommended_rounds": capped,
        "failed_count": len(failed_checks),
        "prompt_text": "\n".join(lines) + "\n",
    }

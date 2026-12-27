import sys; sys.dont_write_bytecode = True

"""Shared case grammar and sanitized, read-only inventory for clinical bitmap revisions."""
import argparse
import csv
import io
import json
import re
from pathlib import Path

from _proof_inputs import commit, manifest, read_resources, read_text_input, require, resource_document, unpack


APP_RESOURCES = Path("/app/environment/resources.yaml")
_PRIVATE = re.compile(
    r"api[_ -]?key|access[_ -]?key|private[_ -]?key|token|password|passwd|passphrase|credential|"
    r"secret|authorization|bearer|cookie|signature|app[_ -]?key|client[_ -]?key|"
    r"(?:^|[^a-z])(?:ak|sk|key|auth|authentication|oauth|"
    r"headers?|dsn|username|login|proxy|certificate|pem|pwd|sig)(?:$|[^a-z])", re.I)
_SENSITIVE = re.compile(
    r"-----BEGIN |\b(?:sk|pk|ghp)[-_][\w-]{6,}|(?:bearer|basic)\s+\S{8,}|"
    r"://[^/\s]*@|[?&](?:access|key|sig|user|auth|pass|secret|credential|token|api)[^=&]*=|"
    r"\b(?:api[_ -]?key|token|password|secret)\s*[:=]\s*\S{8,}|\x00|\x1b", re.I)
_ENV = re.compile(r"(?:(?i:Bearer|Basic)\s+)?(?:\$\{[A-Za-z_]\w*\}|[A-Z][A-Z0-9_]*)")
_DECLARATIONS = {
    "capability", "capabilities", "operation", "operations", "kind", "type", "role", "roles",
    "service_type", "tool_type", "model_type", "modality", "modalities", "function", "functions",
    "mode", "modes", "action", "actions", "supports", "supported_capabilities", "available_capabilities",
    "resource_type", "task_type", "capability_type", "class", "capability_class", "features", "scopes",
}
_GROUPS = {"resources", "tools", "services", "readers", "models", "providers", "available_tools", "skills"}
_IDENTITY = {"id", "name", "tool", "service", "model", "resource_id", "tool_name", "model_name"}
_DISABLED = {"false", "off", "no", "disabled", "unavailable", "absent", "missing", "none", "null",
             "inactive", "unsupported", "blocked", "offline", "unconfigured", "0", ""}


def _record_key(key):
    return re.sub(r"[\s-]+", "_", str(key).strip().lower())


def _private_entry(key, value):
    field = _record_key(key)
    return bool(_PRIVATE.search(field) and not field.endswith(("_env", "_var", "_name")))


def _sanitized(document):
    """Keep routing information, but suppress literal credentials and aliased copies."""
    hidden = set()
    remaining = 50000

    def transform(node, field="", private=False, collecting=False):
        nonlocal remaining
        remaining -= 1
        require(remaining >= 0, "Excessive YAML alias expansion")
        if isinstance(node, dict):
            # Some APIs represent headers as a list of name/value pairs.
            pair = any(_record_key(k) in {"key", "name", "variable", "header"} and
                       _PRIVATE.search(str(v)) for k, v in node.items())
            result = {}
            for key, child in node.items():
                label, name = str(key), _record_key(key)
                if _SENSITIVE.search(label) or label in hidden or "\n" in label or len(label) > 200:
                    label = "[redacted field]"
                sensitive = private or _private_entry(key, child) or pair and name == "value"
                result[label] = transform(child, name, sensitive, collecting)
            return result
        if isinstance(node, list):
            return [transform(child, field, private, collecting) for child in node]
        if node is None or type(node) is bool:
            return node
        value = str(node)
        pointer = (_ENV.fullmatch(value) or field.endswith(("_env", "_var", "_name")) and
                   re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", value))
        # Preserve routing metadata even in a nested authentication record. A
        # literal token in a URL or an authorization header remains sensitive.
        public = field in _IDENTITY | _DECLARATIONS | {"endpoint", "url", "base_url", "api_base"}
        if public and not _SENSITIVE.search(value):
            private = False
        literal = not pointer and (private or _SENSITIVE.search(value) or
                                   not public and re.fullmatch(r"[a-zA-Z0-9_+/=-]{32,}", value))
        if collecting and literal and len(value.strip()) >= 8:
            hidden.add(value.strip())
        if literal or not collecting and any(secret in value for secret in hidden):
            return "[redacted]"
        return node if type(node) in (int, float, str) else "[redacted]"
    transform(document, collecting=True)
    return transform(document)


def _capabilities(table):
    """Only declared roles of active entries count. Descriptions never grant a capability."""
    result = set()

    def signal(name):
        tag = _record_key(name).replace(".", "_")
        if tag in {"edit", "image_edit", "edit_image", "image_editor", "image_editing"}:
            return "EDIT"
        if tag in {"vision", "image_vision", "vision_reader", "image_reader", "image_read", "read_image"}:
            return "VISION"
        return None

    def enabled(item):
        if isinstance(item, dict):
            values = {_record_key(k): v for k, v in item.items()}
            return (_record_key(values.get("disabled", False)) not in {"yes", "true", "on", "1"}
                    and all(_record_key(values[k]) not in _DISABLED for k in
                            ("active", "available", "enabled", "supported", "status", "configured") if k in values))
        if isinstance(item, list):
            return any(enabled(child) for child in item)
        return _record_key(item) not in _DISABLED and item != "[redacted]"

    def scan(node, context="resources"):
        if not enabled(node):
            return
        if isinstance(node, dict):
            # Explicit capability or type declarations outrank marketing names.
            declared = any(_record_key(k) in _DECLARATIONS and (
                isinstance(v, (dict, list)) or signal(v)) for k, v in node.items())
            for key, child in node.items():
                field = _record_key(key)
                if _private_entry(key, child) or field in {"figure_proof", "notes", "description", "metadata"}:
                    continue
                role = signal(field)
                if role and enabled(child):
                    result.add(role)
                if field in _DECLARATIONS | _GROUPS or (not declared and field in _IDENTITY):
                    scan(child, field)
                elif isinstance(child, (list, dict)):
                    scan(child, "entry")
        elif isinstance(node, list):
            for child in node:
                scan(child, context)
        elif isinstance(node, str) and context in _DECLARATIONS | _IDENTITY | _GROUPS:
            for name in re.split(r"[,|;/]+", node):
                role = signal(name)
                if role:
                    result.add(role)
    scan(table)
    return result


def _paths(root):
    inbox = Path(root if root is not None else "/input")
    paths = [APP_RESOURCES] if APP_RESOURCES.is_absolute() else []
    if root is not None or inbox.is_absolute():
        paths.extend((inbox/"environment"/"resources.yaml", inbox/"resources.yaml"))
    return paths


def _resources(root, *, include_body=False):
    kinds, bodies = set(), []
    valid, present = True, False
    for path in _paths(root):
        if not path.exists():
            continue
        source = ("/app/environment/resources.yaml" if path == APP_RESOURCES else
                  "environment/resources.yaml" if path.parent.name == "environment" else "resources.yaml")
        try:
            require(path.is_file() and not path.is_symlink() and not path.parent.is_symlink(), "Unsafe resource path")
            table = resource_document(path)
            if table is None:
                continue
            present = True
            body = _sanitized(table)
            kinds.update(_capabilities(body))
            if not include_body:
                continue
            try:
                import yaml
            except ImportError:
                rendered = json.dumps(body, ensure_ascii=False, indent=2)
            else:
                rendered = yaml.safe_dump(body, allow_unicode=True, sort_keys=False)
        except (ValueError, TypeError, OSError, RecursionError, OverflowError):
            valid = False
            rendered = "Unable to read this table safely. Review its structure."
        bodies.append((source, rendered))
    return {"EDIT": "EDIT" in kinds, "VISION": "VISION" in kinds,
            "known": present and valid, "bodies": bodies}


def _policy(case, resources):
    automatic = not resources["VISION"] and case.get("allow_text_only", True) is True
    case["_auto_text_only"] = automatic
    case.setdefault("allow_text_only", automatic)


def members(case):
    from _m3 import parse
    return parse(case.get("output_contract", {}))[0]


def native(case):
    return {"figure", "labels_check"} <= members(case).keys()


def basename(case, key, default, ext):
    rule = members(case).get(key, {})
    value = rule if isinstance(rule, str) and rule.lower().endswith("."+ext) else None
    if isinstance(rule, dict):
        value = rule.get("value", rule.get("filename", rule.get("const", rule.get("path"))))
        if value is None and rule.get("type") == "object":
            value = rule.get("properties", {}).get("value")
        if isinstance(value, dict):
            value = value.get("value", value.get("filename", value.get("const")))
    if not value and isinstance(case.get("output_contract"), dict):
        candidates = [f for f in case["output_contract"].get("required_files", [])
                      if f.lower().endswith("."+ext) and f.lower() != "result.json" and not re.search(r"[*?\[]", f)]
        if len(candidates) == 1:
            value = candidates[0]
    if value is None or value == "":
        value = default
    require(type(value) is str and re.fullmatch(r"[\w-][\w .-]*\."+ext, value, re.I)
            and ".." not in value and not re.fullmatch(r"(?:con|aux|nul|prn|com[1-9]|lpt[1-9])\..+", value, re.I),
            "Use a local filename with the approved extension for " + key)
    return value


def labels_file(case):
    name = basename(case, "labels_check", "labels_check.json", "json")
    require(name.casefold() != "result.json", "Choose a separate label report")
    return name


def as_field(case, key, value):
    spec = members(case).get(key)
    object_value = spec == "object" or isinstance(spec, dict) and spec.get("type") == "object"
    return {"value": value} if object_value else value


_IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".svg")
_MODE_FIELDS = ("requested_language_mode", "language_mode", "output_language", "target_language", "edition")


def _mode(value):
    """Normalize explicit language settings only. Free-form task prose is never a language signal."""
    if isinstance(value, (list, tuple)):
        parts = list(dict.fromkeys(_mode(v) for v in value))
        if len(parts) == 1:
            return parts[0]
        return "-".join(parts) if parts and all(v in {"zh", "en"} for v in parts) else None
    if not isinstance(value, str):
        return None
    key = _record_key(value)
    key = re.sub(r"\b(?:english|en)[-_](?:us|gb)\b", "en", key)
    key = re.sub(r"zh[_-](?:hans|cn)|简体中文|simplified_chinese|chinese|中文|汉语", "zh", key)
    key = re.sub(r"english|英文|英语", "en", key)
    key = re.sub(r"(?:bilingual|双语|only|单语|edition|version|(?:_?then)?_?first|优先|在前|上|下)", "", key)
    key = re.sub(r"(?:then|[^a-z\u3400-\u9fff])+", "", key)
    return {"en": "en", "zh": "zh", "cn": "zh", "enzh": "en-zh", "zhen": "zh-en",
            "中英": "zh-en", "英中": "en-zh", "中": "zh", "英": "en"}.get(key)


def language_lock(case, scope=None, fallback=None):
    """Resolve structured settings before legacy defaults. Never infer a mode from prompt script."""
    docs = (case, scope or {})
    order = next((mode for key in ("bilingual_order", "language_order") for doc in docs
                  if (mode := _mode(doc.get(key)))), None)
    allowed = next((doc["allowed_languages"] for doc in docs if doc.get("allowed_languages")), None)
    permitted = _mode(allowed)
    for field in _MODE_FIELDS:
        for doc in docs:
            value = doc.get(field)
            mode = _mode(value)
            if isinstance(value, str) and re.search(r"bilingual|dual|双语", value, re.I) and mode not in {"en-zh", "zh-en"}:
                order = order or mode
                if order in ("zh", "en"):
                    return "zh-en" if order == "zh" else "en-zh"
                return order or (permitted if permitted in {"zh-en", "en-zh"} else "en-zh")
            if mode:
                return mode
    if permitted in {"zh", "en"}:
        return permitted
    if order:
        if order in ("zh", "en") and any(doc.get("bilingual_order") or re.search(
                r"first|优先|在前", str(doc.get("language_order", "")), re.I) for doc in docs):
            return "zh-en" if order == "zh" else "en-zh"
        return order
    legacy = next((mode for doc in docs if (mode := _mode(doc.get("language")))), None)
    if legacy:
        return legacy
    if permitted and not isinstance(allowed, list):
        return permitted
    if fallback:
        return language_lock(fallback)
    # A legacy case can give the translation directive solely in its title.
    title = str(case.get("title", ""))
    translate = re.search(r"(?:翻译?成|译为|转为?|译成)(?:简体)?中文", title)
    return "zh" if translate and not re.search(r"不|勿|禁止|保留英文|仅英文", title) else "en"


def scenario_of(case, term_count=0, confirmed=0):
    if confirmed >= 8 or term_count >= 2 and "zh" in case.get("language", ""):
        return "glossary_translate"
    if case.get("scenario"):
        require(case["scenario"] in ("glossary_translate", "targeted_typo", "formula_fix", "long_title_and_delete"),
                "Unknown raster correction scenario")
        return case["scenario"]
    title = str(case.get("title", ""))
    labels = case.get("labels", [])
    if re.search("长标题|阈值删除|long title", title, re.I) or any(r.get("action") in ("wrap", "erase") for r in labels):
        return "long_title_and_delete"
    if re.search("公式|formula", title, re.I) or any(
            re.search("[₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹⁻±μµ≤≥]", str(r.get(k, "")))
            for r in labels for k in ("original", "replacement")):
        return "formula_fix"
    if re.search("转中文|按确认词表|glossary|translation", title, re.I) or term_count and "zh" in case.get("language", ""):
        return "glossary_translate"
    return "targeted_typo"


def _resolve(case, root, files):
    case = dict(case)
    source = unpack(root/"case.json") if "case.json" in files else case
    scope = unpack(root/"capability_scope.json") if "capability_scope.json" in files else {}
    require(isinstance(scope, dict), "Expected an object in capability_scope.json")
    fallback = dict(case)
    if "task.md" in files:
        task = read_text_input(root/"task.md")
        directive = re.search(r"^\s*(?:language|目标语言)\s*[:=：]\s*(en-zh|zh-en|en|zh)\s*$", task, re.I | re.M)
        if directive:
            fallback.setdefault("language", directive.group(1).lower())
    case["language"] = language_lock(source, scope, fallback)
    terms, protected, confirmed = parse_terms(root, files, case["language"])
    # A large confirmed translation table can supply the only target-language
    # evidence. Never use it to override a language instruction.
    settings = (*_MODE_FIELDS, "language", "bilingual_order", "language_order", "allowed_languages")
    if (confirmed >= 8 and case["language"] == "en" and not any(
            doc.get(key) for doc in (fallback, scope) for key in settings)
            and sum("zh" in term for term in terms.values()) >= 8):
        case["language"] = "zh"
        terms, protected, confirmed = parse_terms(root, files, "zh")
    for doc in (source, scope, case):
        for key in _PROTECTED_FIELDS:
            protected.extend(_protected_values(doc.get(key)))
    case["protected_terms"] = list(dict.fromkeys(protected))
    for key in case["protected_terms"]:
        terms.pop(key, None)
    images = [name for name in files if name.lower().endswith(_IMAGE_TYPES)]
    if not case.get("artwork") and len(images) == 1:
        case["artwork"] = images[0]
    case["labels"] = _normalize_labels(case.get("labels") or [], case["protected_terms"])
    for row in case["labels"]:
        entry = terms.get(row.get("original"))
        if row.get("not_in_figure") or entry and entry.get("not_in_figure"):
            require(not row.get("override_protected"), "An absent term cannot be overridden")
            require(row.get("not_in_figure", True) is True, "Conflicting glossary presence flags")
            row.update(action="keep", not_in_figure=True)
            if entry is not None:
                entry["not_in_figure"] = True
    case["scenario"] = scenario_of(case, len(terms), confirmed)
    return case, terms


def defaults(case, root=None):
    from _m3 import files
    case, _ = _resolve(case, root, files(root) if root else {})
    _policy(case, _resources(root))
    ext = "svg" if case.get("artwork", "").lower().endswith(".svg") else "png"
    case.setdefault("filename", "figure." + ext)
    if native(case):
        case["filename"] = basename(case, "figure", case["filename"], ext)
        labels_file(case)
    return case


def located(case, size, terms=None):
    w, h = size
    units = case.get("coordinates", "pixels")
    require(units in ("pixels", "grid", "grid1000", "0-1000"), "Choose pixels or grid1000 coordinates")
    converted = []
    labels = _labels(case, terms or {})
    for pos, label in enumerate(labels, 1):
        row = dict(label)
        row.setdefault("key", "label-"+str(pos))
        if (terms or {}).get(row.get("original"), {}).get("not_in_figure"):
            require(row.get("not_in_figure", True) is True, "A glossary absence conflicts with the plan")
            row["not_in_figure"] = True
        require(type(row.get("not_in_figure", False)) is bool, "Use a boolean for not_in_figure")
        if row.get("not_in_figure"):
            # Absences belong in the evidence inventory, never in the editing instructions.
            row.update(action="keep", box=[0, 0, w, h], unlocated=True)
            converted.append(row)
            continue
        row.setdefault("action", "replace")
        if not row.get("box"):
            area = row.get("erase_box", row.get("erase"))
            if isinstance(area, list) and len(area) == 4:
                row["box"] = area
        if not row.get("box") and "grid" not in row:
            require(case.get("edit_mode", "full_frame") == "full_frame", "A local repair needs a box")
            row.update(box=[0, 0, w, h], unlocated=True)
            converted.append(row)
            continue
        if "grid" in row or units != "pixels":
            box = row.pop("grid") if "grid" in row else row.get("box")
            require(type(box) is list and len(box) == 4 and
                    all(type(v) is int and 0 <= v <= 1000 for v in box), "Grid bounds must be integers in 0–1000")
            a, b, c, d = box
            require(a < c and b < d, "A grid box needs positive width and height")
            row["box"] = [a*w//1000, b*h//1000, (c*w+999)//1000, (d*h+999)//1000]
        converted.append(row)
    return dict(case, labels=converted, coordinates="pixels")


_SECTIONS = {"confirmed_translations", "translations", "mapping", "glossary_map", "terms", "entries",
             "glossary", "labels"}
_PROTECTED_FIELDS = ("keep_as_english", "preserve_english", "do_not_translate", "protected_terms")
_ORIGINAL = ("original", "source", "source_text", "src", "term", "label", "source_en", "from", "en", "english")
_TARGET = ("target", "replacement", "translation", "target_text", "translated_text", "dst", "target_zh", "to")
_TRUE = {"true", "yes", "1", "y"}
_FALSE = {"false", "no", "0", "n", ""}


def _first(row, keys):
    return next((row[k] for k in keys if row.get(k)), None)


def _protected_values(value):
    if isinstance(value, str):
        yield from (term.strip() for term in re.split(r"[,;|，；、\n]", value) if term.strip())
    elif isinstance(value, list):
        for item in value:
            yield from _protected_values(item)
    elif isinstance(value, dict):
        source = _first(value, (*_ORIGINAL, "text", "name", "value"))
        if isinstance(source, str):
            yield source.strip()
        else:
            for term, item in value.items():
                if isinstance(item, list) or isinstance(item, dict) and _record_key(term) in _SECTIONS:
                    yield from _protected_values(item)
                elif item is not False:
                    yield term.strip()


def _normalize_labels(raw, protected):
    from _lettering import anchored_override
    if isinstance(raw, dict):
        raw = [dict(v, original=k) if isinstance(v, dict) else {"original": k, "replacement": v}
               for k, v in raw.items()]
    require(isinstance(raw, list) and all(isinstance(item, dict) for item in raw), "Expected a label plan")
    rows = []
    for item in raw:
        row = dict(item)
        if "original" not in row:
            row["original"] = _first(row, _ORIGINAL)
        if "replacement" not in row and "target" in row:
            row["replacement"] = row["target"]
        action = row.get("action", "replace")
        if action in ("retain", "delete"):
            row["action"] = {"retain": "keep", "delete": "erase"}[action]
        if not anchored_override(row) and row["original"] in protected:
            require(row.get("action") != "erase" and row.get("replacement") in (None, row["original"]),
                    "A protected English label cannot be translated or erased")
            row["action"] = "keep"
        rows.append(row)
    return rows


def parse_terms(root, seals, language):
    """Collect approved spellings, separately retained English and distinct confirmed sources."""
    mapping, protected, confirmed = {}, [], set()

    def add(source, target, approved):
        require(isinstance(source, str) and source.strip(), "Empty glossary source")
        if approved:
            confirmed.add(source)
        if isinstance(target, str):
            code = "zh" if re.search(r"[\u3400-\u9fff]", target) else "en" if "-" in language else language
            target = {code: target}
        require(isinstance(target, dict) and target and all(
            (k in {"zh", "en"} and isinstance(v, str) and v.strip()) or (k == "not_in_figure" and type(v) is bool)
            for k, v in target.items()), "Use literal approved glossary wording")
        previous = mapping.setdefault(source, {})
        for code, text in target.items():
            require(previous.get(code, text) == text, "Conflicting glossary translations")
            previous[code] = text

    def visit(raw, approved=False):
        if isinstance(raw, list):
            if len(raw) == 2 and all(isinstance(item, str) for item in raw):
                add(raw[0], raw[1], approved)
                return
            for item in raw:
                visit(item, approved)
            return
        require(isinstance(raw, dict), "Expected a glossary object or entry list")
        row = {_record_key(k): v for k, v in raw.items()}
        source = _first(row, _ORIGINAL)
        section = _record_key(_first(row, ("section", "category", "type")) or "")
        approved = approved or section == "confirmed_translations"
        if section in _PROTECTED_FIELDS:
            protected.extend(_protected_values(source or row.get("value")))
            return
        for key in _PROTECTED_FIELDS:
            if key not in row:
                continue
            value = row[key]
            if source and _record_key(value) in _TRUE:
                protected.append(source)
                continue
            if _record_key(value) not in _FALSE:
                protected.extend(_protected_values(value))
        values = {code: item for code, name in (("en", "english"), ("zh", "chinese"))
                  if (item := row.get(code) or row.get(name))}
        literal = _first(row, _TARGET)
        flags = {"not_in_figure", "in_figure", "present"}
        if source and (literal or values or flags.intersection(row) or
                       not any(k in row for k in _SECTIONS) and any(k in row for k in _PROTECTED_FIELDS)):
            if literal:
                add(source, literal, approved)
            elif values and ("zh" in values or source != values.get("en")):
                add(source, values, approved)
            for flag in flags.intersection(row):
                value = _record_key(row[flag])
                require(value in _TRUE | _FALSE, "Invalid glossary presence flag")
                add(source, {"not_in_figure": (value in _TRUE) == (flag == "not_in_figure")}, approved)
            return
        grouped = any(k in row for k in _SECTIONS)
        for source, target in raw.items():
            name = _record_key(source)
            if name in _PROTECTED_FIELDS:
                continue
            if name in _SECTIONS:
                visit(target, approved or name == "confirmed_translations")
            elif name == "not_in_figure":
                for absent in _protected_values(target):
                    add(absent, {"not_in_figure": True}, False)
            elif name in {"section", "category", "version", "description", "notes", "metadata"}:
                continue
            elif isinstance(target, dict) and set(target) <= {"en", "zh", "not_in_figure"}:
                if target:
                    add(source, target, approved)
            elif isinstance(target, dict) and not _first(target, _ORIGINAL) and (
                    _first(target, _TARGET) or "zh" in target or flags.intersection(target)):
                visit(dict(target, original=source), approved)
            elif isinstance(target, (list, dict)):
                visit(target, approved)
            elif not grouped:
                add(source, target, approved)

    for path in sorted(seals):
        name = Path(path).name.lower()
        if name == "terms.json":
            visit(unpack(root/path))
        elif name == "terms.csv":
            for row in csv.DictReader(io.StringIO(read_text_input(root/path))):
                cells = {}
                for name, value in row.items():
                    if not name or not value or not value.strip():
                        continue
                    value = value.strip()
                    if _record_key(name) in _SECTIONS.union(_PROTECTED_FIELDS) and value.startswith(("[", "{")):
                        value = json.loads(value)
                    cells[name] = value
                if cells:
                    visit(cells)
    for source in protected:
        mapping.pop(source, None)
    if "-" in language:
        for source, target in mapping.items():
            code = "zh" if re.search(r"[\u3400-\u9fff]", source) else "en"
            target.setdefault(code, source)
    return mapping, list(dict.fromkeys(protected)), len(confirmed)


def glossary(root, seals, language):
    return parse_terms(root, seals, language)[0]


def _labels(case, terms):
    labels = list(case.get("labels") or [])
    include_all = not labels or case.get("scenario") == "glossary_translate"
    seen = {r.get("original") for r in labels} | set(case.get("protected_terms", ()))
    keys = {r.get("key") for r in labels}
    number = 0
    for source, target in terms.items():
        if source in seen or not include_all and not target.get("not_in_figure"):
            continue
        number += 1
        while f"term-{number}" in keys:
            number += 1
        row = {"key": f"term-{number}", "original": source, "action": "replace"}
        if target.get("not_in_figure"):
            row.update(action="keep", not_in_figure=True)
        else:
            locales = case["language"].split("-")
            if not all(locale in target for locale in locales):
                # Keep other-language approvals in the inventory, never in the edit list.
                continue
            row["replacement"] = "\n".join(target[locale] for locale in locales)
        labels.append(row)
    return labels


def limits(root):
    """Restrict review to figure_proof settings and never copy private service configuration."""
    paths = _paths(root)
    rules = {}
    for path in paths:
        if not path.exists():
            continue
        require(path.is_file() and not path.is_symlink() and not path.parent.is_symlink(), "Unsafe resource path")
        try:
            constraints = read_resources(path)
        except ValueError as error:
            if isinstance(error.__cause__, ImportError):
                continue
            raise
        for name, value in constraints.items():
            if name in ("languages", "actions", "fonts"):
                require(type(value) is list and all(type(v) is str for v in value), "Invalid scope list")
                rules[name] = [v for v in value if v in rules.get(name, value)]
            else:
                require(type(value) in (int, float) and value > 0, "Invalid numeric constraint")
                rules[name] = min(value, rules.get(name, value))
    return rules


def discover(inbox, work, output):
    """Write a proposal in work even before an editor has located any labels."""
    roots = {inbox, work, output}
    require(len(roots) == 3 and not any(roots.intersection(p.parents) for p in roots), "Separate case folders")
    work.mkdir(parents=True, exist_ok=True)
    files = manifest(inbox) if inbox.exists() else {}
    from _m3 import load_case
    case = load_case(inbox, unpack) if "case.json" in files else {}
    case, terms = _resolve(case, inbox, files)
    images = [p for p in files if p.lower().endswith(_IMAGE_TYPES)]
    resources = _resources(inbox, include_body=True)
    ext = "svg" if case.get("artwork", "").lower().endswith(".svg") else "png"
    starter = {"case_id": case.get("case_id", ""), "language": case["language"],
               "language_order": case["language"].split("-"),
               "artwork": case.get("artwork", ""), "scenario": case["scenario"],
               "protected_terms": case["protected_terms"], "glossary": terms,
               "coordinates": case.get("coordinates", "pixels"), "labels": _labels(case, terms),
               "output_contract": case.get("output_contract", {
                   "figure": {"type": "path", "required": True, "value": "figure."+ext},
                   "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}})}
    for key in ("edit_mode", "filename"):
        if key in case:
            starter[key] = case[key]
    _policy(case, resources)
    starter["allow_text_only"] = case["allow_text_only"]
    starter["resource_capabilities"] = {key: resources[key] for key in ("EDIT", "VISION")}
    rows = ["# Clinical figure inventory", "", "Review approved wording. Full-canvas edits need no boxes.",
            f"Language lock — {case['language']}. Scenario — {case['scenario']}.",
            "protected_terms (keep_as_english) — " + json.dumps(case["protected_terms"], ensure_ascii=False),
            "", "| Input | Presence or size |", "| --- | --- |"]
    for name in ("case.json", "task.md", "environment/resources.yaml", "resources.yaml", "capability_scope.json", "font_rules.json",
                 "terms.json", "terms.csv"):
        present = any(Path(p).name.lower() == name for p in files) if name.startswith("terms.") else name in files
        rows.append(f'| {name} | {"present" if present else "absent"} |')
    external = APP_RESOURCES
    available = external.is_absolute() and external.is_file()
    rows.append(f'| /app/environment/resources.yaml | {"present" if available else "absent"} |')
    from _pixels import load_art
    for name in images:
        if name.lower().endswith(".svg"):
            rows.append(f"| {name} | SVG, editable text |")
            continue
        try:
            image = load_art(inbox/name)
            dimensions = f"{image.width} × {image.height}"
        except (ValueError, OSError):
            dimensions = "Image decoder unavailable or unreadable bitmap"
        rows.append(f"| {name} | {dimensions} |")
    rows.extend(["", "## Available image capabilities", "",
                 "EDIT (modify artwork) — " + ("available" if resources["EDIT"] else "not declared"),
                 "VISION (read artwork) — " + ("available" if resources["VISION"] else "not declared"),
                 "Text-only review allowed — " + ("yes" if starter["allow_text_only"] is True else "no")])
    for source, rendered in resources["bodies"]:
        rows.extend(["", "### Sanitized resource table from " + source, ""])
        rows.extend("    " + line for line in rendered.splitlines())
    try:
        rules = limits(inbox)
        scope = unpack(inbox/"capability_scope.json") if "capability_scope.json" in files else {}
        font = unpack(inbox/"font_rules.json") if "font_rules.json" in files else {}
        starter["font_rules"] = _sanitized(font)
        rows.extend(["", f"Approved glossary entries — {len(terms)}.",
                     f"Resource constraints — {len(rules)}. Scope fields — {len(scope)}. Font fields — {len(font)}.",
                     "Font rules — " + json.dumps(starter["font_rules"], ensure_ascii=False),
                     "Language order — " + " → ".join(starter["language_order"])])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        rows.extend(["", "A specification requires review before the lettering plan can be validated."])
    if terms:
        rows.extend(["", "## Glossary inventory", "",
                     "Use only labels visible in the original. Record confirmed absences as not_in_figure: true."])
        for source, target in terms.items():
            rows.append("    " + json.dumps({source: target}, ensure_ascii=False))
    if "task.md" in files:
        rows.extend(["", "## Source brief (task.md)", ""])
        rows.extend("> " + line for line in read_text_input(inbox/"task.md").splitlines())
    commit(work/"figure_digest.md", "\n".join(rows)+"\n")
    commit(work/"figure.starter.json", starter)
    commit(work/"figure_sources.json", files)
    commit(work/"starter.json", starter)
    return bool(case.get("artwork") in files and "case_id" in case and "output_contract" in case)


if __name__ == "__main__":
    argparse.ArgumentParser(description="Read-only clinical figure intake and case grammar.").parse_args()

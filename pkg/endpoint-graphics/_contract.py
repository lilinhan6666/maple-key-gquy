import sys; sys.dont_write_bytecode = True
import fnmatch, hashlib, json, os, re, secrets
from pathlib import Path

TYPES = {"string": (str,), "path": (str,), "file": (str,), "integer": (int,), "number": (int, float),
         "boolean": (bool,), "object": (dict,), "array": (list,), "null": (type(None),)}
ALIASES = {"figure": "png", "figure_png": "png", "figure_pdf": "pdf", "figure_svg": "svg",
           "caption_txt": "caption", "caption_md": "caption", "report_md": "report",
           "summary_json": "summary", "ledger_json": "ledger", "reproduce_py": "reproduce",
           "reproduce.py": "reproduce", "n": "N", "sample_size": "N", "valid_n": "N"}
EXT = {"png": ".png", "svg": ".svg", "pdf": ".pdf", "caption": ".caption.md", "ledger": ".ledger.json",
       "report": ".md", "summary": ".json", "reproduce": ".py"}
CHECK = "output_contract_check"
DESCRIPTORS = ("path", "filename", "value", "const")


def read(path):
    return json.loads(Path(path).read_bytes())


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + secrets.token_hex(12))
    try:
        if not isinstance(obj, (str, bytes)):
            obj = json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        tmp.write_bytes(obj if isinstance(obj, bytes) else obj.encode())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def safe(root, rel):
    path = Path(root)
    if not isinstance(rel, str) or re.search(r"[:\\\x00-\x1f*?]", rel):
        raise ValueError(f"Unsafe name: {rel}")
    for part in rel.split("/"):
        path /= part
        if part in ("", ".", "..") or path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError(f"Unsafe path: {rel}")
    return path


def inventory(root):
    files = {}
    for path in sorted(Path(root).rglob("*")):
        rel = path.relative_to(root).as_posix()
        if not safe(root, rel).is_dir():
            files[rel] = sha(path)
    return files


def contract(root):
    for name in ("output_contract.json", "case.json"):
        path = safe(root, name)
        if path.is_file():
            data = read(path)
            return (data.get("output_contract", {} if name == "case.json" else data)
                    if isinstance(data, dict) else data) or {}
    return {}

def case(root):
    path = safe(root, "case.json")
    return {"case_id": root.name, **(read(path) if path.is_file() else {})}

def _unprefix(v):
    return v.removeprefix("/app/output/") if isinstance(v, str) else v

def _relative(p):
    p = _unprefix(p)
    if not isinstance(p, str) or re.search(r"(^|/)\.{0,2}(/|$)|[:\\\x00-\x1f]", p):
        raise ValueError(f"Invalid output path: {p}")
    return p

def _parse(raw, whitelist_only=False):
    fields, required, must, allow, closed, routes = {}, set(), [], [], False, {}
    pending = [raw or {}]
    while pending:
        node = pending.pop()
        node = dict(node) if isinstance(node, dict) else {"fields": node}
        for k in ("output_contract", "result_schema", "result.json", "result", "result_json"):
            if k in node:
                pending.append(node.pop(k))
        for k in ("allowed_files",) if whitelist_only else ("required_files", "required_artifacts", "allowed_files"):
            items = node.pop(k, [])
            pairs = items.items() if isinstance(items, dict) else ((None, p) for p in items)
            for key, p in pairs:
                if isinstance(p, dict):
                    key = p.get("key", p.get("name", key))
                    p = _path(p) or key
                p = _relative(p)
                (allow if k == "allowed_files" else must).append(p)
                if key and _key(key, {"path": p}) in EXT and not any(c in p for c in "*?["):
                    routes[key] = {"path": p}
        if whitelist_only:
            continue
        closed |= node.pop("additionalProperties", True) is False
        req = node.pop("required", [])
        if isinstance(req, list):
            required.update(req)
        schema = "properties" in node
        if schema:
            node = dict(node["properties"])
        elif node.get("type") == "object" and ("fields" in node or req):
            node.pop("type")
        for items in (node.pop("fields", {}), node.pop("required_fields", {}), node):
            pairs = items.items() if isinstance(items, dict) else (
                (f.get("name", f.get("key")), f) if isinstance(f, dict) else (f, {}) for f in items)
            for key, rule in pairs:
                if not isinstance(key, str) or not key:
                    raise ValueError("Missing field name")
                if isinstance(rule, str):
                    rule = {"type": rule} if rule in TYPES else ({"path": rule} if Path(rule).suffix else {})
                fields[key] = rule = dict(rule) if isinstance(rule, dict) else {}
                for attr in DESCRIPTORS:
                    v = rule.get(attr)
                    if isinstance(v, str) and (attr in ("path", "filename") or re.search(r"[/\\]|^[a-zA-Z]:|^\.\.?$", v)):
                        rule[attr] = _relative(v)
                if fields[key].get("required", not schema) is True:
                    required.add(key)
    for k in required:
        fields.setdefault(k, {})
    for key in routes.keys() & fields.keys():
        fields[key] = {**routes[key], **fields[key]}
    return fields, required, must, allow, closed, routes

def _path(rule):
    return next((rule[k] for k in DESCRIPTORS if k in rule), None)

def _key(k, rule):
    key, suffix = k.lower(), Path(str(_path(rule))).suffix.lower()[1:]
    if key in ("summary", "report") and rule.get("type") in ("string", "object") and _path(rule) is None:
        return "business_" + key
    return suffix if key == "figure" and suffix in ("png", "pdf", "svg") else ALIASES.get(key, key)

def publishable(raw, rel):
    allowed = _parse(raw, whitelist_only=True)[3]
    return not allowed or any(fnmatch.fnmatchcase(rel, pat) for pat in allowed)

def layout(raw, names):
    fields, _, must, allowed, _, routes = _parse(raw)
    slots = [{k: name + EXT[k] for k in ("svg", "png", "pdf", "caption", "ledger")} for name in names]
    first, fixed = slots[0], set()
    if not allowed:
        first["reproduce"] = "reproduce.py"
    if "caption_txt" in fields:
        first["caption"] = names[0] + ".caption.txt"
    for key, rule in {**routes, **fields}.items():
        k, path = _key(key, rule), _path(rule)
        if k in EXT:
            first.setdefault(k, k + EXT[k])
            if path:
                if k in fixed and first[k] != path:
                    raise ValueError(f"Conflicting {k} paths")
                first[k] = path
                fixed.add(k)
    used = {(0, k) for k in fixed}
    for p in dict.fromkeys(must + allowed):
        if any(c in p for c in "*?[") or p == "result.json":
            continue
        base, ext = Path(p).stem.lower(), Path(p).suffix.lower()
        k = {".py": "reproduce", ".txt": "caption", ".md": "report" if "report" in base else "caption",
             ".json": "summary" if "summary" in base else "ledger" if "ledger" in base else ""}.get(ext, ext[1:])
        if k in EXT:
            i = next((i for i, s in enumerate(slots) if s.get(k) == p), None)
            if i is None:
                i = next((i for i in range(len(slots)) if (i, k) not in used and (i == 0 or k in slots[i])), None)
            if i is not None:
                slots[i][k] = p
                used.add((i, k))
    paths = [p.casefold() for s in slots for p in s.values()]
    if len(set(paths + ["result.json"])) != len(paths) + 1:
        raise ValueError("Duplicate artifact path")
    return slots

def _validate(v, rule, key):
    kind = rule.get("type")
    if kind and not any(type(v) in TYPES.get(t, ()) for t in (kind if isinstance(kind, list) else [kind])):
        raise ValueError("Wrong type: " + key)
    if (("enum" in rule and _unprefix(v) not in map(_unprefix, rule["enum"])) or
            any(k in rule and _unprefix(v) != _unprefix(rule[k]) for k in DESCRIPTORS)):
        raise ValueError("Wrong value: " + key)
    if type(v) in (float, int) and not rule.get("minimum", v) <= v <= rule.get("maximum", v):
        raise ValueError("Out of range: " + key)
    if isinstance(v, str) and not rule.get("minLength", 0) <= len(v) <= rule.get("maxLength", len(v)):
        raise ValueError("Wrong length: " + key)
    if isinstance(v, list):
        for item in v:
            _validate(item, rule.get("items", {}), key)
    if isinstance(v, dict):
        props, req = rule.get("properties", {}), rule.get("required", [])
        if (isinstance(req, list) and set(req) - v.keys()) or (not rule.get("additionalProperties", True) and v.keys() - props.keys()):
            raise ValueError("Wrong fields: " + key)
        for k in v.keys() & props.keys():
            _validate(v[k], props[k], key + "." + k)

def needs(raw, result):
    return sorted(_parse(raw)[1] - result.keys())

def _present(must, files):
    return all(any(fnmatch.fnmatchcase(f, p) for f in files) for p in must)

def _state(required, result, present=True):
    missing = sorted(required - result.keys() - {CHECK, "status", "all_present", "contract_valid"})
    ok = present and not missing
    return {CHECK: {"needs_agent_mapping": missing}, "status": "partial" if missing else "completed",
            "all_present": ok, "contract_valid": ok}

def receipt(raw, paths, N, hashes, inputs, values=None, *, case_id="input", existing=()):
    fields, _, must, _, closed, _ = _parse(raw)
    facts = dict(paths[0], N=N, hashes=hashes, inputs=inputs, figures=paths, case_id=case_id,
                 sources=inputs, artifacts=hashes, provenance=paths[0].get("ledger", inputs),
                 uncertainty="Valid N counts records. Interval estimates assume independent observations. "
                             "Mean differences alone do not establish statistical significance.")
    result = {} if closed else facts.copy()
    for k, rule in fields.items():
        ref = _key(k, rule)
        if k.lower() == "figure" and ref not in facts and not _path(rule):
            ref = next((x for x in ("svg", "pdf") if x in facts), ref)
        if ref in facts:
            result[k] = facts[ref]
        elif _path(rule) is not None and ref not in EXT:
            result[k] = _path(rule)
    _merge(raw, result, values or {}, result, _present(must, set(hashes) | set(existing) | {"result.json"}))
    return result

def _merge(raw, result, values, expected, present=True):
    fields, required, _, _, closed, _ = _parse(raw)
    protected = {k.casefold() for k in (expected or {})}
    for k, value in values.items():
        ref = _key(k, fields.get(k, {}))
        if (ref in ("N", "inputs", "figures", "hashes", CHECK, "raw_rows", "warnings", "dpi", "error", "kind",
                    "case_id", "status", "all_present", "contract_valid", "sources", "artifacts", "provenance", "uncertainty")
                or "sha256" in ref or "hash" in ref or k.casefold() in protected
                or ref in EXT and (expected is not None or k in result)):
            raise ValueError("Protected field: " + k)
        result[k] = value
    result.update((k, v) for k, v in _state(required, result, present).items() if not closed or k in fields)

def check(raw, output, expected=None, partial=False, *, _result=None, prior=None):
    result = read(output / "result.json") if _result is None else _result
    fields, required, must, allowed, closed, _ = _parse(raw)
    missing = sorted(required - result.keys())
    if (not partial and missing) or (closed and result.keys() - fields.keys()):
        raise ValueError(f"Missing {missing} or unexpected result fields")
    if must or allowed:
        files = set(inventory(output)) | {"result.json"}
        if prior:
            files.update(inventory(prior))
        if not _present(must, files):
            raise ValueError("Required files missing")
        if allowed and any(not publishable(raw, f) for f in files):
            raise ValueError("File outside allowed_files")
    state = _state(required, result)
    for k, value in (expected or {}).items():
        value = state.get(k, value)
        if result.get(k) != value or type(result.get(k)) != type(value):
            raise ValueError("Computed field changed: " + k)
    for k in result:
        rule = fields.get(k, {})
        _validate(result[k], rule, k)
        ref = _key(k, {"path": result[k]} if k.lower() == "figure" and not _path(rule) else rule)
        if ref in EXT or rule.get("type") in ("path", "file") or "path" in rule or "filename" in rule:
            file = safe(output, result[k])
            if prior and not file.exists():
                file = safe(prior, result[k])
            if not file.is_file() or (ref in EXT and ref != "caption" and file.suffix.lower() != Path("x" + EXT[ref]).suffix):
                raise ValueError("Missing or wrong artifact: " + k)
    return missing


def finalize(raw, output, values, expected=None):
    path = output / "result.json"
    result = read(path) if path.exists() else {}
    _merge(raw, result, values, expected)
    check(raw, output, expected, _result=result)
    write(path, result)
    return result


def reproducer(plan, inputs, sidecar=None):
    spec = json.dumps(plan, ensure_ascii=False, separators=(",", ":")).replace("'", "\\u0027")
    lock = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    code = f'''import sys; sys.dont_write_bytecode = True
"""Redraw with the same input files, plan, toolbox and fonts."""
import argparse, hashlib, json, os, subprocess
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--toolbox")
p.add_argument("--input", "--inbox", type=Path, default=Path("/input"))
p.add_argument("--work", "--stage", type=Path, default=Path("/app/work"))
p.add_argument("--output", "--publish", type=Path, default=Path("/app/output"))
a = p.parse_args()
roots = (a.toolbox, os.getenv("ENDPOINT_GRAPHICS_HOME"), "/skills/weekly-skill", Path.cwd())
home = next((Path(d) for d in roots if d and (Path(d) / "figure.py").is_file()), None)
if home is None:
    p.error("Provide --toolbox pointing to endpoint-graphics")
sys.path.insert(0, str(home))
from _contract import inventory, write

sources = json.dumps(inventory(a.input), sort_keys=True).encode()
if hashlib.sha256(sources).hexdigest() != "{lock}":
    p.error("Input SHA-256 mismatch")
if a.work.resolve().is_relative_to(a.input.resolve()):
    p.error("Keep work outside input")
@PLAN@
recipe = a.work / "figure_plan.json"
write(recipe, plan)
sys.exit(subprocess.call([sys.executable, "-B", home / "figure.py", "build",
    "--input", a.input, "--work", a.work, "--output", a.output, "--plan", recipe]))
'''
    inline = code.replace("@PLAN@", "plan = json.loads(r'''" + spec + "''')")
    if len(inline.encode()) < 3000:
        return inline
    if sidecar:
        write(sidecar.with_suffix(".plan.json"), spec)
    return code.replace("@PLAN@", f'''data = Path(__file__).with_suffix(".plan.json").read_bytes()
if hashlib.sha256(data).hexdigest() != "{hashlib.sha256(spec.encode()).hexdigest()}":
    p.error("Plan SHA-256 mismatch")
plan = json.loads(data)''')

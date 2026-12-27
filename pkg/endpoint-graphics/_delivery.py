import sys; sys.dont_write_bytecode = True

"""Map declared delivery routes and make a portable, input-locked redraw."""
import json
from pathlib import Path

from _m3 import digest, encoded, parse, read, safe_name
from _record import caption_text, ensure

ALIASES = {"figure": "png", "figure_png": "png", "figure_svg": "svg", "figure_pdf": "pdf",
           "caption_txt": "caption", "caption_md": "caption", "plot_json": "index",
           "N": "n", "sample_size": "n", "reproduce.py": "reproduce_py"}
DEFAULT = {"svg": "figure.svg", "png": "figure.png", "pdf": "figure.pdf", "index": "plot.json",
           "caption": "caption.txt", "report_md": "report.md", "summary_json": "summary.json",
           "reproduce_py": "reproduce.py"}


def delivery(contract, links):
    rules, _, required, allowed = parse(contract)
    names = {k: DEFAULT[k] for k in ("svg", "png", "pdf", "index", "caption")}
    requested = set(rules)

    def selectors(route):
        if isinstance(route, str):
            requested.add(route.lstrip("/"))
        elif isinstance(route, (dict, list)):
            for entry in route.values() if isinstance(route, dict) else route:
                selectors(entry)

    selectors(links)
    for key in ("summary_json", "report_md", "reproduce_py"):
        if key in requested or DEFAULT[key] in required:
            names[key] = DEFAULT[key]
    if (not rules and not allowed or isinstance(contract, dict) and contract.get("allowed_files") == []
            or "reproduce.py" in requested or "reproduce.py" in allowed):
        names["reproduce_py"] = "reproduce.py"
    dual_caption = "caption_md" in requested and bool({"caption", "caption_txt"} & requested)
    if "caption_md" in requested:
        names["caption_md" if dual_caption else "caption"] = "caption.md"
    declared = {}
    for key, rule in rules.items():
        route = links.get(key, key)
        if not isinstance(route, str):
            continue
        route = route.lstrip("/")
        target = route if route in names else ALIASES.get(route, route)
        if target not in names:
            continue
        if isinstance(rule, dict):
            path = next((rule[k] for k in ("path", "const", "value", "filename") if rule.get(k)), None)
        else:
            path = rule if isinstance(rule, str) and "." in rule else None
        if path is not None:
            path = safe_name(path)
            suffix = Path(path).suffix.lower().lstrip(".")
            if route == "figure" and suffix in ("png", "svg", "pdf"):
                target = suffix
            if target in ("png", "svg", "pdf"):
                ensure(suffix == target, f"Expected a .{target} destination")
            ensure(declared.setdefault(target, path) == path, "Conflicting artifact paths")
    for key, name in names.items():
        suffixes = (".txt", ".md") if key == "caption" and not dual_caption else (Path(name).suffix,)
        choices = [p for p in required or allowed if p.lower().endswith(suffixes)
                   and not any(c in p for c in "*?[]") and p not in ("result.json", "summary.json", "report.md")
                   and p not in declared.values()]
        if len(choices) == 1 and key in ("svg", "pdf", "png", "index", "caption", "reproduce_py"):
            declared.setdefault(key, choices[0])
    names.update(declared)
    ensure(len({p.casefold() for p in names.values()} | {"result.json"}) == len(names)+1,
           "Duplicate publication paths")
    return names


def figure_route(contract):
    rule = parse(contract)[0].get("figure")
    if isinstance(rule, dict):
        rule = next((rule[k] for k in ("path", "const", "value", "filename") if rule.get(k)), None)
    suffix = Path(rule).suffix.lower()[1:] if isinstance(rule, str) else ""
    return suffix if suffix in ("svg", "png", "pdf") else "png"


def facts(names, summary, dpi, contract=None):
    result = dict(names, kind=summary["kind"], error=summary["error"], n=summary["n"], dpi=dpi,
                  point_count=sum(len(s["points"]) for s in summary.get("panels", [summary])))
    result.update({key: result[target] for key, target in ALIASES.items() if target in result})
    if names:
        result["figure"] = names[figure_route(contract or {})]
        result["caption_md"] = names.get("caption_md", names["caption"])
    return result


def supplements(names, case, summary, seals, links):
    texts = {}
    if "summary_json" in names:
        texts[names["summary_json"]] = json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2)+"\n"
    if "caption_md" in names:
        texts[names["caption_md"]] = caption_text(case, summary)
    if "report_md" in names:
        texts[names["report_md"]] = "# Endpoint graphics\n\n" + caption_text(case, summary)
    if "reproduce_py" in names:
        texts[names["reproduce_py"]] = recipe(case["_spec"], seals, links, names)
    return {k: v.encode() for k, v in texts.items()}


def redraw_options(links, spec, receipt, folder):
    args = ["--link="+k+"="+v for k, v in links.items()
            if k not in spec.get("figure_links", {}) and k != v and k != "reproduce.py"]
    if not receipt.is_file():
        return args
    record = read(receipt)
    fields = record["output_contract_check"]["mapped_fields"]
    if not fields:
        return args
    data = encoded({key: record[key] for key in fields})
    ensure(record["contract_valid"] and digest(data) == record["change_record"]["values_sha256"],
           "Reviewed values changed")
    path = folder/"review.json"
    path.write_bytes(data)
    return args + ["--finalize-values", path]


def recipe(spec, seals, links, names=DEFAULT):
    """Keep ordinary plans inline. Bind oversized metadata to the audited plot manifest."""
    def block(data):
        lines = []
        for k, v in sorted(data.items()):
            item = json.dumps({k: v}, sort_keys=True, ensure_ascii=False, allow_nan=False)[1:-1]
            if lines and len(lines[-1])+len(item) < 92:
                lines[-1] += ", " + item
            else:
                lines.append(item)
        return "{\n    " + ",\n    ".join(lines).replace("'", r"\u0027") + "\n}"

    up = "../" * names["reproduce_py"].count("/")
    header = f"""EXPECTED_SOURCES = {block(seals)}
CHART_SPEC = json.loads(r'''{block(spec)}''')
LINKS = {json.dumps(links, sort_keys=True, ensure_ascii=False)}"""
    script = '''"""Rebuild with the same endpoint-graphics installation and fonts."""
import argparse, json, os, subprocess, sys, tempfile
from pathlib import Path
%s

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument("--toolbox", type=Path)
cli.add_argument("--inbox", "--input", type=Path, default=Path("/input"))
cli.add_argument("--stage", "--work", type=Path, default=Path("/app/work"))
cli.add_argument("--publish", "--output", type=Path, default=Path("/app/output"))
args = cli.parse_args()
here = Path(__file__).resolve().parent
roots = [args.toolbox, os.getenv("ENDPOINT_GRAPHICS_HOME"), "/skills/weekly-skill", Path.cwd(), here]
home = next((Path(p).resolve() for p in roots if p and (Path(p)/"figure.py").is_file()), None)
if home is None:
    cli.error("Specify the endpoint-graphics directory with --toolbox")
sys.path.insert(0, str(home))
from _record import hashes, resolve_roots
from _delivery import redraw_options
try:
    source, stage, out = resolve_roots(args)
    if hashes(source) != EXPECTED_SOURCES:
        cli.error("Original input hashes differ")
    stage.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        plan = Path(tmp)/"chart_spec.json"
        plan.write_bytes(json.dumps(CHART_SPEC, ensure_ascii=False).encode())
        cmd = [sys.executable, "-B", home/"figure.py", "build", "--spec", plan,
               "--inbox", source, "--stage", stage, "--publish", out]
        cmd += redraw_options(LINKS, CHART_SPEC, here/%r, Path(tmp))
        sys.exit(subprocess.run(cmd).returncode)
except (OSError, ValueError, KeyError, TypeError) as error:
    cli.error(str(error))
'''
    code = script % (header, up+"result.json")
    if len(code.encode()) <= 3072 and len(code.splitlines()) <= 50:
        return code
    checksum = digest(encoded([seals, spec, links]))
    header = f"""import hashlib
manifest = json.loads((Path(__file__).resolve().parent/{up+names['index']!r}).read_bytes())
EXPECTED_SOURCES = manifest["source_hashes"]
CHART_SPEC = manifest["spec"]
LINKS = manifest["links"]
locked = json.dumps([EXPECTED_SOURCES, CHART_SPEC, LINKS], sort_keys=True, ensure_ascii=False, indent=2)
if hashlib.sha256((locked+"\\n").encode()).hexdigest() != "{checksum}":
    sys.exit("Redraw metadata changed")"""
    return script % (header, up+"result.json")

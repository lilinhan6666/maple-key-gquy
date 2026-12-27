import sys; sys.dont_write_bytecode = True

"""Map declared delivery routes and make a portable, input-locked redraw."""
import json
from pathlib import Path

from _m3 import parse, safe_name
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
        texts[names["reproduce_py"]] = recipe(case["_spec"], seals, links)
    return {k: v.encode() for k, v in texts.items()}


def recipe(spec, seals, links):
    # Plain source snapshots let the script run outside the original installation.
    modules = ("_record.py", "_scratch.py", "_m3.py", "_chart.py", "_data.py", "_delivery.py",
               "figure.py", "audit_figure.py")
    sources = {name: Path(__file__).with_name(name).read_text(encoding="utf-8") for name in modules}
    payload = json.dumps([spec, seals, links, sources], sort_keys=True, ensure_ascii=False, allow_nan=False)
    return """import sys; sys.dont_write_bytecode = True
import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

spec, expected, links, sources = json.loads(""" + repr(payload) + """)
cli = argparse.ArgumentParser(description="Rebuild a sealed figure with its original Python sources.")
cli.add_argument("--inbox", "--input", type=Path, default=Path("/input"))
cli.add_argument("--stage", "--work", type=Path, default=Path("/app/work"))
cli.add_argument("--publish", "--output", type=Path, default=Path("/app/output"))
cli.add_argument("--toolbox", type=Path, help="use an identical installed copy")
args = cli.parse_args()
root, stage, out = (p.resolve() for p in (args.inbox, args.stage, args.publish))
if len({root, stage, out}) != 3 or any({root, stage, out}.intersection(p.parents) for p in (root, stage, out)):
    cli.error("Choose disjoint roots")
actual = {}
for path in root.rglob("*"):
    if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 1024:
        cli.error("Linked source")
    if path.is_file():
        actual[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
if actual != expected:
    cli.error("Original input hashes differ")
stage.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=stage) as location:
    folder = Path(location)
    toolbox = args.toolbox or folder
    for name, source in sources.items():
        if args.toolbox is None:
            (folder/name).write_bytes(source.encode())
        elif (toolbox/name).read_text(encoding="utf-8") != source:
            cli.error("The installed toolbox differs from this release")
    plan = folder/"chart_spec.json"
    plan.write_bytes(json.dumps(spec, ensure_ascii=False).encode())
    command = [sys.executable, "-B", toolbox/"figure.py", "build", "--inbox", root,
               "--stage", stage, "--publish", out, "--spec", plan]
    for key, value in links.items():
        if key not in spec.get("figure_links", {}) and key != value and key != "reproduce.py":
            command.extend(["--link", key+"="+value])
    receipt = Path(__file__).with_name("result.json")
    if receipt.is_file():
        previous = json.loads(receipt.read_bytes())
        mapped = previous["output_contract_check"]["mapped_fields"]
        if mapped:
            values = {key: previous[key] for key in mapped}
            data = (json.dumps(values, sort_keys=True, ensure_ascii=False, indent=2)+"\\n").encode()
            if hashlib.sha256(data).hexdigest() != previous["change_record"]["values_sha256"]:
                cli.error("Reviewed values changed")
            (folder/"review.json").write_bytes(data)
            command.extend(["--finalize-values", folder/"review.json"])
    sys.exit(subprocess.run(command).returncode)
"""

import sys; sys.dont_write_bytecode = True
import runpy as _loader
from pathlib import Path as _SourcePath
Scratch = _loader.run_path(str(_SourcePath(__file__).with_name("_scratch.py")))["Scratch"]

import argparse
import hashlib
import math
from functools import lru_cache
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path


@lru_cache(maxsize=512)
def t975(df):
    """Invert the two-sided Student tail I_{df/(df+t²)}(df/2, 1/2)."""
    ensure(type(df) is int and df > 0, "Student-t requires positive degrees of freedom")
    a, b = df/2, 0.5
    norm = math.lgamma(a+b) - math.lgamma(a) - math.lgamma(b)

    def tail(t):
        # Lentz continued fraction, evaluated on the small-tail branch.
        x = df/(df+t*t)
        c, d = 1.0, 1/(1-(a+b)*x/(a+1))
        fraction = d
        for i in range(1, 512):
            k = a+2*i
            for v in (i*(b-i)*x/((k-1)*k), -(a+i)*(a+b+i)*x/(k*(k+1))):
                d = 1/((1+v*d) or 1e-300)
                c = (1+v/c) or 1e-300
                change = d*c
                fraction *= change
            if abs(change-1) < 2e-14:
                return math.exp(norm + a*math.log(x) + b*math.log1p(-x))*fraction/a
        raise ValueError("Student-t tail failed to converge")

    low, high = 1.95, 13.0
    for _ in range(55):
        mid = (low+high)/2
        if tail(mid) > 0.05:
            low = mid
        else:
            high = mid
    return (low+high)/2


def read_text_input(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def ensure(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    result = dict(pairs)
    ensure(len(result) == len(pairs), "Repeated JSON name")
    return result


def invalid(token):
    raise ValueError("Nonfinite JSON value")


def read(file):
    ensure(file.is_file() and not file.is_symlink(), f"Expected a regular file for {file.name}")
    return json.loads(read_text_input(file), object_pairs_hook=unique, parse_constant=invalid)


def save(file, data):
    if not isinstance(data, (str, bytes)):
        data = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True) + "\n"
    file.parent.mkdir(exist_ok=True, parents=True)
    handle = tempfile.NamedTemporaryFile(delete=False, dir=file.parent)
    swap = Path(handle.name)
    try:
        with handle:
            handle.write(data.encode("utf-8") if isinstance(data, str) else data)
        os.replace(swap, file)
    finally:
        swap.unlink(missing_ok=True)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def hashes(root):
    result, stack = {}, [root]
    while stack:
        path = stack.pop()
        info = path.lstat()
        ensure(not (path.is_symlink() or getattr(info, "st_file_attributes", 0) & 1024),
               "Unsupported link in case files")
        if stat.S_ISDIR(info.st_mode):
            stack.extend(path.iterdir())
        else:
            ensure(stat.S_ISREG(info.st_mode), "Unsupported special file")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(262144), b""):
                    digest.update(chunk)
            result[path.relative_to(root).as_posix()] = digest.hexdigest()
    return dict(sorted(result.items()))


def attachment(root, seals, name):
    ensure(name in seals and not re.search(r"[\\:\x00-\x1f]", name), "Unknown attachment")
    return root / name


def keys(spec):
    if isinstance(spec, dict) and set(spec) in ({"fields"}, {"required_fields"}):
        inside = next(iter(spec.values()))
        if isinstance(inside, (dict, list)):
            spec = inside
    if isinstance(spec, list):
        names = [f["name"] if isinstance(f, dict) else f for f in spec]
    elif isinstance(spec, dict):
        if isinstance(spec.get("properties"), dict) or isinstance(spec.get("required"), list):
            props, required = spec.get("properties", {}), spec.get("required", [])
            ensure(spec.get("type", "object") == "object" and isinstance(props, dict)
                   and isinstance(required, list) and len(required) == len(set(required)), "Invalid result schema")
            names = list(props) + [key for key in required if key not in props]
        else:
            names = list(spec)
    else:
        raise ValueError("Expected a result field list or map")
    ensure(all(isinstance(k, str) and k.strip() for k in names) and len(set(names)) == len(names),
           "Invalid contract names")
    return names


def lookup(route, facts):
    if isinstance(route, list) and route:
        return [lookup(child, facts) for child in route]
    if isinstance(route, dict) and route:
        return {k: lookup(child, facts) for k, child in route.items()}
    ensure(isinstance(route, str) and route, "Supply an evidence selector")
    if route.startswith("/"):
        ensure(not re.search(r"~(?!0|1)", route), "Invalid JSON pointer")
        parts = [k.replace("~1", "/").replace("~0", "~") for k in route[1:].split("/")]
    else:
        parts = route.split(".")
    for key in parts:
        if isinstance(facts, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
            facts = facts[int(key)]
        else:
            ensure(isinstance(facts, dict) and key in facts, "Unresolved evidence selector " + route)
            facts = facts[key]
    return facts


def confirm_delivery(folder, names, case, record):
    """Read every required candidate from disk before committing the result last."""
    required = set(keys(case["output_contract"]))
    present = bool(names) and all((folder/name).is_file() and not (folder/name).is_symlink()
                                  and (folder/name).stat().st_size > 0 for name in names)
    bound = required <= record.keys() and all(record[k] is not None for k in required)
    record["all_present"] = present and bound
    ensure(record["all_present"], "Incomplete contract or missing delivery artifact")


def bind(case, facts, additions=None, status="completed"):
    result = {"case_id": case["case_id"], "status": status}
    result.update(all_present=False, provenance=facts["index"],
                  uncertainty='N counts observations. Interval estimates assume independent rows within each plotted group.')
    fields = keys(case["output_contract"])
    links = case.get("figure_links", {}).copy()
    ensure(isinstance(links, dict), "Expected an object for figure_links")
    for item in additions or []:
        key, sep, selector = item.partition("=")
        ensure(sep and key not in links, "Declare each binding only once")
        links[key] = selector
    ensure(links.keys() <= set(fields)-result.keys(), "Unrequested or reserved field in figure_links")
    for key in fields:
        if key not in result:
            result[key] = lookup(links.setdefault(key, "reproduce_py" if key == "reproduce.py" else key), facts)
    return result, links


def caption_text(case, summary):
    """Bilingual copy template. Each caller supplies its own independently computed summary."""
    if "panels" in summary:
        return "\n".join(f"{chr(65+i)}. " + caption_text(spec, part)
                          for i, (spec, part) in enumerate(zip(case["panels"], summary["panels"])))
    kind = summary["kind"]
    descriptions = {
        "bar": ("Bars show arithmetic means.", "柱高表示各组算术均值。"),
        "line": ("Lines connect arithmetic means in ascending x order.", "折线按横轴数值递增连接各水平的算术均值。"),
        "scatter": ("Each point represents one observation.", "每个点代表一条观测记录。"),
        "strip": ("Points show observations. Horizontal offsets separate ties.", "各点代表原始观测，水平错位用于区分重合值。"),
        "box": ("Boxes span Q1 to Q3 with median lines. Whiskers end at the most extreme observations within "
                "1.5 IQR of the box. Points beyond are outliers.", "箱体表示四分位距，箱内线为中位数。须止于箱外 1.5 倍四分位距内的最远观测，须外为异常值。"),
        "hist": ("Equal-width bins show observation counts. Only the final bin includes its right edge.",
                 "等宽分箱显示观测频数，仅最后一箱包含右端点。"),
        "heatmap": ("Cell values show arithmetic means.", "格内数值表示算术均值。")}
    uncertainty = {
        "none": ("No error bars.", "本图不显示误差棒。"),
        "sd": ("Error bars show ±1 sample standard deviation (SD).", "误差棒表示均值上下一个样本标准差（SD）。"),
        "sem": ("Error bars show ±1 standard error of the mean (SEM).", "误差棒表示均值上下一个均值标准误（SEM）。"),
        "ci95": ("Error bars show approximate 95% confidence intervals (mean ± 1.96 SEM).",
                 "误差棒表示近似 95% 置信区间（均值 ± 1.96 SEM）。"),
        "ci95_t": ("Error bars show Student-t 95% confidence intervals (mean ± t × SEM, df = n − 1).",
                   "误差棒表示 Student-t 95% 置信区间（均值 ± t × SEM，自由度为 n − 1）。")}
    en, zh = descriptions[kind]
    if kind == "line" and summary["x_type"] == "category":
        en, zh = "Lines follow the specified category order.", "折线按指定分类顺序连接各水平的算术均值。"
    if kind == "box" and case.get("show_points"):
        en, zh = en+" All observations are overlaid.", zh+"箱线上叠加了原始观测点。"
    err, err_zh = uncertainty[summary["error"]]
    if "y_err" in case:
        err = f"Error bars use supplied half-widths from {case['y_err']}. N counts estimates."
        err_zh = f"误差棒采用 {case['y_err']} 列所给半宽，N 为汇总记录数。"
    n = summary["n"]
    lines = [case["title"], f"{case['y_label']} by {case['x_label']}. N = {n} observations.", en, err]
    chinese = [f"横轴为 {case['x_label']}，纵轴为 {case['y_label']}。共纳入 N = {n} 条观测记录。", zh + err_zh]
    if kind not in ("scatter", "strip"):
        lines.append("Sample sizes by plotted value")
        for p in summary["points"]:
            lines.append((p["group"]+" / " if p["group"] else "") + p["x"] + f" (n = {p['n']})")
        chinese.append("各绘图位置的样本量 n 见上表。")
    if summary["groups"] != [""]:
        totals = {g: 0 for g in summary["groups"]}
        for p in summary["points"]:
            totals[p["group"]] += p["n"]
        counts = ", ".join(f"{g} n = {v}" for g, v in totals.items())
        lines.append("By group — " + counts)
        chinese.append("各组样本量为 " + counts + "。")
    raw, removed = summary["raw_rows"], summary["filtered_out"]
    zeros, gaps = summary["measured_zero_count"], len(summary["gaps"])
    excluded = summary["excluded"]
    reasons = ", ".join(sorted({repr(item["token"]) for item in excluded}))
    criteria = json.dumps(summary["filter"], sort_keys=True, ensure_ascii=False) if summary["filter"] else ""
    lines.append(f"Raw rows = {raw}. Filtered out = {removed}. " + (f"Filter {criteria}. " if criteria else "")
                 + f"Excluded = {len(excluded)}" + (f" (sampled_missing: {reasons})" if reasons else "") + ".")
    chinese.append(f"原始行数 {raw}，筛除 {removed} 行" + (f"（条件 {criteria}）" if criteria else "")
                   + f"，排除 {len(excluded)} 条" + (f"（采样缺失标记 {reasons}）" if reasons else "") + "。")
    if "y_cols" in case:
        lines.append("N counts valid measurement cells across the selected columns.")
        chinese.append("宽表展开后，N 按所选列的有效观测单元格计数。")
    lines.append(f"Measured zeros retained = {zeros}. Gap positions = {gaps}.")
    chinese.append(f"保留实测零值 {zeros} 条，断线位置 {gaps} 处。")
    lines.append("Group mean differences alone do not establish statistical significance.")
    chinese.append("组间均值差异本身不代表统计学显著性。")
    return "\n".join(lines + [""] + chinese) + "\n"


PLOT_KEYS = set(("source table x y group kind error title x_label y_label figure_links dpi missing_policy "
                 "missing_tokens gap_policy filter where y_cols x_order group_order show_points bins xscale "
                 "yscale y_err hlines vlines panels expectations").split())


def embedded(case):
    return "panels" in case or ({"source", "kind", "title", "x_label", "y_label"} <= case.keys()
                               and ("y" in case or "y_cols" in case or case["kind"] == "hist")
                               and ("x" in case or case["kind"] == "hist"))


def panel(spec):
    spec = spec.copy()
    spec.setdefault("error", "none")
    if spec.get("kind") == "hist":
        spec.setdefault("y", spec.get("x"))
    if "y_cols" in spec:
        spec.pop("y", None)
    for key in ("hlines", "vlines"):
        if key not in spec:
            continue
        ensure(isinstance(spec[key], list), "Reference lines must be a list")
        lines = []
        for item in spec[key]:
            obj = item if type(item) is dict else {"value": item}
            value = obj.get("value", obj.get("y" if key == "hlines" else "x"))
            text = obj.get("label", "")
            ensure(type(value) in (str, float, int) and type(text) is str and len(text) <= 60
                   and (not text or text.isprintable()), "Invalid threshold or label")
            if key == "hlines":
                value = float(value)
                ensure(math.isfinite(value), "Invalid threshold")
            lines.append(dict(value=value, label=text))
        spec[key] = lines
    return spec


def resolve_case(original, plan=None):
    """Keep the brief authoritative. Only chart options can come from a workspace."""
    from _m3 import native
    ensure(type(original["case_id"]) in (str, int), "Expected an integer or text case identifier")
    inline = {k: v for k, v in original.items() if k in PLOT_KEYS}
    spec = {}
    if not embedded(original) and plan is not None:
        ensure(type(plan) is dict and plan.keys() <= PLOT_KEYS | {"case_id", "output_contract"},
               "Unexpected field in chart specification")
        spec = {k: v for k, v in plan.items() if k in PLOT_KEYS}
        if "expectations" in inline and "expectations" in spec:
            inline["expectations"] = {**spec["expectations"], **inline["expectations"]}
    spec.update(inline)
    if "panels" in spec:
        children = spec["panels"]
        ensure(type(children) is list and 2 <= len(children) <= 4, "Supply two to four panels")
        common = {k: v for k, v in spec.items() if k not in ("panels", "expectations", "figure_links")}
        normalized = []
        for child in children:
            ensure(type(child) is dict and child.keys() <= PLOT_KEYS-{"panels", "dpi", "figure_links"},
                   "Invalid panel options")
            merged = {**common, **child}
            if "y" in child and "y_cols" not in child:
                merged.pop("y_cols", None)
            if "source" in child and child["source"] != common.get("source") and "table" not in child:
                merged.pop("table", None)
            normalized.append(panel(merged))
        settings = dict(spec, panels=normalized)
    else:
        settings = panel(spec)
    return native({**original, **settings, "_spec": spec, "_contract": original["output_contract"]})


def load_case(root, work, spec=None, sealed=None):
    original = read(root/"case.json")
    plan = sealed
    if not embedded(original):
        if spec is None and work is not None and (work/"chart_spec.json").is_file():
            spec = work/"chart_spec.json"
        if spec is not None:
            from _m3 import safe_path
            plan = read(safe_path(spec))
    return resolve_case(original, plan)


def spec_hash(spec):
    return sha(json.dumps(spec, sort_keys=True, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode())


def paths(parser):
    parser.add_argument("--inbox", "--input", type=Path, default=Path("/input"), help="original evidence directory")
    parser.add_argument("--stage", "--work", type=Path, default=None, help="working directory (default /app/work)")
    parser.add_argument("--publish", "--output", type=Path, default=Path("/app/output"), help="publication directory")
    parser.add_argument("--spec", "--plan", type=Path, help="workspace chart specification JSON")


def begin(args):
    roots = [p.resolve() for p in (args.inbox, args.stage or Path("/app/work"), args.publish)]
    ensure(len(set(roots)) == 3 and not any(set(roots) & set(p.parents) for p in roots),
           "Choose disjoint case, work and delivery directories")
    root, work, dest = roots
    seals = hashes(root)
    case = load_case(root, work, args.spec)
    dest.mkdir(exist_ok=True, parents=True)
    work.mkdir(exist_ok=True, parents=True)
    prior = {}
    if (dest/"result.json").exists():
        prior = read(dest/"result.json")
        ensure(prior.get("case_id") == case["case_id"], "Choose an output directory for this case")
    partial = {"case_id": case["case_id"], "status": "partial", "all_present": False,
               "provenance": "case.json", "uncertainty": "Evidence verification pending."}
    preserve = False
    if prior.get("status") == "completed":
        check = Path(__file__).with_name("audit_figure.py")
        command = [sys.executable, "-B", check, "--inbox", root, "--publish", dest]
        preserve = subprocess.run(command, capture_output=True).returncode == 0
    if not preserve:
        for key in keys(case["output_contract"]):
            partial.setdefault(key, None)
        save(dest/"result.json", partial)
    if "task.md" in seals:
        read_text_input(root/"task.md")
    else:
        print("Advisory: task.md absent. Check the measurement definitions.", file=sys.stderr)
    if "environment/resources.yaml" in seals:
        read_text_input(root/"environment/resources.yaml")
    return root, work, dest, case, seals


def install(candidate, dest):
    """Preserve a byte copy of every overwritten file until result.json commits."""
    incoming = hashes(candidate)
    previous = hashes(dest)
    ensure(set(previous) <= set(incoming), "Use a clean destination without unrelated or stale files")
    with Scratch(dir=candidate.parent) as tmp:
        backup = Path(tmp)
        touched = []
        try:
            for name in sorted(incoming, key=lambda key: key == "result.json"):
                target = dest/name
                ensure(dest in target.resolve().parents, "Delivery path leaves the output directory")
                if name in previous:
                    save(backup/name, target.read_bytes())
                touched.append(name)
                save(target, (candidate/name).read_bytes())
                if target.suffix == ".sh":
                    target.chmod(0o755)
            ensure(hashes(dest) == incoming, "Publication read-back differs from the verified candidate")
        except (OSError, ValueError):
            for name in reversed(touched):
                if name in previous:
                    save(dest/name, (backup/name).read_bytes())
                else:
                    (dest/name).unlink(missing_ok=True)
            raise


if __name__ == "__main__":
    argparse.ArgumentParser(description="Input fingerprints, output contracts and safe figure delivery.").print_help()

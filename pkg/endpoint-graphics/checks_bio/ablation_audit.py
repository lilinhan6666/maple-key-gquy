import sys; sys.dont_write_bytecode = True

"""Offline comparison on fixed, entirely synthetic endpoint measurements."""
import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _scratch import Scratch
import audit_figure as audit

CURVE = dict(source="curve.csv", x="visit", y="response", group="arm", kind="line", error="none",
             x_label="Visit", y_label="Serum marker (mg/L)", title="Serum marker by visit",
             missing_policy="exclude", expectations=dict(expected_source="curve.csv",
             expected_columns=["visit", "response", "arm"], expected_groups=["A"], exact_valid_n=4,
             preserve_measured_zero=True, require_gap_breaks=True, expected_error="none"))
ARMS = dict(source="arms.csv", x="arm", y="response", kind="bar", error="sd",
            x_label="Arm", y_label="Serum marker (mg/L)", title="Endpoint by treatment",
            missing_policy="exclude", expectations=dict(require_zero_baseline=True, min_valid_n=9))


def verify(ok, message):
    if not ok:
        raise AssertionError(message)


def load(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_bytes((json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode())


def inventory(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def prepare(base, contract=None):
    src = base/"input"
    src.mkdir()
    save(src/"case.json", {"case_id": "SYN-47", "output_contract": contract or {}})
    (src/"00_plate.csv").write_bytes(b"plate,blank\n42,1\n43,2\n")
    (src/"curve.csv").write_bytes(b"visit,response,arm\n1,0,A\n2,5,A\n3,ND,A\n4,7,A\n5,6,A\n")
    (src/"arms.csv").write_bytes(b"arm,response\nA,72.4\nA,74\nA,75\nA,78.2\n"
                                  b"B,80\nB,81\nB,82\nB,83\nB,85.5\nB,ND\n")
    (src/"assay.tsv").write_bytes(("# synthetic\ndate\tfast\tslow\tqc\n2024-4-1\t1\t4\tpass\n"
        "2024-4-2\t2\t3\tpass\n2024-4-3\tND\t2\tpass\n2024-4-4\t4\t1\tpass\n2024-4-5\t9\t8\tfail\n").encode())
    (src/"trial.csv").write_bytes(("# synthetic study\nvisit;arm;result;sem\n" +
        "".join(f"{v};{arm};{v+i+1};0.25\n" for v in range(1, 5) for i, arm in enumerate("ABC"))).encode())
    (src/"stages.csv").write_bytes(("# synthetic\nphase,arm,result\n" +
        "".join(f"{phase},干预组{i},{i+rep+v}\n" for v, phase in enumerate(("Final", "Baseline"))
                for i in range(1, 11) for rep in range(3))).encode("gb18030"))
    db = sqlite3.connect(src/"laboratory.db")
    try:
        db.executescript("CREATE TABLE run1(code TEXT, signal REAL); CREATE TABLE run2(code TEXT, signal REAL);"
                         "INSERT INTO run1 VALUES('001',0); INSERT INTO run2 VALUES('002',12);")
    finally:
        db.close()
    return src


def cli(src, script, *args, ok=True):
    env = dict(os.environ, TMP=str(src.parent), TEMP=str(src.parent), TMPDIR=str(src.parent))
    run = subprocess.run([sys.executable, "-B", ROOT/script, *args, "--input", src], cwd=ROOT, env=env,
                         capture_output=True, timeout=60)
    verify(run.returncode == (0 if ok else 2) and b"Traceback" not in run.stderr,
           (script, args, run.returncode, run.stdout[-800:], run.stderr[-1200:]))
    verify(len(run.stdout.splitlines()) <= 35, "Verbose command output")
    return (run.stdout + run.stderr).decode("utf-8", "replace")


def build(src, name, spec, action="build", option="--spec", ok=True):
    work, out = src.parent/("work-"+name), src.parent/name
    work.mkdir(exist_ok=True)
    save(work/"chart_spec.json", spec)
    args = [option, work/"chart_spec.json"] if option else []
    cli(src, "figure.py", action, "--work", work, "--output", out, *args, ok=ok)
    return out


def summary(out):
    return load(out/"plot.json")["summary"]


def series(out):
    tree = ET.fromstring((out/"figure.svg").read_bytes())
    path = tree.find(".//*[@id='series-1']")
    marks = [node for node in tree.iter() if node.get("id", "").startswith("datum-")]
    return "".join(re.findall("[ML]", path.attrib["d"])), len(marks)


def redraw(src, out):
    fresh, work = src.parent/"fresh", src.parent/"blank"
    fresh.mkdir()
    work.mkdir()
    cli(src, out/"reproduce.py", "--stage", work, "--publish", fresh)
    cli(src, "audit_figure.py", "--output", fresh)
    old, new = inventory(out), inventory(fresh)
    verify(old == new, ("Redraw differs", sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))))
    return fresh


def forge(out, fault, pdf=None):
    """Change actual marks, refresh both manifest and receipt, then test the hash-only baseline."""
    target = out/("figure.pdf" if fault == "pdf" else "figure.svg")
    index, receipt = out/"plot.json", out/"result.json"
    if fault == "pdf":
        replacement = pdf
    else:
        tree = ET.fromstring(target.read_bytes())
        node = tree.find(".//*[@id='datum-1']")
        if fault == "bridge":
            path = tree.find(".//*[@id='series-1']")
            path.set("d", "M" + path.get("d")[1:].replace("M", "L", 1))
        elif fault == "point":
            mark = node.find("*[@class='symbol']")
            mark.set("transform", re.sub(r"(?<=\()[\d.]+", lambda m: str(float(m[0])+9), mark.get("transform"), count=1))
        else:
            mark = node.find(f"*[@class='{fault}']")
            attr = "height" if fault == "bar" else "y2"
            mark.set(attr, str(float(mark.get(attr))-11))
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        replacement = ET.tostring(tree, encoding="utf-8", xml_declaration=True) + b"\n"
    verify(replacement and replacement != target.read_bytes(), "Ineffective injection")
    target.write_bytes(replacement)
    manifest = load(index)
    manifest[target.suffix[1:]+"_sha256"] = hashlib.sha256(replacement).hexdigest()
    save(index, manifest)
    result = load(receipt)
    hashes = inventory(out)
    for item in result["artifacts"]:
        name = item["path"]
        item.update(sha256=hashes[name], bytes=(out/name).stat().st_size)
    save(receipt, result)
    verify(all(item["sha256"] == hashes[item["path"]] for item in load(receipt)["artifacts"])
           and all(hashes["figure."+ext] == load(index)[ext+"_sha256"] for ext in ("svg", "png", "pdf")),
           "Hash-only control rejected a resealed artifact")


def reject_faults(src, curve, bars):
    expected = {"bridge": "gap", "point": "position", "bar": "height", "error": "y2", "pdf": "vector data"}
    for fault, reason in expected.items():
        out = curve if fault in ("bridge", "point") else bars
        original = {p: p.read_bytes() for p in (out/"figure.svg", out/"figure.pdf", out/"plot.json", out/"result.json")}
        try:
            forge(out, fault, (curve/"figure.pdf").read_bytes())
            if fault == "bridge":
                verify(series(out) == ("MLLL", 4), "Bridge control failed")
            message = cli(src, "audit_figure.py", "--output", out, ok=False)
            verify(reason in message.lower(), ("Stopped before content audit", fault, message))
        finally:
            for path, data in original.items():
                path.write_bytes(data)
    result = load(bars/"result.json")
    verify(result["N"] == 9 and result["contract_valid"], "Missing valid N before field injection")
    del result["N"]
    save(bars/"result.json", result)
    verify("N" in cli(src, "audit_figure.py", "--output", bars, ok=False), "Missing N went unnoticed")
    return len(expected)


def reject_expectations(src, curve):
    """Vary only the independent task constraints while keeping the chart and measurements fixed."""
    from _chart import draw
    sql = dict(ARMS, source="laboratory.db", table="run1", x="code", y="signal", error="none", expectations={})
    wrong_rules = {"expected_table": "run2", "expected_source": "00_plate.csv",
                   "expected_columns": ["visit", "blank", "arm"], "expected_groups": ["B"],
                   "require_gap_breaks": True}
    for key, wrong in wrong_rules.items():
        plan = sql if key == "expected_table" else dict(CURVE, expectations={})
        if key == "require_gap_breaks":
            plan["gap_policy"] = "connect"
        actual = audit.reconstruct(plan, src/plan["source"])
        svg = draw(plan, actual) if key in ("expected_table", "require_gap_breaks") else (curve/"figure.svg").read_bytes()
        audit.inspect_svg(svg, plan, actual)
        try:
            audit.inspect_svg(svg, dict(plan, expectations={key: wrong}), actual)
        except ValueError:
            continue
        raise AssertionError("Unenforced task constraint " + key)
    return len(wrong_rules)


def comparison(src):
    candidates = sorted([*src.glob("*.csv"), *src.glob("*.tsv")])
    with candidates[0].open(encoding="utf-8") as table:
        blind = candidates[0].name + "/" + next(csv.reader(table))[0]
    with (src/"curve.csv").open(encoding="utf-8") as table:
        visits = [r["response"] for r in csv.DictReader(table)]
    observed = [float(v) for v in visits if v != "ND"]
    with (src/"arms.csv").open(encoding="utf-8") as table:
        records = list(csv.DictReader(table))
    zero_fill = {g: statistics.fmean(float(r["response"].replace("ND", "0"))
                 for r in records if r["arm"] == g) for g in "AB"}
    bridge = "M" + "L" * (len(observed)-1)
    before = inventory(src)
    zero_count = [float(v.replace("ND", "0")) for v in visits].count(0)
    verify((blind, observed, zero_count) == ("00_plate.csv/plate", [0, 5, 7, 6], 2), "Invalid baseline")
    sizes = {arm: sum(r["arm"] == arm for r in records) for arm in "AB"}
    work = src.parent/"work-curve"
    info = cli(src, "figure.py", "inspect", "--work", work, "--output", src.parent/"curve")
    verify("ambig" in info.lower(), "No intake ambiguity warning")
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(build, src, key, plan) for key, plan in
                (("curve", CURVE), ("bars", ARMS), ("comparison", COMPARISON), ("distributions", DISTRIBUTIONS))]
        curve, bars, comparison, distributions = [job.result() for job in jobs]
    commands, count = series(curve)
    line = summary(curve)
    verify((bridge, commands, count, line["measured_zero_count"], len(line["gaps"])) == ("MLLL", "MLML", 4, 1, 1),
           "Invalid gap geometry or zero retention")
    verify(line["n"] == 4 and len(line["excluded"]) == 1 and line["excluded"][0]["token"] == "ND" and
           [p["y"] for p in line["points"]] == observed, "Incorrect valid marker population")
    verify(load(curve/"plot.json")["spec"]["source"] == CURVE["source"] and
           load(curve/"plot.json")["spec"]["y"] == CURVE["y"], "Explicit measurement selection lost")
    a, b = summary(bars)["points"]
    verify((sizes, round(zero_fill["A"], 2), round(zero_fill["B"], 2)) == ({"A": 4, "B": 6}, 74.9, 68.58),
           "Wrong arm controls")
    bad, good = zero_fill["B"]-zero_fill["A"], b["y"]-a["y"]
    verify((a["n"], b["n"], round(a["y"], 2), round(b["y"], 2), round(bad, 2), round(good, 2)) ==
           (4, 5, 74.90, 82.30, -6.32, 7.40), "Endpoint reversal control failed")
    panel_kinds = [p["kind"] for out in (comparison, distributions) for p in summary(out)["panels"]]
    verify(panel_kinds == ["bar", "line", "scatter", "line", "box", "strip", "hist", "heatmap"], panel_kinds)
    rules = reject_expectations(src, curve)
    faults = reject_faults(src, curve, bars)
    redraw(src, curve)
    verify(inventory(src) == before, "Input changed")
    print("Check                         | Baseline OFF                 | Endpoint Graphics ON")
    print(f"Measurement                   | {blind:28} | {CURVE['source']}/{CURVE['y']}")
    print(f"Missing visit                 | {bridge}, {bridge.count('L')} segments             | {commands}, {commands.count('L')} segments, {count} marks")
    print(f"Measured zeros / ND excluded  | {zero_count} / 0                        | {line['measured_zero_count']} / {len(line['excluded'])}")
    print(f"Arm A, mean                   | n={sizes['A']}, {zero_fill['A']:.2f}                   | n={a['n']}, {a['y']:.2f}")
    print(f"Arm B, mean                   | n={sizes['B']}, {zero_fill['B']:.2f}                   | n={b['n']}, {b['y']:.2f} (1 ND excluded)")
    print(f"Difference B - A              | {bad:+.2f}                        | {good:+.2f}")
    print(f"Bridge/point/base/error/PDF   | 0/{faults} caught (resealed)        | {faults}/{faults} caught")
    print(f"Source/table/column/group/gap | 0/{rules} caught                   | {rules}/{rules} caught")
    print("Missing required N            | unchecked                    | rejected")
    print(f"Panels / chart types          | unchecked                    | 2 figures / {len(set(panel_kinds))} types audited")
    print("Blank-directory redraw        | unavailable                  | 100% byte match, audit passed")
    print("Manual review: collection and entry errors, repeated measures and independence,")
    print("external significance claims without original test data.")


COMPARISON = dict(source="trial.csv", x="visit", y="result", error="none", x_label="Visit",
    y_label="Serum (mg/L)", panels=[
        dict(kind="bar", group="arm", title="Response by arm", y_err="sem"),
        dict(kind="line", title="Serial samples", source="assay.tsv", x="date", y_cols=["fast", "slow"],
             missing_policy="exclude", where={"qc": {"ne": "fail"}}),
        dict(kind="scatter", title="Individual response", yscale="log", hlines=[{"value": 4, "label": "Cutoff"}]),
        dict(kind="line", source="stages.csv", x="phase", group="arm", x_order=["Baseline", "Final"],
             error="ci95_t", x_label="测量阶段", y_label="血清浓度 (mg/L)",
             title="Mean serum marker concentrations at baseline and final visit across ten treatment groups")])
DISTRIBUTIONS = dict(source="trial.csv", x="visit", y="result", error="none", x_label="Visit",
    y_label="Serum (mg/L)", panels=[
        dict(kind="box", title="Quartiles", show_points=True), dict(kind="strip", title="Measurements"),
        dict(kind="hist", title="Distribution", bins=4), dict(kind="heatmap", title="Arm by visit", group="arm")])


if __name__ == "__main__":
    argparse.ArgumentParser(description="Compare governance off and on using synthetic serum assays.").parse_args()
    start = time.monotonic()
    with Scratch(dir=ROOT) as folder:
        comparison(prepare(Path(folder), {"N": "integer", "reproduce_py": "path"}))
    print(f"ABLATION: PASS ({time.monotonic()-start:.2f}s)")

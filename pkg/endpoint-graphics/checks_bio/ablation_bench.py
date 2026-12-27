import argparse, csv, math, statistics, subprocess, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from checks_bio.guard_probes import (BAR, BIOMARKER, GAP, LINE, ROOT, Case, challenge,
                                         mutate, read, snapshot, trace, write)
except ImportError as exc:
    raise ImportError("The ablation benchmark requires the bundled checks_bio/guard_probes.py") from exc


def custom(c):
    """Render the drop-missing baseline, then a corrected custom two-panel release."""
    try:
        import matplotlib as mpl
        mpl.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ImportError("The custom figure benchmark requires Matplotlib with the Agg backend") from exc

    write(c.i / LINE["source"], GAP)
    write(c.i / BAR["source"], BIOMARKER)
    c.inspect()
    rows = list(csv.DictReader(GAP.splitlines()))
    days = [float(r["day"]) for r in rows]
    y = [float(r["value"]) if r["value"] != "ND" else math.nan for r in rows]
    with mpl.rc_context({"svg.fonttype": "none", "pdf.fonttype": 42, "path.simplify": False}):
        fig, (a, b) = plt.subplots(1, 2, figsize=(9, 4), constrained_layout=True)
        groups = list(csv.DictReader(BIOMARKER.splitlines()))
        for group, color, marker in [("A", "#0072B2", "o"), ("B", "#D55E00", "^")]:
            samples = [float(r["value"]) for r in groups if r["group"] == group and r["value"] != "ND"]
            b.scatter([group] * len(samples), samples, color=color, marker=marker)
        b.set(title="B   Serum marker (N = 9)", xlabel="Treatment", ylabel="Marker (AU)")
        b.set_xlim(-.6, 1.6)
        line, = a.plot(*zip(*[(x, v) for x, v in zip(days, y) if math.isfinite(v)]),
                       "o-", gid="ep-band-0", color="#0072B2")
        a.set(title="A   Follow-up (N = 4)", xlabel="Day", ylabel="Response (AU)")
        fig.savefig(c.w / "off.svg")
        line.set_data(days, y)
        for ext in ("svg", "pdf", "png"):
            fig.savefig(c.o / f"figure.{ext}", dpi=320)
        plt.close(fig)
    write(c.o / "caption.md",
          "A. Follow-up by day, N = 4/5, one ND gap, one measured zero. "
          "B. Serum marker (AU), N = 9/10, A n=4, B n=5, one ND excluded. "
          "Raw observations without inference.\n"
          "A. 随访 5 条，保留 4 条（含 1 个实测零），ND 处断线。"
          "B. 血清指标 10 条，排除 1 条 ND，A 组 4 条，B 组 5 条，仅展示观测值。\n")
    write(c.o / "result.json", {})
    c.audit("--check-custom")
    assert trace((c.o / "figure.svg").read_text("utf8")) == "MLML"
    return trace((c.w / "off.svg").read_text("utf8"))


def reproduce(c, target):
    script = c.o / "reproduce.py"
    size, lines = script.stat().st_size, len(script.read_bytes().splitlines())
    assert size < 3000 and lines <= 50
    assert not list(target.o.iterdir()) and not list(target.w.iterdir())
    run = subprocess.run([sys.executable, "-B", script, "--toolbox", ROOT, "--input", c.i,
                          "--work", target.w, "--output", target.o], cwd=target.root,
                         capture_output=True, timeout=180)
    assert run.returncode == 0, run.stdout + run.stderr
    target.i = c.i
    target.audit()
    files = ["figure." + ext for ext in ("svg", "pdf", "png", "caption.md", "ledger.json")]
    identical = sum((c.o / f).read_bytes() == (target.o / f).read_bytes() for f in files)
    assert identical == len(files)
    return f"{identical}/{len(files)} (100%), {lines} lines, {size} bytes"


def measure(base):
    line, bar, hand = (Case(base / d) for d in ("line", "bar", "custom"))
    off_path = custom(hand)
    write(line.i / "a_screen.csv", "day,value\n0,40\n1,42\n")
    write(line.i / LINE["source"], GAP)
    write(line.i / BAR["source"], BIOMARKER)
    write(line.i / "task.md", "Plot the daily response from followup.csv, retaining gaps and zeros.")
    write(bar.i / BAR["source"], BIOMARKER)
    first = sorted(line.i.glob("*.csv"))[0].name
    assert "AMBIGUOUS" in line.inspect()
    line.build(LINE)
    bar.build(BAR)
    trend, serum = [read(c.o / "figure.ledger.json")["panels"][0] for c in (line, bar)]
    chosen = trend["spec"]["source"]
    assert first != chosen == LINE["source"]
    yield "Table selection", first, "AMBIGUOUS + explicit " + chosen
    path = trace((line.o / "figure.svg").read_text("utf8"))
    assert (off_path, path) == ("MLLL", "MLML")
    yield "Missing visit", off_path, path

    rows = list(csv.DictReader((bar.i / BAR["source"]).read_text("utf8").splitlines()))
    a, b = [statistics.mean(0 if r["value"] == "ND" else float(r["value"])
                            for r in rows if r["group"] == g) for g in "AB"]
    heights = [rect[3] for rect in serum["bands"][0]["bars"]]
    diff = heights[1] - heights[0]
    assert [round(b - a, 2), round(diff, 2)] == [-6.32, 7.40]
    yield "Serum B - A", f"{b - a:+.2f} (ND as zero)", f"{diff:+.2f} (ND excluded)"

    off = 0
    attacks = [(line, "ep-band-0", "bridge"), (line, "ep-points-0", "point"),
               (bar, "ep-bar-0-0", "bar"), (bar, "ep-err-0", "error")]
    for c, gid, kind in attacks:
        svg = c.o / "figure.svg"
        error = "SVG path commands" if kind == "bridge" else "SVG geometry"
        off += challenge(c, svg, mutate(svg.read_text("utf8"), gid, kind), error)
    yield "Rehashed faults caught", f"{off}/{len(attacks)}", f"{len(attacks)}/{len(attacks)}"

    rules = line.w / "expectations.json"
    write(rules, {"expected_source": chosen, "exact_valid_n": 4, "require_gap_breaks": True})
    line.audit("--expectations", rules)
    off, clean = 0, snapshot(line.o)
    faults = [{"expected_source": first}, {"expected_columns": ["missing"]},
              {"exact_valid_n": 5}, {"require_gap_breaks": [99]}]
    for bad in faults:
        write(rules, bad)
        off += snapshot(line.o) != clean
        line.audit("--expectations", rules, ok=False)
    yield "Task mismatches caught", f"{off}/{len(faults)}", f"{len(faults)}/{len(faults)}"
    yield "Empty-dir redraw", "no script", reproduce(line, Case(base / "fresh"))
    yield "Custom figure audit", "no audit", "PASS (two panels)"


if __name__ == "__main__":
    argparse.ArgumentParser(description="Contrast explicit synthetic failure baselines with audited plots.").parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        print("Metric | Baseline OFF | Endpoint Graphics ON")
        for row in measure(Path(temp)):
            print(" | ".join(row))
    print("OFF uses first-file selection, deletion/imputation and checksum-only checks.")
    print("Manually review endpoint and units, independence, significance, typography and custom geometry.")

import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import hashlib
import importlib
import io
import json
import re
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
GAP = "day,value\n0,0\n1,5\n2,ND\n3,7\n4,6\n"
BIOMARKER = "group,value\nA,71.2\nA,76.1\nA,75.8\nA,76.5\nB,79.7\nB,80.1\nB,82.3\nB,84.8\nB,84.6\nB,ND\n"
LINE = dict(source="followup.csv", kind="line", x="day", y="value", error="none")
BAR = dict(source="serum.csv", kind="bar", x="group", y="value", error="sd")


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)).encode())


def snapshot(folder):
    return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class Case:
    """Exercise the public CLI parsers; do not call internal plotting or validation routines."""
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.i, self.w, self.o = (self.root / k for k in ("input", "work", "output"))
        for p in (self.i, self.w, self.o):
            p.mkdir(parents=True, exist_ok=True)

    def run(self, module, args, ok):
        args = [*args, "--input", self.i, "--work", self.w, "--output", self.o]
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            code = importlib.import_module(module).main(list(map(str, args)))
        if (code in (0, None)) != ok or "Traceback" in log.getvalue():
            raise AssertionError(f"{module} {args}: code {code}\n{log.getvalue()}")
        return log.getvalue()

    def cli(self, *args, ok=True):
        return self.run("figure", args, ok)

    def audit(self, *args, ok=True):
        return self.run("audit_figure", args, ok)

    def inspect(self):
        return self.cli("inspect")

    def build(self, plan, ok=True):
        write(self.w / "plan.json", plan)
        return self.cli("build", "--plan", self.w / "plan.json", ok=ok)


def rewrite(case, path, new_text):
    """Refresh even transitive hashes (e.g. ledger -> result -> work manifest)."""
    old = path.read_bytes()
    assert new_text.encode() != old, "fault did not change the artifact"
    write(path, new_text)
    queue = [(old, path.read_bytes())]
    if path.is_relative_to(case.i):
        inputs = {p.relative_to(case.i).as_posix(): hashlib.sha256(b).hexdigest()
                  for p, b in snapshot(case.i).items()}
        current = json.dumps(inputs, sort_keys=True).encode()
        inputs[path.relative_to(case.i).as_posix()] = hashlib.sha256(old).hexdigest()
        queue.append((json.dumps(inputs, sort_keys=True).encode(), current))
    files = [p for d in (case.w, case.o) for p in d.rglob("*") if p.suffix in (".json", ".py")]
    for before, after in queue:
        src, dst = (hashlib.sha256(x).hexdigest().encode() for x in (before, after))
        for p in files:
            data = p.read_bytes()
            if src in data:
                update = data.replace(src, dst)
                update = re.sub(rb'("bytes"\s*:\s*)' + str(len(before)).encode() + rb'\b',
                                lambda m: m[1] + str(len(after)).encode(), update)
                p.write_bytes(update)
                queue.append((data, update))


def field(svg, gid, tag="path", attr="d"):
    start = svg.index(f'id="{gid}"')
    return re.compile(fr'<{tag}\b[^>]*?\s{attr}="([^"]+)"').search(svg, start, svg.index("</g>", start))


def trace(svg_text, gid="ep-band-0"):
    return "".join(re.findall("[ML]", field(svg_text, gid)[1]))


def mutate(svg_text, gid, kind):
    m = field(svg_text, gid, "use", "x") if kind == "point" else field(svg_text, gid)
    if kind == "point":
        value = str(float(m[1]) + 7)
    elif kind == "bridge":
        assert trace(svg_text, gid) == "MLML"
        value = "M" + m[1].split("M", 1)[1].replace("M", "L")
    else:
        assert kind in ("bar", "error")
        value = re.sub(r"([ML]\s*[-+.\deE]+\s+)([-+.\deE]+)", lambda x: x[1] + str(float(x[2]) - 7),
                       m[1], count=2 if kind == "bar" else 1)
    return svg_text[:m.start(1)] + value + svg_text[m.end(1):]


def challenge(c, path, new_text, reason=None):
    before = {**snapshot(c.i), **snapshot(c.w), **snapshot(c.o)}
    try:
        rewrite(c, path, new_text)
        hashes = read(c.w / "manifest.json")["hashes"]
        mismatch = any(hashlib.sha256((c.o / rel).read_bytes()).hexdigest() != digest
                       for rel, digest in hashes.items())
        if path.is_relative_to(c.o):
            assert path.relative_to(c.o).as_posix() in hashes
        assert not mismatch, "artifact hash refresh incomplete"
        failure = c.audit(ok=False)
        if reason:
            assert re.search(reason, failure, re.I), failure
        return mismatch
    finally:
        for p, data in before.items():
            if not p.exists() or p.read_bytes() != data:
                p.write_bytes(data)


def exercise(base):
    empty = Case(base / "empty")
    empty.inspect()
    assert not list(empty.i.iterdir()) and not list(empty.o.iterdir())
    assert all((empty.w / name).is_file() for name in ("intake_digest.md", "plan.starter.json"))
    yield "read-only empty intake"

    for plan, data, edits in [(LINE, GAP, [("ep-points-0", "point"), ("ep-band-0", "bridge")]),
                              (BAR, BIOMARKER, [("ep-bar-0-0", "bar"), ("ep-err-0", "error")])]:
        c = Case(base / plan["kind"])
        source = c.i / plan["source"]
        write(source, data)
        c.build(plan)
        c.audit()
        svg = c.o / "figure.svg"
        for gid, kind in edits:
            error = "SVG path commands" if kind == "bridge" else "SVG geometry"
            challenge(c, svg, mutate(svg.read_text("utf8"), gid, kind), error)
            yield "rehashed " + kind
        if plan == LINE:
            caption = c.o / "figure.caption.md"
            challenge(c, caption, re.sub(r"\bN\s*=\s*4\b", "N = 8", caption.read_text("utf8")), "Caption mismatch")
            yield "rehashed caption N"
            challenge(c, source, GAP.replace("1,5", "1,9"), "source statistics")
            yield "rehashed source"
        c.audit()

    c = Case(base / "receipt")
    write(c.i / BAR["source"], BIOMARKER)
    write(c.i / "case.json", {"output_contract": {"clinical_review": {"type": "string", "required": True},
                                                   "N": {"type": "integer", "required": True}}})
    c.build(BAR)
    receipt, values = c.o / "result.json", c.w / "values.json"
    assert "clinical_review" in read(receipt)["output_contract_check"]["needs_agent_mapping"]
    c.audit(ok=False)
    yield "pending required business field"
    clean = snapshot(c.o)
    for key, value in (("clinical_review", 1), ("N", 3), ("hashes", {})):
        write(values, {"clinical_review": "verified", key: value})
        c.cli("finalize", "--finalize-values", values, ok=False)
        assert clean == snapshot(c.o)
        yield "atomic rejection of " + key
    write(values, {"clinical_review": "verified"})
    c.cli("finalize", "--finalize-values", values)
    c.audit()
    assert read(receipt)["clinical_review"] == "verified" and read(receipt)["N"] == 9
    yield "successful finalize"


if __name__ == "__main__":
    argparse.ArgumentParser(description="Run offline, rehashed fault injections.").parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        passed = list(exercise(Path(temp)))
    print(f"GUARD PROBES {len(passed)}/{len(passed)} passed\n" + "\n".join("PASS " + name for name in passed))

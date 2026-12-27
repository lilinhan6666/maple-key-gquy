import sys; sys.dont_write_bytecode = True

"""Exercise seven offline fault cases against a synthetic serum assay release."""
import argparse
import hashlib
import json
import os
import runpy
import subprocess
from pathlib import Path


PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))
from _scratch import Scratch

PRODUCER, AUDITOR = "proof.py", "audit_labels.py"
STEPS = [["inspect"], ["plan-ledger"], ["prompt-compile"], ["finalize", "--review", "readback.json"]]


def verify(ok, reason):
    if not ok:
        raise AssertionError(reason)


def save(path, value):
    path.write_bytes((json.dumps(value, ensure_ascii=False, indent=2)+"\n").encode())


def load(path):
    return json.loads(path.read_bytes())


def snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def study(base, inbox, work):
    inbox.mkdir()
    demo = runpy.run_path(str(PACKAGE/"dryrun/run_dryrun.py"))
    case = demo["example"]()
    case.pop("filename", None)
    case.update(allow_text_only=True, output_contract={"figure": {"type":"path","value":"figure.png"},
                                                     "labels_check":{"type":"path","value":"labels_check.json"}})
    save(inbox/"case.json", case)
    (inbox/"task.md").write_bytes(b"Correct the spelling of the serum marker without changing the plot.")
    demo["scene"]("Serum markr").save(inbox/"panel.png")
    demo["scene"]("Serum marker").save(work/"revised.png")
    case = load(inbox/"case.json")
    return case


def exercise(base, smoke=False):
    inbox, work, out = [base/name for name in ("input", "work", "output")]
    work.mkdir()
    env = dict(os.environ, PATH=str(base), TMP=str(base), TEMP=str(base), TMPDIR=str(base))

    def run(*step, ok=True):
        cmd = [sys.executable, "-B", PACKAGE/(AUDITOR if step[0] == "audit" else PRODUCER)]
        if step[0] != "audit":
            cmd.extend(step)
        cmd.extend(["--inbox", inbox, "--stage", work, "--publish", out])
        result = subprocess.run(cmd, cwd=base, env=env, capture_output=True, timeout=180)
        detail = result.stderr.decode("utf-8", errors="replace")
        verify(result.returncode == (0 if ok else 2) and "Traceback" not in detail,
               str(step) + " gave " + str(result.returncode) + " " + detail[-650:])

    inbox.mkdir()
    run("inspect")
    verify(not list(inbox.iterdir()) and not list(out.glob("*")) and list(work.glob("*_digest.md"))
           and list(work.glob("*.starter.json")), "Empty intake changed inputs or failed to describe the case")
    inbox.rmdir()
    case = study(base, inbox, work)
    if not smoke:
        spec = case["output_contract"]
        spec["reviewed_endpoint"] = {"type": "object", "required": True, "properties": {
            "name": {"type": "string"}, "revision": {"type": "integer", "minimum": 1}}}
        spec["allowed_files"] = []
        save(inbox/"case.json", case)
    before = snapshot(inbox)
    for step in STEPS[:-1]:
        run(*step)
    receipt = out/"result.json"
    # The fixture renders this literal on the edited canvas. Keep it independent of the plan.
    save(work/"readback.json", {"title": "Serum marker"})
    if smoke:
        run(*STEPS[-1])
        run("audit")
        final = load(receipt)
        verify(final["status"] == "completed" and final["contract_valid"] and final["artifacts"],
               "Incomplete synthetic release")
        verify(before == snapshot(inbox), "Source mutation")
        return
    run(*STEPS[-1], ok=False)
    state = load(receipt)
    verify(state["status"] == "partial" and not state["contract_valid"] and
           "reviewed_endpoint" in state["output_contract_check"]["needs_agent_mapping"],
           "Unmapped clinical fields passed an open contract")
    values = work/"contract_values.json"
    save(values, {"reviewed_endpoint": {"name": "Serum CRP", "revision": "invalid"}})
    prior = snapshot(out)
    run("--finalize-values", values, ok=False)
    verify(snapshot(out) == prior, "Invalid typed mapping changed the public release")
    for rev in (1, 2, 2):
        save(values, {"reviewed_endpoint": {"name": "Serum CRP", "revision": rev}})
        run("--finalize-values", values)
        final = load(receipt)
        verify(final["reviewed_endpoint"]["revision"] == rev and final["contract_valid"]
               and final["status"] == "completed" and final["output_contract_check"]["needs_agent_mapping"] == [],
               "Validated overwrite did not preserve the clinical review")
        if rev == 2 and "second" in locals():
            verify(second == snapshot(out), "Identical mapping changed the evidence")
        if rev == 2:
            second = snapshot(out)
    run("audit")
    saved = receipt.read_bytes()
    artifact = out/"labels_check.json"
    original = artifact.read_bytes()
    data = json.loads(original)
    verify(data["visual_verified"] and data["all_verified"] and data["blocking_defects"] == []
           and data["checks"][0]["actual_text_source"] == "reviewer", "Missing independent reading")
    data["verified_count"] = 1234
    altered = json.dumps(data).encode()
    verify(altered != original, "Fault injection made no change")
    artifact.write_bytes(altered)
    for item in final["artifacts"]:
        if item["path"] == artifact.relative_to(out).as_posix():
            item.update(bytes=len(altered), sha256=hashlib.sha256(altered).hexdigest())
    save(receipt, final)
    run("audit", ok=False)
    artifact.write_bytes(original)
    receipt.write_bytes(saved)
    source = inbox/"task.md"
    initial = source.read_bytes()
    source.write_bytes(initial+b"\nChanged assay population.\n")
    run("audit", ok=False)
    source.write_bytes(initial)
    run("audit")
    # A missing mapping masks the native decision until the clinical field is bound.
    (work/"readback.json").unlink()
    run("finalize", "--text-only", ok=False)
    verify(load(receipt)["status"] == "partial", "Missing mapping incorrectly passed")
    run("--finalize-values", values)
    run("audit")
    pending, detail = load(receipt), load(artifact)
    check = detail["checks"][0]
    verify(pending["status"] == "needs_review" and pending["contract_valid"] and pending["all_present"]
           and pending["uncertainty"] and pending["warnings"] and not detail["all_verified"]
           and not detail["visual_verified"] and check["actual_text"] is None
           and check["actual_text_source"] == "unobserved", "Unobserved wording was certified")
    save(receipt, dict(pending, status="completed"))
    run("audit", ok=False)
    save(receipt, pending)
    run("audit")
    verify(snapshot(inbox) == before, "Input evidence changed")


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    initial = snapshot(PACKAGE)
    with Scratch() as folder:
        exercise(Path(folder))
    verify(not Path(folder).exists() and snapshot(PACKAGE) == initial, "Unexpected probe residue")
    print("GUARD PROBES: 7/7 passed")


if __name__ == "__main__":
    main()

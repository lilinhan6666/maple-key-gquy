import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None


TOOLS = Path(__file__).resolve().parents[1]


def store(file, obj):
    file.write_bytes((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def scene(title):
    if Image is None:
        raise ValueError("Install Pillow to run the offline figure check")
    panel = Image.new("RGB", (480, 260), "white")
    draw = ImageDraw.Draw(panel)
    try:
        font = ImageFont.load_default(size=16)
    except TypeError:
        font = ImageFont.load_default()
    draw.text((20, 18), title, fill="#182938", font=font)
    draw.line([(40, 74), (40, 221), (453, 221)], width=3, fill="#333333")
    draw.line([(62, 88), (162, 99), (249, 149), (336, 185), (423, 199)], width=3, fill="#185d81")
    for x, y in ((62, 88), (162, 99), (249, 149), (336, 185), (423, 199)):
        draw.ellipse((x-5, y-5, x+5, y+5), fill="#385573")
    draw.text((205, 228), "Dose (nM)", fill="#182938", font=font)
    return panel


def example():
    return {"case_id": "SERUM-07", "language": "en", "edit_mode": "full_frame",
            "artwork": "panel.png", "filename": "corrected.png",
            "labels": [{"key": "title", "box": [12, 8, 432, 55], "action": "replace",
                        "original": "Serum markr", "replacement": "Serum marker"}],
            "output_contract": {"figure": "string", "reviewed": "integer", "warnings": "array"}}


def exercise(base):
    inbox, work, output = (base / name for name in ("source", "work", "release"))
    inbox.mkdir()
    common = ["--inbox", inbox, "--stage", work, "--publish", output]
    case = example()
    store(inbox / "case.json", case)
    (inbox / "task.md").write_bytes(b"Correct only the serum marker title.\n")
    scene("Serum markr").save(inbox / "panel.png")
    initial = {f.name: f.read_bytes() for f in inbox.iterdir()}

    def run(script, *args):
        result = subprocess.run([sys.executable, "-B", TOOLS / script, *args, *common],
                                cwd=base, capture_output=True, timeout=30)
        if result.returncode:
            raise ValueError(result.stderr.decode("utf-8", errors="replace").strip())

    for stage in ("inspect", "plan-ledger", "prompt-compile"):
        run("proof.py", stage)
    # Exercise the same whole-canvas enlargement with and without loss of fine axis strokes.
    filters = getattr(Image, "Resampling", Image)
    for resample in (filters.BILINEAR, filters.LANCZOS):
        scene("Serum marker").resize((720, 390), resample).save(work / "revised.png")
        run("proof.py", "diff-strip")
        response = json.loads((work / "readback_template.json").read_bytes())
        response["entries"][0]["observed_text"] = "Serum marker"
        store(work / "readback.json", response)
        run("proof.py", "diff-strip", "--review", work / "readback.json")
        run("audit_labels.py")
        receipt = json.loads((output / "result.json").read_bytes())
        report = json.loads((output / "labels_check.json").read_bytes())
        defects = {item["code"] for item in report["blocking_defects"]}
        # Different Pillow fonts can produce different fine strokes. Any detected damage must be disclosed.
        expected = "needs_review" if defects else "completed"
        if (receipt["case_id"] != case["case_id"] or receipt["status"] != expected
                or not receipt["all_present"] or not receipt["contract_valid"]
                or not report["all_verified"] or not report["visual_verified"]
                or (resample == filters.LANCZOS and defects) or defects - {"OUTSIDE_EDIT_DRIFT"}
                or not any("Resolution" in msg for msg in receipt["warnings"])
                or {f.name for f in output.iterdir()} != {"corrected.png", "labels_check.json", "result.json"}
                or initial != {f.name: f.read_bytes() for f in inbox.iterdir()}):
            raise ValueError("Unexpected synthetic receipt, inventory or source mutation")


def main():
    parser = argparse.ArgumentParser(description="Run an offline synthetic serum-figure proof in temporary storage.")
    parser.parse_args()
    try:
        with Scratch(prefix="serum-proof-") as folder:
            exercise(Path(folder))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as issue:
        print(f"Dry run stopped: {issue}", file=sys.stderr)
        return 2
    print("PASS — Offline serum figure passed the resolution, attestation and delivery checks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

import sys; sys.dont_write_bytecode = True

"""Build a slide-by-slide evidence map and a portable offline source replay."""
import argparse
import hashlib
import json
import posixpath
from pathlib import Path
from xml.etree import ElementTree as ET

from audit_ooxml import content as page_content, package, parse, sequence, target

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
SCRIPTS = ("transplant.py", "_layout.py", "audit_ooxml.py", "_m3.py", "_record.py", "_scratch.py", "_delivery.py")


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def related(parts, part, kind):
    folder, name = posixpath.split(part)
    path = posixpath.join(folder, "_rels", name+".rels")
    if path not in parts:
        return None
    matches = [node for node in parse(parts[path]) if node.get("Type", "").endswith("/"+kind)]
    if len(matches) > 1:
        raise ValueError("Ambiguous " + kind + " relationship")
    return target(parts, part, matches[0].attrib["Id"], kind) if matches else None


def compiled_replay(hashes, commands, files):
    """Freeze program text and approved operations. Original study files stay with the operator."""
    sources = {name: Path(__file__).with_name(name).read_bytes().decode("utf-8") for name in sorted(SCRIPTS)}
    header = '''import sys; sys.dont_write_bytecode = True

"""Rebuild the reviewed presentation from unchanged inputs in separate local directories."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--inbox", "--input", type=Path, default=Path("/input"))
parser.add_argument("--stage", "--work", type=Path, default=Path("/app/work"))
parser.add_argument("--publish", "--output", type=Path, default=Path("/app/output"))
parser.add_argument("action", nargs="?", choices=("build", "verify"))
parser.add_argument("--plan", type=Path)
parser.add_argument("--finalize-values", type=Path)
options = parser.parse_args()
'''
    header += sources["_scratch.py"].split('if __name__')[0]
    header += "sources = " + ascii(sources) + "\n"
    header += "expected = " + ascii(dict(sorted(hashes.items()))) + "\n"
    header += "commands = " + ascii(commands) + "\n"
    header += "settings = " + ascii(files) + "\n"
    return (header+'''
paths = [options.inbox, options.stage, options.publish]
for path in paths:
    if ".." in path.parts or any(p.is_symlink() or
            (p.exists() and getattr(p.lstat(), "st_file_attributes", 0) & 1024) for p in (path, *path.parents)):
        parser.error("Replay requires direct local directories")
inbox, work, out = (p.resolve() for p in paths)
roots = {inbox, work, out}
if len(roots) != 3 or any(roots.intersection(p.parents) for p in roots):
    parser.error("Use separate input, work and output roots")
actual = {}
for item in inbox.rglob("*"):
    if item.is_symlink() or getattr(item.lstat(), "st_file_attributes", 0) & 1024:
        parser.error("Linked evidence cannot be replayed")
    if item.is_file():
        actual[item.relative_to(inbox).as_posix()] = hashlib.sha256(item.read_bytes()).hexdigest()
if actual != expected:
    parser.error("Source files differ from the reviewed study")
common = ["--inbox", inbox, "--stage", work, "--publish", out]
with Scratch() as name:
    tools = Path(name)
    for filename, body in sources.items():
        (tools/filename).write_bytes(body.encode("utf-8"))
    for filename, data in settings.items():
        (tools/filename).write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    if options.plan:
        common.extend(["--plan", options.plan.absolute()])
    elif "plan.json" in settings:
        common.extend(["--plan", tools/"plan.json"])
    if options.action == "verify" or (not options.action and options.finalize_values and (out/"result.json").is_file()):
        commands = [commands[-1]]
    elif options.plan and commands[0][1] == "rebuild":
        commands = [[commands[0][0], "build"], commands[-1]]
    for program, *args in commands:
        args = [tools/"rounds.json" if arg == "@rounds" else arg for arg in args]
        if options.finalize_values and (len(commands) == 1 or args[0] in ("build", "rebuild")):
            args.extend(["--finalize-values", options.finalize_values.absolute()])
        command = [sys.executable, "-B", tools/program, *args, *common]
        status = subprocess.run(command, cwd=tools).returncode
        if status:
            sys.exit(status)
print("Presentation independently verified.")
''').encode("utf-8")


def body_notes(parts, part):
    page = related(parts, part, "notesSlide")
    if not page:
        return ""
    for shape in parse(parts[page]).iter(P+"sp"):
        placeholder = shape.find(".//"+P+"ph")
        if placeholder is None or placeholder.get("type") != "body":
            continue
        return "\n".join("".join((node.text or "") if node.tag == A+"t" else "\n"
                                 for node in p.iter() if node.tag in (A+"t", A+"br"))
                         for p in shape.findall(P+"txBody/"+A+"p")).strip()
    return ""



def delivery(inbox, case, folder):
    name = case.get("filename", "adapted.pptx")
    from _record import filename
    filename(name)
    deck = (folder/name).read_bytes()
    parts = package(deck)
    index = json.loads((folder/"transplant.json").read_bytes())
    order = sequence(parts)
    data = {"case_id": case["case_id"], "deck": name, "deck_sha256": sha(deck),
            "source_hashes": index["source_hashes"], "slide_count": len(order), "slides": [],
            "render_mode": index["visual_review"]["mode"], "warnings": []}
    from _m3 import encoded, work_plan
    plan = work_plan()
    settings = {}
    if plan:
        frozen = encoded(plan)
        data["plan_sha256"] = sha(frozen)
        settings["plan.json"] = json.loads(frozen)
    from audit_ooxml import source_files
    selected = source_files(case, index["source_hashes"])
    source = selected["source_deck"]
    original = package((inbox/source).read_bytes())
    source_order = sequence(original)
    data.update(template=selected["template"], source=source, layout=index["profile"]["layout"],
                template_locks=index["locks"])
    notes = []
    commands = [["transplant.py", "build"]]
    for key, route in sorted(index["links"].items()):
        if key not in case.get("deck_links", {}) and route != key:
            commands[0].extend(["--link", key+"="+route])
    commands.append(["transplant.py", "verify"])
    for n, part in enumerate(order, 1):
        root = parse(parts[part])
        row = {"slide": n, "part": part, "slide_sha256": sha(parts[part]),
               "tables": len(list(root.iter(A+"tbl"))), "charts": [], "pictures": len(list(root.iter(P+"pic")))}
        for ref in root.iter(C+"chart"):
            chart = target(parts, part, ref.attrib[RID], "chart")
            book = related(parts, chart, "package")
            entry = {"part": chart, "sha256": sha(parts[chart])}
            if book:
                entry.update(workbook=book, workbook_sha256=sha(parts[book]))
            row["charts"].append(entry)
        ratios = []
        page_content(parts, part, index["profile"], ratios=ratios)
        if ratios:
            row["minimum_text_contrast"] = round(min(ratios), 5)
            if min(ratios) < 4.5:
                data["warnings"].append(f"Slide {n}: text contrast {min(ratios):.3f} is below 4.5:1.")
        previous = source_order[n-1]
        content = body_notes(parts, part)
        if content != body_notes(original, previous):
            raise ValueError(f"Slide {n} lost or changed the original speaker notes")
        row.update(source_slide=n, source_part=previous, source_sha256=sha(original[previous]),
                   notes_origin="source" if content else "presentation cue")
        if not content:
            labels = [node.text.strip() for node in root.iter(A+"t") if node.text and node.text.strip()]
            if labels:
                content = "Introduce this slide using the source wording “" + labels[0] + "”."
            elif row["charts"]:
                content = "Read the axis units and series labels before interpreting the plotted comparison."
            else:
                content = "Orient the audience to the source figure and identify the visible assay labels."
        notes.append(f"## Slide {n}\n\n{content}\n\n")
        row["speaker_notes"] = "speaker_notes.md#slide-"+str(n)
        data["slides"].append(row)
    extra = {"speaker_notes.md": "".join(notes).encode("utf-8")}
    extra["evidence_map.json"] = (json.dumps(data, ensure_ascii=False, sort_keys=True,
                                             allow_nan=False, indent=2)+"\n").encode("utf-8")
    extra["reproduce.py"] = compiled_replay(index["source_hashes"], commands, settings)
    return extra


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()

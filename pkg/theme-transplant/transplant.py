import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

from pathlib import Path
from xml.etree import ElementTree as ET
import argparse
import json
import posixpath
import re
import subprocess
from _m3 import plan_args
import tempfile
import zipfile

from _record import attachment, begin, bind, confirm_delivery, ensure, filename, hashes, install, paths, read, proof_files, save, sha, unzip


P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
LOCKED = re.compile(r"ppt/(?:slideMasters|slideLayouts|theme)/[^/]+\.xml")


def relation(parts, owner, kind, rid=None):
    base, filename = posixpath.split(owner)
    relationships = ET.fromstring(parts[posixpath.join(base, "_rels", filename + ".rels")])
    matches = [node for node in relationships if node.get("Type") == R[1:-1] + "/" + kind
               and (rid is None or node.get("Id") == rid)]
    ensure(len(matches) == 1 and matches[0].get("TargetMode", "Internal") == "Internal",
           "Expected one internal " + kind + " relationship")
    raw = matches[0].attrib["Target"]
    part = posixpath.normpath(posixpath.join(base, raw)).lstrip("/")
    ensure(part in parts and part.startswith("ppt/"), "Missing related part")
    return part


def base_color(master, layout, theme):
    mapping = {"bg1": "lt1", "bg2": "lt2", "tx1": "dk1", "tx2": "dk2"}
    for node in (master.find(P+"clrMap"), layout.find(P+"clrMapOvr/"+A+"overrideClrMapping")):
        if node is not None:
            mapping.update(node.attrib)
    background = layout.find(P+"cSld/"+P+"bg")
    if background is None:
        background = master.find(P+"cSld/"+P+"bg")
    if background is None:
        color = ET.Element(A+"schemeClr", {"val": "bg1"})
    else:
        fill = background.find(P+"bgPr/"+A+"solidFill")
        if fill is None:
            fill = background.find(P+"bgRef")
            ensure(fill is not None and fill.get("idx") == "1001", "Select a solid template background")
            styles = theme.find(A+"themeElements/"+A+"fmtScheme/"+A+"bgFillStyleLst")
            ensure(styles is not None and len(styles) and styles[0].tag == A+"solidFill"
                   and len(styles[0]) == 1 and styles[0][0].tag == A+"schemeClr"
                   and styles[0][0].get("val") == "phClr" and not len(styles[0][0]),
                   "The background fill style does not resolve to a plain theme color")
        ensure(len(fill) == 1, "Ambiguous background color")
        color = fill[0]
    if color.tag == A+"schemeClr":
        ensure(not len(color), "Transformed background colors require a solid-color layout")
        key = color.attrib["val"]
        key = mapping.get(key, key)
        ensure(re.fullmatch(r"(lt[12]|dk[12]|accent[1-6]|hlink|folHlink)", key), "Unknown theme color")
        slot = theme.find(A+"themeElements/"+A+"clrScheme/"+A+key)
        ensure(slot is not None and len(slot) == 1, "Missing theme color")
        color = slot[0]
    ensure(not len(color) and color.tag in (A+"srgbClr", A+"sysClr"), "Expected untransformed RGB")
    value = color.attrib["lastClr" if color.tag == A+"sysClr" else "val"].upper()
    ensure(re.fullmatch(r"[0-9A-F]{6}", value), "Invalid template RGB color")
    return value


def decorations(tree):
    for obj in tree.find(P+"cSld/"+P+"spTree"):
        if obj.tag in (P+"nvGrpSpPr", P+"grpSpPr", P+"extLst"):
            continue
        ensure(obj.tag in {P+t for t in ("sp", "pic", "graphicFrame", "cxnSp", "grpSp")},
               "Cannot determine the bounds of this template decoration")
        if obj.find("./*/"+P+"nvPr/"+P+"ph") is not None:
            continue
        tx = obj.find(P+"xfrm")
        if tx is None:
            tx = obj.find("./*/"+A+"xfrm")
        ensure(tx is not None and int(tx.get("rot", "0")) % 21600000 == 0,
               "Rotated or unpositioned template decoration")
        origin, size = tx.find(A+"off"), tx.find(A+"ext")
        yield [int(origin.attrib["x"]), int(origin.attrib["y"]),
               max(1, int(size.attrib["cx"])), max(1, int(size.attrib["cy"]))]


def free_area(width, height, zones):
    # A maximal clear rectangle has vertical edges at a canvas margin or obstacle boundary.
    edge = max(1, min(width, height)//55)
    gap = max(1, edge//2)
    left, right, upper, lower = edge, width-edge, edge, height-edge
    boxes = [(max(left, x-gap), max(upper, y-gap), min(right, x+w+gap), min(lower, y+h+gap))
             for x, y, w, h in zones]
    boxes = [b for b in boxes if b[0] < b[2] and b[1] < b[3]]
    boxes.sort(key=lambda b: b[1])
    starts = sorted({left} | {b[2] for b in boxes})
    ends = sorted({right} | {b[0] for b in boxes}, reverse=True)
    best, chosen = 0, None
    for x0 in starts:
        for x1 in ends:
            if (x1-x0)*(lower-upper) <= best:
                break
            cursor = upper
            for a, top, b, bottom in boxes + [(left, lower, right, lower)]:
                if b <= x0 or a >= x1:
                    continue
                score = (x1-x0)*(top-cursor)
                if score > best:
                    best, chosen = score, [x0, cursor, x1-x0, top-cursor]
                cursor = max(cursor, bottom)
    ensure(chosen is not None and min(chosen[2:]) >= 457200, "Insufficient clear layout space")
    return chosen


def probe(blob, case):
    parts = unzip(blob)
    locks = {path: sha(data) for path, data in sorted(parts.items()) if LOCKED.fullmatch(path)}
    owner = "ppt/presentation.xml"
    presentation = ET.fromstring(parts[owner])
    size = presentation.find(P+"sldSz")
    w, h = (int(size.attrib[k]) for k in ("cx", "cy"))
    ensure(w > 0 and h > 0, "Invalid template dimensions")
    master_id = presentation.find(P+"sldMasterIdLst/"+P+"sldMasterId")
    master_path = relation(parts, owner, "slideMaster", master_id.attrib[R+"id"])
    master = ET.fromstring(parts[master_path])
    theme_path = relation(parts, master_path, "theme")
    theme = ET.fromstring(parts[theme_path])
    layouts = [relation(parts, master_path, "slideLayout", item.attrib[R+"id"])
               for item in master.findall(P+"sldLayoutIdLst/"+P+"sldLayoutId")]
    number = case.get("layout", next((i for i, name in enumerate(layouts, 1)
                                     if ET.fromstring(parts[name]).get("type") == "blank"), len(layouts)))
    ensure(type(number) is int and 1 <= number <= len(layouts), "Unknown layout index")
    path = layouts[number-1]
    ensure({master_path, path, theme_path} <= locks.keys(), "Unexpected template part locations")
    layout = ET.fromstring(parts[path])
    ensure(relation(parts, path, "slideMaster") == master_path, "Layout is bound to another master")
    regions = [] if layout.get("showMasterSp") in ("0", "false") else list(decorations(master))
    regions.extend(decorations(layout))
    extra = case.get("keep_out", [])
    ensure(isinstance(extra, list), "Supply an array of keep-out rectangles")
    zones = []
    for box in regions + extra:
        ensure(isinstance(box, list) and len(box) == 4 and all(type(v) is int for v in box)
               and min(box[2:]) > 0, "Use positive dimensions and integer EMU coordinates")
        x, y, width, height = box
        x0, y0, x1, y1 = max(0, x), max(0, y), min(w, x+width), min(h, y+height)
        if x0 < x1 and y0 < y1:
            zones.append([x0, y0, x1-x0, y1-y0])
    return {"layout": number, "layout_part": path, "width": w, "height": h, "zones": zones,
            "background": base_color(master, layout, theme), "safe": free_area(w, h, zones)}, locks


def extract(work, sources):
    rows = []
    for role, blob in sources.items():
        for part, media in sorted(unzip(blob).items()):
            if not part.startswith("ppt/media/"):
                continue
            ext = Path(part).suffix.lower()
            ensure(re.fullmatch(r"\.[a-z0-9]{1,10}", ext), "Unsupported media extension")
            fingerprint = sha(media)
            name = "media/" + role + "-" + fingerprint + ext
            save(work/name, media)
            rows.append({"origin": role, "part": part, "file": name, "sha256": fingerprint,
                         "bytes": len(media)})
    save(work/"media.json", rows)
    print(f"Indexed {len(rows)} original media parts")


def discover_decks(case, seals):
    """Resolve explicit names first, then prefer template cues over draft/source cues."""
    options = sorted(name for name in seals if name.lower().endswith((".pptx", ".potx"))
                     and not Path(name).name.startswith("~$"))

    def rank(name):
        leaf = Path(name).name.casefold()
        return (int(leaf.endswith(".potx"))*8 + int(any(term in leaf for term in ("template", "master", "theme", "brand", "模板", "母版")))*4
                - int(any(term in leaf for term in ("source", "draft", "starting", "trial", "assay", "results", "原稿", "源文件")))*2)

    picked = case.copy()
    if "template" not in picked:
        candidates = [n for n in options if n != picked.get("source_deck")]
        ensure(candidates, "Provide a PowerPoint template")
        picked["template"] = max(candidates, key=rank)
    if "source_deck" not in picked:
        choices = [n for n in options if n != picked["template"] and n.lower().endswith(".pptx")]
        if choices:
            picked["source_deck"] = min(choices, key=rank)
    ensure(picked["template"] != picked.get("source_deck"), "Specify distinct template and starting decks")
    return picked


def transplant(args):
    root, work, dest, case, seals = begin(args)
    case = discover_decks(case, seals)
    frame = attachment(root, seals, case["template"]).read_bytes()
    capture = work/"probe_state.json"
    if args.action == "extract-media":
        source = attachment(root, seals, case["source_deck"]).read_bytes()
        extract(work, {"template": frame, "source": source})
    else:
        profile, locks = probe(frame, case)
        state = {"source_hashes": seals, "locks": locks}
        if args.action == "probe-template":
            save(work/"profile.json", profile)
            save(capture, state)
            print(json.dumps(profile, ensure_ascii=True, allow_nan=False))
        else:
            from _layout import migrate
            if capture.exists():
                ensure(read(capture) == state and read(work/"profile.json") == profile,
                       "Stale probe or changed inputs. Probe the template again.")
            source = attachment(root, seals, case["source_deck"]).read_bytes()
            name = filename(case.get("filename", "adapted.pptx"))
            output = migrate(frame, source, profile)
            pages = ET.fromstring(unzip(output)["ppt/presentation.xml"])
            count = len(pages.findall(P+"sldIdLst/"+P+"sldId"))
            ensure(count > 0, "A presentation must include at least one populated slide")
            facts = {"deck": name, "slide_count": count, "checksum": sha(output),
                     "index": "transplant.json", "layout": profile["layout"], "background": profile["background"]}
            with Scratch(dir=work) as directory:
                release = Path(directory)
                review, rendered = proof_files(case, output, work, release, facts)
                result, links = bind(case, facts, args.link)
                save(release/name, output)
                save(release/"transplant.json", dict(state, profile=profile, links=links, visual_review=review))
                confirm_delivery(release, [name, "transplant.json", *rendered], case, result)
                save(release/"result.json", result)
                check = Path(__file__).with_name("audit_ooxml.py")
                run = subprocess.run([sys.executable, "-B", "-S", check, "--inbox", root, "--candidate", "--publish", release, *plan_args()])
                ensure(run.returncode == 0, "The adapted slides failed independent verification")
                ensure(hashes(root) == seals, "The input changed during adaptation")
                install(release, dest)
            print(f"Published {count} slides on layout {profile['layout']}")
    ensure(hashes(root) == seals, "The input changed while reading the source material")


def parser():
    cli = argparse.ArgumentParser(description="Inspect a template and migrate an editable clinical slide deck.")
    shared = argparse.ArgumentParser(add_help=False)
    paths(shared)
    actions = cli.add_subparsers(dest="action", required=True)
    actions.add_parser("probe-template", parents=[shared], help="locate the layout, locked parts and clear area")
    actions.add_parser("extract-media", parents=[shared], help="save original media with part names and SHA-256")
    adapt = actions.add_parser("adapt-slides", parents=[shared], help="fit source content and verify the new PPTX")
    adapt.add_argument("--link", action="append", default=[], help="contract field=evidence selector")
    return cli


def _main():
    try:
        transplant(parser().parse_args())
    except (OSError, ValueError, ArithmeticError, RuntimeError, AttributeError, KeyError, IndexError, TypeError,
            ImportError, zipfile.BadZipFile, ET.ParseError, SyntaxError) as issue:
        print(f"Template adaptation stopped: {issue}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(_main))

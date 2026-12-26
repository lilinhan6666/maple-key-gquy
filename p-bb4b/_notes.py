import sys; sys.dont_write_bytecode = True

"""Add empty, explicitly requested speaker-note slots to an Office package."""
import argparse
import posixpath
import re
from xml.dom import minidom


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
MIME = "application/vnd.openxmlformats-officedocument.presentationml."
INDEX = "ppt/presentation.xml"
NS = f'xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}"'
START = ('<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
         '<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>')
END = '</p:spTree></p:cSld>'
PALETTE = ('<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
           'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" '
           'folHlink="folHlink"/>')


def parse(data):
    if b"<!DOCTYPE" in data.upper():
        raise ValueError("Unexpected document type in Office package")
    return minidom.parseString(data)


def rels(owner):
    folder, leaf = posixpath.split(owner)
    return posixpath.join(folder, "_rels", leaf + ".rels")


def link(parts, owner, kind, destination=None):
    name = rels(owner)
    tree = parse(parts.get(name, f'<Relationships xmlns="{PKG}"/>'.encode()))
    items = tree.getElementsByTagNameNS(PKG, "Relationship")
    matches = [r for r in items if r.getAttribute("Type") == R + "/" + kind]
    if matches:
        item = matches[0]
        raw = item.getAttribute("Target")
        if len(matches) != 1 or item.getAttribute("TargetMode") not in ("", "Internal") or not raw:
            raise ValueError("Ambiguous speaker notes link")
        if re.search(r"[%:#?\\]", raw) or raw.startswith("//"):
            raise ValueError("Invalid speaker notes reference")
        target = posixpath.normpath(posixpath.join(posixpath.dirname(owner), raw)).lstrip("/")
        if target not in parts or target.startswith("../") or destination and destination != target:
            raise ValueError("Unresolved speaker notes resource")
        return target, item.getAttribute("Id")
    if destination is None:
        return None, None
    ids = {item.getAttribute("Id") for item in items}
    rid = next(f"rId{i}" for i in range(1, len(ids)+2) if f"rId{i}" not in ids)
    child = tree.createElementNS(PKG, "Relationship")
    for key, value in (("Id", rid), ("Type", R+"/"+kind),
                       ("Target", posixpath.relpath(destination, posixpath.dirname(owner)))):
        child.setAttribute(key, value)
    tree.documentElement.appendChild(child)
    parts[name] = tree.toxml(encoding="utf-8")
    return destination, rid


def add_part(parts, kind, body):
    index = 1
    while True:
        name = f"ppt/{kind}s/{kind}{index}.xml"
        if name not in parts and rels(name) not in parts:
            break
        index += 1
    registry = parse(parts["[Content_Types].xml"])
    if any(n.getAttribute("PartName") == "/"+name for n in registry.getElementsByTagNameNS("*", "Override")):
        raise ValueError("Existing content type has no notes part")
    item = registry.createElementNS(registry.documentElement.namespaceURI, "Override")
    item.setAttribute("PartName", "/"+name)
    item.setAttribute("ContentType", MIME+kind+"+xml")
    registry.documentElement.appendChild(item)
    parts["[Content_Types].xml"] = registry.toxml(encoding="utf-8")
    tag = "notes" if kind == "notesSlide" else kind
    parts[name] = f'<p:{tag} {NS}>{body}</p:{tag}>'.encode("utf-8")
    return name


def body_shape(number):
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="Speaker notes"/><p:cNvSpPr/>'
            '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="457200" y="4572000"/><a:ext cx="5943600" cy="4114800"/>'
            '</a:xfrm></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t/></a:r></a:p>'
            '</p:txBody></p:sp>')


def ensure_master(parts):
    master, rid = link(parts, INDEX, "notesMaster")
    if master:
        return master
    themes = [name for name in sorted(parts) if re.fullmatch("ppt/theme/theme[0-9]+[.]xml", name)]
    if not themes:
        raise ValueError("No native theme available for a notes master")
    master = add_part(parts, "notesMaster", START+body_shape(2)+END+PALETTE)
    link(parts, master, "theme", themes[0])
    _, rid = link(parts, INDEX, "notesMaster", master)
    deck = parse(parts[INDEX])
    root = deck.documentElement
    existing = root.getElementsByTagNameNS(P, "notesMasterIdLst")
    if existing:
        if len(existing) != 1 or existing[0].getElementsByTagNameNS(P, "notesMasterId"):
            raise ValueError("Inconsistent notes master index")
        listing = existing[0]
    else:
        listing = deck.createElementNS(P, "p:notesMasterIdLst")
        master_list = root.getElementsByTagNameNS(P, "sldMasterIdLst")
        if not master_list:
            raise ValueError("Deck has no slide master index")
        root.insertBefore(listing, master_list[0].nextSibling)
    item = deck.createElementNS(P, "p:notesMasterId")
    item.setAttributeNS(R, "r:id", rid)
    listing.appendChild(item)
    root.setAttribute("xmlns:p", P)
    root.setAttribute("xmlns:r", R)
    parts[INDEX] = deck.toxml(encoding="utf-8")
    return master


def blank_note(parts, owner):
    note, _ = link(parts, owner, "notesSlide")
    if note is None:
        master = ensure_master(parts)
        note = add_part(parts, "notesSlide", START+body_shape(2)+END)
        link(parts, owner, "notesSlide", note)
        link(parts, note, "notesMaster", master)
        link(parts, note, "slide", owner)
        return
    document = parse(parts[note])
    bodies = [n.parentNode.parentNode.parentNode for n in document.getElementsByTagNameNS(P, "ph")
              if n.getAttribute("type") == "body"]
    if len(bodies) > 1:
        raise ValueError("Ambiguous notes body")
    if not bodies:
        ids = [int(m.getAttribute("id")) for m in document.getElementsByTagNameNS(P, "cNvPr")]
        shape = parse(("<p:notes "+NS+">"+body_shape(max(ids, default=1)+1)+"</p:notes>").encode())
        tree = document.getElementsByTagNameNS(P, "spTree")[0]
        tree.appendChild(document.importNode(shape.documentElement.firstChild, deep=True))
    else:
        body = bodies[0]
        if body.getElementsByTagNameNS(A, "fld") or any(t.firstChild and t.firstChild.data.strip()
                                                       for t in body.getElementsByTagNameNS(A, "t")):
            raise ValueError("Existing notes require a matching original phrase")
        frames = body.getElementsByTagNameNS(P, "txBody")
        if len(frames) != 1:
            raise ValueError("Expected one empty notes text frame")
        frame = frames[0]
        for p in list(frame.getElementsByTagNameNS(A, "p")):
            frame.removeChild(p)
        paragraph = parse(('<a:p xmlns:a="'+A+'"><a:r><a:t/></a:r></a:p>').encode())
        frame.appendChild(document.importNode(paragraph.documentElement, deep=True))
    document.documentElement.setAttribute("xmlns:p", P)
    document.documentElement.setAttribute("xmlns:a", A)
    parts[note] = document.toxml(encoding="utf-8")


def prepare_notes(original, operations, order):
    """Acquire an empty notes slot only for an explicit empty-old notes operation."""
    if not any(isinstance(op, dict) and op.get("op") == "notes" and op.get("old") == "" for op in operations):
        return original
    parts = original.copy()
    pages = list(order)
    used = set()
    for op in operations:
        if op["op"] == "delete":
            del pages[op["slide"]-1]
        elif op["op"] == "reorder":
            pages = [pages[i-1] for i in op["order"]]
        elif op["op"] == "notes" and op.get("old") == "":
            owner = pages[op["slide"]-1]
            if owner in used:
                raise ValueError("Only one creation request is allowed for a notes body")
            used.add(owner)
            blank_note(parts, owner)
    return parts


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()

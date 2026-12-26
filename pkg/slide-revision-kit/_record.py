import sys; sys.dont_write_bytecode = True
import runpy as _loader
from pathlib import Path as _SourcePath
Scratch = _loader.run_path(str(_SourcePath(__file__).with_name("_scratch.py")))["Scratch"]

import argparse
import hashlib
import io
import json
import os
import re
import stat
import tempfile
import zipfile
from pathlib import Path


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
        data = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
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
        ensure(not (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024),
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


def filename(name):
    from _m3 import safe_name
    safe_name(name)
    ensure(name.lower().endswith(".pptx") and not re.search(r'["<>|]', name)
           and all(not part.startswith(".") and part.strip() == part for part in name.split("/"))
           and name.split("/")[0].lower() not in {"versions", "replay", "previews"},
           "Provide a safe relative .pptx filename outside the evidence folders")
    return name


def unzip(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = archive.namelist()
        ensure(len(set(names)) == len(names) and all(
            not name.startswith("/") and ".." not in name.split("/") and "\\" not in name for name in names),
            "Ambiguous package paths")
        return {name: archive.read(name) for name in names if not name.endswith("/")}


def archive(parts):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as output:
        for name in sorted(parts):
            info = zipfile.ZipInfo(name)
            output.writestr(info, parts[name], compress_type=zipfile.ZIP_DEFLATED)
    return stream.getvalue()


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
    facts.update(evidence_map="evidence_map.json", reproduce="reproduce.py", reproduce_py="reproduce.py", reproduce_sh="reproduce.sh")
    result = {"case_id": case["case_id"], "status": status}
    result.update(all_present=False, provenance="content_map.json",
                  uncertainty='Edit validation preserves supplied evidence. Rendering can vary with fonts and software.')
    fields = keys(case["output_contract"])
    links = case.get("deck_links", {}).copy()
    ensure(isinstance(links, dict), "Expected an object for deck_links")
    for item in additions or []:
        key, sep, selector = item.partition("=")
        ensure(sep and key not in links, "Declare each binding only once")
        links[key] = selector
    ensure(links.keys() <= set(fields)-result.keys(), "Unrequested or reserved field in deck_links")
    for key in fields:
        if key not in result:
            result[key] = lookup(links.setdefault(key, key), facts)
    return result, links


def paths(parser):
    parser.add_argument("--inbox", type=Path, default=Path("/input"), help="original evidence directory")
    parser.add_argument("--stage", type=Path, default=Path("/app/work"), help="working directory")
    parser.add_argument("--publish", type=Path, default=Path("/app/output"), help="publication directory")


def begin(args):
    roots = [p.resolve() for p in (args.inbox, args.stage, args.publish)]
    ensure(len(set(roots)) == 3 and not any(set(roots) & set(p.parents) for p in roots),
           "Choose disjoint case, work and delivery directories")
    root, work, dest = roots
    from _m3 import load_case, native as project_case
    case = project_case(load_case(root, read))
    ensure(type(case["case_id"]) in (str, int), "Expected an integer or text case identifier")
    dest.mkdir(exist_ok=True, parents=True)
    work.mkdir(exist_ok=True, parents=True)
    prior = {}
    if (dest / "result.json").exists():
        prior = read(dest / "result.json")
        ensure(prior.get("case_id") == case["case_id"], "Choose an output directory for this case")
    partial = {"case_id": case["case_id"], "status": "partial", "all_present": False,
               "provenance": "case.json", "uncertainty": "Evidence verification pending."}
    # Inspection after a plan edit must not overwrite the previous inventory.
    # The final auditor still checks the plan, all inputs and every artifact.
    seals = hashes(root)
    preserve = (prior.get("contract_valid") is True and prior.get("status") == "completed"
                and {item["path"]: item["sha256"] for item in prior.get("sources", [])} == seals)
    if not preserve:
        save(dest / "result.json", partial)
        for key in keys(case["output_contract"]):
            partial.setdefault(key, None)
        save(dest / "result.json", partial)
    if "task.md" in seals:
        read_text_input(root / "task.md")
    if "environment/resources.yaml" in seals:
        read_text_input((root / "environment/resources.yaml"))
    return root, work, dest, case, seals



def page_readback(page, preview=None):
    """Check the rendered page, using word boxes to distinguish overlap from touching lines."""
    canvas = page.rect
    image = page.get_pixmap(dpi=96, alpha=False)
    warnings = set()
    if image.is_unicolor:
        warnings.add("blank")
    words = sorted(page.get_text("words"), key=lambda row: row[1])
    active = []
    for word in words:
        x0, y0, x1, y1 = word[:4]
        if min(x0, y0) < -1 or x1 > canvas.width+1 or y1 > canvas.height+1:
            warnings.add("overflow")
        if x1 <= x0 or y1 <= y0:
            continue
        active = [other for other in active if other[3] > y0]
        for a, b, c, d, token, block, line, _ in active:
            if (block, line) == tuple(word[5:7]):
                continue
            area = max(0, min(c, x1)-max(a, x0))*max(0, min(d, y1)-max(b, y0))
            if area > 0.55*min((c-a)*(d-b), (x1-x0)*(y1-y0)):
                warnings.add("overlap")
        active.append(word)
    result = {"words": len(words), "warnings": sorted(warnings), "raster_sha256": sha(image.samples)}
    if preview is not None:
        data = image.tobytes("png")
        save(preview, data)
        result["preview_sha256"] = sha(data)
    return result


def render_review(blob, work, count, required=False, publish=None, pdf_name="visual_review.pdf",
                  strict_layout=None):
    """Bind each actual PDF and PNG proof to its deck and preserve renderer advisories."""
    import contextlib
    import shutil
    import subprocess
    from xml.etree import ElementTree as ET

    if strict_layout is None:
        strict_layout = required
    try:
        timeout = int(os.environ.get("SOFFICE_TIMEOUT", "90"))
        if timeout <= 0:
            timeout = 90
    except ValueError:
        timeout = 90

    def unavailable(reason):
        review = {"mode": "xml-only", "reason": reason, "deck_sha256": sha(blob)}
        save(work/"visual_review.json", review)
        ensure(not required, "A full slide render was required. " + reason)
        print("Visual check unavailable. " + reason, file=sys.stderr)
        return review

    program = next((shutil.which(name) for name in ("soffice.com", "soffice", "libreoffice")
                    if shutil.which(name)), None)
    if not program:
        return unavailable("LibreOffice is unavailable.")
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import pymupdf as pdf
        except ImportError:
            try:
                import fitz as pdf
            except ImportError:
                return unavailable("PyMuPDF is unavailable.")
    for name, content in unzip(blob).items():
        if name.endswith(".rels") and any(link.get("TargetMode") == "External"
                and not link.get("Type", "").endswith("/hyperlink") for link in ET.fromstring(content)):
            return unavailable("The presentation depends on linked external files.")
        if name.lower().endswith("vbaproject.bin"):
            return unavailable("An active presentation cannot be rendered safely here.")
    try:
        with Scratch(dir=work) as folder:
            scratch = Path(folder).resolve()
            source = scratch/"preview.pptx"
            save(source, blob)
            cmd = [program, "-env:UserInstallation="+(scratch/"profile").as_uri(), "--headless", "--norestore", "--nolockcheck",
                   "--convert-to", "pdf:impress_pdf_Export", "--outdir", str(scratch), str(source)]
            status = subprocess.run(cmd, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            output = scratch/"preview.pdf"
            if status.returncode or not output.is_file():
                return unavailable("LibreOffice did not return a readable proof.")
            proof = output.read_bytes()
            with pdf.open(stream=proof, filetype="pdf") as doc:
                pages = [page_readback(page, scratch/f"slide-{i:03d}.png" if publish is not None else None)
                         for i, page in enumerate(doc, 1)]
            if publish is not None:
                data = [(file.name, file.read_bytes()) for file in sorted(scratch.glob("slide-*.png"))]
    except subprocess.TimeoutExpired:
        return unavailable(f"LibreOffice timed out after {timeout} seconds.")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return unavailable("The local converter could not finish.")
    if publish is not None:
        ensure(isinstance(pdf_name, str) and pdf_name.lower().endswith(".pdf")
               and not re.search(r'[\\:*?"<>|\x00-\x1f]', pdf_name)
               and all(k not in ("", ".", "..") and k == k.strip() for k in pdf_name.split("/")),
               "Choose a safe relative PDF name")
        for name, image in data:
            save(publish/"previews"/name, image)
        save(publish/pdf_name, proof)
    save(work/"visual_review.pdf", proof)
    review = {"mode": "rendered", "deck_sha256": sha(blob), "pdf_sha256": sha(proof), "pages": pages}
    if publish is not None:
        review.update(pdf=pdf_name, previews=[f"previews/slide-{i:03d}.png" for i in range(1, len(pages)+1)])
    save(work/"visual_review.json", review)
    ensure(len(pages) == count and all("blank" not in page["warnings"] for page in pages),
           "The rendered slide count changed or a slide is blank. The candidate was withheld.")
    if any(page["warnings"] for page in pages):
        print("Inspect the flagged text boxes in visual_review.pdf.", file=sys.stderr)
        ensure(not strict_layout, "The requested strict visual check detected a layout problem.")
    return review


def proof_files(case, blob, work, output, facts):
    spec = case.get("output_contract", {})
    requested = spec.get("required_files", []) if isinstance(spec, dict) else []
    required_pdf = next((x for x in requested if type(x) is str and x.lower().endswith(".pdf")), None)
    pdf_name = case.get("render_pdf", required_pdf or "visual_review.pdf")
    proof = render_review(blob, work, facts["slide_count"], bool(case.get("require_render") or required_pdf),
                          publish=output, pdf_name=pdf_name, strict_layout=bool(case.get("strict_layout")))
    facts["render_mode"] = proof["mode"]
    files = []
    if proof["mode"] == "rendered":
        facts.update(pdf=proof["pdf"], previews=proof["previews"])
        files = [proof["pdf"], *proof["previews"]]
    return proof, files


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
    argparse.ArgumentParser(description="Case, evidence and archive utilities for the presentation tools.").print_help()

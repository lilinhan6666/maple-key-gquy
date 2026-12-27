import sys; sys.dont_write_bytecode = True
from _scratch import Scratch

from pathlib import Path
import argparse
import contextlib
import csv
import math
import sqlite3
import struct
import subprocess
import zlib

from _data import summarize
from _delivery import delivery, facts, supplements
from _record import (attachment, begin, bind, caption_text as caption, confirm_delivery, ensure,
                     hashes, install, paths, read, save, sha, spec_hash)


def pdf_engine():
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import pymupdf as pdf
        except ImportError:
            try:
                import fitz as pdf
            except ImportError as exc:
                raise ValueError("Install PyMuPDF for vector PDF export") from exc
    return pdf


def vector_page(svg):
    pdf = pdf_engine()
    with pdf.open(stream=svg, filetype="svg") as source:
        vector = source.convert_to_pdf()
    with pdf.open(stream=vector, filetype="pdf") as doc:
        ensure(len(doc) == 1 and not doc[0].get_images(), "Expected one vector PDF page")
        doc.subset_fonts()
        return doc.tobytes(garbage=4, deflate=True, no_new_id=True)


def print_png(svg, dpi):
    width, height = 8*dpi, math.ceil(16*dpi/3)
    try:
        from resvg_py import svg_to_bytes
    except ImportError:
        pdf = pdf_engine()
        with pdf.open(stream=svg, filetype="svg") as source:
            pixels = source[0].get_pixmap(matrix=pdf.Matrix(width/1200, height/800),
                                          alpha=False).tobytes("png")
        renderer = "pymupdf"
    else:
        pixels = svg_to_bytes(svg_string=svg.decode("utf-8"), width=width, height=height, font_family="Arial")
        renderer = "resvg"
    ensure(pixels[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", pixels[16:24]) == (width, height),
           "Rasterizer returned an unexpected image size")
    # A pHYs chunk records pixels per metre, independent of SVG layout units.
    ppm = math.ceil(dpi/0.0254)
    stamp = b"pHYs" + struct.pack(">IIB", ppm, ppm, 1)
    output = [pixels[:8]]
    cursor = 8
    while cursor < len(pixels):
        size, key = struct.unpack_from(">I4s", pixels, cursor)
        stop = cursor + size + 12
        ensure(stop <= len(pixels), "Incomplete raster output")
        if key != b"pHYs":
            output.append(pixels[cursor:stop])
        if key == b"IHDR":
            output.append(struct.pack(">I", 9) + stamp + struct.pack(">I", zlib.crc32(stamp)))
        cursor = stop
    return b"".join(output), renderer


def draft(case, summary, seals, images, renderer):
    return dict(source_hashes=seals, summary=summary, spec=case["_spec"], spec_sha256=spec_hash(case["_spec"]),
                renderer=renderer, dpi=case.get("dpi", 300),
                **{ext+"_sha256": sha(data) for ext, data in images.items()})


def publish(args, roots, case, seals, summary):
    root, work, dest = roots
    images = {fmt: (work/("figure."+fmt)).read_bytes() for fmt in ("svg", "png", "pdf")}
    previous = read(work/"render.json")
    record = draft(case, summary, seals, images, previous["renderer"])
    ensure(previous == record, "Draft, plan or source changed. Render the selected chart again.")
    routes = dict(case.get("figure_links", {}))
    routes.update(item.split("=", 1) for item in args.link)
    names = delivery(case["_contract"], routes)
    result, links = bind(case, facts(names, summary, record["dpi"], case["_contract"]), args.link)
    with Scratch(dir=work) as folder:
        release = Path(folder)
        for fmt, data in images.items():
            save(release/names[fmt], data)
        save(release/names["caption"], caption(case, summary))
        save(release/names["index"], dict(record, links=links))
        for name, data in supplements(names, case, summary, seals, links).items():
            save(release/name, data)
        confirm_delivery(release, names.values(), case, result)
        save(release/"result.json", result)
        command = [sys.executable, "-B", Path(__file__).with_name("audit_figure.py"), "--inbox", root,
                   "--stage", work, "--candidate", "--publish", release]
        if args.spec:
            command.extend(["--spec", args.spec])
        ensure(subprocess.run(command).returncode == 0 and hashes(root) == seals, "Figure audit did not pass")
        install(release, dest)
    print(f"Audited {summary['kind']} for {summary['n']} observations at {record['dpi']} dpi")


def run(args):
    root, work, dest, case, seals = begin(args)
    dpi = case.get("dpi", 300)
    ensure(type(dpi) is int and 300 <= dpi <= 600, "Use an integer print resolution from 300 to 600 dpi")

    def analyze(part):
        return summarize(attachment(root, seals, part["source"]), part)

    if "panels" in case:
        parts = [analyze(part) for part in case["panels"]]
        summary = dict(kind="panels", error="none", n=sum(p["n"] for p in parts), panels=parts)
    else:
        summary = analyze(case)
    profile = dict(summary, source_hashes=seals, spec_sha256=spec_hash(case["_spec"]))
    file = work/"profile.json"
    build = args.command in ("build", "run")
    if build or args.command == "profile":
        save(file, profile)
        print(f"Verified {summary['n']} observations and {facts({}, summary, dpi)['point_count']} plotted values")
    if build or args.command == "render-chart":
        from _chart import draw
        if file.exists():
            ensure(read(file) == profile, "Profile changed. Profile the current source again.")
        else:
            save(file, profile)
        svg = draw(case, summary)
        png, renderer = print_png(svg, dpi)
        images = dict(svg=svg, png=png, pdf=vector_page(svg))
        for fmt, data in images.items():
            save(work/("figure."+fmt), data)
        save(work/"render.json", draft(case, summary, seals, images, renderer))
        print(f"Rendered editable SVG, vector PDF and {dpi} dpi PNG via {renderer}")
    if build or args.command == "write-caption":
        publish(args, (root, work, dest), case, seals, summary)
    ensure(hashes(root) == seals, "Input evidence changed during chart production")


def parser():
    cli = argparse.ArgumentParser(description="Profile and visualize clinical measurements for publication.",
                                  epilog="Use --finalize-values FILE with the same roots to resolve pending fields.")
    shared = argparse.ArgumentParser(add_help=False)
    paths(shared)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect", parents=[shared], help="inventory tables, columns and dictionaries")
    commands.add_parser("profile", parents=[shared], help="check rows and summarize every plotted value")
    commands.add_parser("render-chart", parents=[shared], help="render an editable SVG, PDF and PNG")
    for name, aliases, description in (("write-caption", [], "generate caption, audit and publish"),
                                       ("build", ["run"], "profile, render, audit and publish")):
        finish = commands.add_parser(name, aliases=aliases, parents=[shared], help=description)
        finish.add_argument("--link", action="append", default=[], help="exact result field=evidence selector")
    return cli


def _main():
    try:
        run(parser().parse_args())
    except (ArithmeticError, AttributeError, IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError,
            csv.Error, sqlite3.Error, struct.error, zlib.error) as exc:
        print(f"Figure production stopped: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(_main))

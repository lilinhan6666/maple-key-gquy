import sys; sys.dont_write_bytecode = True

"""Pixel-coordinate guide and evidence for the optional clean-plate route."""
import argparse
from pathlib import Path

from _adaptive import png
from _pixels import load_art, normalized
from _proof_inputs import checksum, commit, require, unpack

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    Image = ImageChops = ImageDraw = None


def grid(image, step):
    require(Image is not None and step > 0, "Use a positive pixel step and install Pillow")
    canvas = image.convert("RGBA")
    lines = Image.new("RGBA", canvas.size)
    pen = ImageDraw.Draw(lines)
    for axis, maximum in enumerate(canvas.size):
        for n in range(0, maximum, step):
            segment = (0, n, canvas.width, n) if axis else (n, 0, n, canvas.height)
            pen.line(segment, fill=(0, 109, 195, 150))
            origin = (2, n + 2) if axis else (n + 2, 2)
            pen.text(origin, str(n), fill="white", stroke_width=1, stroke_fill="#003952")
    return Image.alpha_composite(canvas, lines).convert("RGB")


def under_work(path, work):
    return path if path.is_absolute() or path.is_file() else work/path


def typeset(opts, root, work, source, labels, font):
    from _lettering import authorized_mask, typeset_clean
    plate = opts.clean if opts.clean is not True else (opts.revision or Path("clean.png"))
    plate = under_work(plate, work)
    require(plate.resolve().parent == work and plate.name != "touched.png" and not plate.is_symlink(),
            "Use a separate clean plate under work")
    clean = load_art(plate)
    if clean.size != source.size:
        clean = normalized(source, clean)
    mask = None
    if opts.mask:
        file = under_work(opts.mask, work)
        require(file.is_file() and not file.is_symlink(), "Missing clean-plate mask")
        with Image.open(file, formats=["PNG"]) as supplied:
            mask = supplied.convert("RGBA") if "transparency" in supplied.info else supplied.copy()
    report = {}
    if opts.font_index is not None:
        font = dict(font, font_index=opts.font_index)
    output = typeset_clean(source, clean, labels, font, root, opts.key, opts.font, report=report, mask=mask)
    authorized = authorized_mask(source.size, labels, root, opts.key, mask=mask)
    commit(work/"authorized.png", png(authorized))
    commit(work/"touched.png", png(output))
    report.update(image_sha256=checksum(work/"touched.png"), mask_sha256=checksum(work/"authorized.png"),
                  source_sha256=checksum(work/"original.png"), keys=opts.key, mask_supplied=mask is not None)
    commit(work/"clean_review.json", report)
    return work/"touched.png"


def clean_record(work, digest):
    path = work/"clean_review.json"
    if path.is_file():
        report = unpack(path)
        if report.get("image_sha256") == digest and report.get("source_sha256") == checksum(work/"original.png"):
            return report
    return None


def check_lock(work, root, source, final, labels, record, stats):
    """Recompute the authorized superset and count changed bytes in every channel."""
    from _lettering import authorized_mask
    path = work/"authorized.png"
    require(checksum(path) == record["mask_sha256"], "The authorized mask changed")
    with Image.open(path, formats=["PNG"]) as image:
        mask = image.convert("L")
    allowed = authorized_mask(source.size, labels, root, record["keys"],
                              mask=mask if record.get("mask_supplied") else None)
    require(mask.size == source.size == final.size and source.mode == final.mode and
            not ImageChops.subtract(mask, allowed).getbbox(), "Mask exceeds the approved edits")
    bands = ImageChops.difference(source, final).split()
    peak = bands[0]
    for band in bands[1:]:
        peak = ImageChops.lighter(peak, band)
    outside = mask.point(lambda level: 0 if level else 255)
    changed = sum(peak.histogram(outside)[1:])
    require(changed == 0, "Corrupt clean-plate figure outside the authorized mask")
    stats.update(outside_changed_pixels=changed, clean_plate=record)
    stats.setdefault("warnings", []).extend(record.get("warnings", []))


if __name__ == "__main__":
    argparse.ArgumentParser(description="Pixel grid and clean plate evidence.").parse_args()

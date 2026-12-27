import sys; sys.dont_write_bytecode = True

"""Route clinical figure edits and verify localized repairs on the original pixel grid."""
import argparse
import hashlib
import io
import json
import re

from _pixels import clip_keys, load_art, prompt_line, white
from _proof_inputs import checksum, commit, require, same, unpack

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    Image = None


def png(image):
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


def safe_folder(work, name):
    folder = work/name
    require(not folder.is_symlink() and folder.resolve().parent == work, "Use a local evidence directory")
    folder.mkdir(exist_ok=True)
    return folder


def route(labels, terms):
    edits = [row for row in labels if row["action"] != "keep" and not row.get("not_in_figure")]
    wide_formula = any((a["box"][2]-a["box"][0]) >= 4*(a["box"][3]-a["box"][1])
                       and re.search(r"[₀-₉⁰¹²³⁴-⁹⁺⁻µμΔ℃°±≤≥−×]", a["expected"]) for a in edits)
    return {"route": "full_canvas",
            "wide_formula": bool(wide_formula), "keys": [item["key"] for item in edits],
            "max_rounds": 3, "repair_route": "context_crops"}


def crop_spec(record):
    left, top, right, bottom = record["box"]
    wide = max(right-left, bottom-top)
    pad = max(24, (wide+7)//8)
    side = wide+2*pad
    x0, y0 = (left+right-side)//2, (top+bottom-side)//2
    edge = min(3072, max(1024, 3*side))
    target = [round(v*edge/side) for v in (left-x0, top-y0, right-x0, bottom-y0)]
    return {"key": record["key"], "box": record["box"], "origin": [x0, y0], "side": side,
            "edge": edge, "target_pixels": target, "return_file": record["key"]+".edited.png"}


def context_image(image, spec):
    x, y = spec["origin"]
    side = spec["side"]
    # White padding preserves the full border context of labels next to the canvas edge.
    square = Image.new("RGB", (side, side), "white")
    square.paste(white(image), (-x, -y))
    return square.resize((spec["edge"],)*2, getattr(Image, "Resampling", Image).LANCZOS)


def context(work, base, labels, keys, number, language, digest):
    candidates = {r["key"]: r for r in labels if r["action"] != "keep"}
    chosen = keys or list(candidates)
    require(0 < len(chosen) <= 2 and len(chosen) == len(set(chosen)) and set(chosen) <= candidates.keys(),
            "Choose one or two different editable keys")
    folder = safe_folder(work, f"crops-{number}")
    records = []
    for key in chosen:
        row = candidates[key]
        spec = crop_spec(row)
        source = folder/(key+".png")
        data = png(context_image(base, spec))
        commit(source, data)
        spec["context_sha256"] = hashlib.sha256(data).hexdigest()
        instruction = [f"Edit only the rectangle {spec['target_pixels']} in this square crop.",
                       "Preserve all context and return the same square canvas.",
                       "Target language " + language + ". " + prompt_line(row),
                       "Approved lines " + json.dumps(row["lines"], ensure_ascii=False)]
        commit(folder/(key+".txt"), "\n".join(instruction)+"\n")
        records.append(spec)
    commit(folder/"plan.json", {"round": number, "base_sha256": digest, "crops": records})


def composite(work, image, labels, number, digest):
    folder = safe_folder(work, f"crops-{number}")
    plan = unpack(folder/"plan.json")
    require(plan["base_sha256"] == digest and plan["round"] == number, "Stale context crop source")
    labels = {r["key"]: r for r in labels if r["action"] != "keep"}
    result = image.copy()
    keys = [r["key"] for r in plan["crops"]]
    require(1 <= len(keys) <= 2 and len(keys) == len(set(keys)), "Invalid crop count")
    for item in plan["crops"]:
        key = item["key"]
        spec = crop_spec(labels[key])
        spec["context_sha256"] = hashlib.sha256(png(context_image(image, spec))).hexdigest()
        require(same(item, spec) and checksum(folder/(key+".png")) == spec["context_sha256"],
                "Changed crop coordinates or source image")
        patch = load_art(folder/spec["return_file"])
        require(patch.width == patch.height and patch.width >= spec["side"]//2, "Supply a clear square return")
        left, top, right, bottom = item["box"]
        x, y = item["origin"]
        rect = (left-x, top-y, right-x, bottom-y)
        tile = white(patch).resize((item["side"],)*2, getattr(Image, "Resampling", Image).LANCZOS).crop(rect)
        require(tile.size == (right-left, bottom-top), "Invalid crop geometry")
        # Feather inwards only. Pixels outside the approved target remain byte-identical.
        mask = Image.new("L", tile.size, 255)
        draw = ImageDraw.Draw(mask)
        for offset, strength in enumerate((85, 170)):
            if min(tile.size) > 2*(offset+1):
                draw.rectangle((offset, offset, tile.width-1-offset, tile.height-1-offset),
                               outline=strength, width=1)
        require(ImageChops.difference(white(image).crop(tuple(item["box"])), tile).getbbox(),
                "Unchanged crop was returned")
        result.paste(tile.convert(image.mode), (left, top), mask)
    return result


def touch_up(candidate, digest, plan, labels):
    """A bounded repair on an existing candidate, never a replacement for the original edit."""
    require(set(plan) == {"image_sha256", "repairs"} and plan["image_sha256"] == digest,
            "The repair approval must name this edited PNG")
    edits = {r["key"]: r["box"] for r in labels if r["action"] != "keep"}
    repairs = plan["repairs"]
    require(type(repairs) is list and 1 <= len(repairs) <= 32, "Approve 1–32 local corrections")
    result = candidate.copy()
    for step in repairs:
        a, b, c, d = edits[step["key"]]
        box = step["box"]
        require(type(box) is list and len(box) == 4 and all(type(k) is int for k in box), "Use integer bounds")
        x, y, r, s = box
        require(a <= x < r <= c and b <= y < s <= d and (r-x)*(s-y) <= 1024,
                "Keep each surgical repair inside its label and within 1024 pixels")
        if set(step) == {"key", "box", "rgb"}:
            rgb = step["rgb"]
            require(type(rgb) is list and len(rgb) == 3 and all(type(k) is int and 0 <= k <= 255 for k in rgb),
                    "Use three RGB bytes")
            result.paste(tuple(rgb), tuple(box))
        else:
            require(set(step) == {"key", "box", "clone_from"}, "Choose rgb or clone_from")
            u, v = step["clone_from"]
            require(type(u) is type(v) is int and 0 <= u <= candidate.width-(r-x)
                    and 0 <= v <= candidate.height-(s-y), "Unknown donor pixel")
            result.paste(candidate.crop((u, v, u+r-x, v+s-y)), (x, y))
    require(result.tobytes() != candidate.tobytes(), "The requested correction has no visible effect")
    return result


def _proof_windows(size, labels):
    """Split large regions into full-resolution crops. Share a canvas scan across unlocated terms."""
    present = [row for row in labels if not row.get("not_in_figure")]
    regions = [(row["key"], row["box"]) for row in present
               if not row.get("unlocated") and row.get("box")]
    if not present or len(regions) != len(present):
        regions.append((None, (0, 0, *size)))
    for key, (left, top, right, bottom) in regions:
        # Bound a 3× before/after/delta triptych to ~3.8 MP even on wide banners.
        # Distribute remainders over all pieces instead of leaving a sliver at the edge.
        columns, rows = (right-left+479)//480, (bottom-top+287)//288
        for row in range(rows):
            for col in range(columns):
                x = left + (right-left)*col//columns
                y = top + (bottom-top)*row//rows
                r = left + (right-left)*(col+1)//columns
                b = top + (bottom-top)*(row+1)//rows
                yield key, (x, y, r, b)


def proof_strip(before, after, box):
    """Show source, publication and absolute RGB difference with no interpolation."""
    left, middle = before.crop(box), after.crop(box)
    w, h = left.size
    triptych = Image.new("RGB", (3*w, h))
    triptych.paste(left)
    triptych.paste(middle, (w, 0))
    triptych.paste(ImageChops.difference(left, middle), (2*w, 0))
    return triptych.resize((9*w, 3*h), getattr(Image, "Resampling", Image).NEAREST)


def _write_strips(work, before, after, labels):
    folder = safe_folder(work, "audit_strips")
    w, h = before.size

    def write(path, key, box):
        data = png(proof_strip(before, after, box))
        commit(path, data)
        return {"path": "audit_strips/"+path.name, "key": key, "box": list(box),
                "sha256": hashlib.sha256(data).hexdigest()}

    strips, margins = [], []
    for index, (key, box) in enumerate(_proof_windows(before.size, labels), 1):
        if key is not None:
            x, y, r, b = box
            box = (max(0, x-12), max(0, y-12), min(w, r+12), min(h, b+12))
        strips.append(write(folder / f"strip-{index:04d}.png", key, box))
    width = min(w, 240, max(80, w//8))
    for edge, left in (("left", 0), ("right", w-width)):
        path = folder / f"margin-{edge}.png"
        if 5*w >= 9*h:
            margins.append(write(path, None, (left, 0, left+width, h)))
        elif path.is_file() and not path.is_symlink():
            path.unlink()
    # Do not show crops from an older, longer plan on a subsequent review.
    for path in folder.glob("strip-*.png"):
        match = re.fullmatch(r"strip-([0-9]{4,})\.png", path.name)
        if match and int(match[1]) > len(strips) and path.is_file() and not path.is_symlink():
            path.unlink()
    return strips, margins


def diagnostics(work, before, after, labels, digest, number):
    delta = ImageChops.difference(before, after)
    channels = delta.split()
    maximum = ImageChops.lighter(channels[0], ImageChops.lighter(channels[1], channels[2]))
    commit(work/"diff_heatmap.png", png(Image.merge("RGB", (maximum, maximum.point(lambda x: x//3),
                                                           Image.new("L", maximum.size)))))
    folder = safe_folder(work, "audit_tiles")
    legacy = safe_folder(work, "tiles")
    tiles = []
    w, h = before.size
    for j in range(2):
        for i in range(2):
            box = (i*w//2, j*h//2, max(1, (i+1)*w//2), max(1, (j+1)*h//2))
            name = f"tile-{j+1}-{i+1}.png"
            tile = after.crop(box)
            pair = Image.new("RGB", (2*tile.width, tile.height))
            pair.paste(before.crop(box))
            pair.paste(tile, (tile.width, 0))
            data = png(pair)
            commit(folder/name, data)
            commit(legacy/name, data)
            tiles.append({"path": "audit_tiles/"+name, "box": list(box), "sha256": hashlib.sha256(data).hexdigest()})
    strips, margins = _write_strips(work, before, after, labels)
    clipped = clip_keys(before, after, labels)
    unchanged = [r["key"] for r in labels if r["action"] != "keep" and not r.get("not_in_figure")
                 and maximum.crop(tuple(r.get("box") or (0, 0, w, h))).getextrema()[1] <= 12]
    report = {"round": number, "candidate_sha256": digest, "tile_grid": [2, 2], "tiles": tiles,
              "strip_zoom": 3, "strips": strips, "margin_strips": margins,
              "edge_clip_2px": clipped, "unchanged": unchanged,
              "repair_keys": sorted(set(clipped+unchanged))}
    commit(work/"tile_review.json", report)
    return report


if __name__ == "__main__":
    argparse.ArgumentParser(description="Clinical figure region editing and isolated review utilities.").parse_args()

import sys; sys.dont_write_bytecode = True

import argparse
import io
import math
import re
import unicodedata

try:
    from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat
except ImportError:
    Image = None


_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def fold(text):
    """Ignore ordinary layout whitespace without mapping any printed code point."""
    # A line wrap within continuous Han lettering inserts no word boundary.
    text = re.sub(rf"(?<={_HAN.pattern})[ \t]*[\r\n]+[ \t]*(?={_HAN.pattern})", "", text)
    return re.sub(r"[ \t\r\n\f\v]+", " ", text).strip(" ")


def check(value, message):
    if not value:
        raise ValueError(message)


def load_art(path):
    check(Image is not None, "Install Pillow for image inspection")
    check(path.is_file() and not path.is_symlink(), "Expected a regular image")
    with Image.open(path, formats=["PNG", "JPEG"]) as opened:
        check(getattr(opened, "n_frames", 1) == 1, "Supply a single still image")
        check(opened.mode in ("RGB", "RGBA", "P", "1", "L", "LA", "CMYK"), "Unsupported image encoding")
        image = ImageOps.exif_transpose(opened)
        if image.mode != "RGBA" and ("transparency" in image.info or image.mode == "LA"):
            image = image.convert("RGBA")
        elif image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGB")
        image.load()
        return image.copy()


def white(image):
    if image.mode == "RGB":
        return image.copy()
    return Image.alpha_composite(Image.new("RGBA", image.size, "white"), image.convert("RGBA")).convert("RGB")


def canonical_png(path, image):
    """Remove non-image metadata, retaining an ordinary reviewed PNG byte for byte."""
    if path.suffix.lower() == ".png" and image.mode in ("RGB", "RGBA"):
        with Image.open(path) as opened:
            if (opened.format == "PNG" and opened.mode == image.mode and not opened.info
                    and opened.size == image.size and opened.tobytes() == image.tobytes()):
                return path.read_bytes()
    clean = Image.frombytes(image.mode, image.size, image.tobytes())
    data = io.BytesIO()
    clean.save(data, format="PNG")
    return data.getvalue()


def normalized(source, candidate):
    w, h = source.size
    x, y = candidate.size
    check(20 * abs(x*h-y*w) <= y*w, "Aspect ratio changed by more than five percent")
    return white(candidate).resize((w, h), getattr(Image, "Resampling", Image).BILINEAR)


def prompt_line(entry):
    action = entry["action"]
    if action == "erase":
        return "Erase only the named lettering. Reconstruct the local background without ghost marks."
    if action == "keep":
        return "Preserve this reference label and its position."
    if action == "wrap":
        return "Remove the old title without ghost marks. Place exactly the two balanced lines below without clipping curves or arrows."
    special = re.compile(r"[₀-₉⁰¹²³⁴-⁹⁺⁻µμΔ℃°±≤≥−′×]")
    if special.search(entry["expected"]):
        symbols = dict.fromkeys(special.findall(entry["expected"]))
        guide = ", ".join(f"{c} ({unicodedata.name(c)})" for c in symbols)
        return "Retain every literal symbol, subscript, sign, unit and numerical qualifier. Check " + guide + "."
    return "Apply the approved spelling or glossary wording exactly, with no additional translation."


def _grid_size(size):
    w, h = size
    if 5 * max(w, h) < 9 * min(w, h):
        return (64, 64)
    short = max(16, round(96 * min(w, h) / max(w, h)))
    return (96, short) if w >= h else (short, 96)


def scores(a, b, mask):
    """Use premultiplied box means. Never treat hidden bytes or excluded labels as background."""
    size = _grid_size(a.size)
    box = getattr(Image, "Resampling", Image).BOX
    tiles = []
    for original in (a, b):
        rgba = original.filter(ImageFilter.GaussianBlur(.65)).convert("RGBA")
        rgba.putalpha(mask)
        tiles.append(rgba.resize(size, box))
    valid = tiles[0].getchannel("A").tobytes()
    if not any(valid):
        # A very narrow margin can vanish on reduction. Fall back to the whole grid.
        return scores(a, b, Image.new("L", a.size, 255))
    if 255 in valid:
        # Fractional edge tiles can acquire rounding error during premultiplication.
        valid = bytes(255 if opacity == 255 else 0 for opacity in valid)

    def values(tile, mode):
        raw = tile.convert(mode).tobytes()
        stride = 1 if mode == "L" else 3
        return [v for i, v in enumerate(raw) if valid[i//stride]]

    def similarity(mode):
        x, y = [values(t, mode) for t in tiles]
        n = len(x)
        xx = sum(v*v for v in x)
        yy = sum(v*v for v in y)
        xy = sum(u*v for u, v in zip(x, y))
        if mode == "L":
            sx, sy = sum(x), sum(y)
            xx, yy, xy = n*xx-sx*sx, n*yy-sy*sy, n*xy-sx*sy
        if max(max(x)-min(x), max(y)-min(y)) <= 2:
            return 1.0
        if not xx or not yy:
            return 1.0 if max(abs(u-v) for u, v in zip(x, y)) <= 12 else 0.0
        return xy/math.sqrt(xx*yy)

    # Estimate color from foreground ink only. White panels should not dominate a thin curve.
    rgb = [tile.convert("RGB").tobytes() for tile in tiles]
    foreground = [i for i, alpha in enumerate(valid) if alpha and
                  any(min(data[i*3:i*3+3]) < 249 for data in rgb)]
    vectors = [[255-data[3*i+k] for i in foreground for k in range(3)] for data in rgb]
    x, y = vectors
    norm = math.sqrt(sum(v*v for v in x)*sum(v*v for v in y))
    cosine = sum(u*v for u, v in zip(x, y))/norm if norm else float(x == y)
    return similarity("L"), cosine


THRESHOLDS = {"targeted_typo": (.88, .92), "formula_fix": (.88, .92),
              "glossary_translate": (.78, .85), "long_title_and_delete": (.84, .90)}


def _components(changes, padding):
    width, height = changes.size
    for (a, b, c, d), _ in _component_stats(changes):
        yield max(0, a-padding), max(0, b-padding), min(width, c+padding), min(height, d+padding)


def _component_stats(changes, hot=None):
    """Join 8-connected runs but count only original hot pixels, never the dilation."""
    data = changes.tobytes()
    samples = hot.tobytes() if hot is not None else None
    width, height = changes.size
    runs = re.compile(rb"[^\x00]+")
    previous, bounds = [], {}
    next_id = 0
    # Only components with ink in the preceding row can still grow. A blank
    # sentinel row flushes the last set of components at the bottom edge.
    for y in range(height + 1):
        parent = {}

        def root(index):
            while index in parent:
                index = parent[index]
            return index

        start = y * width
        current = []
        cursor = 0
        for span in runs.finditer(data, start, start + width):
            left, right = span.start() - start, span.end() - start
            while cursor < len(previous) and previous[cursor][1] < left:
                cursor += 1
            idx = next_id
            next_id += 1
            box = (left, y, right, y + 1)
            count = right-left if samples is None else samples.count(b"\xff", span.start(), span.end())
            pos = cursor
            while pos < len(previous) and previous[pos][0] <= right:
                other = root(previous[pos][2])
                pos += 1
                if other == idx:
                    continue
                (a, b, c, d), n = bounds.pop(other)
                count += n
                if idx > other:
                    parent[idx] = other
                    idx = other
                else:
                    parent[other] = idx
                box = (min(a, box[0]), min(b, box[1]), max(c, box[2]), max(d, box[3]))
            bounds[idx] = box, count
            current.append((left, right, idx))
        previous = [(a, b, root(idx)) for a, b, idx in current]
        active = {idx for _, _, idx in previous}
        for idx in bounds.keys() - active:
            yield bounds.pop(idx)


def _flat_background(tile):
    """Estimate a smooth border only where almost the entire rim agrees."""
    w, h = tile.size
    if min(w, h) < 4:
        return None
    rim = Image.new("L", tile.size, 255)
    rim.paste(0, (1, 1, w-1, h-1))
    size = rim.histogram()[255]
    color = []
    for channel in tile.convert("RGB").split():
        bins = channel.histogram(rim)
        count = 0
        for value, quantity in enumerate(bins):
            count += quantity
            if count * 2 >= size:
                break
        if sum(bins[max(0, value-12):value+13])*100 < 96*size:
            return None
        color.append(value)
    return tuple(color)


def _ink_mask(tile, background, noise):
    delta = ImageChops.difference(tile.convert("RGB"), Image.new("RGB", tile.size, background))
    a, b, c = delta.split()
    peak = ImageChops.lighter(a, ImageChops.lighter(b, c))
    return peak.point([255 if value > noise else 0 for value in range(256)])


def _smooth_erasures(original, result, labels):
    """Neutralize low-amplitude seams on solid fills. Never paint over residual ink."""
    smoothed = []
    for row in labels:
        if row["action"] != "erase" or row.get("unlocated") or not row.get("box") or row.get("not_in_figure"):
            continue
        rect = tuple(row["box"])
        old, tile = original.crop(rect), result.crop(rect)
        if any(image.mode == "RGBA" and image.getchannel("A").getextrema()[0] < 255 for image in (old, tile)):
            continue
        fill = _flat_background(old)
        if fill is None:
            continue
        # Only near-background samples inside this deletion are eligible. Feather
        # from the original rim to the returned fill without softening nearby ink.
        eligible = ImageChops.invert(_ink_mask(tile, fill, 12))
        edge = Image.new("L", tile.size, 255)
        if min(tile.size) > 12:
            edge.paste(0, (6, 6, tile.width-6, tile.height-6))
            edge = edge.filter(ImageFilter.GaussianBlur(3))
        mask = ImageChops.darker(edge, eligible)
        result.paste(Image.new(result.mode, tile.size, fill), rect, mask)
        smoothed.append(row.get("key", "region"))
    return smoothed


def _outer_ring(image, box):
    x, y, r, b = box
    left, top = max(0, x-3), max(0, y-3)
    tile = image.crop((left, top, min(image.width, r+3), min(image.height, b+3)))
    ring = Image.new("L", tile.size, 255)
    ring.paste(0, (x-left, y-top, r-left, b-top))
    return tile, ring


def _paper(tile, ring, noisy=False):
    mask = ring if ring.getbbox() else None
    medians = ImageStat.Stat(tile, mask).median
    if noisy:
        # A finite sample of a broad, noisy fill can put the median one or two
        # levels off centre. Keep the nearest median covering the most samples
        # within ±18. A flat rim with isolated line colours stays unchanged.
        for index, channel in enumerate(tile.split()):
            bins = channel.histogram(mask)
            mid = medians[index]
            if sum(n > 0 for n in bins[max(0, mid-24):mid+25]) >= 20:
                near = range(max(0, mid-5), min(256, mid+6))
                medians[index] = max(near, key=lambda v: (sum(bins[max(0, v-18):v+19]), -abs(v-mid)))
    return tuple(medians)


def _ring_paper(image, box):
    """Sample the visible paper outside a label using a three-pixel ring."""
    return _paper(*_outer_ring(image, box))


def _boundary_ink(mask):
    """Separate pixels connected to any box edge, including diagonal line segments."""
    w, h = mask.size
    data = bytearray(mask.tobytes())
    crossing = bytearray(len(data))
    stack = []

    def visit(index):
        if data[index]:
            data[index] = 0
            crossing[index] = 255
            stack.append(index)

    for x in range(w):
        visit(x)
        visit(len(data)-w+x)
    for y in range(1, h-1):
        visit(y*w)
        visit(y*w+w-1)
    while stack:
        index = stack.pop()
        y, x = divmod(index, w)
        for yy in range(max(0, y-1), min(h, y+2)):
            for xx in range(max(0, x-1), min(w, x+2)):
                visit(yy*w+xx)
    return (Image.frombytes("L", mask.size, bytes(crossing)),
            Image.frombytes("L", mask.size, bytes(data)))


def _erase_defects(before, after, box, key):
    old, edited = before.crop(box), after.crop(box)
    tile, ring = _outer_ring(before, box)
    orig_paper = _paper(tile, ring)
    edited_paper = _paper(*_outer_ring(after, box), noisy=True)
    text = _ink_mask(old, orig_paper, 24)
    if _ink_mask(tile, orig_paper, 28).histogram(ring)[255] >= 4:
        crossing, text = _boundary_ink(text)
        count = crossing.histogram()[255]
        if count >= 8:
            retained = _ink_mask(edited, edited_paper, 24).histogram(crossing)[255]
            if retained * 5 < count and max(ImageStat.Stat(edited).stddev) < 2.5:
                yield {"code": "ERASE_CUT_LINE", "key": key,
                       "detail": f"Flat deletion cut a crossing line ({retained}/{count} ink pixels retained)."}
    total = text.histogram()[255]
    residual = _ink_mask(edited, edited_paper, 18).histogram(text)[255]
    if residual >= 4 and residual * 100 >= 8 * total:
        yield {"code": "RESIDUAL_ERASE_INK", "key": key,
               "detail": f"Residual lettering after deletion ({residual}/{total} ink pixels)."}


def _unmatched(one, other):
    """Distance to the other full canvas's per-channel range within two pixels."""
    low = other.filter(ImageFilter.MinFilter(5))
    high = other.filter(ImageFilter.MaxFilter(5))
    distance = ImageChops.lighter(ImageChops.subtract(low, one), ImageChops.subtract(one, high))
    red, green, blue = distance.split()
    return ImageChops.lighter(red, ImageChops.lighter(green, blue))


def _pixel_defects(before, after, labels, exterior, unlocated, strict, delta, notes):
    threshold = 12 if strict else 45
    hot = delta.point([0] * (threshold+1) + [255] * (255-threshold))
    outside = ImageChops.darker(hot, exterior)
    defects, erasures = [], []
    if outside.getbbox():
        joined = outside if strict else outside.filter(ImageFilter.MaxFilter(3))
        box, count = max(_component_stats(joined, None if strict else outside), key=lambda item: item[1])
        if count >= (16 if strict else 24):
            detail = f"{count} changed pixels clustered outside editable boxes near {box}."
            if unlocated:
                notes.append("OUTSIDE_EDIT_DRIFT: " + detail + " Check unlocated edits on the strips.")
            else:
                defects.append({"code": "OUTSIDE_EDIT_DRIFT", "key": "canvas", "detail": detail})
    for row in labels:
        if row.get("not_in_figure") or row.get("unlocated") or not row.get("box"):
            continue
        key, box = row.get("key", "region"), tuple(row["box"])
        if row["action"] == "keep":
            tile = hot.crop(box)
            count = tile.histogram()[255]
            if count >= max(4 if strict else 12, int(.005 * tile.width * tile.height)):
                defects.append({"code": "RETAINED_LABEL_MUTATED", "key": key,
                                "detail": f"A protected label changed ({count} pixels)."})
        elif row["action"] == "erase":
            erasures.append(key)
            defects.extend(_erase_defects(before, after, box, key))
        else:
            old = before.crop(box)
            background = _flat_background(old)
            if background is not None and _ink_mask(old, background, 32).getbbox():
                if not _ink_mask(after.crop(box), _ring_paper(after, box), 32).getbbox():
                    notes.append("The target lettering is blank: " + key)
    for issue in defects:
        notes.append(f"{issue['code']}: {issue['detail']} Label: {issue['key']}")
    return defects, erasures


def _median_delta(reference, returned, mask):
    """Median of paired RGB differences, excluding edits and unsupported pixels."""
    total = mask.histogram()[255]
    if not total:
        return (0, 0, 0)
    bins = ImageChops.subtract(reference, returned, offset=128).histogram(mask)
    offsets = []
    for channel in range(3):
        count = 0
        for level, n in enumerate(bins[channel*256:(channel+1)*256]):
            count += n
            if 2 * count >= total:
                break
        # Large jumps at a patch boundary indicate different artwork, not drift.
        offsets.append(level - 128 if abs(level - 128) <= 32 else 0)
    return tuple(offsets)


def _tint(image, offsets):
    tables = [max(0, min(255, value + bias)) for bias in offsets for value in range(256)]
    if image.mode == "RGBA":
        tables.extend(range(256))
    return image.point(tables)


def _registration(reference, returned, labels, radius=4):
    """Find the correction with minimum RGB MAE on a fixed, common interior."""
    width, height = reference.size
    if min(width, height) <= 8:
        return (0, 0)
    interior = (4, 4, width-4, height-4)
    fixed = reference.crop(interior)
    outside = Image.new("L", fixed.size, 255)
    unlocated = not labels
    for row in labels:
        if row.get("action") == "keep" or row.get("not_in_figure"):
            continue
        if row.get("unlocated") or not row.get("box"):
            unlocated = True
        else:
            x, y, r, b = row["box"]
            # Four-pixel margin around the target, in interior coordinates.
            outside.paste(0, (x-8, y-8, r, b))
    if not outside.getbbox() or all(lo == hi for lo, hi in fixed.getextrema()):
        return (0, 0)
    bias = _median_delta(fixed, returned.crop(interior), outside)
    if any(bias):
        returned = _tint(returned, bias)

    def moved(dx, dy):
        return returned.crop((4-dx, 4-dy, width-4-dx, height-4-dy))

    # Keep thin axis lines. A regular decimated sampling grid can miss them all.
    offsets = sorted(((x, y) for x in range(-radius, radius+1) for y in range(-radius, radius+1)),
                     key=lambda pos: abs(pos[0]) + abs(pos[1]))

    def minimize(mask, cap):
        # All offsets share the same mask and denominator. Test zero first
        # so that ambiguous motions on flat panels do not displace lettering.
        cost = [min(value, cap) for value in range(256)] * 3
        best = None
        for dx, dy in offsets:
            hist = ImageChops.difference(fixed, moved(dx, dy)).histogram(mask)
            error = sum(n*c for n, c in zip(hist, cost))
            if best is None or error < best[0]:
                best = error, dx, dy
                if not error:
                    break
        return best[1:]

    if not unlocated:
        return minimize(outside, 255)
    # Without boxes, estimate once with bounded outlier influence. Exclude
    # changed ink at that alignment, then minimize ordinary MAE on the rest.
    initial = minimize(outside, 48)
    changed = _difference_mask(fixed, moved(*initial))
    if not changed.getbbox():
        return initial
    valid = _exclude_lettering(outside, changed)
    # A solid background has no registration landmarks. Prefer no correction
    # over moving an isolated newly wrapped title to match fragments of old ink.
    hist = fixed.histogram(valid)
    if all(sum(n > 0 for n in hist[k:k+256]) <= 1 for k in (0, 256, 512)):
        return (0, 0)
    return minimize(valid, 255)


def _difference_mask(before, after):
    r, g, b = ImageChops.difference(before, after).split()
    return ImageChops.lighter(r, ImageChops.lighter(g, b)).point([0]*13 + [255]*243)


def _exclude_lettering(mask, ink):
    """Estimate only small ink islands when the editor supplied no label boxes."""
    w, h = mask.size
    if ink.histogram()[255] * 100 > 45*w*h:
        return mask
    result = mask.copy()
    # Small isolated strokes of words can dominate the correlation of an
    # otherwise blank chart. Retain long connectors and panel-sized fills.
    for left, top, right, bottom in _components(ink, 0):
        width, height = right-left, bottom-top
        if (width <= max(24, w//5) and height <= max(16, h//6)
                and width*height <= max(100, w*h//50)):
            result.paste(0, (left-2, top-2, right+2, bottom+2))
    return result if result.histogram()[255] >= max(1, w*h//5) else mask


def _tone_match(original, model, changes, coverage):
    """Measure each patch against its own three-pixel ring, before feathering."""
    corrected = model.copy()
    offsets = []
    for box in _components(coverage, 0):
        old, new = original.crop(box), model.crop(box)
        rim = ImageChops.invert(changes.crop(box))
        if min(rim.size) > 6:
            rim.paste(0, (3, 3, rim.width-3, rim.height-3))
        # A transparent original does not provide a reliable background color.
        for tile in (old, new):
            if tile.mode == "RGBA":
                rim = ImageChops.darker(rim, tile.getchannel("A").point([0]*255 + [255]))
        delta = _median_delta(white(old), white(new), rim)
        if any(delta):
            corrected.paste(_tint(new, delta), box)
        offsets.append(list(delta))
    return corrected, offsets


def _feather(coverage, changes, radius):
    """Use exactly radius intermediate opacities, all inside the expanded footprint."""
    mask = Image.new("L", coverage.size)
    interior = coverage
    for step in range(1, radius+2):
        mask.paste(round(255*step/(radius+1)), (0, 0, *coverage.size), interior)
        if step <= radius:
            interior = interior.filter(ImageFilter.MinFilter(3))
    return ImageChops.lighter(mask, changes)


def _translated(original, full, dx, dy):
    if not (dx or dy):
        return full
    # Fill exposed edges from the original, never from the opposite edge.
    shifted = original.convert("RGBA" if "RGBA" in (original.mode, full.mode) else "RGB")
    shifted.paste(full.convert(shifted.mode), (dx, dy))
    return shifted


def composite_forbidden(scope):
    """Respect explicit capability_scope.json rules that forbid local pixel compositing."""
    if not isinstance(scope, dict):
        return False
    for flag in ("allow_composite", "allow_local_composite", "composite_allowed", "allow_patch_composite"):
        if scope.get(flag) is False:
            return True
    if scope.get("model_only") is True or scope.get("model_only_edit") is True:
        return True
    for key in ("forbidden_operations", "disallowed_operations", "prohibited_operations"):
        vals = scope.get(key)
        if isinstance(vals, list) and any(
                isinstance(v, str) and v.strip().lower() in ("composite", "local_composite", "pixel_composite", "patch_composite")
                for v in vals):
            return True
    return False


def composite_requested(case, scope):
    """Run local patch compositing only when explicitly requested and permitted by scope."""
    if composite_forbidden(scope):
        return False
    for doc in (case, scope):
        if not isinstance(doc, dict):
            continue
        if any(doc.get(k) is True for k in ("local_composite", "allow_local_composite", "composite_return")):
            return True
        mode = doc.get("composite_mode")
        if isinstance(mode, str) and mode.strip().lower() in ("local", "cluster", "local_patch", "on", "true"):
            return True
    return False


def _prepare(original, candidate, scenario, edit_mode, labels, exact, allow_composite=True):
    """Return the publication canvas and the aligned pre-composite audit canvas."""
    check(Image is not None, "Install Pillow to composite a reviewed edit")
    check(scenario in THRESHOLDS, "Unknown edit scenario")
    check(edit_mode in ("full_frame", "local_patch"), "Unknown image edit mode")
    width, height = original.size
    x, y = candidate.size
    check(20 * abs(x*height-y*width) <= y*width, "Aspect ratio changed by more than five percent")
    resized = original.size != candidate.size
    info = {"applied": False, "resized": resized, "threshold": 12, "clusters": 0,
            "padding_px": 10, "feather_px": 3, "source_size": list(original.size),
            "candidate_size": list(candidate.size), "shift": [0, 0]}
    full = candidate.resize(original.size, getattr(Image, "Resampling", Image).BILINEAR) if resized else candidate.copy()
    bypass = ("exact_mask" if exact else "local_patch" if edit_mode == "local_patch" else
              "glossary_translate" if scenario == "glossary_translate" else
              "direct_full_canvas" if not allow_composite else None)
    reference, visible = white(original), white(full)
    dx, dy = (0, 0) if bypass else _registration(reference, visible, labels)
    shifted = _translated(original, full, dx, dy)
    if shifted is not full:
        visible = white(shifted)
    changes = _difference_mask(reference, visible)
    count, area = changes.histogram()[255], width * height
    if not bypass and count * 100 >= 90 * area and any(lo != hi for lo, hi in reference.getextrema()):
        # A small coherent exposure step >12 would tag the entire panel. Only
        # treat it as exposure if at least 90% of the canvas agrees.
        bias = _median_delta(reference, visible, Image.new("L", original.size, 255))
        if any(bias):
            balanced = _translated(original, _tint(full, bias), dx, dy)
            localized = _difference_mask(reference, white(balanced))
            adjusted_count = localized.histogram()[255]
            if adjusted_count * 100 <= 10 * area:
                changes, count = localized, adjusted_count
                shifted, visible = balanced, white(balanced)
                info["global_tone_rgb"] = list(bias)
    info.update(changed_pixels=count, changed_ratio=round(count/area, 10))
    if bypass or 100 * count > 45 * area:
        info["reason"] = bypass or "widespread_changes"
        return full, info, full
    info["shift"] = [dx, dy]
    if not count:
        # Retain low-contrast corrections for visual inspection.
        info.update(reason="no_significant_change", applied=bool(dx or dy or info.get("global_tone_rgb")))
        return shifted, info, shifted

    coverage = Image.new("L", original.size)
    for box in _components(changes, info["padding_px"]):
        coverage.paste(255, box)
    # Newly exposed edges came from the original, with no camera bias. Do not
    # include those pixels in a ring estimate or retint them at the canvas rim.
    support = (max(dx, 0), max(dy, 0), width + min(dx, 0), height + min(dy, 0))
    if dx or dy:
        bounded = Image.new("L", original.size)
        bounded.paste(coverage.crop(support), support)
        coverage = bounded
    foreground = shifted.convert("RGBA") if original.mode == "RGBA" else visible
    foreground, offsets = _tone_match(original, foreground, changes, coverage)
    weight = _feather(coverage, changes, info["feather_px"])
    if original.mode == "RGBA":
        alpha = ImageChops.difference(original.getchannel("A"), foreground.getchannel("A"))
        weight = Image.composite(changes, weight, alpha.point([0] + [255]*255))
    info.update(applied=True, clusters=len(offsets), tone_offsets_rgb=offsets, reason="localized_edits")
    result = Image.composite(foreground, original, weight)
    info["smoothed_erase_edges"] = _smooth_erasures(original, result, labels)
    return result, info, foreground


def cluster_return(original, candidate, scenario, edit_mode="full_frame", labels=()):
    """Composite localized changes; retain the entire resized panel for large edits."""
    result, details, _ = _prepare(original, candidate, scenario, edit_mode, labels, False)
    return result, details


def reviewed_return(original, candidate, labels, scenario, *, exact=False, allow_composite=True):
    """Register before evaluating structure, then bind diagnostics to the native file."""
    result, info, aligned = _prepare(original, candidate, scenario, "full_frame", labels, exact,
                                     allow_composite=allow_composite)
    _, raw = native_review(original, aligned, labels, scenario, strict_exterior=exact)
    if info["resized"]:
        raw["aspect_drift"] = _size_review(original, candidate, raw["warnings"])
    return result, info, raw


def clip_keys(before, after, labels):
    """Find high-contrast changes intersecting the two-pixel image perimeter."""
    w, h = before.size
    bands = ImageChops.difference(before, after).split()
    delta = ImageChops.lighter(bands[0], ImageChops.lighter(bands[1], bands[2]))
    if min(w, h) > 4:
        delta.paste(0, (2, 2, w-2, h-2))
    if delta.getextrema()[1] <= 64:
        return []
    issues = []
    for row in labels:
        if row["action"] == "keep" or row.get("not_in_figure") or row.get("unlocated") or not row.get("box"):
            continue
        if delta.crop(tuple(row["box"])).getextrema()[1] > 64:
            issues.append(row.get("key", "region"))
    return issues or ["canvas"]


def _flat_grid_tone(before, after, mask):
    """A uniform paper grid has no edges to register. Bound every sample."""
    if not mask.getbbox():
        return None
    reference = ImageStat.Stat(before, mask).extrema
    if any(low != high for low, high in reference):
        return None
    returned = ImageStat.Stat(after, mask)
    offsets = []
    for (level, _), median, (low, high) in zip(reference, returned.median, returned.extrema):
        bias = level - median
        if abs(bias) > 20 or low < median-18 or high > median+18:
            return None
        offsets.append(bias)
    return tuple(offsets)


def _size_review(original, final, notes):
    w, h = original.size
    drift = abs(final.width*h - final.height*w) / (final.height*w)
    if final.size != original.size:
        notes.append(f"Resolution changed from {w}x{h} to {final.width}x{final.height}. Compared on the source grid.")
    if .02 < drift <= .05:
        notes.append(f"Aspect ratio drift of {drift:.2%}. Inspect margins and the placement of axis labels.")
    return drift


def native_review(original, final, labels, scenario="targeted_typo", strict_exterior=False):
    corr_min, cos_min = THRESHOLDS[scenario]
    notes = []
    before, after = white(original), normalized(original, final)
    w, h = before.size
    changed_size = final.size != original.size
    rgb = ImageChops.difference(before, after).split()
    maximum = ImageChops.lighter(ImageChops.lighter(rgb[0], rgb[1]), rgb[2])
    total = sum(maximum.histogram()[1:])
    # Keep the exact, unpadded mask for the historical RGB counters. Defect
    # detection and structural correlation require different safety margins.
    outside = Image.new("L", before.size, 255)
    padded, exterior = outside.copy(), outside.copy()
    unlocated = False
    for row in labels:
        if row["action"] == "keep" or row.get("not_in_figure"):
            continue
        if row.get("unlocated") or not row.get("box"):
            unlocated = True
            continue
        x, y, r, b = row["box"]
        outside.paste(0, (x, y, r, b))
        exterior.paste(0, (max(0, x-2), max(0, y-2), min(w, r+2), min(h, b+2)))
        padded.paste(0, (max(0, x-20), max(0, y-20), min(w, r+20), min(h, b+20)))
    if padded.histogram()[255] < max(1, w*h//50):
        padded = outside
    if original.mode == final.mode == "RGBA" and not changed_size:
        alpha = ImageChops.difference(original.getchannel("A"), final.getchannel("A"))
        if ImageChops.darker(alpha, outside).getbbox():
            notes.append("Alpha changed outside approved edits.")
    pixels = outside.histogram()[255]
    if not pixels:
        notes.append("The full canvas is editable. Structure is measured on the whole figure.")
        padded = Image.new("L", before.size, 255)
    error = sum(i*n for channel in rgb for i, n in enumerate(channel.histogram(outside)))
    histogram = maximum.histogram(outside)
    large = sum(histogram[33:])
    if error > 12 * 3 * pixels:
        notes.append("Mean RGB error outside edits exceeds 12.")
    # Allow antialiasing along existing edges, but do not let a thin missing curve hide in white space.
    excess = maximum.point(lambda n: 255 if n > 12 else 0)
    if min(w, h) > 4 and excess.histogram()[255] < w*h//4:
        # A sparse edge speck on a flat panel can make Pearson's r undefined.
        # Keep the raw counts and clipping report. Do not create a spurious
        # border by removing the frame of a uniform exposure change.
        excess.paste(0, (0, 0, w, 2))
        excess.paste(0, (0, h-2, w, h))
        excess.paste(0, (0, 2, 2, h-2))
        excess.paste(0, (w-2, 2, w, h-2))
    corrected = Image.composite(after, before, excess)
    if unlocated:
        padded = _exclude_lettering(padded, excess)
        if padded.histogram()[255] < pixels:
            notes.append("No box for some edits. Inspect small changed ink regions on the 3x strips.")
    # Filter before cropping. Both directions are needed to detect missing ink
    # as well as inserted ink without manufacturing edges at the label boxes.
    diff = maximum
    if not strict_exterior and maximum.getextrema()[1] > 32:
        diff = ImageChops.lighter(_unmatched(before, after), _unmatched(after, before))
    corr, cos = scores(before, corrected, padded)
    grid_shift, grid_tone = (0, 0), (0, 0, 0)
    if not strict_exterior and corr < .65 and not sum(diff.histogram(exterior)[46:]):
        paper_tone = _flat_grid_tone(before, after, padded)
        if paper_tone is not None:
            grid_tone = paper_tone
            corr, cos = scores(before, _tint(after, grid_tone), padded)
        else:
            # Sparse clinical diagrams can lose correlation after a one-pixel
            # translation. Require matching forward/reverse registration and no
            # unexplained exterior ink. Only compare the overlapping canvas, never
            # shift the publication or copy original pixels back into a label.
            dx, dy = _registration(before, after, labels, radius=2)
            if (dx or dy) and _registration(after, before, labels, radius=2) == (-dx, -dy):
                overlap = Image.new("L", before.size)
                overlap.paste(255, (max(0, dx)+2, max(0, dy)+2, w+min(0, dx)-2, h+min(0, dy)-2))
                valid = ImageChops.darker(padded, overlap)
                if valid.getbbox():
                    aligned = ImageChops.offset(after, dx, dy)
                    grid_tone = _median_delta(before, aligned, valid)
                    corr, cos = scores(before, _tint(aligned, grid_tone), valid)
                    grid_shift = (dx, dy)
    check(corr >= .65, "Background structure correlation below 0.65")
    if corr < corr_min or cos < cos_min:
        notes.append("Review foreground color or grid structure against the scenario thresholds.")
    defects, erasures = _pixel_defects(before, after, labels, exterior, unlocated, strict_exterior, diff, notes)
    if large:
        if sum(diff.histogram(outside)[33:])*100 > 2*pixels:
            notes.append("Inspect large background changes above two percent.")
        strong = ImageChops.darker(diff.point(lambda v: 255 if v > 64 else 0), outside)
        if strong.filter(ImageFilter.BoxBlur(4)).getextrema()[1] >= 24:
            notes.append("Concentrated changes outside edits may obscure a curve or move a feature.")
    clipped = clip_keys(before, after, labels)
    if clipped:
        notes.append("Check two-pixel edge ink for " + ", ".join(clipped) + ".")
    canvas_peak = maximum.getextrema()[1]
    for row in labels:
        if row["action"] == "keep" or row.get("not_in_figure"):
            continue
        box = row.get("box") if not row.get("unlocated") else None
        peak = maximum.crop(tuple(box)).getextrema()[1] if box else canvas_peak
        if peak <= 12:
            notes.append("No measurable text change beyond noise in " + row.get("key", "region") + ".")
    drift = _size_review(original, final, notes)
    if sum(histogram[1:]):
        notes.append("RGB variation outside approved edits. Inspect curves and anchors.")
    return total, {"scenario": scenario, "grid_corr_target": corr_min, "color_cos_target": cos_min,
                   "grid_size": list(_grid_size(before.size)), "grid_shift": list(grid_shift),
                   "grid_tone_rgb": list(grid_tone), "wide_banner": 5*w >= 9*h,
                   "strict_exterior": bool(strict_exterior), "checked_erasures": erasures,
                   "defects": defects, "blocking_defects": list(defects),
                   "changed_ratio": round(total/(w*h), 8), "aspect_drift": drift,
                   "edge_clip_2px": clipped, "outside_pixels": pixels, "changed_outside": sum(histogram[1:]),
                   "mean_abs_rgb": round(error/(3*max(1, pixels)), 6), "fraction_over_32": round(large/max(1, pixels), 8),
                   "grid_corr": round(corr, 6), "color_cos": round(cos, 6),
                   "structure": round(corr, 6), "color_cosine": round(cos, 6), "warnings": notes}


if __name__ == "__main__":
    argparse.ArgumentParser(description="Masked, white-composited image comparison for review.").parse_args()

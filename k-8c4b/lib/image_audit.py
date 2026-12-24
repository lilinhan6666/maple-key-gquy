"""Image structural auditing (64x64 correlation + 20px pad), 3x crop export, and SVG precision editing."""

import sys

sys.dont_write_bytecode = True

import math
import re
import struct
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}\b")


# ---------------------------------------------------------------------------
# Pure-Python minimal PNG reader/writer fallback (used only when Pillow absent)
# ---------------------------------------------------------------------------
def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _read_png_stdlib(path: Path) -> Tuple[int, int, str, List[Tuple[int, int, int]]]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Unsupported non-PNG image without Pillow: {path}")
    pos = 8
    width = height = bit_depth = color_type = 0
    plte: List[Tuple[int, int, int]] = []
    trns: bytes = b""
    idat_chunks: List[bytes] = []
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or interlace != 0:
                raise ValueError("Stdlib PNG reader supports 8-bit non-interlaced PNG only")
        elif ctype == b"PLTE":
            plte = [(chunk[i], chunk[i + 1], chunk[i + 2]) for i in range(0, len(chunk), 3)]
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat_chunks.append(chunk)
        elif ctype == b"IEND":
            break
    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    mode_map = {0: "L", 2: "RGB", 3: "P", 4: "LA", 6: "RGBA"}
    bpp = bpp_map[color_type]
    raw = zlib.decompress(b"".join(idat_chunks))
    stride = width * bpp
    recon = bytearray(height * stride)
    src_i = 0
    for y in range(height):
        ftype = raw[src_i]
        src_i += 1
        row_start = y * stride
        for x in range(stride):
            val = raw[src_i]
            src_i += 1
            a = recon[row_start + x - bpp] if x >= bpp else 0
            b = recon[row_start - stride + x] if y > 0 else 0
            c = recon[row_start - stride + x - bpp] if (y > 0 and x >= bpp) else 0
            if ftype == 0:
                r = val
            elif ftype == 1:
                r = (val + a) & 0xFF
            elif ftype == 2:
                r = (val + b) & 0xFF
            elif ftype == 3:
                r = (val + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                r = (val + _paeth(a, b, c)) & 0xFF
            else:
                raise ValueError(f"Unknown PNG filter {ftype}")
            recon[row_start + x] = r

    pixels: List[Tuple[int, int, int]] = []
    for y in range(height):
        row = recon[y * stride : (y + 1) * stride]
        for x in range(width):
            if color_type == 2:
                pixels.append((row[x * 3], row[x * 3 + 1], row[x * 3 + 2]))
            elif color_type == 6:
                r, g, b, a = row[x * 4 : x * 4 + 4]
                pixels.append(
                    (
                        (r * a + 255 * (255 - a)) // 255,
                        (g * a + 255 * (255 - a)) // 255,
                        (b * a + 255 * (255 - a)) // 255,
                    )
                )
            elif color_type == 0:
                v = row[x]
                pixels.append((v, v, v))
            elif color_type == 4:
                v, a = row[x * 2], row[x * 2 + 1]
                comp = (v * a + 255 * (255 - a)) // 255
                pixels.append((comp, comp, comp))
            elif color_type == 3:
                idx = row[x]
                r, g, b = plte[idx] if idx < len(plte) else (255, 255, 255)
                a = trns[idx] if idx < len(trns) else 255
                pixels.append(
                    (
                        (r * a + 255 * (255 - a)) // 255,
                        (g * a + 255 * (255 - a)) // 255,
                        (b * a + 255 * (255 - a)) // 255,
                    )
                )
    return width, height, mode_map[color_type], pixels


def _write_png_stdlib(path: Path, width: int, height: int, pixels: List[Tuple[int, int, int]]) -> None:
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        off = y * width
        for x in range(width):
            r, g, b = pixels[off + x]
            raw.extend((r, g, b))

    def chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


# ---------------------------------------------------------------------------
# Unified RGB loader (Pillow preferred; composites RGBA/LA/P onto white)
# ---------------------------------------------------------------------------
def load_rgb_image(path: Path) -> Tuple[int, int, str, Any]:
    """Load raster image composited onto pure white RGB canvas."""
    if Image is not None:
        with Image.open(path) as img:
            orig_mode = img.mode
            if orig_mode in ("RGBA", "LA") or (orig_mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                rgb = Image.alpha_composite(bg, rgba).convert("RGB")
            else:
                rgb = img.convert("RGB")
            rgb.load()
            return rgb.width, rgb.height, orig_mode, rgb
    w, h, mode, pixels = _read_png_stdlib(path)
    return w, h, mode, {"width": w, "height": h, "pixels": pixels}


def _resize_bilinear_stdlib(img_dict: Dict[str, Any], new_w: int, new_h: int) -> Dict[str, Any]:
    src_w, src_h = img_dict["width"], img_dict["height"]
    src_px = img_dict["pixels"]
    out: List[Tuple[int, int, int]] = []
    for y in range(new_h):
        fy = (y + 0.5) * src_h / new_h - 0.5
        y0 = max(0, min(src_h - 1, int(math.floor(fy))))
        y1 = min(src_h - 1, y0 + 1)
        wy = max(0.0, min(1.0, fy - y0))
        for x in range(new_w):
            fx = (x + 0.5) * src_w / new_w - 0.5
            x0 = max(0, min(src_w - 1, int(math.floor(fx))))
            x1 = min(src_w - 1, x0 + 1)
            wx = max(0.0, min(1.0, fx - x0))
            p00 = src_px[y0 * src_w + x0]
            p10 = src_px[y0 * src_w + x1]
            p01 = src_px[y1 * src_w + x0]
            p11 = src_px[y1 * src_w + x1]
            c = []
            for ch in range(3):
                top = p00[ch] * (1.0 - wx) + p10[ch] * wx
                bot = p01[ch] * (1.0 - wx) + p11[ch] * wx
                c.append(int(round(top * (1.0 - wy) + bot * wy)))
            out.append((c[0], c[1], c[2]))
    return {"width": new_w, "height": new_h, "pixels": out}


def resize_rgb_bilinear(img_obj: Any, new_w: int, new_h: int) -> Any:
    if Image is not None and isinstance(img_obj, Image.Image):
        resample = getattr(Image, "Resampling", Image).BILINEAR
        return img_obj.resize((new_w, new_h), resample)
    return _resize_bilinear_stdlib(img_obj, new_w, new_h)


def _extract_rgb_pixels(img_obj: Any) -> List[Tuple[int, int, int]]:
    if Image is not None and isinstance(img_obj, Image.Image):
        if hasattr(img_obj, "get_flattened_data"):
            return list(img_obj.get_flattened_data())
        return list(img_obj.getdata())
    return list(img_obj["pixels"])


def _quantize_palette(img_obj: Any, top_k: int = 6) -> List[str]:
    small = resize_rgb_bilinear(img_obj, 48, 48)
    counts: Dict[Tuple[int, int, int], int] = {}
    for r, g, b in _extract_rgb_pixels(small):
        qr, qg, qb = (r // 16) * 16, (g // 16) * 16, (b // 16) * 16
        counts[(qr, qg, qb)] = counts.get((qr, qg, qb), 0) + 1
    top = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
    return [f"#{r:02X}{g:02X}{b:02X}" for (r, g, b), _ in top]


def probe_image_or_svg(path: Path) -> Dict[str, Any]:
    """Return geometry, mode, and palette for raster image or SVG."""
    warnings: List[str] = []
    if path.suffix.lower() == ".svg":
        text = path.read_text(encoding="utf-8", errors="replace")
        root = ET.fromstring(text)
        w = _parse_svg_dim(root.get("width"))
        h = _parse_svg_dim(root.get("height"))
        vb = root.get("viewBox")
        if (w is None or h is None) and vb:
            parts = [float(p) for p in re.split(r"[\s,]+", vb.strip()) if p]
            if len(parts) == 4:
                w = w or parts[2]
                h = h or parts[3]
        w = int(round(w or 800))
        h = int(round(h or 600))
        colors = sorted(set(c.upper() for c in HEX_COLOR_RE.findall(text)))[:8]
        text_nodes = [el for el in root.iter() if el.tag.endswith("}text") or el.tag == "text"]
        return {
            "kind": "svg",
            "width": w,
            "height": h,
            "aspect_ratio": round(w / max(h, 1), 4),
            "mode": "SVG",
            "palette": colors,
            "svg_text_count": len(text_nodes),
            "warnings": warnings,
        }

    w, h, mode, img_obj = load_rgb_image(path)
    if Image is None:
        warnings.append("pillow_unavailable_using_stdlib_png_fallback")
    return {
        "kind": "raster",
        "width": w,
        "height": h,
        "aspect_ratio": round(w / max(h, 1), 4),
        "mode": mode,
        "palette": _quantize_palette(img_obj),
        "svg_text_count": 0,
        "warnings": warnings,
    }


def _parse_svg_dim(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", raw)
    return float(m.group(1)) if m else None


def resolve_bbox_px(bbox: Optional[Sequence[float]], unit: str, width: int, height: int) -> Optional[Tuple[int, int, int, int]]:
    if not bbox or len(bbox) != 4:
        return None
    x0, y0, x1, y1 = [float(v) for v in bbox]
    if unit == "norm" or (max(x0, y0, x1, y1) <= 1.0 and min(x0, y0, x1, y1) >= 0.0):
        x0, x1 = x0 * width, x1 * width
        y0, y1 = y0 * height, y1 * height
    ix0 = max(0, min(width, int(math.floor(min(x0, x1)))))
    iy0 = max(0, min(height, int(math.floor(min(y0, y1)))))
    ix1 = max(0, min(width, int(math.ceil(max(x0, x1)))))
    iy1 = max(0, min(height, int(math.ceil(max(y0, y1)))))
    if ix1 <= ix0 or iy1 <= iy0:
        return None
    return ix0, iy0, ix1, iy1


def _pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    if n < 2:
        return 1.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    dx = math.sqrt(sum((a - mx) ** 2 for a in xs))
    dy = math.sqrt(sum((b - my) ** 2 for b in ys))
    if dx < 1e-9 and dy < 1e-9:
        return 1.0
    if dx < 1e-9 or dy < 1e-9:
        return 0.0
    return num / (dx * dy)


def _cosine_sim(xs: Sequence[float], ys: Sequence[float]) -> float:
    num = sum(a * b for a, b in zip(xs, ys))
    nx = math.sqrt(sum(a * a for a in xs))
    ny = math.sqrt(sum(b * b for b in ys))
    if nx < 1e-9 and ny < 1e-9:
        return 1.0
    if nx < 1e-9 or ny < 1e-9:
        return 0.0
    return num / (nx * ny)


def _build_grid_mask(
    width: int,
    height: int,
    edits: Sequence[Dict[str, Any]],
    pad_px: int = 20,
    grid_size: int = 64,
) -> List[bool]:
    """Return length grid_size*grid_size mask where True means cell is OUTSIDE padded edit boxes."""
    padded_boxes: List[Tuple[float, float, float, float]] = []
    for e in edits:
        if e.get("action") == "keep":
            continue
        box = resolve_bbox_px(e.get("bbox"), str(e.get("bbox_unit", "px")), width, height)
        if box is None:
            continue
        x0, y0, x1, y1 = box
        padded_boxes.append(
            (
                max(0, x0 - pad_px) / max(width, 1),
                max(0, y0 - pad_px) / max(height, 1),
                min(width, x1 + pad_px) / max(width, 1),
                min(height, y1 + pad_px) / max(height, 1),
            )
        )
    keep_mask: List[bool] = []
    for gy in range(grid_size):
        cy = (gy + 0.5) / grid_size
        for gx in range(grid_size):
            cx = (gx + 0.5) / grid_size
            inside = any(bx0 <= cx <= bx1 and by0 <= cy <= by1 for bx0, by0, bx1, by1 in padded_boxes)
            keep_mask.append(not inside)
    return keep_mask


def generate_3x_comparison_crop(
    orig_img: Any,
    cand_img: Any,
    bbox_px: Tuple[int, int, int, int],
    out_path: Path,
    pad_px: int = 12,
    zoom: int = 3,
) -> Dict[str, Any]:
    """Export side-by-side 3x zoomed before/after comparison crop for independent reading."""
    if Image is not None and isinstance(orig_img, Image.Image) and isinstance(cand_img, Image.Image):
        w, h = orig_img.size
        x0 = max(0, bbox_px[0] - pad_px)
        y0 = max(0, bbox_px[1] - pad_px)
        x1 = min(w, bbox_px[2] + pad_px)
        y1 = min(h, bbox_px[3] + pad_px)
        crop_a = orig_img.crop((x0, y0, x1, y1))
        crop_b = cand_img.crop((x0, y0, x1, y1))
        resample = getattr(Image, "Resampling", Image).BICUBIC
        zw, zh = max(1, (x1 - x0) * zoom), max(1, (y1 - y0) * zoom)
        za = crop_a.resize((zw, zh), resample)
        zb = crop_b.resize((zw, zh), resample)
        sep = 6
        canvas = Image.new("RGB", (zw * 2 + sep, zh), (220, 224, 230))
        canvas.paste(za, (0, 0))
        canvas.paste(zb, (zw + sep, 0))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path, format="PNG")
        return {"crop_path": str(out_path), "crop_size": [zw * 2 + sep, zh], "zoom": zoom}

    w, h = orig_img["width"], orig_img["height"]
    x0 = max(0, bbox_px[0] - pad_px)
    y0 = max(0, bbox_px[1] - pad_px)
    x1 = min(w, bbox_px[2] + pad_px)
    y1 = min(h, bbox_px[3] + pad_px)
    cw, ch = max(1, x1 - x0), max(1, y1 - y0)

    def _sub(img_d: Dict[str, Any]) -> Dict[str, Any]:
        px = []
        for yy in range(y0, y1):
            row_off = yy * w
            px.extend(img_d["pixels"][row_off + x0 : row_off + x1])
        return {"width": cw, "height": ch, "pixels": px}

    zw, zh = cw * zoom, ch * zoom
    za = _resize_bilinear_stdlib(_sub(orig_img), zw, zh)
    zb = _resize_bilinear_stdlib(_sub(cand_img), zw, zh)
    sep = 6
    out_w = zw * 2 + sep
    combined: List[Tuple[int, int, int]] = []
    for yy in range(zh):
        combined.extend(za["pixels"][yy * zw : (yy + 1) * zw])
        combined.extend([(220, 224, 230)] * sep)
        combined.extend(zb["pixels"][yy * zw : (yy + 1) * zw])
    _write_png_stdlib(out_path, out_w, zh, combined)
    return {"crop_path": str(out_path), "crop_size": [out_w, zh], "zoom": zoom}


def audit_raster_candidate(
    original_path: Path,
    candidate_path: Path,
    edits: Sequence[Dict[str, Any]],
    crops_dir: Path,
    grid_corr_min: float = 0.88,
    color_cos_min: float = 0.95,
    pad_px: int = 20,
    max_ar_drift: float = 0.05,
) -> Dict[str, Any]:
    """Run 64x64 structural & color audit with 5% aspect-ratio tolerance and 3x crop export."""
    warnings: List[str] = []
    hard_errors: List[str] = []

    try:
        ow, oh, omode, oimg = load_rgb_image(original_path)
    except Exception as exc:
        return {"passed": False, "hard_errors": [f"unreadable_original:{exc}"], "warnings": warnings}
    try:
        cw, ch, cmode, cimg = load_rgb_image(candidate_path)
    except Exception as exc:
        return {"passed": False, "hard_errors": [f"unreadable_candidate:{exc}"], "warnings": warnings}

    oar = ow / max(oh, 1)
    car = cw / max(ch, 1)
    ar_drift = abs(car - oar) / max(oar, 1e-9)

    resized_for_compare = False
    if (cw, ch) != (ow, oh):
        if ar_drift <= max_ar_drift:
            cimg = resize_rgb_bilinear(cimg, ow, oh)
            resized_for_compare = True
            warnings.append(
                f"dimension_drift_within_5pct:orig={ow}x{oh},cand={cw}x{ch},ar_drift={ar_drift:.4f}"
            )
        else:
            hard_errors.append(
                f"aspect_ratio_exceeded:orig={ow}x{oh},cand={cw}x{ch},ar_drift={ar_drift:.4f}"
            )
            return {
                "passed": False,
                "original_size": [ow, oh],
                "candidate_size": [cw, ch],
                "original_mode": omode,
                "candidate_mode": cmode,
                "aspect_ratio_drift": round(ar_drift, 5),
                "resized_for_compare": False,
                "grid_corr": 0.0,
                "color_cos": 0.0,
                "crops": [],
                "hard_errors": hard_errors,
                "warnings": warnings,
            }

    grid_n = 64
    ogrid = _extract_rgb_pixels(resize_rgb_bilinear(oimg, grid_n, grid_n))
    cgrid = _extract_rgb_pixels(resize_rgb_bilinear(cimg, grid_n, grid_n))
    keep_mask = _build_grid_mask(ow, oh, edits, pad_px=pad_px, grid_size=grid_n)
    if sum(1 for k in keep_mask if k) < 16:
        # Fallback to full frame if edit boxes cover almost the whole image
        keep_mask = [True] * (grid_n * grid_n)
        warnings.append("edit_boxes_cover_most_of_canvas_using_full_grid")

    ogray: List[float] = []
    cgray: List[float] = []
    orgb: List[float] = []
    crgb: List[float] = []
    for keep, op, cp in zip(keep_mask, ogrid, cgrid):
        if not keep:
            continue
        ogray.append(0.299 * op[0] + 0.587 * op[1] + 0.114 * op[2])
        cgray.append(0.299 * cp[0] + 0.587 * cp[1] + 0.114 * cp[2])
        orgb.extend((float(op[0]), float(op[1]), float(op[2])))
        crgb.extend((float(cp[0]), float(cp[1]), float(cp[2])))

    grid_corr = _pearson_corr(ogray, cgray)
    color_cos = _cosine_sim(orgb, crgb)

    if grid_corr < grid_corr_min:
        hard_errors.append(f"structural_drift_grid_corr:{grid_corr:.4f}<{grid_corr_min:.2f}")
    if color_cos < color_cos_min:
        hard_errors.append(f"color_shift_color_cos:{color_cos:.4f}<{color_cos_min:.2f}")

    crops: List[Dict[str, Any]] = []
    for e in edits:
        box = resolve_bbox_px(e.get("bbox"), str(e.get("bbox_unit", "px")), ow, oh)
        if box is None:
            continue
        eid = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(e.get("id", "edit")))
        crop_info = generate_3x_comparison_crop(
            oimg,
            cimg,
            box,
            crops_dir / f"{eid}_3x.png",
            pad_px=12,
            zoom=3,
        )
        crop_info["id"] = e.get("id")
        crop_info["bbox_px"] = list(box)
        crops.append(crop_info)

    return {
        "passed": len(hard_errors) == 0,
        "original_size": [ow, oh],
        "candidate_size": [cw, ch],
        "original_mode": omode,
        "candidate_mode": cmode,
        "aspect_ratio_drift": round(ar_drift, 5),
        "resized_for_compare": resized_for_compare,
        "grid_size": grid_n,
        "edit_bbox_pad_px": pad_px,
        "unmasked_cells": sum(1 for k in keep_mask if k),
        "grid_corr": round(grid_corr, 5),
        "grid_corr_threshold": grid_corr_min,
        "color_cos": round(color_cos, 5),
        "color_cos_threshold": color_cos_min,
        "crops": crops,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Pure Vector SVG <text> Precision Edit Channel
# ---------------------------------------------------------------------------
def _elem_full_text(elem: ET.Element) -> str:
    return "".join(elem.itertext())


def apply_svg_text_edits(
    original_svg: Path,
    output_svg: Path,
    edits: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Precision in-place SVG <text> edit channel without rasterizing."""
    tree = ET.parse(original_svg)
    root = tree.getroot()
    parent_map = {child: parent for parent in root.iter() for child in parent}
    text_elems = [el for el in root.iter() if el.tag.endswith("}text") or el.tag == "text"]

    observations: List[Dict[str, Any]] = []
    warnings: List[str] = []
    hard_errors: List[str] = []

    for edit in edits:
        eid = str(edit["id"])
        action = str(edit["action"])
        src = str(edit.get("source_text", ""))
        tgt = str(edit.get("target_text", ""))
        lines = edit.get("lines") or ([tgt] if tgt else [])

        matched: Optional[ET.Element] = None
        for el in text_elems:
            if el not in parent_map and el is not root:
                continue
            full = " ".join(_elem_full_text(el).split())
            if full == " ".join(src.split()) or (src and src in _elem_full_text(el)):
                matched = el
                break

        if matched is None:
            hard_errors.append(f"svg_text_not_found:{eid}:{src}")
            observations.append(
                {
                    "id": eid,
                    "observed_text": "",
                    "erased": False,
                    "source": "svg_dom",
                }
            )
            continue

        if action == "erase":
            parent = parent_map.get(matched)
            if parent is not None:
                parent.remove(matched)
                text_elems.remove(matched)
            observations.append({"id": eid, "observed_text": "", "erased": True, "source": "svg_dom"})
        elif action == "keep":
            observations.append(
                {
                    "id": eid,
                    "observed_text": _elem_full_text(matched).strip(),
                    "erased": False,
                    "source": "svg_dom",
                }
            )
        else:
            # Replace text while preserving position/style attributes; build <tspan> for multi-line
            x_attr = matched.get("x", "0")
            matched.text = None
            for child in list(matched):
                matched.remove(child)
            if len(lines) <= 1:
                matched.text = tgt
            else:
                tag_prefix = f"{{{SVG_NS}}}" if matched.tag.startswith("{") else ""
                for i, line in enumerate(lines):
                    ts = ET.SubElement(matched, f"{tag_prefix}tspan")
                    ts.set("x", x_attr)
                    ts.set("dy", "0" if i == 0 else "1.2em")
                    ts.text = line
            observed = "\n".join(lines) if len(lines) > 1 else (matched.text or "")
            observations.append({"id": eid, "observed_text": observed, "erased": False, "source": "svg_dom"})

    output_svg.parent.mkdir(parents=True, exist_ok=True)
    tree.write(output_svg, encoding="utf-8", xml_declaration=True)
    return {
        "passed": len(hard_errors) == 0,
        "output_svg": str(output_svg),
        "observations": observations,
        "hard_errors": hard_errors,
        "warnings": warnings,
    }

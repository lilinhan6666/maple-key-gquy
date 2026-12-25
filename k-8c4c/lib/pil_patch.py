"""Final-image surgical Pillow micro-patcher: single-spot ghost removal or single-label reset without overwriting other edits."""

import sys

sys.dont_write_bytecode = True

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None

from lib.image_audit import _write_png_stdlib, load_rgb_image, resolve_bbox_px


def _sample_border_bg_color(img_obj: Any, box: Tuple[int, int, int, int]) -> Tuple[int, int, int]:
    """Sample median RGB from a 2px outer ring around box for clean solid-background inpainting."""
    x0, y0, x1, y1 = box
    samples: List[Tuple[int, int, int]] = []
    if Image is not None and isinstance(img_obj, Image.Image):
        w, h = img_obj.size
        px = img_obj.load()
        for xx in range(max(0, x0 - 2), min(w, x1 + 2)):
            for yy in (max(0, y0 - 2), min(h - 1, y1 + 1)):
                samples.append(px[xx, yy])
        for yy in range(max(0, y0 - 2), min(h, y1 + 2)):
            for xx in (max(0, x0 - 2), min(w - 1, x1 + 1)):
                samples.append(px[xx, yy])
    else:
        w, h, px = img_obj["width"], img_obj["height"], img_obj["pixels"]
        for xx in range(max(0, x0 - 2), min(w, x1 + 2)):
            for yy in (max(0, y0 - 2), min(h - 1, y1 + 1)):
                samples.append(px[yy * w + xx])
    if not samples:
        return (255, 255, 255)
    rs = sorted(c[0] for c in samples)
    gs = sorted(c[1] for c in samples)
    bs = sorted(c[2] for c in samples)
    mid = len(samples) // 2
    return (rs[mid], gs[mid], bs[mid])


def apply_micro_patches(
    candidate_path: Path,
    output_path: Path,
    patches: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Apply surgical solid-background single-spot ghost removal or single-label reset on existing candidate."""
    w, h, _, img_obj = load_rgb_image(candidate_path)
    applied: List[Dict[str, Any]] = []

    if Image is not None and ImageDraw is not None and isinstance(img_obj, Image.Image):
        canvas = img_obj.copy()
        draw = ImageDraw.Draw(canvas)
        for p in patches:
            op = str(p.get("op", "erase_spot")).lower()
            box = resolve_bbox_px(p.get("bbox"), str(p.get("bbox_unit", "px")), w, h)
            if box is None:
                continue
            bg = tuple(p["bg_rgb"]) if isinstance(p.get("bg_rgb"), list) and len(p["bg_rgb"]) == 3 else _sample_border_bg_color(canvas, box)
            draw.rectangle(box, fill=bg)
            if op == "relabel_spot" and p.get("text"):
                fg = tuple(p["fg_rgb"]) if isinstance(p.get("fg_rgb"), list) and len(p["fg_rgb"]) == 3 else (20, 25, 35)
                tx = box[0] + int(p.get("pad_x", 4))
                ty = box[1] + int(p.get("pad_y", 2))
                font_obj = None
                if ImageFont is not None:
                    try:
                        font_obj = ImageFont.load_default()
                    except Exception:
                        font_obj = None
                draw.text((tx, ty), str(p["text"]), fill=fg, font=font_obj)
            applied.append({"op": op, "bbox_px": list(box), "bg_rgb": list(bg)})
        output_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(output_path, format="PNG")
    else:
        px = list(img_obj["pixels"])
        for p in patches:
            op = str(p.get("op", "erase_spot")).lower()
            box = resolve_bbox_px(p.get("bbox"), str(p.get("bbox_unit", "px")), w, h)
            if box is None:
                continue
            bg = tuple(p["bg_rgb"]) if isinstance(p.get("bg_rgb"), list) and len(p["bg_rgb"]) == 3 else _sample_border_bg_color(img_obj, box)
            for yy in range(box[1], box[3]):
                for xx in range(box[0], box[2]):
                    px[yy * w + xx] = bg  # type: ignore
            applied.append({"op": op, "bbox_px": list(box), "bg_rgb": list(bg)})
        _write_png_stdlib(output_path, w, h, px)

    return {"patched_path": str(output_path), "patches_applied": len(applied), "details": applied}

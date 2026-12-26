"""Reframing by cropping, always on copies.

Subject location comes from face boxes when available, else from a simple
saliency proxy (local gradient energy). The crop keeps the original aspect
ratio, shrinks toward the subject when there is dead space, and shifts the
subject toward a rule-of-thirds intersection. The result is a suggestion
written to a separate output folder; inputs are never modified, and the
function refuses to write into the input directory.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .metrics import load_thumbnail


def subject_box(img: Image.Image, faces: list[dict] | None = None) -> tuple:
    """Return (x0, y0, x1, y1) relative subject bounds, 0..1."""
    if faces:
        x0 = min(f["x"] for f in faces)
        y0 = min(f["y"] for f in faces)
        x1 = max(f["x"] + f["w"] for f in faces)
        y1 = max(f["y"] + f["h"] for f in faces)
        # faces are part of a person: expand downward/outward generously
        pad_x, pad_top, pad_bottom = 0.35 * (x1 - x0) + 0.05, 0.4 * (y1 - y0), 2.2 * (y1 - y0)
        return (max(0.0, x0 - pad_x), max(0.0, y0 - pad_top),
                min(1.0, x1 + pad_x), min(1.0, y1 + pad_bottom))
    # saliency proxy: gradient energy, threshold at 70th percentile
    gray = np.asarray(img.convert("L"), dtype=np.float64)
    gy, gx = np.gradient(gray)
    energy = np.hypot(gx, gy)
    # smooth with a coarse block average to find the busy region
    bh, bw = max(1, energy.shape[0] // 24), max(1, energy.shape[1] // 24)
    blocks = energy[:bh * 24, :bw * 24].reshape(24, bh, 24, bw).mean(axis=(1, 3))
    mask = blocks >= np.percentile(blocks, 70)
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return (0.15, 0.15, 0.85, 0.85)
    return (xs.min() / 24, ys.min() / 24, (xs.max() + 1) / 24, (ys.max() + 1) / 24)


def suggest_crop(size: tuple[int, int], box: tuple,
                 max_shrink: float = 0.75) -> tuple[int, int, int, int]:
    """Pixel crop box: same aspect, subject near a thirds intersection.

    Only shrinks when the subject occupies a small part of the frame
    (dead space to remove); otherwise returns the full frame.
    """
    w, h = size
    x0, y0, x1, y1 = box
    subject_w, subject_h = x1 - x0, y1 - y0
    if subject_w > 0.8 and subject_h > 0.8:
        return (0, 0, w, h)
    # crop size: subject should fill ~70% of the smaller dimension, capped
    scale = min(1.0, max(max_shrink, max(subject_w, subject_h) / 0.7))
    if scale >= 0.98:
        return (0, 0, w, h)
    crop_w, crop_h = w * scale, h * scale
    cx, cy = (x0 + x1) / 2 * w, (y0 + y1) / 2 * h
    # place subject centre on the nearest thirds intersection
    tx = min((crop_w / 3, 2 * crop_w / 3), key=lambda t: abs((cx - t) - (w - crop_w) / 2))
    ty = min((crop_h / 3, 2 * crop_h / 3), key=lambda t: abs((cy - t) - (h - crop_h) / 2))
    left = min(max(cx - tx, 0), w - crop_w)
    top = min(max(cy - ty, 0), h - crop_h)
    return (round(left), round(top), round(left + crop_w), round(top + crop_h))


def reframe_photo(src: Path, out_dir: Path,
                  faces: list[dict] | None = None) -> dict:
    """Write a reframed copy of src into out_dir. Returns what was done."""
    src, out_dir = Path(src), Path(out_dir)
    if out_dir.resolve() == src.parent.resolve():
        raise ValueError("refusing to write reframed copies into the input folder")
    thumb = load_thumbnail(src, max_edge=1024)
    box = subject_box(thumb, faces)
    with Image.open(src) as full:
        full = ImageOps.exif_transpose(full).convert("RGB")
        crop = suggest_crop(full.size, box)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{src.stem}_reframed.jpg"
        if crop == (0, 0, full.width, full.height):
            return {"name": src.name, "action": "kept as-is (framing fine)",
                    "crop": crop, "output": None}
        full.crop(crop).save(out_path, quality=92)
        return {"name": src.name, "action": "cropped copy written",
                "crop": crop, "output": str(out_path)}


ASPECTS = {"original": None, "1:1": 1.0, "4:5": 4 / 5, "3:2": 3 / 2,
           "16:9": 16 / 9}


def crop_rectangle(size: tuple[int, int], box: tuple,
                   aspect: str = "original",
                   tightness: float = 0.0) -> dict:
    """Reframe as data: a relative crop rectangle the UI can preview/nudge.

    Returns {x, y, w, h} in 0..1 relative coordinates plus whether the
    framing was already fine. `tightness` 0..1 shrinks the crop further
    toward the subject; `aspect` forces an output aspect ratio.
    """
    w, h = size
    base = suggest_crop(size, box)
    if tightness > 0:
        # shrink the suggested crop toward the subject centre
        cx, cy = (box[0] + box[2]) / 2 * w, (box[1] + box[3]) / 2 * h
        bw, bh = base[2] - base[0], base[3] - base[1]
        scale = 1.0 - 0.5 * min(max(tightness, 0.0), 1.0)
        nw, nh = bw * scale, bh * scale
        left = min(max(cx - nw / 2, 0), w - nw)
        top = min(max(cy - nh / 2, 0), h - nh)
        base = (round(left), round(top), round(left + nw), round(top + nh))
    ratio = ASPECTS.get(aspect)
    if ratio:
        bw, bh = base[2] - base[0], base[3] - base[1]
        if bw / bh > ratio:      # too wide: trim width around centre
            nw = bh * ratio
            cx = (base[0] + base[2]) / 2
            left = min(max(cx - nw / 2, 0), w - nw)
            base = (round(left), base[1], round(left + nw), base[3])
        else:                    # too tall: trim height around centre
            nh = bw / ratio
            cy = (base[1] + base[3]) / 2
            top = min(max(cy - nh / 2, 0), h - nh)
            base = (base[0], round(top), base[2], round(top + nh))
    return {
        "x": base[0] / w, "y": base[1] / h,
        "w": (base[2] - base[0]) / w, "h": (base[3] - base[1]) / h,
        "pixel_box": list(base),
        "framing_fine": base == (0, 0, w, h),
        "subject_box": list(box),
        "aspect": aspect, "tightness": tightness,
    }


def apply_crop(src: Path, out_path: Path, rect: dict) -> Path:
    """Write a cropped copy of src using a crop_rectangle() result."""
    src, out_path = Path(src), Path(out_path)
    if out_path.resolve().parent == src.resolve().parent:
        raise ValueError("refusing to write reframed copies into the input folder")
    with Image.open(src) as full:
        full = ImageOps.exif_transpose(full).convert("RGB")
        box = tuple(rect["pixel_box"]) if rect.get("pixel_box") else (
            round(rect["x"] * full.width), round(rect["y"] * full.height),
            round((rect["x"] + rect["w"]) * full.width),
            round((rect["y"] + rect["h"]) * full.height))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        full.crop(box).save(out_path, quality=92)
    return out_path

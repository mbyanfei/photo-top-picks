"""Generate synthetic burst photos for testing/demo (no real photos needed).

Creates two bursts: a sharp/blurred/dark set of the same scene, and an
off-centre subject with dead space that should trigger a reframe crop.
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def scene(subject_xy=(0.5, 0.5), size=(1200, 900), seed=1):
    rng = np.random.default_rng(seed)
    img = Image.fromarray(
        np.tile(np.linspace(90, 170, size[1], dtype=np.uint8)[:, None, None],
                (1, size[0], 3)))
    d = ImageDraw.Draw(img)
    cx, cy = subject_xy[0] * size[0], subject_xy[1] * size[1]
    d.ellipse([cx - 140, cy - 180, cx + 140, cy + 180], fill=(220, 170, 60))
    d.ellipse([cx - 55, cy - 80, cx - 15, cy - 40], fill=(30, 30, 30))   # eye
    d.ellipse([cx + 15, cy - 80, cx + 55, cy - 40], fill=(30, 30, 30))   # eye
    d.arc([cx - 70, cy + 10, cx + 70, cy + 110], 15, 165, fill=(30, 30, 30), width=8)
    for _ in range(400):  # texture so sharpness metrics have signal
        x, y = rng.integers(0, size[0]), rng.integers(0, size[1])
        d.point((x, y), fill=tuple(rng.integers(0, 255, 3)))
    return img


def main(out="synthetic-photos"):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    base = scene()
    base.save(out / "IMG_0001.JPG", quality=92)                       # sharp, centred
    base.filter(ImageFilter.GaussianBlur(4)).save(out / "IMG_0002.JPG", quality=92)
    dark = Image.fromarray((np.asarray(base) * 0.5).astype(np.uint8))
    dark.save(out / "IMG_0003.JPG", quality=92)                       # underexposed
    scene(subject_xy=(0.18, 0.5), seed=2).save(out / "IMG_0010.JPG", quality=92)
    scene(subject_xy=(0.2, 0.48), seed=3).filter(
        ImageFilter.GaussianBlur(3)).save(out / "IMG_0011.JPG", quality=92)
    # stagger mtimes so time-grouping sees two bursts (no EXIF in synthetic)
    import os
    base = 1_700_000_000
    for name, offset in [("IMG_0001.JPG", 0), ("IMG_0002.JPG", 4),
                         ("IMG_0003.JPG", 9), ("IMG_0010.JPG", 3600),
                         ("IMG_0011.JPG", 3605)]:
        os.utime(out / name, (base + offset, base + offset))
    print(f"wrote 5 synthetic photos to {out}")


if __name__ == "__main__":
    main()

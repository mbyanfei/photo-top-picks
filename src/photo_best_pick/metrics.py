"""Cheap classical per-photo metrics, computed on a downscaled copy.

Everything here runs on a thumbnail-sized image (default max edge 1024px),
never on full-resolution RAW data. That is what makes the pipeline viable
at hundreds-of-thousands-of-photos scale: triage cost per photo is a small
JPEG decode plus a few NumPy passes.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


@dataclass
class PhotoMetrics:
    path: str
    name: str
    key: str = ""                   # unique within a run (relative path)
    folder: str = ""                # provenance subfolder, "" = input root
    taken_at: str = ""              # ISO capture time, filled by engine
    width: int = 0
    height: int = 0
    sharpness: float = 0.0          # Laplacian variance (higher = sharper)
    exposure_mean: float = 0.0      # 0..1 mean luminance
    highlight_clip: float = 0.0     # fraction of pixels >= 250
    shadow_clip: float = 0.0        # fraction of pixels <= 5
    contrast: float = 0.0           # luminance std-dev, 0..1
    colorfulness: float = 0.0       # Hasler & Suesstrunk metric
    phash: str = ""                 # 64-bit perceptual hash, hex
    dhash: str = ""                 # 64-bit difference hash, hex
    color_hist: list = field(default_factory=list)  # 27-bin RGB histogram
    faces: list = field(default_factory=list)   # [{x,y,w,h,eyes}] relative 0..1
    face_count: int = 0
    eyes_open_score: float = 0.0    # 0..1 heuristic; 0.5 = unknown/no faces
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def file_fingerprint(path: Path) -> str:
    """Cache key: size + mtime + hash of first/last 64KiB.

    Full-file hashing of a 33MB RAW is wasteful for an index key; head+tail
    plus size/mtime is effectively unique for photos and ~free to compute.
    """
    st = path.stat()
    h = hashlib.sha256()
    h.update(f"{st.st_size}:{int(st.st_mtime)}".encode())
    with path.open("rb") as fh:
        h.update(fh.read(65536))
        if st.st_size > 65536:
            fh.seek(max(0, st.st_size - 65536))
            h.update(fh.read(65536))
    return h.hexdigest()


def load_thumbnail(path: Path, max_edge: int = 1024) -> Image.Image:
    """Decode a photo downscaled. Uses JPEG draft mode so the decoder itself
    returns a smaller image instead of decoding 24MP and shrinking after."""
    img = Image.open(path)
    if img.format == "JPEG":
        img.draft("RGB", (max_edge, max_edge))
    img = ImageOps.exif_transpose(img).convert("RGB")
    if max(img.size) > max_edge:
        img.thumbnail((max_edge, max_edge), Image.LANCZOS)
    return img


def _laplacian_variance(gray: np.ndarray) -> float:
    g = gray.astype(np.float64)
    lap = -4.0 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]
    return float(lap.var())


def _phash(gray_img: Image.Image) -> str:
    """64-bit DCT perceptual hash."""
    small = gray_img.resize((32, 32), Image.LANCZOS)
    px = np.asarray(small, dtype=np.float64)
    px = (px - px.mean()) / (px.std() or 1.0)  # exposure-invariant
    # 2D DCT-II via matrix multiply (32x32, trivial cost)
    n = 32
    k = np.arange(n)
    basis = np.cos((2 * k[None, :] + 1) * k[:, None] * math.pi / (2 * n))
    basis[0, :] *= 1.0 / math.sqrt(2)
    dct = basis @ px @ basis.T
    low = dct[:8, :8]
    med = np.median(low[1:, :])  # exclude DC term influence
    bits = (low > med).flatten()
    value = 0
    for b in bits:
        value = (value << 1) | int(b)
    return f"{value:016x}"


def _dhash(gray_img: Image.Image) -> str:
    small = gray_img.resize((9, 8), Image.LANCZOS)
    px = np.asarray(small)
    bits = (px[:, 1:] > px[:, :-1]).flatten()
    value = 0
    for b in bits:
        value = (value << 1) | int(b)
    return f"{value:016x}"


def _color_hist(arr: np.ndarray) -> list[float]:
    """Coarse 3x3x3 RGB histogram (normalised).

    Scene merging uses this as background evidence: posed shots against
    the same mural/wall/tower share a dominant palette even when the
    subject's pose moves the perceptual hash a long way.
    """
    bins = np.minimum((arr / 86).astype(int), 2)  # 0..255 -> 0,1,2
    idx = bins[:, :, 0] * 9 + bins[:, :, 1] * 3 + bins[:, :, 2]
    hist = np.bincount(idx.ravel(), minlength=27).astype(np.float64)
    hist /= hist.sum() or 1.0
    return [round(float(x), 5) for x in hist]


def color_similarity(a: list, b: list) -> float:
    """Histogram intersection, 0..1 (1 = identical palette)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(min(x, y) for x, y in zip(a, b)))


def hamming(hex_a: str, hex_b: str) -> int:
    if not hex_a or not hex_b:
        return 64
    return bin(int(hex_a, 16) ^ int(hex_b, 16)).count("1")


def compute_metrics(path: str | Path, max_edge: int = 1024,
                    detect_faces: bool = True) -> PhotoMetrics:
    p = Path(path)
    m = PhotoMetrics(path=str(p), name=p.name)
    try:
        with Image.open(p) as probe:
            m.width, m.height = probe.size
        img = load_thumbnail(p, max_edge)
    except Exception as exc:  # unreadable/corrupt: record, don't crash the run
        m.error = f"{type(exc).__name__}: {exc}"
        return m

    arr = np.asarray(img, dtype=np.float64)
    gray = arr.mean(axis=2)
    m.sharpness = _laplacian_variance(gray)
    m.exposure_mean = float(gray.mean() / 255.0)
    m.highlight_clip = float((gray >= 250).mean())
    m.shadow_clip = float((gray <= 5).mean())
    m.contrast = float(gray.std() / 255.0)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    rg, yb = r - g, 0.5 * (r + g) - b
    m.colorfulness = float(math.sqrt(rg.std() ** 2 + yb.std() ** 2)
                           + 0.3 * math.sqrt(rg.mean() ** 2 + yb.mean() ** 2))
    gray_img = img.convert("L")
    m.phash = _phash(gray_img)
    m.dhash = _dhash(gray_img)
    m.color_hist = _color_hist(arr)

    if detect_faces:
        from .faces import detect_faces_and_eyes
        m.faces = detect_faces_and_eyes(img)
        m.face_count = len(m.faces)
        if m.faces:
            # Haar eye detection is noisy: 2 eyes = likely open (1.0),
            # 1 = probably open (0.7), 0 = maybe closed, maybe just a
            # detection miss (0.3, not 0 -- don't let it veto sharpness).
            per_face = [{0: 0.3, 1: 0.7}.get(min(f.get("eyes", 0), 2), 1.0)
                        for f in m.faces]
            m.eyes_open_score = float(np.mean(per_face))
        else:
            m.eyes_open_score = 0.5  # unknown: neutral, don't penalize scenery
    return m

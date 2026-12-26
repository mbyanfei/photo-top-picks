"""Optional face/eye detection via OpenCV Haar cascades.

OpenCV is an optional dependency (`pip install photo-best-pick[faces]`).
Without it, detection returns [] and the eyes-open score stays neutral,
so scenery and people photos are ranked on the other metrics alone.
Haar cascades are old but fast, offline, and good enough for the
"did someone blink in this frame" signal within a burst. For a future
upgrade, swap this module for a DNN detector (e.g. MediaPipe / YuNet)
behind the same function signature.
"""
from __future__ import annotations

from PIL import Image

_CASCADES = None


def _load_cascades():
    global _CASCADES
    if _CASCADES is not None:
        return _CASCADES
    try:
        import cv2
    except ImportError:
        _CASCADES = False
        return _CASCADES
    base = cv2.data.haarcascades
    face = cv2.CascadeClassifier(base + "haarcascade_frontalface_default.xml")
    eye = cv2.CascadeClassifier(base + "haarcascade_eye.xml")
    _CASCADES = (cv2, face, eye) if not face.empty() else False
    return _CASCADES


def available() -> bool:
    return bool(_load_cascades())


def detect_faces_and_eyes(img: Image.Image) -> list[dict]:
    """Return [{x, y, w, h, eyes}] with coords relative to image size (0..1)."""
    loaded = _load_cascades()
    if not loaded:
        return []
    cv2, face_cascade, eye_cascade = loaded
    import numpy as np

    gray = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY)
    gray = cv2.equalizeHist(gray)
    height, width = gray.shape
    faces = face_cascade.detectMultiScale(
        gray, scaleFactor=1.1, minNeighbors=5,
        minSize=(max(24, width // 40), max(24, height // 40)))
    results = []
    for (x, y, w, h) in faces:
        roi = gray[y:y + h // 2, x:x + w]  # eyes live in the top half
        eyes = eye_cascade.detectMultiScale(roi, scaleFactor=1.1, minNeighbors=6)
        results.append({
            "x": round(float(x / width), 4), "y": round(float(y / height), 4),
            "w": round(float(w / width), 4), "h": round(float(h / height), 4),
            "eyes": int(len(eyes)),
        })
    return results

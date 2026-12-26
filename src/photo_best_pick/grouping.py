"""Group photos into burst/scene sessions from timestamps alone.

Stage 1 of the funnel needs no image decoding at all: sort by capture time
(EXIF DateTimeOriginal when present, else file mtime) and split where the
gap exceeds a threshold. Same-pose retakes happen seconds apart; walking to
the next viewpoint takes a minute or more. The perceptual-hash stage later
splits a session that contains two scenes and merges retakes that straddle
a gap, so this grouping only needs to be approximately right.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from PIL import Image

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".webp"}


def capture_time(path: Path) -> datetime:
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            raw = exif.get(36867) or exif.get(306)  # DateTimeOriginal / DateTime
            if raw:
                return datetime.strptime(str(raw), "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    return datetime.fromtimestamp(path.stat().st_mtime)


# Output folders that may sit inside the input parent folder (the
# owner's layout: "Florida - Miami Key West Trip/top-picks" next to the
# date subfolders). Never re-ingest our own exports on a re-run.
OUTPUT_DIR_NAMES = {"top-picks", "top-picks-output",
                    "photo-best-pick-output", "contact_sheets",
                    "reframed", "thumbs"}


def scan_folder(folder: str | Path, recursive: bool = True,
                exclude_dirs: list[str | Path] | None = None) -> list[Path]:
    """All photos under folder (recursive by default).

    A parent folder containing date subfolders works as-is; a leaf
    folder of photos works too. Excluded: any explicitly excluded
    directory (the run's output folder) and known output-folder names
    below the root, so picks/exports are never scanned back in.
    """
    folder = Path(folder)
    excluded = [Path(d).resolve() for d in (exclude_dirs or [])]
    pattern = "**/*" if recursive else "*"
    found = []
    for p in folder.glob(pattern):
        if not p.is_file() or p.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        rel_parts = p.relative_to(folder).parts[:-1]
        if any(part.lower() in OUTPUT_DIR_NAMES for part in rel_parts):
            continue
        resolved = p.resolve()
        if any(resolved == d or d in resolved.parents for d in excluded):
            continue
        found.append(p)
    return sorted(found)


def group_by_time(paths: list[Path], gap_seconds: float = 60.0) -> list[dict]:
    """Return [{id, start, end, count, photos:[{name, path, taken_at}]}]."""
    timed = sorted(((capture_time(p), p) for p in paths), key=lambda t: t[0])
    groups: list[list[tuple[datetime, Path]]] = []
    for taken, path in timed:
        if groups and (taken - groups[-1][-1][0]).total_seconds() <= gap_seconds:
            groups[-1].append((taken, path))
        else:
            groups.append([(taken, path)])
    return [{
        "id": f"G{i + 1:03d}",
        "start": g[0][0].isoformat(),
        "end": g[-1][0].isoformat(),
        "count": len(g),
        "photos": [{"name": p.name, "path": str(p), "taken_at": t.isoformat()}
                   for t, p in g],
    } for i, g in enumerate(groups)]


def load_groups(path: str | Path) -> list[dict]:
    """Load a groups JSON produced by this tool or an external inventory.

    Accepts either {"groups": [...]} or a bare list. Each photo needs at
    least a name; path may be a local path or a source-machine path that a
    later stage maps onto downloaded files by filename.
    """
    data = json.loads(Path(path).read_text())
    groups = data["groups"] if isinstance(data, dict) else data
    for i, g in enumerate(groups):
        g.setdefault("id", f"G{i + 1:03d}")
        g.setdefault("count", len(g.get("photos", [])))
    return groups

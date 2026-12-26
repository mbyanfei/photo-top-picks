"""Per-group contact sheets: the human/AI review surface.

Instead of reviewing thousands of photos, a reviewer (person or vision
model) looks at one labelled sheet per group: thumbnails in capture order,
rank and score under each, the algorithmic pick outlined. Only groups
where the top scores are close, or the pick looks wrong on the sheet,
need a second look at full size. This is the stage that keeps expensive
vision review proportional to groups, not photos.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

from .metrics import load_thumbnail

CELL_W, CELL_H, LABEL_H = 320, 240, 34


def make_contact_sheet(ranked: list[dict], photo_paths: dict[str, Path],
                       out_path: Path, title: str = "",
                       pick_keys: set[str] | None = None) -> Path:
    """ranked: scoring.rank_group output; photo_paths: key/name -> file.
    Every scene pick is outlined, not just rank 1."""
    cols = min(5, max(1, math.ceil(math.sqrt(len(ranked)))))
    rows = math.ceil(len(ranked) / cols)
    header = 40 if title else 0
    sheet = Image.new("RGB", (cols * CELL_W, header + rows * (CELL_H + LABEL_H)),
                      (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    if title:
        draw.text((10, 12), title, fill=(255, 255, 255))
    # capture order on the sheet, rank shown in the label
    ordered = sorted(ranked, key=lambda r: r.get("key", r["name"]))
    for i, row in enumerate(ordered):
        x = (i % cols) * CELL_W
        y = header + (i // cols) * (CELL_H + LABEL_H)
        path = photo_paths.get(row.get("key", "")) or photo_paths.get(row["name"])
        if path and Path(path).exists():
            try:
                thumb = load_thumbnail(Path(path), max_edge=CELL_W)
                thumb.thumbnail((CELL_W - 8, CELL_H - 8), Image.LANCZOS)
                sheet.paste(thumb, (x + (CELL_W - thumb.width) // 2,
                                    y + (CELL_H - thumb.height) // 2))
            except Exception:
                draw.text((x + 10, y + 10), "(unreadable)", fill=(255, 120, 120))
        label = f"#{row['rank']} {row['name']}  score {row['score']:.2f}"
        draw.text((x + 8, y + CELL_H + 8), label, fill=(230, 230, 230))
        if (row.get("key") in pick_keys if pick_keys else row["rank"] == 1):
            draw.rectangle([x + 2, y + 2, x + CELL_W - 3, y + CELL_H - 3],
                           outline=(80, 220, 120), width=4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=88)
    return out_path

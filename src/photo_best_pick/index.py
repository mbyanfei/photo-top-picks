"""Resumable SQLite index of per-photo metrics.

At hundreds of thousands of photos, re-runs must be incremental: every
photo's metrics are cached keyed by a cheap fingerprint (size + mtime +
head/tail hash). A second run over the same library only processes new or
changed files, and an interrupted run resumes where it stopped. SQLite
keeps this to one file with no server and safe concurrent readers.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .metrics import PhotoMetrics, file_fingerprint

_SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    fingerprint TEXT PRIMARY KEY,
    path        TEXT NOT NULL,
    name        TEXT NOT NULL,
    metrics     TEXT NOT NULL,
    indexed_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_photos_name ON photos(name);
CREATE TABLE IF NOT EXISTS overrides (
    group_id    TEXT PRIMARY KEY,
    photo_name  TEXT NOT NULL,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


class PhotoIndex:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.executescript(_SCHEMA)

    def get(self, path: Path) -> PhotoMetrics | None:
        fp = file_fingerprint(path)
        row = self._conn.execute(
            "SELECT metrics FROM photos WHERE fingerprint = ?", (fp,)).fetchone()
        if row is None:
            return None
        data = json.loads(row[0])
        data["path"], data["name"] = str(path), path.name  # file may have moved
        return PhotoMetrics(**data)

    def put(self, metrics: PhotoMetrics) -> None:
        fp = file_fingerprint(Path(metrics.path))
        self._conn.execute(
            "INSERT OR REPLACE INTO photos (fingerprint, path, name, metrics)"
            " VALUES (?, ?, ?, ?)",
            (fp, metrics.path, metrics.name, json.dumps(metrics.to_dict())))
        self._conn.commit()

    # -- review state: human pick overrides survive restarts/re-runs --
    def set_override(self, group_id: str, photo_name: str | None) -> None:
        if photo_name is None:
            self._conn.execute("DELETE FROM overrides WHERE group_id = ?",
                               (group_id,))
        else:
            self._conn.execute(
                "INSERT OR REPLACE INTO overrides (group_id, photo_name)"
                " VALUES (?, ?)", (group_id, photo_name))
        self._conn.commit()

    def get_override(self, group_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT photo_name FROM overrides WHERE group_id = ?",
            (group_id,)).fetchone()
        return row[0] if row else None

    def all_overrides(self) -> dict[str, str]:
        return dict(self._conn.execute(
            "SELECT group_id, photo_name FROM overrides").fetchall())

    def count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

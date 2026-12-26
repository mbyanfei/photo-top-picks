"""Source connectors: where photos come from.

The engine never talks to a folder path directly. It consumes a stream of
PhotoRecords from a connector, asks the connector for thumbnails during
triage, and asks for full-resolution files only for the final picks. That
is what lets the same funnel run over a local folder today and a cloud
library tomorrow without downloading the library wholesale: triage moves
thumbnails, only the ~1-in-7 picks move at full size.

Connector interface (duck-typed; see LocalFolderSource for the reference
implementation). The full contract — ID stability, capture-time
precedence, thumbnail/full-res semantics, pagination/retry/rate-limit,
change detection, least-privilege auth — is specified in
ARCHITECTURE.md, "Connector contract". Summary:

    kind: str                      "local", "google-drive", "onedrive", ...
    label: str                     human-readable, shown in the UI
    list_records() -> [PhotoRecord]     enumerate; may paginate internally
    local_path(record) -> Path | None   already-on-disk path, if any
    thumbnail(record, max_edge) -> PIL.Image
                                   triage image, long edge <= max_edge;
                                   must work even when the provider has
                                   no thumbnail (fallback: ranged/full
                                   download, downscaled locally)
    full_path(record) -> Path      full-res file on disk (download/cache
                                   for cloud sources; the file itself
                                   for local ones). Picks only.

Connectors are read-only by contract: nothing here writes to the source.
Originals-untouched is an engine invariant, and it starts here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image

from .grouping import capture_time, scan_folder
from .metrics import load_thumbnail


@dataclass
class PhotoRecord:
    """One photo as the engine sees it, wherever it lives.

    `id` is stable and source-namespaced (see ARCHITECTURE.md): the same
    photo must yield the same id across runs so the SQLite index and
    human overrides keep matching it. Never a download URL (those expire)
    and never a bare filename (those collide).
    """
    id: str                 # stable, source-namespaced unique id
    name: str               # filename, e.g. IMG_0001.JPG (display only)
    taken_at: str = ""      # ISO 8601 capture time; "" if unknown.
                            # Precedence: provider photo facet / EXIF
                            # DateTimeOriginal, then file mtime. Naive
                            # EXIF times carry no timezone — see the
                            # timezone caveat in ARCHITECTURE.md.
    taken_at_source: str = ""   # "exif" | "provider" | "mtime" | ""
    size_bytes: int = 0
    width: int = 0          # pixels, 0 if the provider doesn't say
    height: int = 0
    mime_type: str = ""     # e.g. "image/jpeg"; "" if unknown
    fingerprint: str = ""   # provider content hash when offered
                            # (Drive md5Checksum, OneDrive quickXorHash);
                            # change detection without downloading
    path: str = ""          # local path when the source is on disk, else ""

    def to_dict(self) -> dict:
        return asdict(self)


class LocalFolderSource:
    """Photos in a folder on this computer (searched recursively).

    Also covers synced cloud folders (Google Drive for Desktop, OneDrive,
    iCloud for Windows): to the engine they are just local folders.
    """

    kind = "local"

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        if not self.folder.is_dir():
            raise ValueError(f"input folder not found: {folder}")
        self.label = f"Local folder: {self.folder}"
        self._by_id: dict[str, Path] = {}

    def list_records(self) -> list[PhotoRecord]:
        records = []
        self._by_id = {}
        for p in scan_folder(self.folder):
            rel = str(p.relative_to(self.folder))
            self._by_id[rel] = p
            records.append(PhotoRecord(
                id=rel, name=p.name,
                taken_at=capture_time(p).isoformat(),
                size_bytes=p.stat().st_size, path=str(p),
                fingerprint=f"local:{p.stat().st_size}:"
                            f"{int(p.stat().st_mtime)}"))
        return records

    def local_path(self, record: PhotoRecord) -> Path | None:
        p = self._by_id.get(record.id) or (Path(record.path)
                                           if record.path else None)
        return p if p is not None and p.exists() else None

    def thumbnail(self, record: PhotoRecord, max_edge: int = 1024) -> Image.Image:
        path = self.local_path(record)
        if path is None:
            raise FileNotFoundError(record.id)
        return load_thumbnail(path, max_edge)

    def full_path(self, record: PhotoRecord) -> Path:
        path = self.local_path(record)
        if path is None:
            raise FileNotFoundError(record.id)
        return path


# Cloud connectors are iteration 3 (Google Drive, then OneDrive, then the
# Google Photos Picker). They implement the contract above; the UI
# lists them as coming soon until then. See ARCHITECTURE.md "Sources".
COMING_SOON_SOURCES = [
    {"kind": "google-drive", "label": "Google Drive",
     "note": "Coming soon — Drive API, thumbnail-first"},
    {"kind": "onedrive", "label": "OneDrive",
     "note": "Coming soon — Microsoft Graph, thumbnail-first"},
    {"kind": "google-photos", "label": "Google Photos album",
     "note": "Coming soon — via Google's photo picker"},
]

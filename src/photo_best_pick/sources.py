"""Source connectors: where photos come from.

The engine never talks to a folder path directly. It consumes a stream of
PhotoRecords from a connector, asks the connector for thumbnails during
triage, and asks for full-resolution files only for the final picks. That
is what lets the same funnel run over a local folder today and a cloud
library tomorrow without downloading the library wholesale: triage moves
thumbnails, only the ~1-in-7 picks move at full size.

Connector interface (duck-typed; see LocalFolderSource for the reference
implementation). The full contract — account-namespaced IDs,
enumeration scope, shared/remote-item exclusion, capture-time
precedence, thumbnail/full-res semantics, pagination/retry/rate-limit,
change detection, read-only least-privilege auth — is specified in
ARCHITECTURE.md, "Connector contract". Summary:

    kind: str                      "local", "google-drive", "onedrive", ...
    label: str                     human-readable, shown in the UI
    account_id: str                stable provider account id (never an
                                   email); part of every record id, so
                                   personal + work/school accounts on
                                   one provider never collide
    scope: SourceScope             exactly what list_records() enumerates
                                   (folder subtree, whole drive, album,
                                   picker session) — shown in the UI,
                                   never silently widened
    list_records() -> [PhotoRecord]     enumerate the scope; may paginate
                                   internally; shared/remote items
                                   (OneDrive remoteItem, Drive shortcuts
                                   and shared drives) are excluded in
                                   v1 and counted, not followed
    local_path(record) -> Path | None   already-on-disk path, if any
    thumbnail(record, max_edge) -> PIL.Image
                                   triage image, long edge <= max_edge,
                                   orientation normalised by the
                                   connector regardless of source;
                                   must work even when the provider has
                                   no thumbnail (fallback: ranged/full
                                   download, downscaled locally).
                                   Provider thumbnails also make
                                   locally-undecodable formats (HEIC)
                                   triageable cloud-side
    full_path(record) -> Path      full-res file on disk (download/cache
                                   for cloud sources; the file itself
                                   for local ones). Picks only.

Connectors are read-only by contract: nothing here writes to the source.
Originals-untouched is an engine invariant, and it starts here. Write-back
would need a scope upgrade and fresh consent; the UI must not promise it.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote

from PIL import Image

from .grouping import capture_time, scan_folder
from .metrics import load_thumbnail


def _segment(value: str) -> str:
    """Percent-escape one id segment so ':' separators can't be forged."""
    return quote(str(value), safe="-._~")


def namespaced_id(kind: str, account_id: str, *parts: str) -> str:
    """Stable, account-namespaced record id.

    Provider item ids are only unique within an account/tenant, so the
    account is part of the namespace: personal and work/school accounts
    on one provider must never alias in the index or override store.
    E.g. namespaced_id("onedrive", acct, drive_id, item_id),
    namespaced_id("drive", acct, file_id).
    """
    return ":".join([kind, _segment(account_id),
                     *(_segment(p) for p in parts)])


@dataclass(frozen=True)
class SourceScope:
    """Exactly what a connector enumerates — explicit, never widened.

    kind: "folder" (one subtree) | "drive-root" (whole drive) |
          "album" | "picker-session".
    root_id: provider id of the folder/drive/album/session ("" only
          where the kind needs none).
    Changing scope is a new enumeration under a new scope_id: records
    outside it leave the groups, their index entries/overrides are
    retained, and no delta token carries over (see ARCHITECTURE.md).
    """
    kind: str
    root_id: str = ""
    label: str = ""

    @property
    def scope_id(self) -> str:
        return f"{self.kind}:{_segment(self.root_id)}" if self.root_id \
            else self.kind


def delta_token_key(kind: str, account_id: str, drive_id: str,
                    scope: SourceScope) -> str:
    """Index key for a persisted delta token: account + drive + scope.

    A token minted for a folder-scoped delta is meaningless for a
    whole-drive delta (and vice versa), and tokens from two accounts
    must never be replayed against each other.
    """
    return ":".join([kind, _segment(account_id), _segment(drive_id),
                     scope.scope_id])


def change_fingerprint(content_hash: str = "", ctag: str = "",
                       size_bytes: int = 0,
                       modified_at: str = "") -> tuple[str, str]:
    """(fingerprint, fingerprint_source) with fixed precedence.

    Content hash (Drive md5Checksum, OneDrive quickXorHash) first, then
    cTag, then size+modified composite. Never eTag alone: eTags change
    on metadata-only edits and would invalidate cached metrics for
    unchanged bytes. Content hashes can be absent (Drive omits
    md5Checksum for some items) — absence falls through, it does not
    mean "changed every run".
    """
    if content_hash:
        return f"hash:{content_hash}", "content-hash"
    if ctag:
        return f"ctag:{ctag}", "ctag"
    return f"size-mtime:{size_bytes}:{modified_at}", "size-mtime"


@dataclass
class PhotoRecord:
    """One photo as the engine sees it, wherever it lives.

    `id` is stable and account-namespaced (see ARCHITECTURE.md): the same
    photo must yield the same id across runs so the SQLite index and
    human overrides keep matching it, and the same provider item id in
    two accounts must yield two different ids. Never a download URL
    (those expire) and never a bare filename (those collide).
    """
    id: str                 # stable, account-namespaced unique id
    name: str               # filename, e.g. IMG_0001.JPG (display only)
    account_id: str = ""    # stable provider account id ("local" for
                            # folders); never an email address
    scope_id: str = ""      # SourceScope.scope_id it was enumerated in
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
    fingerprint: str = ""   # change-detection signal; precedence:
                            # content hash > cTag > size+modified,
                            # never eTag alone (change_fingerprint())
    fingerprint_source: str = ""  # "content-hash" | "ctag" |
                            # "size-mtime" | "local" | ""
    path: str = ""          # local path when the source is on disk, else ""
    folder: str = ""        # provenance: subfolder under the input root
                            # ("" = root itself), e.g. "2026-12-20"

    def to_dict(self) -> dict:
        return asdict(self)


class LocalFolderSource:
    """Photos in a folder on this computer (searched recursively).

    Also covers synced cloud folders (Google Drive for Desktop, OneDrive,
    iCloud for Windows): to the engine they are just local folders.
    """

    kind = "local"
    account_id = "local"    # the one implicit local account

    def __init__(self, folder: str | Path,
                 exclude_dirs: list[str | Path] | None = None):
        self.folder = Path(folder)
        if not self.folder.is_dir():
            raise ValueError(f"input folder not found: {folder}")
        self.label = f"Local folder: {self.folder}"
        self.scope = SourceScope("folder", str(self.folder), self.label)
        self._by_id: dict[str, Path] = {}
        # Directories never scanned (the run's output folder when it
        # lives inside the input parent). Engine adds its output dir.
        self.exclude_dirs = list(exclude_dirs or [])

    def list_records(self) -> list[PhotoRecord]:
        """Recursive: a parent folder of date subfolders and a leaf
        folder of photos both work; each record keeps its subfolder
        as provenance. Output folders are excluded (scan_folder)."""
        records = []
        self._by_id = {}
        for p in scan_folder(self.folder, exclude_dirs=self.exclude_dirs):
            rel = str(p.relative_to(self.folder))
            parent = str(p.parent.relative_to(self.folder))
            self._by_id[rel] = p
            records.append(PhotoRecord(
                id=rel, name=p.name,
                folder="" if parent == "." else parent,
                account_id=self.account_id,
                scope_id=self.scope.scope_id,
                taken_at=capture_time(p).isoformat(),
                size_bytes=p.stat().st_size, path=str(p),
                fingerprint=f"local:{p.stat().st_size}:"
                            f"{int(p.stat().st_mtime)}",
                fingerprint_source="local"))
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

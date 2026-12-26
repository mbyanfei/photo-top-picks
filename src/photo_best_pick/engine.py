"""The Top Picks engine: one library, three shells.

The CLI, the local web UI (`top-picks serve`) and the future desktop app
are thin shells over this API. The engine is a library, not a service:
shells call it in-process, it emits progress events, and the only server
anywhere is the small local one the web shell starts.

    engine = Engine(output_dir)
    report = engine.run(LocalFolderSource(folder),
                        on_progress=lambda e: print(e.stage, e.done, e.total))

Design invariants:
- Originals are never written. Sources are read-only; every output is a
  copy in the output folder, and output == input is refused.
- Deterministic and explainable: every pick carries its scores/reasons.
- Incremental and resumable: measurements and human overrides live in a
  SQLite index in the output folder. Cancel anytime; re-running resumes
  from cache and respects overrides.
"""
from __future__ import annotations

import io
import json
import shutil
import threading
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from PIL import Image

from .contact_sheet import make_contact_sheet
from .index import PhotoIndex
from .metrics import PhotoMetrics, compute_metrics, file_fingerprint, load_thumbnail
from .reframe import apply_crop, crop_rectangle, reframe_photo, subject_box
from .scoring import rank_group, split_by_phash
from .sources import LocalFolderSource, PhotoRecord

CLOSE_CALL_MARGIN = 0.5   # top-2 score gap below which a group is a close call


@dataclass
class ProgressEvent:
    stage: str              # scan | group | measure | rank | export | done
    done: int = 0
    total: int = 0
    message: str = ""
    cached: int = 0         # measure stage: photos served from cache

    def to_dict(self) -> dict:
        return {"stage": self.stage, "done": self.done, "total": self.total,
                "message": self.message, "cached": self.cached}


class CancelToken:
    """Cooperative cancellation: shells set it, the engine checks it
    between photos/stages and stops cleanly (cache keeps the progress)."""

    def __init__(self):
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


class EngineCancelled(Exception):
    def __init__(self, stage: str, done: int, total: int):
        super().__init__(f"cancelled during {stage} ({done}/{total})")
        self.stage, self.done, self.total = stage, done, total


@dataclass
class EngineOptions:
    gap_seconds: float = 60.0
    workers: int = 4
    max_edge: int = 1024
    detect_faces: bool = True
    make_sheets: bool = True
    reframe_picks: bool = True
    top_k: int = 3
    phash_max_distance: int = 18  # see scoring.PHASH_MAX_DISTANCE


def _metrics_worker(args: tuple[str, int, bool]) -> dict:
    path, max_edge, detect_faces = args
    return compute_metrics(path, max_edge=max_edge,
                           detect_faces=detect_faces).to_dict()


def group_records(records: list[PhotoRecord],
                  gap_seconds: float = 60.0) -> list[dict]:
    """Burst/scene grouping on capture-time gaps (no decoding)."""
    def when(r: PhotoRecord) -> datetime:
        try:
            return datetime.fromisoformat(r.taken_at)
        except (ValueError, TypeError):
            return datetime.min
    timed = sorted(records, key=when)
    groups: list[list[PhotoRecord]] = []
    for rec in timed:
        if groups and (when(rec) - when(groups[-1][-1])).total_seconds() <= gap_seconds:
            groups[-1].append(rec)
        else:
            groups.append([rec])
    return [{"id": f"G{i + 1:03d}",
             "start": g[0].taken_at, "end": g[-1].taken_at,
             "count": len(g),
             "photos": [{"name": r.name, "path": r.path,
                         "taken_at": r.taken_at} for r in g]}
            for i, g in enumerate(groups)]


class Engine:
    def __init__(self, output_dir: str | Path):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.index = PhotoIndex(self.output_dir / "index.sqlite")
        self.report: dict | None = None
        self._paths_by_name: dict[str, Path] = {}

    def close(self) -> None:
        self.index.close()

    # -- review state -------------------------------------------------
    def set_override(self, group_id: str, photo_name: str | None) -> None:
        """Remember a human's pick for a group (None clears it)."""
        self.index.set_override(group_id, photo_name)
        if self.report:
            for g in self.report["groups"]:
                if g["id"] == group_id:
                    names = [r["name"] for r in g["ranked"]]
                    g["override"] = photo_name if photo_name in names else None
                    g["pick"] = g["override"] or g["engine_pick"]

    def overrides(self) -> dict[str, str]:
        return self.index.all_overrides()

    # -- thumbnail service --------------------------------------------
    def register_paths(self, paths_by_name: dict[str, Path]) -> None:
        self._paths_by_name.update(paths_by_name)

    def path_for(self, name: str) -> Path | None:
        """Resolve a photo name from the current report to its file.
        Only names the engine has seen resolve — no path traversal."""
        p = self._paths_by_name.get(Path(name).name)
        return p if p is not None and p.exists() else None

    def thumbnail_bytes(self, name: str, size: int = 400) -> bytes | None:
        """Cached JPEG thumbnail for the UI grid; never decodes full-res
        more than once, never touches the original."""
        path = self.path_for(name)
        if path is None:
            return None
        size = max(64, min(int(size), 1600))
        cache = (self.output_dir / "thumbs" /
                 f"{path.stem}_{file_fingerprint(path)[:8]}_{size}.jpg")
        if cache.exists():
            return cache.read_bytes()
        img = load_thumbnail(path, max_edge=size)
        cache.parent.mkdir(parents=True, exist_ok=True)
        img.save(cache, quality=82)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82)
        return buf.getvalue()

    # -- reframe as data ----------------------------------------------
    def crop_for(self, name: str, aspect: str = "original",
                 tightness: float = 0.0) -> dict | None:
        path = self.path_for(name)
        if path is None:
            return None
        faces = None
        if self.report:
            for g in self.report["groups"]:
                for r in g["ranked"]:
                    if r["name"] == name:
                        faces = r["metrics"].get("faces") or None
        thumb = load_thumbnail(path, max_edge=1024)
        with Image.open(path) as full:
            size = full.size
        rect = crop_rectangle(size, subject_box(thumb, faces),
                              aspect=aspect, tightness=tightness)
        rect["name"] = name
        return rect

    # -- the funnel -----------------------------------------------------
    def run(self, source, options: EngineOptions | None = None,
            on_progress: Callable[[ProgressEvent], None] | None = None,
            cancel: CancelToken | None = None,
            groups: list[dict] | None = None) -> dict:
        """Run group -> measure -> rank -> pick -> reframe over a source.

        `groups` optionally supplies precomputed groups (names only);
        records are then matched by filename. Raises EngineCancelled if
        the cancel token fires; cached measurements make re-running a
        resume, not a restart.
        """
        opts = options or EngineOptions()
        cancel = cancel or CancelToken()
        emit = on_progress or (lambda e: None)

        if isinstance(source, LocalFolderSource) and \
                source.folder.resolve() == self.output_dir.resolve():
            raise ValueError("--out must be a different folder from the "
                             "input (originals are never touched)")

        emit(ProgressEvent("scan", message=f"Scanning {source.label}"))
        records = source.list_records()
        by_name: dict[str, PhotoRecord] = {}
        for r in records:
            by_name.setdefault(r.name, r)
        self._paths_by_name = {r.name: source.local_path(r)
                               for r in records
                               if source.local_path(r) is not None}
        if cancel.cancelled:
            raise EngineCancelled("scan", 0, len(records))

        if groups is not None:
            # groups file may carry usable local paths of its own
            for g in groups:
                for ph in g["photos"]:
                    pp = Path(ph.get("path", ""))
                    if ph["name"] not in by_name and pp.exists():
                        rec = PhotoRecord(id=str(pp), name=ph["name"],
                                          path=str(pp))
                        by_name[ph["name"]] = rec
                        self._paths_by_name[ph["name"]] = pp
        if groups is None:
            groups = group_records(records, opts.gap_seconds)
        emit(ProgressEvent("group", done=len(records), total=len(records),
                           message=f"{len(records)} photos in "
                                   f"{len(groups)} groups"))

        wanted_names = [ph["name"] for g in groups for ph in g["photos"]
                        if ph["name"] in by_name]
        missing = [ph["name"] for g in groups for ph in g["photos"]
                   if ph["name"] not in by_name]
        metrics = self._measure(source, [by_name[n] for n in wanted_names],
                                opts, emit, cancel)

        emit(ProgressEvent("rank", message="Ranking groups"))
        overrides = self.index.all_overrides()
        report_groups = []
        for g in groups:
            members = [metrics[ph["name"]] for ph in g["photos"]
                       if ph["name"] in metrics]
            members.sort(key=lambda m: m.name)
            sub_groups = (split_by_phash(members, opts.phash_max_distance)
                          if len(members) > 1 else [members])
            for si, sub in enumerate(sub_groups):
                if not sub:
                    continue
                ranked = rank_group(sub)
                sub_id = g["id"] if len(sub_groups) == 1 else f"{g['id']}.{si + 1}"
                engine_pick = ranked[0]["name"] if ranked else None
                override = overrides.get(sub_id)
                if override not in [r["name"] for r in ranked]:
                    override = None
                close = (len(ranked) > 1 and
                         ranked[0]["score"] - ranked[1]["score"] < CLOSE_CALL_MARGIN)
                report_groups.append({
                    "id": sub_id, "day": g.get("day"),
                    "start": g.get("start"), "count": len(sub),
                    "ranked": ranked, "engine_pick": engine_pick,
                    "override": override,
                    "pick": override or engine_pick,
                    "alternates": [r["name"] for r in ranked[1:opts.top_k]],
                    "close_call": bool(close),
                })

        self.report = {
            "photo_count": len(wanted_names),
            "missing_count": len(missing), "missing_sample": missing[:20],
            "group_count": len(report_groups),
            "source": {"kind": source.kind, "label": source.label},
            "groups": report_groups,
            "picks": [],
        }
        self.export(opts, emit, cancel)
        emit(ProgressEvent("done", done=len(report_groups),
                           total=len(report_groups),
                           message=f"{len(self.report['picks'])} best shots picked"))
        return self.report

    def _measure(self, source, records: list[PhotoRecord],
                 opts: EngineOptions, emit, cancel) -> dict[str, PhotoMetrics]:
        results: dict[str, PhotoMetrics] = {}
        todo: list[PhotoRecord] = []
        cached = 0
        for rec in records:
            path = source.local_path(rec)
            hit = self.index.get(path) if path is not None else None
            if hit is not None:
                results[rec.name] = hit
                cached += 1
            else:
                todo.append(rec)
        total = len(records)
        emit(ProgressEvent("measure", done=cached, total=total, cached=cached,
                           message=f"Measuring photos ({cached} from cache)"))
        if cancel.cancelled:
            raise EngineCancelled("measure", cached, total)
        if not todo:
            return results

        jobs = []
        for rec in todo:  # cloud sources fetch full/thumbnail to disk first
            jobs.append((str(source.full_path(rec)), opts.max_edge,
                         opts.detect_faces))
        done = cached
        if opts.workers > 1 and len(jobs) > 8:
            pool = ProcessPoolExecutor(max_workers=opts.workers)
            try:
                futures = [pool.submit(_metrics_worker, j) for j in jobs]
                for fut in as_completed(futures):
                    if cancel.cancelled:
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise EngineCancelled("measure", done, total)
                    m = PhotoMetrics(**fut.result())
                    results[m.name] = m
                    if not m.error:
                        self.index.put(m)
                    done += 1
                    emit(ProgressEvent("measure", done=done, total=total,
                                       cached=cached,
                                       message="Measuring photos"))
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
        else:
            for job in jobs:
                if cancel.cancelled:
                    raise EngineCancelled("measure", done, total)
                m = PhotoMetrics(**_metrics_worker(job))
                results[m.name] = m
                if not m.error:
                    self.index.put(m)
                done += 1
                emit(ProgressEvent("measure", done=done, total=total,
                                   cached=cached, message="Measuring photos"))
        return results

    # -- export ---------------------------------------------------------
    def export(self, options: EngineOptions | None = None,
               on_progress=None, cancel: CancelToken | None = None) -> dict:
        """Write picks/, reframed/, contact_sheets/ and the report for the
        current report, honouring overrides. Safe to re-run after review:
        copies only, originals untouched."""
        if self.report is None:
            raise RuntimeError("nothing to export: run the engine first")
        opts = options or EngineOptions()
        cancel = cancel or CancelToken()
        emit = on_progress or (lambda e: None)
        groups = self.report["groups"]
        for i, g in enumerate(groups):
            if cancel.cancelled:
                raise EngineCancelled("export", i, len(groups))
            emit(ProgressEvent("export", done=i, total=len(groups),
                               message="Writing picks and contact sheets"))
            pick_path = self.path_for(g["pick"]) if g["pick"] else None
            if opts.make_sheets and g["count"] > 1:
                sheet = make_contact_sheet(
                    g["ranked"], self._paths_by_name,
                    self.output_dir / "contact_sheets" / f"{g['id']}.jpg",
                    title=f"{g['id']}  {g['count']} photos  pick: {g['pick']}")
                g["contact_sheet"] = str(sheet)
            if pick_path is not None:
                picks_dir = self.output_dir / "picks"
                picks_dir.mkdir(parents=True, exist_ok=True)
                dest = picks_dir / g["pick"]
                if not dest.exists():
                    shutil.copy2(pick_path, dest)
                g["pick_copy"] = str(dest)
                if opts.reframe_picks:
                    faces = next((r["metrics"].get("faces")
                                  for r in g["ranked"]
                                  if r["name"] == g["pick"]), None)
                    g["reframe"] = reframe_photo(
                        pick_path, self.output_dir / "reframed", faces=faces)
                    rect = self.crop_for(g["pick"])
                    if rect:
                        g["crop"] = {k: rect[k] for k in
                                     ("x", "y", "w", "h", "framing_fine")}
        self.report["picks"] = [g["pick"] for g in groups if g["pick"]]
        self._write_report()
        return {"picks": len(self.report["picks"]),
                "groups": len(groups),
                "output_dir": str(self.output_dir)}

    def export_reframed(self, name: str, rect: dict) -> str | None:
        """Write one reframed copy from a UI-adjusted crop rectangle."""
        path = self.path_for(name)
        if path is None:
            return None
        out = self.output_dir / "reframed" / f"{path.stem}_reframed.jpg"
        apply_crop(path, out, rect)
        return str(out)

    def _write_report(self) -> None:
        report = self.report
        (self.output_dir / "report.json").write_text(
            json.dumps(report, indent=1))
        lines = ["# Top picks report", "",
                 f"{report['photo_count']} photos in, "
                 f"{report['group_count']} groups, "
                 f"{len(report['picks'])} picks.", "",
                 "| Group | Photos | Pick | Alternates | Why |",
                 "|---|---|---|---|---|"]
        for g in report["groups"]:
            top = g["ranked"][0] if g["ranked"] else {}
            pick = g["pick"] + (" (your override)" if g.get("override") else "")
            lines.append(f"| {g['id']} | {g['count']} | {pick} | "
                         f"{', '.join(g['alternates'])} | "
                         f"{'; '.join(top.get('reasons', []))} |")
        (self.output_dir / "report.md").write_text("\n".join(lines) + "\n")

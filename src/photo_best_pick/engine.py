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
from .scoring import (merge_scenes, picks_for_scene, rank_group,
                      select_scene_picks, split_by_phash)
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
    phash_max_distance: int = 18  # burst split, see scoring
    scene_phash_distance: int = 26  # scene merge, looser + palette gate
    scene_gap_seconds: float = 1800.0
    picks_density: str = "balanced"  # fewer | balanced | more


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
    timed = sorted(records, key=lambda r: (when(r), r.id))
    groups: list[list[PhotoRecord]] = []
    for rec in timed:
        if (groups and rec.folder == groups[-1][-1].folder
                and (when(rec) - when(groups[-1][-1])).total_seconds()
                <= gap_seconds):
            groups[-1].append(rec)
        else:
            groups.append([rec])
    return [{"id": f"G{i + 1:03d}",
             "start": g[0].taken_at, "end": g[-1].taken_at,
             "count": len(g), "folder": g[0].folder,
             "photos": [{"name": r.name, "path": r.path, "key": r.id,
                         "folder": r.folder,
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
        """Remember a human's pick for a scene (None clears it).

        The override becomes the scene's first pick; the remaining
        scene picks are re-selected around it for variety. Accepts a
        photo key (relative path) or a bare filename.
        """
        self.index.set_override(group_id, photo_name)
        if self.report:
            for g in self.report["groups"]:
                if g["id"] == group_id:
                    keys = {r["key"]: r for r in g["ranked"]}
                    names = {r["name"]: r for r in g["ranked"]}
                    row = keys.get(photo_name) or names.get(photo_name)
                    g["override"] = row["name"] if row else None
                    subgroup_of = {k: sg["id"] for sg in g["subgroups"]
                                   for k in sg["photo_keys"]}
                    chosen = select_scene_picks(
                        g["ranked"], g["pick_target"], subgroup_of,
                        forced_key=row["key"] if row else None)
                    g["picks"] = [r["name"] for r in chosen]
                    g["pick_keys"] = [r["key"] for r in chosen]
                    g["pick"] = g["picks"][0] if g["picks"] else None

    def overrides(self) -> dict[str, str]:
        return self.index.all_overrides()

    # -- thumbnail service --------------------------------------------
    def register_paths(self, paths_by_name: dict[str, Path]) -> None:
        self._paths_by_name.update(paths_by_name)

    def path_for(self, name: str) -> Path | None:
        """Resolve a photo name from the current report to its file.
        Only names the engine has seen resolve — no path traversal."""
        p = (self._paths_by_name.get(name)
             or self._paths_by_name.get(Path(name).name))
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

        if isinstance(source, LocalFolderSource):
            if source.folder.resolve() == self.output_dir.resolve():
                raise ValueError("--out must be a different folder from the "
                                 "input (originals are never touched)")
            # Output may live inside the input parent (…/top-picks next
            # to the date subfolders) — exclude it from the scan so
            # exports are never re-ingested.
            if self.output_dir.resolve() not in \
                    [Path(d).resolve() for d in source.exclude_dirs]:
                source.exclude_dirs.append(self.output_dir)

        emit(ProgressEvent("scan", message=f"Scanning {source.label}"))
        records = source.list_records()
        by_key: dict[str, PhotoRecord] = {r.id: r for r in records}
        by_name: dict[str, PhotoRecord] = {}
        for r in records:
            by_name.setdefault(r.name, r)
        self._paths_by_name = {}
        for r in records:
            local = source.local_path(r)
            if local is not None:
                self._paths_by_name[r.id] = local
                self._paths_by_name.setdefault(r.name, local)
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
                        by_key[rec.id] = rec
                        self._paths_by_name[ph["name"]] = pp
                        self._paths_by_name[rec.id] = pp
        if groups is None:
            groups = group_records(records, opts.gap_seconds)
        emit(ProgressEvent("group", done=len(records), total=len(records),
                           message=f"{len(records)} photos in "
                                   f"{len(groups)} burst groups"))

        def record_for(ph: dict) -> PhotoRecord | None:
            return by_key.get(ph.get("key", "")) or by_name.get(ph["name"])

        wanted = [record_for(ph) for g in groups for ph in g["photos"]]
        wanted = [r for r in wanted if r is not None]
        missing = [ph["name"] for g in groups for ph in g["photos"]
                   if record_for(ph) is None]
        # de-duplicate while keeping order (groups files may repeat)
        seen: set[str] = set()
        unique_wanted = []
        for r in wanted:
            if r.id not in seen:
                seen.add(r.id)
                unique_wanted.append(r)
        metrics = self._measure(source, unique_wanted, opts, emit, cancel)

        emit(ProgressEvent("rank", message="Merging bursts into scenes"))
        overrides = self.index.all_overrides()

        # Level 1: burst subgroups (phash split within a time session).
        subgroups = []
        for g in groups:
            members = []
            for ph in g["photos"]:
                rec = record_for(ph)
                if rec is not None and rec.id in metrics:
                    members.append(metrics[rec.id])
            members.sort(key=lambda m: (m.taken_at, m.key))
            if not members:
                continue
            subs = (split_by_phash(members, opts.phash_max_distance)
                    if len(members) > 1 else [members])
            for si, sub in enumerate(subs):
                if not sub:
                    continue
                subgroups.append({
                    "id": g["id"] if len(subs) == 1 else f"{g['id']}.{si + 1}",
                    "members": sub,
                    "folder": sub[0].folder,
                    "start": sub[0].taken_at or g.get("start", ""),
                    "end": sub[-1].taken_at or g.get("end", ""),
                    "day": g.get("day"),
                })
        subgroups.sort(key=lambda sg: (sg["start"], sg["id"]))

        # Level 2: scenes — neighbouring subgroups, same scenery.
        scenes = merge_scenes(subgroups, opts.scene_phash_distance,
                              opts.scene_gap_seconds)
        report_groups = []
        for i, scene in enumerate(scenes):
            members = sorted(scene["members"],
                             key=lambda m: (m.taken_at, m.key))
            ranked = rank_group(members)
            subgroup_of = {m.key: sg["id"] for sg in scene["subgroups"]
                           for m in sg["members"]}
            for row in ranked:
                row["subgroup"] = subgroup_of.get(row["key"])
            scene_id = f"S{i + 1:03d}"
            target = picks_for_scene(len(members), opts.picks_density)
            # Overrides: scene id first, then a legacy subgroup id
            # (pre-0.4 runs stored one pick per subgroup).
            override_name = overrides.get(scene_id)
            if override_name is None:
                for sg in scene["subgroups"]:
                    if overrides.get(sg["id"]):
                        override_name = overrides[sg["id"]]
                        break
            forced = None
            if override_name:
                forced = next((r["key"] for r in ranked
                               if r["key"] == override_name
                               or r["name"] == override_name), None)
            chosen = select_scene_picks(ranked, target, subgroup_of,
                                        forced_key=forced)
            engine_chosen = select_scene_picks(ranked, target, subgroup_of)
            chosen_keys = {r["key"] for r in chosen}
            close = (len(ranked) > target and target >= 1 and
                     ranked[target - 1]["score"] - ranked[target]["score"]
                     < CLOSE_CALL_MARGIN)
            report_groups.append({
                "id": scene_id,
                "day": scene["subgroups"][0].get("day"),
                "folder": scene["folder"],
                "folders": sorted({sg["folder"]
                                   for sg in scene["subgroups"]}),
                "start": scene["start"], "end": scene["end"],
                "count": len(members),
                "subgroup_count": len(scene["subgroups"]),
                "subgroups": [{
                    "id": sg["id"], "count": len(sg["members"]),
                    "folder": sg["folder"],
                    "start": sg["start"], "end": sg["end"],
                    "photo_keys": [m.key for m in sg["members"]],
                    "photos": [m.name for m in sg["members"]],
                } for sg in scene["subgroups"]],
                "ranked": ranked,
                "pick_target": target,
                "engine_pick": engine_chosen[0]["name"] if engine_chosen else None,
                "engine_picks": [r["name"] for r in engine_chosen],
                "override": (chosen[0]["name"]
                             if forced and chosen else None),
                "pick": chosen[0]["name"] if chosen else None,
                "picks": [r["name"] for r in chosen],
                "pick_keys": [r["key"] for r in chosen],
                "pick_labels": [r["label"] for r in chosen],
                "alternates": [r["name"] for r in ranked
                               if r["key"] not in chosen_keys][:opts.top_k],
                "close_call": bool(close),
            })

        folders = sorted({r.folder for r in records})
        self.report = {
            "photo_count": len(unique_wanted),
            "missing_count": len(missing), "missing_sample": missing[:20],
            "group_count": len(report_groups),      # scenes (compat name)
            "scene_count": len(report_groups),
            "subgroup_count": len(subgroups),
            "folders": folders,
            "picks_density": opts.picks_density,
            "source": {"kind": source.kind, "label": source.label},
            "groups": report_groups,
            "scenes": report_groups,
            "picks": [],
        }
        self.export(opts, emit, cancel)
        emit(ProgressEvent("done", done=len(report_groups),
                           total=len(report_groups),
                           message=f"{len(self.report['picks'])} best shots "
                                   f"picked from {len(report_groups)} scenes"))
        return self.report

    def _measure(self, source, records: list[PhotoRecord],
                 opts: EngineOptions, emit, cancel) -> dict[str, PhotoMetrics]:
        results: dict[str, PhotoMetrics] = {}
        todo: list[PhotoRecord] = []
        cached = 0
        for rec in records:
            path = source.local_path(rec)
            hit = self.index.get(path) if path is not None else None
            if hit is not None and hit.color_hist:
                hit.key, hit.folder = rec.id, rec.folder
                hit.taken_at = rec.taken_at
                results[rec.id] = hit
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
            jobs.append((rec, str(source.full_path(rec))))
        done = cached
        if opts.workers > 1 and len(jobs) > 8:
            pool = ProcessPoolExecutor(max_workers=opts.workers)
            try:
                futures = {pool.submit(
                    _metrics_worker,
                    (path, opts.max_edge, opts.detect_faces)): rec
                    for rec, path in jobs}
                for fut in as_completed(futures):
                    if cancel.cancelled:
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise EngineCancelled("measure", done, total)
                    m = PhotoMetrics(**fut.result())
                    rec = futures[fut]
                    m.key, m.folder, m.taken_at = rec.id, rec.folder, rec.taken_at
                    results[rec.id] = m
                    if not m.error:
                        self.index.put(m)
                    done += 1
                    emit(ProgressEvent("measure", done=done, total=total,
                                       cached=cached,
                                       message="Measuring photos"))
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
        else:
            for rec, path in jobs:
                if cancel.cancelled:
                    raise EngineCancelled("measure", done, total)
                m = PhotoMetrics(**_metrics_worker(
                    (path, opts.max_edge, opts.detect_faces)))
                m.key, m.folder, m.taken_at = rec.id, rec.folder, rec.taken_at
                results[rec.id] = m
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
        all_picks: list[str] = []
        for i, g in enumerate(groups):
            if cancel.cancelled:
                raise EngineCancelled("export", i, len(groups))
            emit(ProgressEvent("export", done=i, total=len(groups),
                               message="Writing picks and contact sheets"))
            if opts.make_sheets and g["count"] > 1:
                sheet = make_contact_sheet(
                    g["ranked"], self._paths_by_name,
                    self.output_dir / "contact_sheets" / f"{g['id']}.jpg",
                    title=(f"{g['id']}  {g['count']} photos  "
                           f"{g.get('subgroup_count', 1)} bursts  "
                           f"picks: {', '.join(g['picks'])}"),
                    pick_keys=set(g["pick_keys"]))
                g["contact_sheet"] = str(sheet)
            g["pick_copies"] = []
            g["reframes"] = []
            for key in g["pick_keys"]:
                row = next(r for r in g["ranked"] if r["key"] == key)
                pick_path = self.path_for(key)
                if pick_path is None:
                    continue
                # Mirror the provenance subfolder: picks/2026-12-20/…
                sub = Path(row["folder"]) if row["folder"] else Path(".")
                dest = self.output_dir / "picks" / sub / row["name"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.exists():
                    shutil.copy2(pick_path, dest)
                g["pick_copies"].append(str(dest))
                all_picks.append(row["label"])
                if opts.reframe_picks:
                    faces = row["metrics"].get("faces") or None
                    g["reframes"].append(reframe_photo(
                        pick_path,
                        self.output_dir / "reframed" / sub, faces=faces))
            g["pick_copy"] = g["pick_copies"][0] if g["pick_copies"] else None
            g["reframe"] = g["reframes"][0] if g["reframes"] else None
            if g["pick"]:
                rect = self.crop_for(g["pick_keys"][0])
                if rect:
                    g["crop"] = {k: rect[k] for k in
                                 ("x", "y", "w", "h", "framing_fine")}
        self.report["picks"] = all_picks
        self._write_report()
        return {"picks": len(all_picks),
                "groups": len(groups), "scenes": len(groups),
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
                 f"{report.get('subgroup_count', '?')} burst groups merged "
                 f"into {report['scene_count']} scenes, "
                 f"{len(report['picks'])} picks "
                 f"(density: {report.get('picks_density', 'balanced')}).",
                 "",
                 "| Scene | Folder | Photos | Bursts | Picks | Alternates | Why |",
                 "|---|---|---|---|---|---|---|"]
        for g in report["groups"]:
            top = g["ranked"][0] if g["ranked"] else {}
            picks = ", ".join(g["pick_labels"])
            if g.get("override"):
                picks += " (first pick is your override)"
            lines.append(
                f"| {g['id']} | {g.get('folder') or '.'} | {g['count']} | "
                f"{g.get('subgroup_count', 1)} | {picks} | "
                f"{', '.join(g['alternates'])} | "
                f"{'; '.join(top.get('reasons', []))} |")
        (self.output_dir / "report.md").write_text("\n".join(lines) + "\n")

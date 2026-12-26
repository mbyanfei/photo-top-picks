"""Backwards-compatible pipeline entry point.

The funnel itself lives in engine.py now (iteration 1): the CLI, the local
web UI and the future desktop app are shells over the same Engine API.
`run()` keeps its original signature for existing callers/tests.
"""
from __future__ import annotations

from pathlib import Path

from .engine import CancelToken, Engine, EngineOptions
from .grouping import load_groups
from .index import PhotoIndex
from .metrics import PhotoMetrics
from .sources import LocalFolderSource


def collect_metrics(paths: list[Path], index: PhotoIndex | None,
                    workers: int = 4, max_edge: int = 1024,
                    detect_faces: bool = True) -> dict[str, PhotoMetrics]:
    """Metrics for every path, from cache where possible (compat helper)."""
    from .engine import _metrics_worker
    results: dict[str, PhotoMetrics] = {}
    for p in paths:
        cached = index.get(p) if index else None
        if cached is not None:
            results[p.name] = cached
        else:
            m = PhotoMetrics(**_metrics_worker((str(p), max_edge, detect_faces)))
            results[m.name] = m
            if index and not m.error:
                index.put(m)
    return results


def run(input_dir: str | Path | None = None,
        groups_file: str | Path | None = None,
        output_dir: str | Path = "photo-best-pick-output",
        gap_seconds: float = 60.0, workers: int = 4,
        max_edge: int = 1024, detect_faces: bool = True,
        make_sheets: bool = True, reframe_picks: bool = True,
        top_k: int = 3, phash_max_distance: int = 18,
        scene_phash_distance: int = 26, scene_gap_seconds: float = 1800.0,
        picks_density: str = "balanced", on_progress=None,
        cancel: CancelToken | None = None) -> dict:
    """Run the funnel over a folder. Originals are only read."""
    if not input_dir and not groups_file:
        raise ValueError("provide input_dir and/or groups_file")
    if input_dir and Path(output_dir).resolve() == Path(input_dir).resolve():
        raise ValueError("--out must be a different folder from the input "
                         "(originals are never touched)")
    groups = load_groups(groups_file) if groups_file else None
    # A groups file from another machine still needs local files to
    # measure; they are matched by filename inside input_dir.
    source = LocalFolderSource(input_dir) if input_dir else _EmptySource()
    engine = Engine(output_dir)
    try:
        return engine.run(
            source,
            EngineOptions(gap_seconds=gap_seconds, workers=workers,
                          max_edge=max_edge, detect_faces=detect_faces,
                          make_sheets=make_sheets,
                          reframe_picks=reframe_picks, top_k=top_k,
                          phash_max_distance=phash_max_distance,
                          scene_phash_distance=scene_phash_distance,
                          scene_gap_seconds=scene_gap_seconds,
                          picks_density=picks_density),
            on_progress=on_progress, cancel=cancel, groups=groups)
    finally:
        engine.close()


class _EmptySource:
    kind = "local"
    label = "groups file (no local folder)"

    def list_records(self):
        return []

    def local_path(self, record):
        return None

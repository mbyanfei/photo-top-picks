"""photo-best-pick / Top Picks: pick the best frame from every burst,
reframe the rest. One engine, three shells (CLI, local web UI, desktop).

Thumbnail-first, cache-backed, parallel. Originals are never modified.
"""
from .engine import CancelToken, Engine, EngineCancelled, EngineOptions
from .pipeline import run
from .sources import LocalFolderSource, PhotoRecord

__version__ = "0.2.1"
__all__ = ["run", "Engine", "EngineOptions", "EngineCancelled",
           "CancelToken", "LocalFolderSource", "PhotoRecord", "__version__"]

"""photo-best-pick / Top Picks: pick the best frame from every burst,
reframe the rest. One engine, three shells (CLI, local web UI, desktop).

Thumbnail-first, cache-backed, parallel. Originals are never modified.
"""
from .engine import CancelToken, Engine, EngineCancelled, EngineOptions
from .pipeline import run
from .sources import (LocalFolderSource, PhotoRecord,
                      SourceScope, change_fingerprint,
                      delta_token_key, namespaced_id)

__version__ = "0.3.0"
__all__ = ["run", "Engine", "EngineOptions", "EngineCancelled",
           "CancelToken", "LocalFolderSource", "PhotoRecord",
           "SourceScope", "namespaced_id", "delta_token_key",
           "change_fingerprint", "__version__"]

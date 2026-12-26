"""Local web server for `top-picks serve` (iteration 1).

Stdlib only — http.server, no framework. Justification: the UI is one
page plus a handful of JSON endpoints on localhost; a framework would add
install weight and a second thing to keep updated for zero user benefit.
Progress is polled (GET /api/state) rather than SSE: simpler, robust
through proxies/browsers, and progress updates are coarse by design.

Binds 127.0.0.1 by default: this serves your photo thumbnails, so it is
not exposed to the network unless you explicitly ask (--host).
"""
from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .engine import CancelToken, Engine, EngineCancelled, EngineOptions
from .sources import COMING_SOON_SOURCES, LocalFolderSource
from .webui import HTML


class AppState:
    """One engine job at a time; the UI polls this."""

    def __init__(self, input_dir: str = "", output_dir: str = ""):
        self.input = input_dir
        self.output = output_dir
        self.status = "idle"          # idle|running|done|cancelled|error
        self.progress: dict = {}
        self.error = ""
        self.engine: Engine | None = None
        self.cancel = CancelToken()
        self.lock = threading.Lock()

    def start_run(self, input_dir: str, output_dir: str,
                  gap: float = 60.0, picks_density: str = "balanced",
                  scene_distance: int = 26) -> None:
        if not input_dir or not Path(input_dir).is_dir():
            raise ValueError(f"photo folder not found: {input_dir or '(empty)'}")
        if not output_dir:
            raise ValueError("choose an output folder")
        if Path(input_dir).resolve() == Path(output_dir).resolve():
            raise ValueError("output folder must be different from the photo "
                             "folder (originals are never touched)")
        with self.lock:
            if self.status == "running":
                raise RuntimeError("a run is already in progress")
            self.input, self.output = input_dir, output_dir
            self.status, self.error, self.progress = "running", "", {}
            self.cancel = CancelToken()
            if self.engine is not None:
                self.engine.close()
            self.engine = Engine(output_dir)
            engine, cancel = self.engine, self.cancel

        def work():
            try:
                engine.run(
                    LocalFolderSource(input_dir),
                    EngineOptions(
                        gap_seconds=gap,
                        picks_density=(picks_density if picks_density in
                                       ("fewer", "balanced", "more")
                                       else "balanced"),
                        scene_phash_distance=max(18, min(34,
                                                         int(scene_distance)))),
                    on_progress=lambda e: setattr(
                        self, "progress", e.to_dict()),
                    cancel=cancel)
                self.status = "done"
            except EngineCancelled:
                self.status = "cancelled"
            except Exception as exc:  # surfaced to the UI, not swallowed
                self.status, self.error = "error", f"{type(exc).__name__}: {exc}"

        threading.Thread(target=work, daemon=True).start()

    def public_state(self) -> dict:
        return {"status": self.status, "progress": self.progress,
                "error": self.error, "input": self.input,
                "output": self.output}


def _group_view(g: dict) -> dict:
    """One scene for the UI: picks first-class, burst subgroups nested."""
    return {"id": g["id"], "count": g["count"], "pick": g["pick"],
            "picks": g["picks"], "pick_keys": g["pick_keys"],
            "pick_labels": g["pick_labels"],
            "pick_target": g["pick_target"],
            "folder": g.get("folder", ""),
            "subgroup_count": g.get("subgroup_count", 1),
            "subgroups": g.get("subgroups", []),
            "engine_pick": g["engine_pick"], "override": g["override"],
            "close_call": g["close_call"], "alternates": g["alternates"],
            "ranked": [{"name": r["name"], "key": r["key"],
                        "label": r["label"], "folder": r["folder"],
                        "subgroup": r.get("subgroup"),
                        "score": r["score"],
                        "rank": r["rank"], "reasons": r["reasons"]}
                       for r in g["ranked"]]}


def make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal clean
            pass

        def _json(self, data, status=200):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            return json.loads(self.rfile.read(length) or b"{}")

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            try:
                if url.path == "/":
                    body = HTML.encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif url.path == "/api/state":
                    self._json(state.public_state())
                elif url.path == "/api/sources":
                    self._json({"sources": [
                        {"kind": "local", "label": "📁 Local folder",
                         "note": "Photos on this computer (incl. synced "
                                 "Drive/OneDrive/iCloud folders)",
                         "available": True},
                        *[{**s, "available": False}
                          for s in COMING_SOON_SOURCES]]})
                elif url.path == "/api/groups":
                    if not state.engine or not state.engine.report:
                        return self._json({"error": "no results yet"}, 409)
                    r = state.engine.report
                    self._json({"photo_count": r["photo_count"],
                                "group_count": r["group_count"],
                                "scene_count": r["scene_count"],
                                "subgroup_count": r["subgroup_count"],
                                "pick_count": len(r["picks"]),
                                "folders": r.get("folders", []),
                                "groups": [_group_view(g)
                                           for g in r["groups"]]})
                elif url.path == "/api/thumb":
                    name = (q.get("name") or [""])[0]
                    size = int((q.get("size") or ["400"])[0])
                    data = (state.engine.thumbnail_bytes(name, size)
                            if state.engine else None)
                    if data is None:
                        return self._json({"error": "unknown photo"}, 404)
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "private, max-age=3600")
                    self.end_headers()
                    self.wfile.write(data)
                elif url.path == "/api/reframe":
                    name = (q.get("name") or [""])[0]
                    rect = state.engine.crop_for(
                        name, aspect=(q.get("aspect") or ["original"])[0],
                        tightness=float((q.get("tightness") or ["0"])[0]))
                    if rect is None:
                        return self._json({"error": "unknown photo"}, 404)
                    self._json({"rect": rect})
                else:
                    self._json({"error": "not found"}, 404)
            except Exception as exc:
                self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

        def do_POST(self):
            url = urlparse(self.path)
            try:
                if url.path == "/api/run":
                    body = self._body()
                    state.start_run(body.get("input", ""),
                                    body.get("output", ""),
                                    float(body.get("gap", 60)),
                                    body.get("picks_density", "balanced"),
                                    int(body.get("scene_distance", 26)))
                    self._json({"ok": True})
                elif url.path == "/api/cancel":
                    state.cancel.cancel()
                    self._json({"ok": True})
                elif url.path == "/api/override":
                    body = self._body()
                    state.engine.set_override(body["group_id"],
                                              body.get("name"))
                    self._json({"ok": True,
                                "overrides": state.engine.overrides()})
                elif url.path == "/api/reframe":
                    body = self._body()
                    out = state.engine.export_reframed(body["name"],
                                                       body["rect"])
                    if out is None:
                        return self._json({"error": "unknown photo"}, 404)
                    self._json({"ok": True, "output": out})
                elif url.path == "/api/export":
                    self._json(state.engine.export())
                else:
                    self._json({"error": "not found"}, 404)
            except (ValueError, RuntimeError) as exc:
                self._json({"error": str(exc)}, 400)
            except Exception as exc:
                self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    return Handler


def make_server(input_dir: str = "", output_dir: str = "",
                host: str = "127.0.0.1", port: int = 8765):
    """Create (but do not start) the HTTP server; returns (httpd, url).

    Port 0 asks the OS for a free port — the desktop wrapper uses that
    so it never collides with a `top-picks serve` already running.
    The caller owns the lifecycle: serve_forever(), shutdown(),
    server_close().
    """
    state = AppState(input_dir, output_dir)
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    url = f"http://{host}:{httpd.server_address[1]}/"
    return httpd, url


def serve(input_dir: str = "", output_dir: str = "", host: str = "127.0.0.1",
          port: int = 8765, open_browser: bool = True) -> None:
    httpd, url = make_server(input_dir, output_dir, host, port)
    print(f"Top Picks is running at {url}")
    print("Press Ctrl+C to stop. Your originals are never touched.")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()

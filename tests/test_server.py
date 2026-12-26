"""Iteration 1 local web UI tests, headless over real HTTP on an ephemeral
port. Run: python tests/test_server.py  (or pytest)"""
import json
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent / "examples"))

from make_synthetic import main as make_synthetic  # noqa: E402
from photo_best_pick.server import AppState, make_handler  # noqa: E402


def _req(base, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _json(base, path, body=None):
    status, raw = _req(base, path, body)
    return status, json.loads(raw or b"{}")


def test_web_ui_end_to_end():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        photos = tmp / "photos"
        make_synthetic(str(photos))
        out = tmp / "out"
        state = AppState()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            status, raw = _req(base, "/")
            assert status == 200 and b"Top Picks" in raw

            status, d = _json(base, "/api/sources")
            kinds = {s["kind"]: s["available"] for s in d["sources"]}
            assert kinds["local"] and not kinds["google-photos"]

            # out == input is refused, missing folder is refused
            status, d = _json(base, "/api/run",
                              {"input": str(photos), "output": str(photos)})
            assert status == 400 and "different" in d["error"]
            status, d = _json(base, "/api/run",
                              {"input": str(tmp / "nope"), "output": str(out)})
            assert status == 400

            status, d = _json(base, "/api/run",
                              {"input": str(photos), "output": str(out)})
            assert status == 200
            for _ in range(100):
                _, s = _json(base, "/api/state")
                if s["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.2)
            assert s["status"] == "done", s

            status, d = _json(base, "/api/groups")
            assert d["photo_count"] == 5 and d["group_count"] == 2
            g = d["groups"][0]
            assert g["pick"] == "IMG_0001.JPG" and g["ranked"][0]["score"] >= \
                g["ranked"][1]["score"]

            status, raw = _req(base, "/api/thumb?name=IMG_0001.JPG&size=200")
            assert status == 200 and raw[:2] == b"\xff\xd8"
            status, _ = _req(base, "/api/thumb?name=..%2F..%2Fetc%2Fpasswd")
            assert status == 404

            # override the winner, then export honours it
            status, d = _json(base, "/api/override",
                              {"group_id": g["id"], "name": "IMG_0002.JPG"})
            assert status == 200
            _, d = _json(base, "/api/groups")
            assert d["groups"][0]["pick"] == "IMG_0002.JPG"
            assert d["groups"][0]["override"] == "IMG_0002.JPG"

            status, d = _json(base,
                              "/api/reframe?name=IMG_0010.JPG&aspect=1:1")
            assert status == 200 and 0 < d["rect"]["w"] <= 1
            status, d = _json(base, "/api/reframe",
                              {"name": "IMG_0010.JPG", "rect": d["rect"]})
            assert status == 200 and Path(d["output"]).exists()

            status, d = _json(base, "/api/export", {})
            assert status == 200 and d["picks"] == 2
            assert (out / "picks" / "IMG_0002.JPG").exists()
            assert (out / "report.md").exists()
            # originals untouched
            assert sorted(p.name for p in photos.iterdir()) == [
                "IMG_0001.JPG", "IMG_0002.JPG", "IMG_0003.JPG",
                "IMG_0010.JPG", "IMG_0011.JPG"]
        finally:
            httpd.shutdown()
            if state.engine:
                state.engine.close()


if __name__ == "__main__":
    test_web_ui_end_to_end()
    print("all server tests passed")

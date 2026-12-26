"""Iteration 1 engine API tests: progress, cancel/resume, overrides,
thumbnail service, reframe-as-data, source connector.
Run: python tests/test_engine.py  (or pytest)"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent / "examples"))

from make_synthetic import main as make_synthetic  # noqa: E402
from photo_best_pick.engine import (CancelToken, Engine, EngineCancelled,  # noqa: E402
                                    EngineOptions)
from photo_best_pick.sources import LocalFolderSource  # noqa: E402

OPTS = EngineOptions(workers=1, detect_faces=False)


def _photos(tmp: Path) -> Path:
    photos = tmp / "photos"
    make_synthetic(str(photos))
    return photos


def test_progress_events_and_report():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        events = []
        engine = Engine(tmp / "out")
        report = engine.run(LocalFolderSource(_photos(tmp)), OPTS,
                            on_progress=events.append)
        stages = [e.stage for e in events]
        assert stages[0] == "scan" and stages[-1] == "done"
        assert "measure" in stages and "group" in stages
        measure = [e for e in events if e.stage == "measure"]
        assert measure[-1].done == measure[-1].total == 5
        assert report["photo_count"] == 5 and report["group_count"] == 2
        assert report["groups"][0]["pick"] == "IMG_0001.JPG"
        assert report["source"]["kind"] == "local"
        engine.close()


def test_cancel_then_resume_from_cache():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        photos = _photos(tmp)
        token = CancelToken()
        seen = {"n": 0}

        def cancel_after_two(event):
            if event.stage == "measure" and event.done >= 2:
                token.cancel()
            seen["n"] += 1

        engine = Engine(tmp / "out")
        try:
            engine.run(LocalFolderSource(photos), OPTS,
                       on_progress=cancel_after_two, cancel=token)
            raise AssertionError("should have cancelled")
        except EngineCancelled as exc:
            assert exc.stage == "measure"
        # resume: same output folder, cache makes it finish the job
        events = []
        report = engine.run(LocalFolderSource(photos), OPTS,
                            on_progress=events.append)
        assert report["photo_count"] == 5
        cached = max(e.cached for e in events if e.stage == "measure")
        assert cached >= 2, "resume should reuse cached measurements"
        engine.close()


def test_override_persists_across_engines_and_reruns():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        photos = _photos(tmp)
        engine = Engine(tmp / "out")
        report = engine.run(LocalFolderSource(photos), OPTS)
        gid = report["groups"][0]["id"]
        engine.set_override(gid, "IMG_0002.JPG")
        assert engine.report["groups"][0]["pick"] == "IMG_0002.JPG"
        engine.export(OPTS)
        engine.close()
        # new engine, same output folder: override survives and re-runs obey it
        engine2 = Engine(tmp / "out")
        report2 = engine2.run(LocalFolderSource(photos), OPTS)
        g = report2["groups"][0]
        assert g["engine_pick"] == "IMG_0001.JPG"
        assert g["override"] == "IMG_0002.JPG" and g["pick"] == "IMG_0002.JPG"
        engine2.set_override(gid, None)
        assert engine2.overrides() == {}
        engine2.close()


def test_thumbnail_service_and_traversal_refusal():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        engine = Engine(tmp / "out")
        engine.run(LocalFolderSource(_photos(tmp)), OPTS)
        data = engine.thumbnail_bytes("IMG_0001.JPG", size=200)
        assert data[:2] == b"\xff\xd8"  # JPEG magic
        assert engine.thumbnail_bytes("../../etc/passwd") is None
        assert engine.thumbnail_bytes("NOPE.JPG") is None
        # second call serves the cached thumbnail file
        assert list((tmp / "out" / "thumbs").glob("*.jpg"))
        engine.close()


def test_crop_rectangle_as_data():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        engine = Engine(tmp / "out")
        engine.run(LocalFolderSource(_photos(tmp)), OPTS)
        rect = engine.crop_for("IMG_0010.JPG")  # off-centre subject
        assert 0 <= rect["x"] < 1 and 0 < rect["w"] <= 1
        square = engine.crop_for("IMG_0010.JPG", aspect="1:1", tightness=0.5)
        assert square["w"] < rect["w"] or square["h"] < rect["h"]
        out = engine.export_reframed("IMG_0010.JPG", square)
        assert Path(out).exists()
        assert engine.crop_for("NOPE.JPG") is None
        engine.close()


def test_out_equals_input_refused():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        photos = _photos(tmp)
        engine = Engine(photos)
        try:
            engine.run(LocalFolderSource(photos), OPTS)
            raise AssertionError("should refuse out == input")
        except ValueError:
            pass
        engine.close()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
    print("all engine tests passed")

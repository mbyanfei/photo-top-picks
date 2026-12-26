"""Smoke tests on synthetic photos: python -m pytest tests/ -q
(or run directly: python tests/test_pipeline.py)"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent / "examples"))

from make_synthetic import main as make_synthetic  # noqa: E402
from photo_best_pick.metrics import compute_metrics, hamming  # noqa: E402
from photo_best_pick.pipeline import run  # noqa: E402
from photo_best_pick.reframe import reframe_photo  # noqa: E402


def _synthetic_dir(tmp: Path) -> Path:
    photos = tmp / "photos"
    make_synthetic(str(photos))
    return photos


def test_sharp_beats_blurred_and_dark():
    with tempfile.TemporaryDirectory() as td:
        photos = _synthetic_dir(Path(td))
        sharp = compute_metrics(photos / "IMG_0001.JPG", detect_faces=False)
        blurred = compute_metrics(photos / "IMG_0002.JPG", detect_faces=False)
        dark = compute_metrics(photos / "IMG_0003.JPG", detect_faces=False)
        assert sharp.sharpness > blurred.sharpness
        assert dark.exposure_mean < sharp.exposure_mean
        # same scene -> close perceptual hashes; different scene -> farther
        assert hamming(sharp.phash, blurred.phash) <= 12


def test_pipeline_end_to_end_and_cache():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        photos = _synthetic_dir(tmp)
        groups = {"groups": [
            {"id": "G001", "photos": [{"name": n} for n in
                                      ("IMG_0001.JPG", "IMG_0002.JPG", "IMG_0003.JPG")]},
            {"id": "G002", "photos": [{"name": n} for n in
                                      ("IMG_0010.JPG", "IMG_0011.JPG")]},
        ]}
        groups_file = tmp / "groups.json"
        groups_file.write_text(json.dumps(groups))
        out = tmp / "out"
        report = run(input_dir=photos, groups_file=groups_file,
                      output_dir=out, workers=1, detect_faces=False)
        assert report["photo_count"] == 5
        assert report["groups"][0]["pick"] == "IMG_0001.JPG"
        assert (out / "contact_sheets" / "S001.jpg").exists()
        assert (out / "report.json").exists()
        # second run hits the SQLite cache and still succeeds (resumable)
        report2 = run(input_dir=photos, groups_file=groups_file,
                      output_dir=out, workers=1, detect_faces=False)
        assert report2["picks"] == report["picks"]
        # originals untouched
        assert sorted(p.name for p in photos.iterdir()) == [
            "IMG_0001.JPG", "IMG_0002.JPG", "IMG_0003.JPG",
            "IMG_0010.JPG", "IMG_0011.JPG"]


def test_reframe_writes_copy_only():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        photos = _synthetic_dir(tmp)
        result = reframe_photo(photos / "IMG_0010.JPG", tmp / "reframed")
        assert result["output"] is None or Path(result["output"]).exists()
        try:
            reframe_photo(photos / "IMG_0010.JPG", photos)
            raise AssertionError("should refuse input folder as output")
        except ValueError:
            pass


if __name__ == "__main__":
    test_sharp_beats_blurred_and_dark()
    test_pipeline_end_to_end_and_cache()
    test_reframe_writes_copy_only()
    print("all tests passed")

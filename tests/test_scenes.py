"""Scene-level grouping + recursive parent-folder tests (v0.4.0).

The Florida pilot failure: one scenery (mural / pink wall / lifeguard
tower) split into a burst subgroup per pose, one pick each — 25 frames
in, ~20 "top picks" out. Scenes must collapse that to a handful.
Run: python tests/test_scenes.py  (or pytest)"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from PIL import Image, ImageDraw  # noqa: E402

from photo_best_pick.engine import Engine, EngineOptions  # noqa: E402
from photo_best_pick.grouping import scan_folder  # noqa: E402
from photo_best_pick.metrics import PhotoMetrics  # noqa: E402
from photo_best_pick.scoring import (merge_scenes, picks_for_scene,  # noqa: E402
                                     same_scene, select_scene_picks)
from photo_best_pick.sources import LocalFolderSource  # noqa: E402

OPTS = EngineOptions(workers=1, detect_faces=False)


def _metric(name, phash_bits, hist_peak=0, folder="2026-12-20",
            taken="2026-12-20T10:00:00"):
    hist = [0.02] * 27
    hist[hist_peak] = 0.48
    total = sum(hist)
    return PhotoMetrics(
        path=name, name=name, key=f"{folder}/{name}", folder=folder,
        taken_at=taken, sharpness=100.0, exposure_mean=0.45,
        contrast=0.2, colorfulness=20.0, eyes_open_score=0.5,
        phash=f"{phash_bits:016x}", dhash=f"{phash_bits:016x}",
        color_hist=[h / total for h in hist])


def test_picks_scale_sublinearly():
    # owner's numbers: 10 -> 1-2, 20 -> 3-4, 25 -> not 20
    assert picks_for_scene(1) == 1
    assert picks_for_scene(8) == 1
    assert picks_for_scene(10) == 2
    assert picks_for_scene(20) == 3
    assert picks_for_scene(25) == 4
    assert picks_for_scene(200) == 6  # cap
    assert picks_for_scene(10, "fewer") == 1
    assert picks_for_scene(25, "fewer") == 3
    assert picks_for_scene(20, "more") == 4


def test_fragmented_subgroups_merge_into_one_scene():
    # 16 pose subgroups against one mural: hashes drift pose to pose
    # (each step flips ~6 bits), palette stays the mural's.
    subgroups = []
    bits = 0
    for i in range(16):
        members = [_metric(f"IMG_{4500 + i * 2 + j}.JPG",
                           bits ^ (0b111 << (j * 3)), hist_peak=20,
                           taken=f"2026-12-20T10:{i:02d}:00")
                   for j in range(2)]
        subgroups.append({"id": f"G031.{i + 1}", "members": members,
                          "folder": "2026-12-20",
                          "start": members[0].taken_at,
                          "end": members[-1].taken_at})
        bits ^= 0b111111 << (i % 8)  # pose change: hash moves on
    scenes = merge_scenes(subgroups)
    assert len(scenes) == 1, f"expected 1 scene, got {len(scenes)}"
    assert len(scenes[0]["members"]) == 32
    assert picks_for_scene(32) == 4  # not 16 picks


def test_different_scenery_does_not_merge():
    mural = [_metric("A.JPG", 0x0000000000000000, hist_peak=20)]
    beach = [_metric("B.JPG", 0xFFFFFFFF00000000, hist_peak=3,
                     taken="2026-12-20T10:05:00")]
    assert not same_scene(mural, beach)
    # same place, hours later: new scene, not a bigger one
    later = [_metric("C.JPG", 0x0000000000000001, hist_peak=20,
                     taken="2026-12-20T15:00:00")]
    subs = [{"id": "G001", "members": mural, "folder": "2026-12-20",
             "start": mural[0].taken_at, "end": mural[0].taken_at},
            {"id": "G002", "members": later, "folder": "2026-12-20",
             "start": later[0].taken_at, "end": later[0].taken_at}]
    assert len(merge_scenes(subs)) == 2
    # different date folder never merges
    subs[1]["folder"] = "2026-12-21"
    subs[1]["members"][0].folder = "2026-12-21"
    subs[1]["start"] = subs[1]["end"] = "2026-12-20T10:10:00"
    assert len(merge_scenes(subs)) == 2


def test_scene_picks_prefer_variety_over_near_duplicates():
    ranked = []
    for i, (score, bits) in enumerate([(5.0, 0), (4.9, 0b1),
                                       (4.0, 0xFFFF0000FFFF0000)]):
        m = _metric(f"P{i}.JPG", bits)
        ranked.append({"name": m.name, "key": m.key, "folder": m.folder,
                       "label": m.key, "score": score, "rank": i + 1,
                       "reasons": [], "metrics": m.to_dict()})
    subgroup_of = {r["key"]: f"G00{i + 1}" for i, r in enumerate(ranked)}
    chosen = select_scene_picks(ranked, 2, subgroup_of)
    # second pick is the different pose, not the near-duplicate runner-up
    assert [c["name"] for c in chosen] == ["P0.JPG", "P2.JPG"]
    forced = select_scene_picks(ranked, 2, subgroup_of,
                                forced_key=ranked[1]["key"])
    assert forced[0]["name"] == "P1.JPG"


def _photo(path: Path, bg, subject_x, seed=0):
    img = Image.new("RGB", (800, 600), bg)
    d = ImageDraw.Draw(img)
    for i in range(60):  # background texture, same every frame
        x = (i * 137 + seed) % 800
        d.rectangle([x, (i * 89) % 600, x + 30, (i * 89) % 600 + 30],
                    fill=tuple(min(255, c + 40) for c in bg))
    d.ellipse([subject_x, 200, subject_x + 120, 420], fill=(240, 220, 200))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, quality=90)


def test_parent_folder_recursive_output_excluded_provenance():
    with tempfile.TemporaryDirectory() as td:
        parent = Path(td) / "Florida - Miami Key West Trip"
        base = 1_767_000_000
        # two date subfolders, same filenames in both (collision case),
        # posed shots against one pink wall, minutes apart
        for day_i, day in enumerate(["2026-12-20", "2026-12-21"]):
            for i in range(10):
                p = parent / day / f"IMG_{4500 + i}.JPG"
                _photo(p, (235, 120, 160), 80 + i * 55, seed=day_i)
                t = base + day_i * 86400 + i * 90  # 90s apart: new burst
                os.utime(p, (t, t))
        # a previous run's output inside the parent must not re-ingest
        stale = parent / "top-picks" / "picks" / "IMG_9999.JPG"
        _photo(stale, (10, 10, 10), 100)
        (parent / "notes.txt").write_text("not a photo")

        found = scan_folder(parent)
        assert len(found) == 20, found
        assert all("top-picks" not in p.parts for p in found)

        out = parent / "top-picks"
        engine = Engine(out)
        report = engine.run(LocalFolderSource(parent), OPTS)
        engine.close()
        assert report["photo_count"] == 20
        assert report["folders"] == ["2026-12-20", "2026-12-21"]
        # one scene per day (not one pick per pose), 2 picks each
        assert report["scene_count"] == 2, report["scenes"]
        assert len(report["picks"]) == 4
        for scene in report["scenes"]:
            assert scene["count"] == 10
            assert len(scene["picks"]) == 2
            assert scene["subgroup_count"] >= 1
        # picks mirror the date subfolders; duplicate names don't clash
        copied = sorted(p.relative_to(out / "picks").as_posix()
                        for p in (out / "picks").rglob("*.JPG")
                        if p.name != "IMG_9999.JPG")  # stale, pre-existing
        assert len(copied) == 4, copied
        assert any(c.startswith("2026-12-20/") for c in copied)
        assert any(c.startswith("2026-12-21/") for c in copied)
        # re-run: output inside input still excluded, same result
        engine = Engine(out)
        report2 = engine.run(LocalFolderSource(parent), OPTS)
        engine.close()
        assert report2["photo_count"] == 20
        assert len(report2["picks"]) == 4


def test_leaf_folder_still_works_and_override_forces_first_pick():
    with tempfile.TemporaryDirectory() as td:
        leaf = Path(td) / "photos"
        base = 1_767_000_000
        for i in range(6):
            p = leaf / f"IMG_{100 + i}.JPG"
            _photo(p, (120, 180, 220), 60 + i * 90)
            os.utime(p, (base + i * 30, base + i * 30))
        engine = Engine(Path(td) / "out")
        report = engine.run(LocalFolderSource(leaf), OPTS)
        scene = report["scenes"][0]
        other = next(r for r in scene["ranked"]
                     if r["key"] not in scene["pick_keys"])
        engine.set_override(scene["id"], other["key"])
        assert engine.report["scenes"][0]["picks"][0] == other["name"]
        assert engine.report["scenes"][0]["override"] == other["name"]
        engine.close()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
    print("all scene tests passed")

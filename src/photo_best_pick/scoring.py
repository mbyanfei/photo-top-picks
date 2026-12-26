"""Rank photos within a group and split groups by perceptual hash.

Scoring is relative within the group (z-scored), because absolute sharpness
varies with scene and lens. Weights favour the things that actually ruin a
frame in a burst: blinked eyes and motion blur first, then exposure.
"""
from __future__ import annotations

import math
import statistics

from .metrics import PhotoMetrics, color_similarity, hamming

WEIGHTS = {
    "eyes_open_score": 2.0,
    "sharpness_log": 2.0,
    "exposure": 1.5,        # closeness of mean luminance to 0.45
    "clipping": 1.0,        # penalty for blown highlights / crushed shadows
    "contrast": 0.5,
    "colorfulness": 0.25,
}


def _features(m: PhotoMetrics) -> dict[str, float]:
    return {
        "eyes_open_score": m.eyes_open_score,
        "sharpness_log": math.log1p(max(m.sharpness, 0.0)),
        "exposure": -abs(m.exposure_mean - 0.45),
        "clipping": -(m.highlight_clip + m.shadow_clip),
        "contrast": m.contrast,
        "colorfulness": math.log1p(max(m.colorfulness, 0.0)),
    }


def rank_group(metrics: list[PhotoMetrics]) -> list[dict]:
    """Return [{name, score, rank, reasons, metrics}] best first."""
    usable = [m for m in metrics if not m.error]
    if not usable:
        return [{"name": m.name, "key": m.key or m.name,
                 "folder": m.folder, "score": 0.0, "rank": i + 1,
                 "reasons": [f"unreadable: {m.error}"], "metrics": m.to_dict()}
                for i, m in enumerate(metrics)]
    feats = {id(m): _features(m) for m in usable}
    # Haar detection is flaky: if faces are found in only a minority of the
    # group, "no eyes detected" more likely means detection failed than
    # everyone blinked. Neutralise the eyes feature in that case.
    if sum(1 for m in usable if m.face_count) < len(usable) / 2:
        for f in feats.values():
            f["eyes_open_score"] = 0.5
    stats = {}
    for key in WEIGHTS:
        values = [feats[id(m)][key] for m in usable]
        stats[key] = (statistics.mean(values),
                      statistics.pstdev(values) or 1.0)
    scored = []
    for m in usable:
        score, reasons = 0.0, []
        for key, weight in WEIGHTS.items():
            mean, sd = stats[key]
            z = (feats[id(m)][key] - mean) / sd if len(usable) > 1 else 0.0
            score += weight * z
            if z >= 1.0:
                reasons.append(f"best-in-group {key.replace('_', ' ')}")
            elif z <= -1.5:
                reasons.append(f"weak {key.replace('_', ' ')}")
        if m.face_count and m.eyes_open_score < 0.5:
            reasons.append("eyes may be closed")
        scored.append({"name": m.name, "key": m.key or m.name,
                       "folder": m.folder,
                       "label": f"{m.folder}/{m.name}" if m.folder else m.name,
                       "score": round(score, 3),
                       "reasons": reasons, "metrics": m.to_dict()})
    scored.sort(key=lambda r: r["score"], reverse=True)
    for i, row in enumerate(scored):
        row["rank"] = i + 1
    return scored


# Hamming distance (of 64 bits) at or below which consecutive frames count
# as the same scene. Pilot evidence (30-photo subset, Dec 2026): true
# retakes measured <=13, scene changes/panning frames >=22, so 18 sits in
# the empty band between them. Raising it towards 28 merges genuinely
# different scenes (unrelated phashes average ~32); lowering it splits
# retakes. See ARCHITECTURE.md "Grouping tuning".
PHASH_MAX_DISTANCE = 18


def split_by_phash(metrics: list[PhotoMetrics],
                   max_distance: int = PHASH_MAX_DISTANCE
                   ) -> list[list[PhotoMetrics]]:
    """Split a time-session into visually-similar sub-groups.

    Greedy chaining in capture order: a photo joins the current sub-group
    while its phash is close to the previous photo's; a big jump means the
    photographer turned to a different scene within the same minute.
    Note chaining is transitive: a slow pan can drift far from its first
    frame while every step stays under the threshold.
    """
    if not metrics:
        return []
    sub_groups = [[metrics[0]]]
    for prev, cur in zip(metrics, metrics[1:]):
        if hamming(prev.phash, cur.phash) <= max_distance:
            sub_groups[-1].append(cur)
        else:
            sub_groups.append([cur])
    return sub_groups


# --- Scene level (v0.4.0) -------------------------------------------------
# Burst sub-groups are too fragmented to pick from directly: posed shots
# against one mural/wall/tower split into a subgroup per pose, and one
# pick per subgroup turns 25 frames of one scenery into ~20 "top picks".
# Scenes merge neighbouring subgroups that share a background, and the
# number of picks per scene grows sublinearly with scene size.

SCENE_PHASH_DISTANCE = 26     # looser than burst split (18), with palette gate
SCENE_GAP_SECONDS = 1800.0    # neighbours up to 30 min apart can be one scene
PICKS_DENSITIES = ("fewer", "balanced", "more")
_DENSITY_STEP = {"fewer": 12, "balanced": 8, "more": 5}
MAX_PICKS_PER_SCENE = 6


def picks_for_scene(count: int, density: str = "balanced") -> int:
    """How many picks a scene of `count` photos earns.

    Balanced (default, owner's numbers): 1-8 photos -> 1, 9-16 -> 2,
    17-24 -> 3, 25-32 -> 4, capped at 6. So ~10 frames of one scenery
    give 2 picks, ~20 give 3, 25 give 4 — never one per pose.
    """
    if count <= 0:
        return 0
    step = _DENSITY_STEP.get(density, _DENSITY_STEP["balanced"])
    return min(MAX_PICKS_PER_SCENE, 1 + (count - 1) // step)


def _pair_stats(a: list[PhotoMetrics], b: list[PhotoMetrics]):
    distances = sorted(hamming(x.phash, y.phash) for x in a for y in b)
    color = max((color_similarity(x.color_hist, y.color_hist)
                 for x in a for y in b), default=0.0)
    dhash = min((hamming(x.dhash, y.dhash) for x in a for y in b),
                default=64)
    return distances[0], distances[len(distances) // 2], color, dhash


def same_scene(a: list[PhotoMetrics], b: list[PhotoMetrics],
               scene_distance: int = SCENE_PHASH_DISTANCE) -> bool:
    """Do two neighbouring burst subgroups show the same scenery?

    Evidence, strongest first: a genuinely close frame pair; a moderately
    close pair with a shared palette (same mural/wall behind different
    poses); or a typically-close pair with a very shared palette. The
    palette gate is what stops a loose hash threshold from merging two
    different places that merely hash alike.
    """
    if not a or not b:
        return False
    closest, median, color, dhash = _pair_stats(a, b)
    if closest <= 22:
        return True
    if closest <= scene_distance and color >= 0.62:
        return True
    if median <= scene_distance and color >= 0.72:
        return True
    return closest <= scene_distance + 4 and dhash <= 24 and color >= 0.78


def merge_scenes(subgroups: list[dict],
                 scene_distance: int = SCENE_PHASH_DISTANCE,
                 scene_gap_seconds: float = SCENE_GAP_SECONDS) -> list[dict]:
    """Merge chronologically neighbouring subgroups into scenes.

    Each subgroup: {id, members:[PhotoMetrics], folder, start, end}
    (start/end ISO strings). Only neighbours merge, only within the same
    provenance folder, and only within the time window — returning to
    the same tower after lunch is a new scene, not a bigger one.
    Returns [{subgroups:[...], members:[...], folder, start, end}].
    """
    from datetime import datetime

    def when(value: str):
        try:
            return datetime.fromisoformat(value)
        except (ValueError, TypeError):
            return None

    scenes: list[dict] = []
    for sub in subgroups:
        merged = False
        if scenes:
            prev = scenes[-1]
            gap = None
            end, start = when(prev["end"]), when(sub["start"])
            if end and start:
                gap = (start - end).total_seconds()
            if (prev["folder"] == sub["folder"]
                    and (gap is None or -60 <= gap <= scene_gap_seconds)
                    and same_scene(prev["subgroups"][-1]["members"],
                                   sub["members"], scene_distance)):
                prev["subgroups"].append(sub)
                prev["members"].extend(sub["members"])
                prev["end"] = sub["end"]
                merged = True
        if not merged:
            scenes.append({"subgroups": [sub],
                           "members": list(sub["members"]),
                           "folder": sub["folder"],
                           "start": sub["start"], "end": sub["end"]})
    return scenes


def select_scene_picks(ranked: list[dict], target: int,
                       subgroup_of: dict[str, str],
                       forced_key: str | None = None) -> list[dict]:
    """Choose `target` picks from a scene's ranked photos, with variety.

    First pick is the best frame (or the human override). Later picks
    trade a little score for a different pose/framing: near-duplicates
    of an already-picked frame are penalised, frames from subgroups not
    yet represented get a bonus, and eyes-open faces keep their edge
    (already in the score, plus a small explicit bonus).
    """
    if not ranked or target <= 0:
        return []
    by_key = {r["key"]: r for r in ranked}
    selected: list[dict] = []
    if forced_key and forced_key in by_key:
        selected.append(by_key[forced_key])
    if not selected:
        selected.append(ranked[0])

    def utility(row: dict) -> float:
        m = row["metrics"]
        value = row["score"]
        if m.get("face_count") and m.get("eyes_open_score", 0) >= 0.7:
            value += 0.25
        represented = {subgroup_of.get(s["key"]) for s in selected}
        if subgroup_of.get(row["key"]) not in represented:
            value += 0.35
        for s in selected:
            dist = hamming(m.get("phash", ""), s["metrics"].get("phash", ""))
            similarity = max(0.0, 1.0 - dist / 32.0)
            value -= 1.4 * similarity
            if dist <= 8:
                value -= 1.0  # near-duplicate of a pick: almost never
        return value

    pool = [r for r in ranked if r not in selected]
    while len(selected) < min(target, len(ranked)) and pool:
        best = max(pool, key=utility)
        selected.append(best)
        pool.remove(best)
    return selected

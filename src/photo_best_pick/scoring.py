"""Rank photos within a group and split groups by perceptual hash.

Scoring is relative within the group (z-scored), because absolute sharpness
varies with scene and lens. Weights favour the things that actually ruin a
frame in a burst: blinked eyes and motion blur first, then exposure.
"""
from __future__ import annotations

import math
import statistics

from .metrics import PhotoMetrics, hamming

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
        return [{"name": m.name, "score": 0.0, "rank": i + 1,
                 "reasons": [f"unreadable: {m.error}"], "metrics": m.to_dict()}
                for i, m in enumerate(metrics)]
    feats = {m.name: _features(m) for m in usable}
    # Haar detection is flaky: if faces are found in only a minority of the
    # group, "no eyes detected" more likely means detection failed than
    # everyone blinked. Neutralise the eyes feature in that case.
    if sum(1 for m in usable if m.face_count) < len(usable) / 2:
        for f in feats.values():
            f["eyes_open_score"] = 0.5
    stats = {}
    for key in WEIGHTS:
        values = [feats[m.name][key] for m in usable]
        stats[key] = (statistics.mean(values),
                      statistics.pstdev(values) or 1.0)
    scored = []
    for m in usable:
        score, reasons = 0.0, []
        for key, weight in WEIGHTS.items():
            mean, sd = stats[key]
            z = (feats[m.name][key] - mean) / sd if len(usable) > 1 else 0.0
            score += weight * z
            if z >= 1.0:
                reasons.append(f"best-in-group {key.replace('_', ' ')}")
            elif z <= -1.5:
                reasons.append(f"weak {key.replace('_', ' ')}")
        if m.face_count and m.eyes_open_score < 0.5:
            reasons.append("eyes may be closed")
        scored.append({"name": m.name, "score": round(score, 3),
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

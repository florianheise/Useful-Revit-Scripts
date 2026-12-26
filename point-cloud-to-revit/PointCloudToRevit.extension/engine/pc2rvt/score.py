"""Runs the detection on the training examples and compares it with their right answers.

Usage: python -m pc2rvt.score <examples folder>

"Found" is the share of the right answer that was detected. "Right" is the share of the
detection that is in the right answer. Walls count by length, areas by square metre.
"""

import os
import sys

import numpy as np

from .detect import detect
from .example import read_json
from .geometry import inside
from .job import load_scan
from .settings import Settings

STEP = 0.1
ASIDE = 0.10  # how far off a wall's centre line may be
OPENING_ASIDE = 0.30


def _walls(result):
    return [wall for storey in result["storeys"] for wall in storey["walls"]]


def _matched_walls(walls, others):
    """(matched, total) length of the walls that lie along one of the others."""
    matched = total = 0.0
    for wall in walls:
        a, b = np.array(wall["start"]), np.array(wall["end"])
        length = np.hypot(*(b - a))
        direction = (b - a) / max(length, 1e-9)
        spots = a + np.arange(STEP / 2, max(length, STEP), STEP)[:, None] * direction
        hit = np.zeros(len(spots), bool)
        middle = wall["base"] + wall["height"] / 2
        for other in others:
            c, d = np.array(other["start"]), np.array(other["end"])
            along = (d - c) / max(np.hypot(*(d - c)), 1e-9)
            if abs(direction[0] * along[1] - direction[1] * along[0]) > 0.09:
                continue
            if not other["base"] < middle < other["base"] + other["height"]:
                continue
            t, off = (spots - c) @ along, np.abs((spots - c) @ [-along[1], along[0]])
            hit |= (t > -STEP) & (t < np.hypot(*(d - c)) + STEP) & (off < ASIDE)
        matched += hit.mean() * length
        total += length
    return matched, total


def _openings(result, kind):
    found = []
    for wall in _walls(result):
        a, b = np.array(wall["start"]), np.array(wall["end"])
        for o in wall["openings"]:
            if o["kind"] == kind:
                xy = a + o["position"] * (b - a) / np.hypot(*(b - a))
                found.append([*xy, wall["base"] + o["sill"] + o["height"] / 2])
    return np.array(found).reshape(-1, 3)


def _matched_openings(some, others):
    if not len(some) or not len(others):
        return 0, len(some)
    gap = np.linalg.norm(some[:, None] - others[None], axis=2)
    return int((gap.min(axis=1) < OPENING_ASIDE).sum()), len(some)


def _areas(result, kind):
    """[(height, loops)] of the floors or ceilings."""
    if kind == "floors":
        return [(s["elevation"], loops) for s in result["storeys"] for loops in s["floors"]]
    return [(c["elevation"], c["outline"]) for s in result["storeys"] for c in s["ceilings"]]


def _matched_areas(some, others):
    matched = total = 0.0
    for z, loops in some:
        outer = np.array(loops[0])
        x, y = np.meshgrid(*(np.arange(outer[:, k].min(), outer[:, k].max(), STEP) for k in (0, 1)))
        spots = np.stack([x.ravel(), y.ravel()], axis=1)

        def within(shape):
            result = inside(np.array(shape[0]), spots)
            for hole in shape[1:]:
                result &= ~inside(np.array(hole), spots)
            return result

        own = within(loops)
        hit = np.zeros(len(spots), bool)
        for height, shape in others:
            if abs(height - z) < 0.15:
                hit |= within(shape)
        matched += float((own & hit).sum()) * STEP**2
        total += float(own.sum()) * STEP**2
    return matched, total


def compare(found, right):
    """{kind: (matched, in the right answer, matched, in the detection)}"""
    scores = {"walls": _matched_walls(_walls(right), _walls(found)) + _matched_walls(_walls(found), _walls(right))}
    for kind in ("door", "window"):
        a, b = _openings(right, kind), _openings(found, kind)
        scores[kind + "s"] = _matched_openings(a, b) + _matched_openings(b, a)
    for kind in ("floors", "ceilings"):
        a, b = _areas(right, kind), _areas(found, kind)
        scores[kind] = _matched_areas(a, b) + _matched_areas(b, a)
    return scores


def score_library(library, log=print):
    totals = {}

    def show(name, scores):
        cells = [
            "%s %s found, %s right" % (kind, *("%.0f%%" % (100 * a / b) if b else "-" for a, b in (s[:2], s[2:])))
            for kind, s in scores.items()
        ]
        log("%s: %s" % (name, "; ".join(cells)))

    for name in sorted(os.listdir(library)):
        folder = os.path.join(library, name)
        if not os.path.isfile(os.path.join(folder, "final.json")):
            continue
        job, right = read_json(folder, "job.json"), read_json(folder, "final.json")
        points = load_scan(os.path.join(folder, "scan.npz"))
        found = detect(points, Settings.from_dict(job["settings"] or {}), levels=job["levels"])
        scores = compare(found, right)
        show(name, scores)
        for kind, values in scores.items():
            totals[kind] = np.add(totals.get(kind, 0), values)
    if totals:
        show("All", totals)
    return totals


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    score_library(sys.argv[1])

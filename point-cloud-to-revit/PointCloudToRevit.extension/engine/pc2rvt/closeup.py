"""Measures the doors and windows that Detect found, each from a fine reading of the scan around it.

Usage: python -m pc2rvt.closeup <job folder> <number of an item> ...

Reads closeups.json, written by the add-on, and closeups/<id>/points.f32 with job.json for each
item, see job.py. Writes closeups/<id>.json: what was measured, and pictures for the checklist.

An item has its own axes: u along the wall from its middle, v across the wall to the left of u,
and heights above the foot of the wall.
"""

import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from .door import measure_door
from .door_preview import _elevation as door_elevation, _picture
from .door_wall import Frame
from .job import load_points
from .window import measure_window
from .window_preview import _elevation as window_elevation

# Metres of wall looked at beside an opening, and how much of that may lie past halfway to the next
# opening. They are tried in this order. What Detect took for the next opening can be a part of this one.
TRIES = ((0.60, 0.30), (0.30, 0.30), (0.30, 0.0))
SAME = 0.55  # share that the measured opening and the one from Detect must have in common along the wall
SHRINK = 0.6  # least height measured, as a share of what Detect found
WORKERS = 4


def frame_of(item):
    return Frame(np.array(item["along"], float), np.array(item["at"], float))


def _shared(a, b):
    """Length that two stretches have in common, over the length of both together."""
    return (min(a[1], b[1]) - max(a[0], b[0])) / (max(a[1], b[1]) - min(a[0], b[0]))


def _tried(points, u, item, margin, least):
    """A measurement from the scan up to `margin` beside the opening, or the reason why there is none."""
    half = item["width"] / 2
    low = max(-half - margin, min(item["limits"][0], -half - least))
    high = min(half + margin, max(item["limits"][1], half + least))
    chosen = points[(u > low) & (u < high)]
    frame = frame_of(item)
    try:
        found = (measure_door if item["kind"] == "door" else measure_window)(chosen, [frame])
    except ValueError:
        return None, "The close look could not make out a %s here." % item["kind"]
    ends = [(np.array(found["place"][k]) - frame.middle) @ frame.along for k in ("start", "end")]
    found["ends"] = [float(min(ends)), float(max(ends))]
    if _shared(found["ends"], (-half, half)) < SAME or found["height"] < SHRINK * item["height"]:
        return None, "The close look shows an opening of another size or in another place."
    return found, None


def measure(points, item):
    """What the scan shows of one item, see the module. points are in model metres."""
    frame = frame_of(item)
    p = frame.local(points, item["base"])
    best, reason = None, None
    for margin, least in TRIES:
        found, why = _tried(points, p[:, 0], item, margin, least)
        reason = reason or why
        if found is None:
            continue
        # Next to another door or a corner, the leaf can be easier to see in a narrower stretch.
        if best is None or found["leaf"] != "missing":
            best = found
        if best.get("leaf") != "missing":
            break
    ends = best["ends"] if best else [-item["width"] / 2, item["width"] / 2]
    faces = [-item["thickness"] / 2, item["thickness"] / 2]
    out = {"id": item["id"], "measured": best is not None, "reason": reason, "ends": ends}
    if best:
        place = best["place"]
        own = best.pop("frame")
        if item["kind"] == "door":
            pull = place["pull"]
            out["opens"] = place["out"][pull] if pull < len(place["out"]) else -place["out"][0]
            out["hinge"] = place["hinge"]
            out["sill"] = 0.0
            elevation = door_elevation(own.local(points, best["floor"]), best, min(pull, len(place["out"]) - 1))
        else:
            inside = place["out"] if best["seen_from"] == "inside" else -place["out"]
            out["outside"] = -inside
            out["sill"] = place["bottom"] - item["base"]
            elevation = window_elevation(own.local(points, 0.0), best)
        if best["measured"]["wall_thickness"]:
            faces = sorted(place["faces"])
        out["design"] = best
    else:
        elevation = _bare_elevation(p, item)
    out["faces"] = [float(v) for v in faces]
    out["views"] = {"elevation": elevation, "plan": _plan(p, item, ends)}
    return out


def _bare_elevation(p, item):
    """The wall round an opening that could not be measured, with the place that Detect gave it."""
    half = item["width"] / 2
    way = 1 if (p[:, 1] > 0).sum() >= (p[:, 1] < 0).sum() else -1  # the side that was scanned best
    x, behind = -way * p[:, 0], item["thickness"] / 2 - way * p[:, 1]
    low = (-half - 0.35, item["sill"] - 0.10)
    high = (half + 0.35, item["sill"] + item["height"] + 0.35)
    near = behind > -0.12
    image, size = _picture(x[near], p[near, 2], low, high, behind[near])
    return (
        '<figure><figcaption>Not measured closely</figcaption><svg viewBox="0 0 %.4f %.4f"><image width="%.4f" height="%.4f" '
        'href="%s"/><rect x=".35" y=".35" width="%.4f" height="%.4f" fill="none" stroke="#e0650a" stroke-width=".008" '
        'stroke-dasharray=".04 .03"/></svg></figure>' % (*size, *size, image, item["width"], item["height"])
    )


def _plan(p, item, ends):
    """A cut through the opening. The page draws the door or window over it."""
    level = item["sill"] + min(1.05, item["height"] / 2)
    cut = p[np.abs(p[:, 2] - level) < 0.20]
    reach = item["thickness"] / 2 + (min(ends[1] - ends[0], 1.1) + 0.1 if item["kind"] == "door" else 0.35)
    low, high = (ends[0] - 0.4, -reach), (ends[1] + 0.4, reach)
    image, size = _picture(cut[:, 0], cut[:, 1], low, high)
    return {"image": image, "low": [float(v) for v in low], "size": [float(v) for v in size]}


def run_one(folder, item):
    """Measure one item and write its file."""
    found = measure(load_points(os.path.join(folder, "closeups", item["id"])), item)
    target = os.path.join(folder, "closeups", item["id"] + ".json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(found, f)
    os.replace(target + ".tmp", target)


def run(folder, ids):
    with open(os.path.join(folder, "closeups.json"), encoding="utf-8") as f:
        items = [item for item in json.load(f)["items"] if item["id"] in ids]
    if len(items) == 1:
        return run_one(folder, items[0])
    with ProcessPoolExecutor(min(WORKERS, os.cpu_count() or 1, len(items))) as pool:
        list(pool.map(run_one, [folder] * len(items), items))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    try:
        run(sys.argv[1], sys.argv[2:])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))

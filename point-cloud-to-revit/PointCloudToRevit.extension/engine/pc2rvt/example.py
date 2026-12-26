"""Stores a scan with its right answer as a training example.

Usage: python -m pc2rvt.example <job folder> <examples folder>

The answer is model.json, which the add-on writes from the finished Revit model, or else
edited.json from the page for corrections. An example is a folder with

scan.npz       the thinned scan, see job.py
job.json       the settings and levels of the run, without the name of the model
detected.json  what Detect found
final.json     the right answer, in the same form
preview.html   the right answer drawn over the scan
"""

import json
import os
import secrets
import shutil
import sys

import numpy as np
from scipy.spatial import ConvexHull

from .geometry import polygon_area
from .job import load_scan
from .preview import write_preview

SAME_LEVEL = 0.05


def read_json(folder, name):
    with open(os.path.join(folder, name), encoding="utf-8") as f:
        return json.load(f)


def _write(folder, name, data):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)


def _inside(points, low, high):
    """True if the middle of these points lies within the scan."""
    middle = np.mean(points, axis=0)
    return bool(((middle >= low[: len(middle)]) & (middle <= high[: len(middle)])).all())


def _column(column):
    """Size and direction of the smallest rectangle around a column's foot."""
    xy = np.array(column["footprint"], float)
    corners = xy[ConvexHull(xy).vertices]
    best = None
    for a, b in zip(corners, np.roll(corners, -1, axis=0)):
        angle = np.arctan2(*(b - a)[::-1])
        turn = np.array([[np.cos(angle), np.sin(angle)], [-np.sin(angle), np.cos(angle)]])
        turned = corners @ turn.T
        low, high = turned.min(axis=0), turned.max(axis=0)
        if best is None or np.prod(high - low) < np.prod(best[0]):
            best = high - low, (low + high) / 2 @ turn, angle
    size, centre, angle = best
    return {
        "centre": centre.tolist(),
        "width": float(size[0]),
        "depth": float(size[1]),
        "angle": float(angle),
        "round": bool(abs(polygon_area(corners)) < 0.85 * np.prod(size)),
        "height": column["height"],
        "confidence": 1.0,
    }


def _roof(roof):
    a, b, c = roof["normal"]
    slope = float(np.hypot(a, b) / c)
    outline = max(roof["loops"], key=lambda loop: abs(polygon_area(np.array(loop)[:, :2])))
    return {
        "outline": outline,
        "slope": slope if slope > 0.026 else 0.0,
        "downhill": [a / np.hypot(a, b), b / np.hypot(a, b)] if slope > 0.026 else None,
        "scanned_face": "top",
        "thickness": None,
    }


def from_model(model, points, detected):
    """The finished model in the form of result.json, without what lies outside the scan."""
    low, high = points.min(axis=0) - 0.5, points.max(axis=0) + 0.5
    elevations = []

    def storey_of(item, z):
        level = z if item["level"] is None else item["level"]
        for k, known in enumerate(elevations):
            if abs(known - level) < SAME_LEVEL:
                return k
        elevations.append(level)
        return len(elevations) - 1

    parts = []  # (storey, kind, element)
    for wall in model["walls"]:
        z = wall["base"] + wall["height"] / 2
        if _inside([[*wall["start"], z], [*wall["end"], z]], low, high):
            wall.update(thickness_measured=True, coverage=1.0, confidence=1.0, under_roof=[])
            for opening in wall["openings"]:
                opening["confidence"] = 1.0
            parts.append((storey_of(wall, wall["base"]), "walls", wall))
    for floor in model["floors"]:
        loops = sorted(floor["outline"], key=lambda loop: -abs(polygon_area(loop)))
        if loops and _inside([[*p, floor["top"]] for p in loops[0]], low, high):
            parts.append((storey_of(floor, floor["top"]), "floors", loops))
    for ceiling in model["ceilings"]:
        loops = sorted(ceiling["outline"], key=lambda loop: -abs(polygon_area(loop)))
        if loops and _inside([[*p, ceiling["elevation"]] for p in loops[0]], low, high):
            item = {"outline": loops, "elevation": ceiling["elevation"], "seen": 1.0,
                    "soffit": ceiling.get("soffit", False)}
            parts.append((storey_of(ceiling, ceiling["elevation"]), "ceilings", item))
    for column in model["columns"]:
        z = column["base"] + column["height"] / 2
        if _inside([[*p, z] for p in column["footprint"]], low, high):
            parts.append((storey_of(column, column["base"]), "columns", _column(column)))

    storeys = []
    for k in np.argsort(elevations):
        storey = {"elevation": elevations[k], "annex": False, "ceiling_found": True, "slab_thickness": None}
        for kind in ("walls", "floors", "ceilings", "columns"):
            storey[kind] = [item for number, own, item in parts if number == k and own == kind]
        tops = [w["base"] + w["height"] - storey["elevation"] for w in storey["walls"]]
        storey["height"] = float(np.median(tops)) if tops else 2.4
        storeys.append(storey)
    roofs = [
        _roof(roof) for roof in model["roofs"]
        if roof["loops"] and _inside(max(roof["loops"], key=len), low, high)
    ]
    return {
        "engine": detected["engine"],
        "units": "metres",
        "levels_given": detected["levels_given"],
        "storeys": storeys,
        "roofs": roofs,
        "warnings": [],
    }


def save_example(job, library):
    """Returns the folder of the example. Saving a job again replaces its example."""
    points = load_scan(os.path.join(job, "scan.npz"))
    detected = read_json(job, "result.json")
    detected.pop("survey", None)  # examples hold no names of drawings, and are scored without them
    if os.path.isfile(os.path.join(job, "model.json")):
        final, source = from_model(read_json(job, "model.json"), points, detected), "model"
    else:
        final, source = read_json(job, "edited.json"), "markup"
    final.pop("survey", None)
    if not any(storey["walls"] for storey in final["storeys"]):
        raise ValueError("There are no walls inside the scanned area, so there is nothing to learn from.")

    settings = read_json(job, "job.json")
    if "example" not in settings:
        # Two computers can save into one folder, so the time alone is not enough.
        settings["example"] = "%s-%s" % (os.path.basename(os.path.normpath(job)), secrets.token_hex(3))
        _write(job, "job.json", settings)
    target = os.path.join(library, settings["example"])
    os.makedirs(target, exist_ok=True)
    shutil.copyfile(os.path.join(job, "scan.npz"), os.path.join(target, "scan.npz"))
    kept = {key: settings.get(key) for key in ("levels", "settings")}
    _write(target, "job.json", dict(kept, source=source))
    _write(target, "detected.json", detected)
    write_preview(os.path.join(target, "preview.html"), points, final)
    _write(target, "final.json", final)
    return target


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        print(save_example(*sys.argv[1:]))
    except (OSError, ValueError, KeyError) as error:
        sys.exit("The example could not be saved: %s" % error)

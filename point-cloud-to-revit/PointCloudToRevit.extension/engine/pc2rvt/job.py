"""Reads and writes the job folder shared with the Revit add-on.

job.json     written by the add-on: {"transform": 3 rows of 4, "settings": {},
             "levels": [elevations in metres] or null}.
             The transform takes raw cloud coordinates to metres in Revit's
             internal coordinate system.
survey.json  written by the add-on if a survey drawing was chosen: {"name": ...,
             "walls": lines, "roof": lines}, each line a list of [x, y, z] in model metres
points.f32   raw little-endian float32 X, Y, Z triples in cloud coordinates
result.json  written by the engine, see detect.py
preview.html plan views to check before creating anything
plans.json   pictures of the scan for the page for corrections, see markup.py
edited.json  written by that page: a corrected result.json, which Create prefers
scan.npz     a thinned copy of the points in model metres, see save_scan
"""

import json
import os

import numpy as np

from .detect import detect
from .geometry import thin
from .joinery import add_joinery
from .preview import write_plans, write_preview
from .settings import Settings


def save_scan(path, points):
    """Stores points compactly: whole steps from an origin, 1 mm long for scans up to 65 m, in metres."""
    origin = points.min(axis=0)
    step = max(0.001, float(np.ptp(points, axis=0).max()) / 65535)
    steps = np.round((points - origin) / step).astype("u2")
    # Neighbours in the file are then neighbours in space, which compresses better.
    steps = steps[np.lexsort((steps[:, 2], steps[:, 1] >> 5, steps[:, 0] >> 5))]
    np.savez_compressed(path, points=steps.T, origin=origin, step=step)


def load_scan(path):
    with np.load(path) as scan:
        return scan["points"].T * float(scan["step"]) + scan["origin"]


def load_points(folder):
    """The points that the add-on read into a job folder, in model metres."""
    with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    raw = np.fromfile(os.path.join(folder, "points.f32"), "<f4")
    if len(raw) % 3:
        raise ValueError("points.f32 is incomplete. Run the extraction again.")
    matrix = np.array(job["transform"], float)
    return raw.reshape(-1, 3) @ matrix[:, :3].T + matrix[:, 3]


def run_job(folder, log=print):
    with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    points = load_points(folder)
    log("%d points read" % len(points))

    settings = Settings.from_dict(job.get("settings", {}))
    survey = None
    if os.path.isfile(os.path.join(folder, "survey.json")):
        with open(os.path.join(folder, "survey.json"), encoding="utf-8") as f:
            survey = json.load(f)
    result = detect(points, settings, log, job.get("levels"), survey)
    add_joinery(thin(points, settings.spacing), result, log)
    write_preview(os.path.join(folder, "preview.html"), points, result)
    write_plans(os.path.join(folder, "plans.json"), points, result)
    save_scan(os.path.join(folder, "scan.npz"), thin(points, settings.spacing))
    # Written last and moved into place, so a result file is always complete.
    target = os.path.join(folder, "result.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    os.replace(target + ".tmp", target)
    return result

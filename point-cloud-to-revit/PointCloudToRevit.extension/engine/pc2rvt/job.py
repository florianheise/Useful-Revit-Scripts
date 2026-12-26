"""Reads and writes the job folder shared with the Revit add-on.

job.json     written by the add-on: {"transform": 3 rows of 4, "settings": {},
             "levels": [elevations in metres] or null}.
             The transform takes raw cloud coordinates to metres in Revit's
             internal coordinate system.
points.f32   raw little-endian float32 X, Y, Z triples in cloud coordinates
result.json  written by the engine, see detect.py
preview.html plan views to check before creating anything
scan_50mm.npz a thinned copy of the points in model metres, to look into missed walls
"""

import json
import os

import numpy as np

from .detect import detect
from .geometry import thin
from .preview import write_preview
from .settings import Settings


def run_job(folder, log=print):
    with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    raw = np.fromfile(os.path.join(folder, "points.f32"), "<f4")
    if len(raw) % 3:
        raise ValueError("points.f32 is incomplete. Run the extraction again.")
    matrix = np.array(job["transform"], float)
    points = raw.reshape(-1, 3) @ matrix[:, :3].T + matrix[:, 3]
    log("%d points read" % len(points))

    result = detect(points, Settings.from_dict(job.get("settings", {})), log, job.get("levels"))
    write_preview(os.path.join(folder, "preview.html"), points, result)
    origin = np.floor(points.min(axis=0))
    small = thin(points, 0.05) - origin
    np.savez_compressed(
        os.path.join(folder, "scan_50mm.npz"), points=small.astype("f4"), origin=origin
    )
    # Written last and moved into place, so a result file is always complete.
    target = os.path.join(folder, "result.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    os.replace(target + ".tmp", target)
    return result

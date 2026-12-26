# -*- coding: utf-8 -*-
"""Reads the scan finely round each of many things that Detect found, and has the engine measure them."""
from __future__ import division

import os

from Autodesk.Revit import DB
from System.IO import Directory

from pc2rvt_addin import FEET
from pc2rvt_addin import cloud as reader
from pc2rvt_addin import jobs

BATCH = 8  # items read before they are measured, so that the points never fill the disk


def _region(item, box):
    """The box of an item, given in its own axes in metres, as a region for reader.extract."""
    (x, y), (dx, dy) = item["at"], item["along"]
    frame = DB.Transform.Identity
    frame.Origin = DB.XYZ(x / FEET, y / FEET, item["base"] / FEET)
    frame.BasisX, frame.BasisY, frame.BasisZ = DB.XYZ(dx, dy, 0), DB.XYZ(-dy, dx, 0), DB.XYZ.BasisZ
    low, high = [tuple([v / FEET for v in corner]) for corner in box]
    return low, high, frame


def _read(cloud, item, box, folder, spacing):
    """Read the points of one item. Without any, an empty file is left for the engine."""
    os.makedirs(folder)
    transform = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    try:
        transform = reader.extract(cloud, _region(item, box), folder, spacing, lambda done, total: True)[1]
    except ValueError:  # no points here, or too many in one spot
        open(os.path.join(folder, "points.f32"), "wb").close()
    jobs.write_json(os.path.join(folder, "job.json"), {"transform": transform})


def look_closely(cloud, items, box_of, folder, spacing, progress, module="pc2rvt.closeup"):
    """Read and measure every item. Returns {id: result}, or None if the user cancels.

    items are dictionaries with at least "id", "at", "along" and "base", see closeup.py of the
    engine. They are written to closeups.json in the job folder, where module finds them.
    box_of(item) gives the corners of what to read, in the axes of the item. progress(done, total)
    returns False to cancel. Raises RuntimeError if the engine fails.
    """
    place = os.path.join(folder, "closeups")
    if os.path.isdir(place):
        Directory.Delete(place, True)
    os.makedirs(place)
    jobs.write_json(os.path.join(folder, "closeups.json"), {"items": items})
    looks = {}
    for first in range(0, len(items), BATCH):
        batch = items[first : first + BATCH]
        try:
            for k, item in enumerate(batch):
                if not progress(first + k, len(items)):
                    return None
                _read(cloud, item, box_of(item), os.path.join(place, item["id"]), spacing)
            jobs.run_engine(folder, *[item["id"] for item in batch], module=module)
        finally:
            for item in batch:
                if os.path.isdir(os.path.join(place, item["id"])):
                    Directory.Delete(os.path.join(place, item["id"]), True)
        for item in batch:
            looks[item["id"]] = jobs.read_json(os.path.join(place, item["id"] + ".json"))
    return looks

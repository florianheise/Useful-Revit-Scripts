"""Measures the fixed joinery that was isolated in the scan, to make families of it.

Usage: python -m pc2rvt.joinery_item <job folder>

Reads points.f32 and job.json, see job.py, and writes joinery.json and joinery.html. The
units are described as in joinery.py.
"""

import os
import sys

import numpy as np

from .door_wall import floor_of, in_wall_frames
from .geometry import surface_density, thin
from .job import load_points
from .joinery import describe, island_unit, notes_on, overlap, save, without_repeats
from .joinery_find import CELL, NEAREST, find_islands, find_units
from .joinery_measure import measure
from .joinery_page import write_item_page

FINE, COARSE = 0.004, 0.02  # spacing of the points for measuring and for finding
USUAL_DEPTH = 0.60
FACE = 0.10  # share of the box that the face of a wall covers at least
LIKELY = 0.45
SPECK = 0.12  # size of a unit next to the largest one, below which it is something else
TOO_FEW = (
    "No joinery could be made out. Set the section box around one item or one run of cupboards. Include the "
    "floor, and the wall behind it where it shows."
)


def measure_items(points):
    """(units on plan, height of the floor, notes). Raises ValueError without any joinery."""
    if len(points) < 1000:
        raise ValueError(TOO_FEW)
    floor, floor_seen = floor_of(points)
    fine, points = thin(points, FINE), thin(points, COARSE)
    cell = max(CELL, 1.6 * surface_density(points) ** -0.5)
    notes = [] if floor_seen else ["The floor was not seen, so heights count from the lowest point of the section box."]
    frame = next(iter(in_wall_frames(points, floor, 1)))
    p, q = frame.local(points, floor), frame.local(fine, floor)
    ceiling = _ceiling(p)
    found = []
    axes = [(frame.along, frame.across, p, q)]
    turned = lambda r: np.column_stack([r[:, 1], -r[:, 0], r[:, 2]])
    axes.append((frame.across, -frame.along, turned(p), turned(q)))
    for along, across, near, all_points in axes:
        for face in _faces(near, cell):
            for side in (1, -1):
                found += _along(face, side, near, all_points, along, across, frame.middle, ceiling, cell)
    turn = np.column_stack([frame.along, frame.across])
    islands = []
    for island in find_islands(p, lambda x, y: np.zeros(len(x), bool), cell, free=True):
        item = island_unit(q, island, turn)
        for key in ("start", "end"):
            item[key] = (np.array(item[key]) + frame.middle).tolist()
        islands.append(item)
    # The parts of an island look like units against its own sides.
    units = islands + without_repeats([item for item in found if not any(overlap(item, i) > 0.2 for i in islands)])
    if units:
        largest = max(_volume(unit) for unit in units)
        units = [unit for unit in units if _volume(unit) > SPECK * largest]
    if not units:
        # Built in from wall to wall, the fronts are all that shows.
        for along, across, near, all_points in axes:
            for face in _faces(near, cell)[:1]:
                for side in (1, -1):
                    behind = side * (face - near[:, 1]) > 0.05
                    if behind.mean() < 0.02:
                        found += _along(face - side * USUAL_DEPTH, side, near, all_points, along, across, frame.middle, ceiling, cell)
        units = without_repeats(found)
        for unit in units:
            unit["measured"]["depth"] = False
        if units:
            notes.append("The wall behind it was not seen, so the depth is assumed to be 600 mm.")
    if not units:
        raise ValueError(TOO_FEW)
    units.sort(key=lambda unit: (np.array(unit["start"]) @ frame.along, unit["bottom"]))
    return units, floor, notes + notes_on(points)


def _volume(unit):
    return unit["width"] * unit["depth"] * (unit["top"] - unit["bottom"])


def _faces_room(p, unit):
    """True unless the floor lies behind a unit rather than in front of it. Then it is a wall seen from a cupboard."""
    floor = (np.abs(p[:, 2]) < 0.03) & (p[:, 0] > unit.low) & (p[:, 0] < unit.high)
    out = p[floor, 1]
    return (out > unit.front + 0.05).sum() >= (out < -0.05).sum()


def _ceiling(p):
    """Height of the ceiling, or well above the box if it was left out."""
    top = np.percentile(p[:, 2], 99.9)
    level = p[np.abs(p[:, 2] - top) < 0.04]
    cells = lambda r: len(np.unique(np.floor(r[:, :2] / 0.1).astype(int), axis=0))
    return float(np.median(level[:, 2])) if top > 1.9 and cells(level) > 0.3 * cells(p) else float(top + 1.0)


def _faces(p, cell):
    """Positions of the upright planes across the box, the largest first."""
    u, v, z = p.T
    upright = z > 0.05
    u, v, z = u[upright], v[upright], z[upright]
    start = v.min()
    count = np.convolve(np.bincount(((v - start) / 0.01).astype(int)), np.ones(3), "same")
    whole = max(np.ptp(u) * np.ptp(z), 0.1)
    faces = []
    for k in np.argsort(-count, kind="stable")[:60]:
        at = start + (k + 0.5) * 0.01
        if any(abs(at - other) < 0.05 for _, other in faces):
            continue
        on = np.abs(v - at) < 0.015
        area = len(np.unique(np.floor(np.column_stack([u[on], z[on]]) / cell).astype(int), axis=0)) * cell**2
        if area > FACE * whole:
            faces.append((area, float(np.median(v[on]))))
    return [at for _, at in sorted(faces, reverse=True)][:8]


def _along(face, side, near, fine, along, across, middle, ceiling, cell):
    """Units that stand on one side of a plane."""
    low = near[:, 0].min()
    length = float(np.ptp(near[:, 0]))

    def seen_from(r):
        r = np.column_stack([r[:, 0] - low, side * (r[:, 1] - face), r[:, 2]])
        return r

    everything, q = seen_from(near), seen_from(fine)
    p, q = everything[everything[:, 1] > -0.08], q[q[:, 1] > -0.08]
    if (p[:, 1] > NEAREST).mean() < 0.05:
        return []
    origin = middle + along * low + across * face
    items = []
    for unit in find_units(p, length, ceiling, cell):
        if unit.confidence < LIKELY or not _faces_room(everything, unit):
            continue
        items.append(describe(measure(q, unit), origin, along, side * across))
    return items


def run(folder, log=print):
    points = load_points(folder)
    log("%d points read" % len(points))
    units, floor, notes = measure_items(points)
    units = [dict(unit, number=k, storey=1, elevation=floor, sure=True) for k, unit in enumerate(units, 1)]
    write_item_page(os.path.join(folder, "joinery.html"), points, units, floor, notes)
    save(folder, {"units": units, "notes": notes})
    return units


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))

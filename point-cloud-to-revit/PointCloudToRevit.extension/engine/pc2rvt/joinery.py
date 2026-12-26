"""Finds the fixed joinery of a building that was detected before, and measures it.

Usage: python -m pc2rvt.joinery <job folder>

Reads scan.npz and result.json, or edited.json if the plan was corrected, and writes
joinery.json and joinery.html. Detect finds joinery as well, see add_joinery, so that
cupboards do not come in as walls, doors or windows. Its findings are used again here.

A unit is described as {"kind", "start", "end", "out", ...}: start and end are the ends of its
back on plan, and out points from there to its front. Lengths are metres.
"""

import json
import os
import sys

import numpy as np

from .curves import line_of
from .geometry import inside, surface_density
from .joinery_find import CELL, LEAST, Unit, find_islands, find_units
from .joinery_measure import measure

SURE = 0.60  # units that are ticked in the list, and that walls and openings give way to
SHOWN = 0.50  # less likely ones are left out
FREE = 0.35  # an island is at least this far from a wall
REACH = 1.0  # how far from a wall its points are looked at


def axes_of(start, end):
    """(length, direction along, direction to the left) of a line on plan."""
    start, end = np.asarray(start, float), np.asarray(end, float)
    length = float(np.linalg.norm(end - start))
    along = (end - start) / length
    return length, along, np.array([-along[1], along[0]])


def find_joinery(points, result):
    """A list of units for each storey of a detection result."""
    cell = max(CELL, 1.6 * surface_density(points) ** -0.5)
    return [_in_storey(points, storey, cell) for storey in result["storeys"]]


def _in_storey(points, storey, cell):
    floor, ceiling = storey["elevation"], storey["height"]
    band = points[(points[:, 2] > floor - 0.05) & (points[:, 2] < floor + min(ceiling, 3.0) + 0.02)]
    found = []
    walls = [wall for wall in storey["walls"] if not wall.get("surveyed") and not wall.get("middle")]
    for wall in walls:
        length, along, left = axes_of(wall["start"], wall["end"])
        offset = band[:, :2] - wall["start"]
        u, v = offset @ along, offset @ left
        half = wall["thickness"] / 2
        near = (u > -0.05) & (u < length + 0.05) & (np.abs(v) < half + REACH)
        for side in (1, -1):
            p = np.column_stack([u[near], side * v[near] - half, band[near, 2] - floor])
            p = p[p[:, 1] > -0.08]
            for unit in find_units(p, length, ceiling, cell, building=True):
                item = describe(measure(p, unit), wall["start"], along, side * left, half)
                if item["width"] < 0.8 * LEAST[item["kind"]]:
                    continue
                if _indoors(item, storey) and not _is_wall(item, walls, wall):
                    found.append(item)
    found = without_repeats(found)
    found += _islands(band, storey, found, walls, cell)
    return sorted(
        (item for item in found if item["confidence"] >= SHOWN), key=lambda item: (round(item["start"][1], 1), item["start"][0])
    )


def describe(unit, origin, along, out, half=0.0):
    """Turn a unit in the axes of a wall face into one on plan."""
    a, b = (np.asarray(origin) + along * u + out * (half + unit["back"]) for u in (unit.pop("low"), unit.pop("high")))
    if along[0] * out[1] - along[1] * out[0] < 0:
        a, b = b, a  # out is then always to the left of start to end
    unit.pop("back")
    return dict(unit, start=a.tolist(), end=b.tolist(), out=np.asarray(out).tolist())


def corners_of(item, grow=0.0):
    """Outline of a unit on plan."""
    a, b, out = (np.array(item[key]) for key in ("start", "end", "out"))
    along = (b - a) / np.linalg.norm(b - a) * grow
    far = out * (item["depth"] + grow)
    return np.array([a - along - out * grow, b + along - out * grow, b + along + far, a - along + far])


def _indoors(item, storey):
    """True if the front of the unit stands on a floor that was found."""
    a, b, out = (np.array(item[key]) for key in ("start", "end", "out"))
    places = np.array([a + t * (b - a) + out * item["depth"] * 0.9 for t in (0.25, 0.5, 0.75)])
    within = np.zeros(len(places), bool)
    for loops in storey["floors"]:
        on = inside(np.array(loops[0]), places)
        for hole in loops[1:]:
            on &= ~inside(np.array(hole), places)
        within |= on
    return bool(within.mean() > 0.6)


def _is_wall(item, walls, own):
    """True if the front is the face of another wall that was measured from both sides, or runs up to the ceiling."""
    if not (item["to_ceiling"] or item["kind"] == "tall"):
        return False
    a, b, out = (np.array(item[key]) for key in ("start", "end", "out"))
    places = a + np.linspace(0.1, 0.9, 9)[:, None] * (b - a) + out * item["front"]
    for wall in walls:
        if wall is own or not (wall["thickness_measured"] and item["to_ceiling"]):
            continue
        length, along, left = axes_of(wall["start"], wall["end"])
        u, v = (places - wall["start"]) @ along, (places - wall["start"]) @ left
        if ((u > 0) & (u < length) & (np.abs(v) < wall["thickness"] / 2 + 0.04)).mean() > 0.6:
            return True
    return False


def overlap(a, b):
    """Share of the smaller of two units, on plan and in height, that the other takes up."""
    high = min(a["top"], b["top"]) - max(a["bottom"], b["bottom"])
    if high <= 0:
        return 0.0
    low, size = np.array(a["start"]), a["width"]
    along, out = (np.array(a["end"]) - low) / size, np.array(a["out"])
    grid = np.stack(np.meshgrid(np.linspace(0.02, 0.98, 25) * size, np.linspace(0.05, 0.95, 12) * a["depth"]), -1).reshape(-1, 2)
    places = low + grid[:, :1] * along + grid[:, 1:] * out
    common = inside(corners_of(b), places).mean() * size * a["depth"]
    share = common / min(size * a["depth"], b["width"] * b["depth"])
    return float(share * high / min(a["top"] - a["bottom"], b["top"] - b["bottom"]))


def without_repeats(items):
    """Units found from two walls count once, and at a corner one of two benches stops at the other."""
    kept = []
    for item in sorted(items, key=lambda i: -i["confidence"] * min(i["width"], 2.0) ** 0.5):
        item = _cut_back(item, kept)
        if item is not None and all(overlap(item, other) < 0.25 for other in kept):
            kept.append(item)
    return kept


def _cut_back(item, others):
    """Shorten a unit where a longer one round the corner takes up its end."""
    for other in others:
        if min(item["top"], other["top"]) - max(item["bottom"], other["bottom"]) < 0.1:
            continue
        a, b = np.array(item["start"]), np.array(item["end"])
        if abs(np.array(item["out"]) @ other["out"]) > 0.3:
            continue
        steps = np.linspace(0, 1, 101)
        places = a + steps[:, None] * (b - a) + np.array(item["out"]) * item["depth"] / 2
        free = ~inside(corners_of(other), places)
        if free.all():
            continue
        if not free.any() or (free[0] and free[-1]):
            return None
        first, last = steps[np.flatnonzero(free)[[0, -1]]]
        item = dict(item, start=(a + first * (b - a)).tolist(), end=(a + last * (b - a)).tolist())
        item["width"] = float(np.linalg.norm(np.subtract(item["end"], item["start"])))
        if item["width"] < 0.3:
            return None
    return item


def _islands(band, storey, found, walls, cell):
    if not walls:
        return []
    longest = max(walls, key=lambda wall: np.hypot(*np.subtract(wall["end"], wall["start"])))
    _, along, left = axes_of(longest["start"], longest["end"])
    turn = np.column_stack([along, left])
    p = np.column_stack([band[:, :2] @ turn, band[:, 2] - storey["elevation"]])
    outlines = [corners_of(item, 0.05) for item in found]

    def taken(x, y):
        places = np.column_stack([x, y]) @ turn.T
        there = np.zeros(len(places), bool)
        for outline in outlines:
            there |= inside(outline, places)
        for wall in walls:
            length, e, n = axes_of(wall["start"], wall["end"])
            u, v = (places - wall["start"]) @ e, (places - wall["start"]) @ n
            there |= (u > -FREE) & (u < length + FREE) & (np.abs(v) < wall["thickness"] / 2 + FREE)
        return there

    islands = [island_unit(p, item, turn) for item in find_islands(p, taken, cell)]
    return [item for item in islands if _indoors(item, storey)]


def island_unit(p, island, turn):
    """An island as a unit. Its back is the long side with the larger overhang, where people sit."""
    low, high, height, confidence, setback = island
    size = high - low
    k = int(np.argmax(size))  # the axis that it is long in
    sides = setback[2 * (1 - k)], setback[2 * (1 - k) + 1]
    front_high = sides[0] >= sides[1]
    e, n = turn[:, k], turn[:, 1 - k]
    out = n if front_high else -n
    origin = turn @ np.array([low[0], low[1]] if front_high else ([low[0], high[1]] if k == 0 else [high[0], low[1]]))
    u = p[:, k] - low[k]
    away = p[:, 1 - k] - low[1 - k] if front_high else high[1 - k] - p[:, 1 - k]
    near = (u > -0.1) & (u < size[k] + 0.1) & (away > -0.1) & (away < size[1 - k] + 0.1)
    unit = Unit(
        "island", 0.0, float(size[k]), 0.0, height, float(size[1 - k]), confidence, float(size[1 - k] - min(sides)),
        back=0.0,
    )
    unit = measure(np.column_stack([u[near], away[near], p[near, 2]]), unit)
    unit["back_overhang"] = float(max(sides)) if max(sides) >= 0.1 else 0.0
    return describe(unit, origin, e, out)


def clean(points, storey, items):
    """Take out the walls, doors and windows that are really joinery. Returns how many of each."""
    sure = [item for item in items if item["confidence"] >= SURE]
    removed = {"walls": 0, "openings": 0}
    kept = []
    for wall in storey["walls"]:
        if any(_stands_for(wall, storey, item) or _is_its_back(wall, storey, item, points) for item in sure):
            removed["walls"] += 1
            continue
        kept.append(wall)
        if wall.get("middle"):
            continue
        openings = [o for o in wall["openings"] if not any(_hides(wall, o, storey, item) for item in sure)]
        removed["openings"] += len(wall["openings"]) - len(openings)
        wall["openings"] = openings
    storey["walls"] = kept
    return removed


def _stands_for(wall, storey, item):
    """True if a wall lies within a unit that stops below the ceiling, so that it is its front."""
    if item["top"] > storey["height"] - 0.12 or wall.get("middle") or wall.get("surveyed"):
        return False
    line = line_of(wall)
    places = line.at(np.linspace(0.03, 0.97, 15) * line.length)
    a, out = np.array(item["start"]), np.array(item["out"])
    along = axes_of(wall["start"], wall["end"])[1]
    # The wall behind the unit is a real one, so only what stands well in front of it counts.
    if abs(along @ out) > 0.2 or np.median((places - a) @ out) < 0.12:
        return False
    return bool(inside(corners_of(item, 0.12), places).mean() > 0.85)


def _is_its_back(wall, storey, item, points):
    """True if a wall scanned from one side is the back of a bench, with nothing but air above it."""
    if wall.get("middle") or wall.get("surveyed") or wall["thickness_measured"] or item["top"] > 1.3:
        return False
    length, along, left = axes_of(wall["start"], wall["end"])
    a, b = ((np.array(item[key]) - wall["start"]) for key in ("start", "end"))
    if abs(np.array(item["out"]) @ along) > 0.2 or abs(a @ left) > wall["thickness"] / 2 + 0.15:
        return False
    low, high = max(0.0, min(a @ along, b @ along)), min(length, max(a @ along, b @ along))
    if high - low < 0.85 * length:
        return False
    offset = points[:, :2] - wall["start"]
    u, z = offset @ along, points[:, 2] - storey["elevation"] - item["top"]
    above = (u > low) & (u < high) & (np.abs(offset @ left) < wall["thickness"] / 2 + 0.05) & (z > 0.25) & (z < 0.75)
    cells = np.zeros((int((high - low) / 0.1) + 1, 5), bool)
    cells[((u[above] - low) / 0.1).astype(int), np.minimum(((z[above] - 0.25) / 0.1).astype(int), 4)] = True
    return bool(cells.mean() < 0.2)


def _hides(wall, opening, storey, item):
    """True if a unit stands right before an opening, or the opening is in the unit itself."""
    length, along, left = axes_of(wall["start"], wall["end"])
    a, b = ((np.array(item[key]) - wall["start"]) for key in ("start", "end"))
    if abs(np.array(item["out"]) @ along) > 0.2 or abs(a @ left) > wall["thickness"] / 2 + 0.15:
        return False
    low, high = sorted((a @ along, b @ along))
    left_edge, right_edge = (opening["position"] + side * opening["width"] / 2 for side in (-1, 1))
    foot = wall["base"] - storey["elevation"] + opening["sill"]
    wide = max(0.0, min(high, right_edge) - max(low, left_edge))
    tall = max(0.0, min(item["top"], foot + opening["height"]) - max(item["bottom"], foot))
    return wide * tall > 0.5 * opening["width"] * opening["height"]


def add_joinery(points, result, log=print):
    """Add the joinery to every storey of a detection result, and take out what it was mistaken for."""
    removed = {"walls": 0, "openings": 0}
    for storey, items in zip(result["storeys"], find_joinery(points, result)):
        storey["joinery"] = items
        for key, count in clean(points, storey, items).items():
            removed[key] += count
    count = sum(len(storey["joinery"]) for storey in result["storeys"])
    log("%d unit(s) of fixed joinery found" % count)
    if removed["walls"] or removed["openings"]:
        note = "%d wall(s) and %d door(s) or window(s) were left out, because they are cupboards or shelves." % (
            removed["walls"], removed["openings"],
        )
        result["warnings"].append(note)
        log(note)


def run(folder, log=print):
    # Imported here, because the job module uses this one.
    from .job import load_scan
    from .joinery_page import write_plan_page

    edited = os.path.join(folder, "edited.json")
    with open(edited if os.path.isfile(edited) else os.path.join(folder, "result.json"), encoding="utf-8") as f:
        result = json.load(f)
    points = load_scan(os.path.join(folder, "scan.npz"))
    if not all("joinery" in storey for storey in result["storeys"]):  # found by an earlier version
        for storey, items in zip(result["storeys"], find_joinery(points, result)):
            storey["joinery"] = items
    units = []
    for number, storey in enumerate(result["storeys"], 1):
        for item in storey["joinery"]:
            units.append(dict(item, number=len(units) + 1, storey=number, elevation=storey["elevation"], sure=item["confidence"] >= SURE))
    write_plan_page(os.path.join(folder, "joinery.html"), points, result, units)
    save(folder, {"units": units, "notes": notes_on(points)})
    log("%d unit(s) of fixed joinery" % len(units))
    return units


def notes_on(points):
    spacing = surface_density(points) ** -0.5
    if spacing < 0.04:
        return []
    return ["The scan has only one point about every %.0f mm, so sizes can be off by as much and clutter can look like joinery." % (spacing * 1000)]


def save(folder, data):
    target = os.path.join(folder, "joinery.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(target + ".tmp", target)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))

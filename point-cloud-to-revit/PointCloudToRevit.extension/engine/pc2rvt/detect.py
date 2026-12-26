"""The whole detection: points in, a plain dictionary of building elements out."""

from dataclasses import replace

import numpy as np

from .geometry import thin
from .annexes import find_annexes
from .levels import (
    find_storeys,
    find_surfaces,
    keep_real_storeys,
    make_grid,
    storeys_at_levels,
    trace_floor,
)
from .roofs import find_planes, find_roofs
from .settings import Settings
from .walls import drop_repeats, find_walls, main_axis


def detect(points, settings=None, log=lambda message: None, levels=None):
    """Find storeys, floors, walls and roofs in an N x 3 array of points, in metres.

    levels: elevations to use for the storeys. By default they are found.
    """
    settings = settings or Settings()
    points = np.asarray(points, float)
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 1000:
        raise ValueError("Only %d points were supplied. Pick a larger region." % len(points))

    # Work near zero so that large site coordinates do not cost precision.
    shift = np.floor(points.min(axis=0))
    points = points - shift
    points = thin(points, settings.spacing)
    log("%d points after thinning to %d mm" % (len(points), settings.spacing * 1000))

    grid = make_grid(points, settings)
    surfaces = find_surfaces(points, grid, settings)
    candidates = find_storeys(points, surfaces, grid, settings)
    storeys = keep_real_storeys(candidates, settings)
    planes = find_planes(points, settings)
    annexes = find_annexes(points, storeys, grid, settings, planes)
    roofs = find_roofs(points, storeys, grid, settings, planes)
    if levels:
        chosen = [level - shift[2] for level in levels]
        storeys = storeys_at_levels(chosen, candidates, points, grid, settings)
        annexes = find_annexes(points, storeys, grid, settings, planes)

    walls_of = [find_walls(points, storey, grid, settings, roofs) for storey in storeys]
    for annex in annexes:
        # Ground under a deck or carport looks like a room too, but has no walls of
        # its own, only those of the house beside it.
        found = find_walls(points, annex, grid, settings, roofs)
        trial = drop_repeats(storeys + [annex], [list(map(replace, w)) for w in walls_of + [found]])
        if sum(w.top is None for w in trial[-1]) >= 2:
            storeys, walls_of = storeys + [annex], walls_of + [found]
            log("Found a room with its floor at %.2f m" % (annex.floor.z + shift[2]))
    if any(s.room is not None for s in storeys):
        # The flat ceiling of a new room is not a roof after all.
        roofs = find_roofs(points, storeys, grid, settings, planes)
    walls_of = drop_repeats(storeys, walls_of)
    order = sorted(range(len(storeys)), key=lambda k: storeys[k].elevation)
    storeys, walls_of = [storeys[k] for k in order], [walls_of[k] for k in order]
    log("%d floor level(s) and %d roof plane(s) found" % (len(storeys), len(roofs)))

    result = {
        "units": "metres",
        "levels_given": bool(levels),
        "storeys": [],
        "roofs": [describe(roof, shift) for roof in roofs],
        "warnings": [],
    }
    if levels and len(storeys) < len(levels):
        result["warnings"].append(
            "%d of the chosen levels had too few points above them." % (len(levels) - len(storeys))
        )
    if not storeys and not roofs:
        result["warnings"].append(
            "No floor was found. Check that the region includes a floor of at least "
            "%.0f m2 and the space above it." % settings.min_level_area
        )
    for number, (storey, walls) in enumerate(zip(storeys, walls_of), 1):
        axis = main_axis(walls)
        floors = trace_floor(points, storey, walls, axis, settings, grid)
        log("Level %d: %d walls, %d floor area(s)" % (number, len(walls), len(floors)))
        if levels and not storey.floor.area:
            result["warnings"].append(
                "Level %d: no floor was found within %.0f mm of the chosen level, so only walls "
                "are shown." % (number, settings.level_tolerance * 1000)
            )
        elif abs(storey.elevation - storey.floor.z) > 0.05:
            result["warnings"].append(
                "Level %d: the scanned floor is %.0f mm %s the chosen level."
                % (
                    number,
                    abs(storey.floor.z - storey.elevation) * 1000,
                    "above" if storey.floor.z > storey.elevation else "below",
                )
            )
        if not storey.ceiling_found:
            result["warnings"].append(
                "Level %d: no ceiling was found, so wall height comes from the highest "
                "points above the floor." % number
            )
        one_sided = sum(not w.two_sided for w in walls)
        if one_sided:
            result["warnings"].append(
                "Level %d: %d wall(s) were scanned from one side only, so their thickness "
                "is assumed." % (number, one_sided)
            )
        result["storeys"].append(
            {
                "elevation": float(storey.elevation + shift[2]),
                "height": float(storey.ceiling_z - storey.elevation),
                "ceiling_found": storey.ceiling_found,
                "annex": storey.room is not None,
                "slab_thickness": storey.slab_thickness,
                "floors": [[(loop + shift[:2]).tolist() for loop in loops] for loops in floors],
                "walls": [
                    {
                        "start": (w.start + shift[:2]).tolist(),
                        "end": (w.end + shift[:2]).tolist(),
                        "thickness": round(w.thickness, 4),
                        "thickness_measured": w.two_sided,
                        "coverage": round(w.coverage, 2),
                        "confidence": w.confidence,
                        "base": float((storey.elevation if w.base is None else w.base) + shift[2]),
                        "height": round(wall_height(w, storey, roofs), 3),
                        "under_roof": under_roof(w, storey, roofs),
                    }
                    for w in walls
                ],
            }
        )
    return result


def describe(roof, shift):
    plane = roof.plane
    down = (-plane.a / plane.slope, -plane.b / plane.slope) if plane.slope > 0.026 else None
    corners = roof.outline
    return {
        "outline": [
            [float(x + shift[0]), float(y + shift[1]), float(z + shift[2])]
            for (x, y), z in zip(corners, plane.z(corners))
        ],
        "slope": plane.slope if down else 0.0,  # rise over run
        "downhill": down,  # direction on plan, None for a flat roof
        "scanned_face": roof.scanned_face,
        "thickness": roof.thickness,
    }


def _roof_heights(wall, roof):
    """Heights of the roof's lower face along the part of the wall beneath it."""
    t = np.linspace(0.02, 0.98, 25)[:, None]
    line = wall.start + t * (wall.end - wall.start)
    return roof.underside(line[roof.covers(line)])


def under_roof(wall, storey, roofs):
    """Indexes of the roofs that the wall should be attached to."""
    # Under a flat ceiling, a lower roof alongside is a verandah or deck.
    if storey.ceiling_found or wall.top is not None:
        return []
    found = []
    for index, roof in enumerate(roofs):
        z = _roof_heights(wall, roof)
        if len(z) >= 5 and z.min() > storey.floor.z + 0.3:
            found.append(index)
    return found


def wall_height(wall, storey, roofs):
    """Up to the ceiling, or to the highest point where it meets a lower roof."""
    base = storey.elevation if wall.base is None else wall.base
    if wall.top is not None:
        return float(wall.top - base)
    tops = [_roof_heights(wall, roofs[k]).max() for k in under_roof(wall, storey, roofs)]
    top = min(storey.ceiling_z, max(tops)) if tops else storey.ceiling_z
    return float(top - base)

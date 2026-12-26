"""The whole detection: points in, a plain dictionary of building elements out."""

import numpy as np

from .geometry import thin
from .levels import (
    find_storeys,
    find_surfaces,
    keep_real_storeys,
    make_grid,
    storeys_at_levels,
    trace_floor,
)
from .roofs import find_roofs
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
    roofs = find_roofs(points, storeys, grid, settings)
    if levels:
        chosen = [level - shift[2] for level in levels]
        storeys = storeys_at_levels(chosen, candidates, points, grid, settings)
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
    walls_of = [find_walls(points, storey, grid, settings, roofs) for storey in storeys]
    walls_of = drop_repeats(storeys, walls_of)
    for number, (storey, walls) in enumerate(zip(storeys, walls_of), 1):
        axis = main_axis(walls)
        floors = trace_floor(points, storey, walls, axis, settings)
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
    found = []
    for index, roof in enumerate(roofs):
        z = _roof_heights(wall, roof)
        if len(z) >= 5 and z.min() > storey.floor.z + 0.3:
            if not storey.ceiling_found or z.min() < storey.ceiling_z - 0.05:
                found.append(index)
    return found


def wall_height(wall, storey, roofs):
    """Up to the ceiling, or to the highest point where it meets a lower roof."""
    tops = [_roof_heights(wall, roofs[k]).max() for k in under_roof(wall, storey, roofs)]
    top = min(storey.ceiling_z, max(tops)) if tops else storey.ceiling_z
    return float(top - storey.elevation)

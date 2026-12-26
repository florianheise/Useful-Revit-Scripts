"""The whole detection: points in, a plain dictionary of building elements out."""

import numpy as np

from .geometry import thin
from .levels import find_storeys, find_surfaces, make_grid, trace_floor
from .settings import Settings
from .walls import find_walls, main_axis


def detect(points, settings=None, log=lambda message: None):
    """Find storeys, floors and walls in an N x 3 array of points, in metres."""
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
    storeys = find_storeys(points, surfaces, grid, settings)
    log("%d floor level(s) found" % len(storeys))

    result = {"units": "metres", "storeys": [], "warnings": []}
    if not storeys:
        result["warnings"].append(
            "No floor was found. Check that the region includes a floor of at least "
            "%.0f m2 and the space above it." % settings.min_level_area
        )
    for number, storey in enumerate(storeys, 1):
        walls = find_walls(points, storey, grid, settings)
        axis = main_axis(walls)
        floors = trace_floor(points, storey, walls, axis, settings)
        log("Level %d: %d walls, %d floor area(s)" % (number, len(walls), len(floors)))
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
                "elevation": float(storey.floor.z + shift[2]),
                "height": float(storey.ceiling_z - storey.floor.z),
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
                    }
                    for w in walls
                ],
            }
        )
    return result

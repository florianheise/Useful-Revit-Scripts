"""Finds rooms whose floor is off the main level, such as a sunken garage.

Their floor is often level with the ground outside, slopes a little, or sits
under a pitched roof with no flat ceiling, so the search for storeys misses it.
A room is taken to be a floor plane with another plane overhead.
"""

import numpy as np
from scipy import ndimage

from .levels import Storey, Surface
from .roofs import find_planes

MAX_FLOOR_SLOPE = 0.06  # garage floors and ramps fall towards the door


def _mask(plane, grid, gap=0.15):
    """Plan cells of a plane, joined across gaps of up to twice the given size."""
    size = max(2, int(np.ceil(gap / grid.cell)))
    padded = np.pad(grid.mask(plane.points[:, :2]), size)
    return ndimage.binary_closing(padded, iterations=size)[size:-size, size:-size]


def find_annexes(points, storeys, grid, settings, planes=None):
    """Rooms beside the given storeys that have their own floor height."""
    planes = find_planes(points, settings) if planes is None else planes
    masks = [_mask(plane, grid) for plane in planes]
    x, y = np.meshgrid(
        *(grid.origin[k] + (np.arange(grid.shape[k]) + 0.5) * grid.cell for k in (0, 1)),
        indexing="ij",
    )
    centres = np.stack([x, y], axis=-1)

    annexes = []
    for i, floor in enumerate(planes):
        if floor.slope > MAX_FLOOR_SLOPE:
            continue
        z = float(np.median(floor.points[:, 2]))
        beside = [s for s in storeys if abs(s.floor.z - z) < settings.min_storey_height]
        if not beside:
            continue

        # The lowest plane overhead at each position.
        overhead = np.full(grid.shape, np.inf)
        flat = np.zeros(grid.shape, bool)
        blocked = np.zeros(grid.shape, bool)
        for j, other in enumerate(planes):
            if i == j:
                continue
            height = other.z(centres[masks[j]])
            # The underside of a slab has the next floor just above it.
            blocked[masks[j]] |= (height > z + 0.06) & (height <= z + settings.min_storey_height)
            tall = (height > z + settings.min_storey_height) & (
                height < z + settings.max_storey_height
            )
            lower = tall & (height < overhead[masks[j]])
            overhead[masks[j]] = np.where(lower, height, overhead[masks[j]])
            flat[masks[j]] = np.where(lower, other.slope < 0.03, flat[masks[j]])
        covered = np.isfinite(overhead) & ~blocked
        for storey in beside:
            if abs(storey.floor.z - z) < 0.06:
                covered &= ~storey.seen
        # Planes stop just short of a ridge or beam. Bridge that.
        covered = ndimage.binary_closing(covered, np.ones((3, 3)), iterations=int(0.4 / grid.cell))
        # Furniture hides much of a garage floor, so join it generously.
        covered &= _mask(floor, grid, gap=0.8)
        # Leave out narrow strips, such as ground under the eaves.
        covered = ndimage.binary_opening(covered, np.ones((3, 3)), iterations=int(0.6 / grid.cell))

        rooms, count = ndimage.label(covered)
        for room in range(1, count + 1):
            cells = rooms == room
            under = cells & masks[i]
            if (
                cells.sum() * grid.cell**2 < settings.min_annex_area
                or under.sum() * grid.cell**2 < settings.min_level_area
                or under.sum() < 0.15 * cells.sum()
            ):
                continue
            level_ceiling = flat[cells].mean() > 0.6
            heights = overhead[cells & np.isfinite(overhead)]
            top = float(np.percentile(heights, 50 if level_ceiling else 98))
            area = float(under.sum() * grid.cell**2)
            annexes.append(
                Storey(
                    Surface(float(np.median(floor.z(centres[under]))), area, under),
                    top,
                    bool(level_ceiling),
                    None,
                    cells,
                    room=cells,
                    floor_plane=floor,
                )
            )
    return annexes

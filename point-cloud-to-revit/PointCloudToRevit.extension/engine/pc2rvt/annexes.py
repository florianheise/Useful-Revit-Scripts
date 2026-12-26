"""Finds rooms whose floor is off the main level, such as a sunken garage.

Their floor is often level with the ground outside, slopes a little, or sits
under a pitched roof with no flat ceiling, so the search for storeys misses it.
A room is taken to be a floor plane with another plane overhead.
"""

from dataclasses import replace

import numpy as np
from scipy import ndimage

from .levels import Storey, Surface
from .roofs import Plane, find_planes
from .rooms import FLOOR_STEP, HEADROOM, enclosure, nearest_floor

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
        # Small differences, such as tiles beside carpet, are one floor.
        if not beside or any(abs(s.floor.z - z) < FLOOR_STEP for s in beside):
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
            tall = (height > z + max(HEADROOM, settings.min_storey_height)) & (
                height < z + settings.max_storey_height
            )
            lower = tall & (height < overhead[masks[j]])
            overhead[masks[j]] = np.where(lower, height, overhead[masks[j]])
            flat[masks[j]] = np.where(lower, other.slope < 0.03, flat[masks[j]])
        covered = np.isfinite(overhead) & ~blocked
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


def _smooth(mask, grid):
    return ndimage.binary_opening(mask, iterations=int(0.3 / grid.cell))


def other_floors(main, rooms, labels, settings):
    """Stand-in storeys for the floor heights of closed rooms that differ from the main floor."""
    cell = rooms.grid.cell**2
    height = nearest_floor(rooms, labels)
    left = np.abs(height - main.floor.z) >= FLOOR_STEP
    found = []
    while left.sum() * cell >= settings.min_annex_area:
        values = height[left]
        bins = np.round((values - values.min()) / 0.02).astype(int)
        z = float(np.median(values[bins == np.bincount(bins).argmax()]))
        here = left & (np.abs(height - z) < 0.05)
        if here.sum() * cell < settings.min_annex_area:
            break
        found.append(
            replace(main, floor=Surface(z, float(here.sum() * cell), here), elevation=z, room=None)
        )
        left &= ~here
    return found


def room_at(storey, main, rooms, enclosed, points, grid, settings):
    """The part of a main storey whose floor is at another storey's height, or None.

    rooms: the height maps of the main storey.
    enclosed: labels of the rooms with walls all round, 0 elsewhere.
    """
    level = storey.elevation
    if abs(level - main.floor.z) < FLOOR_STEP:
        return None
    off_main = np.abs(rooms.floor - main.floor.z)
    near = rooms.covered & (np.abs(rooms.floor - level) < min(0.25, 0.6 * abs(level - main.floor.z)))
    if not near.any():
        return None
    # The height that most of it shares, close to the level if there is enough.
    close = near & (np.abs(rooms.floor - level) < 0.06)
    if close.sum() * grid.cell**2 >= settings.min_annex_area:
        near = close
    heights, count = np.unique(rooms.floor[near], return_counts=True)
    z = heights[np.convolve(count, np.ones(3), "same").argmax()]
    here = rooms.covered & (np.abs(rooms.floor - z) < 0.07) & (np.abs(rooms.floor - z) < off_main)
    here = ndimage.binary_opening(here, np.ones((3, 3)), iterations=int(0.3 / grid.cell))
    # Cars and shelves hide much of a garage floor.
    size = int(0.8 / grid.cell)
    elsewhere = off_main < FLOOR_STEP / 2
    room = ndimage.binary_closing(np.pad(here, size), iterations=size)[size:-size, size:-size]
    room &= rooms.covered & ~elsewhere
    room = ndimage.binary_opening(room, np.ones((3, 3)), iterations=int(0.4 / grid.cell))
    parts, count = ndimage.label(room)
    for k in range(1, count + 1):
        if (parts == k).sum() * grid.cell**2 < settings.min_level_area:
            room[parts == k] = False
    # Where walls close a room off, all of it has the floor seen nearest by.
    height = nearest_floor(rooms, enclosed)
    whole = (np.abs(height - z) < 0.07) & (np.abs(height - z) < np.abs(height - main.floor.z))
    # Drop small patches of either height, then give each cell to the nearer of the two.
    lower = _smooth(whole, grid)
    rest = _smooth((enclosed > 0) & ~whole, grid)
    to_lower, to_rest = [
        ndimage.distance_transform_edt(~part) if part.any() else np.full(part.shape, np.inf)
        for part in (lower, rest)
    ]
    whole = (enclosed > 0) & (to_lower < to_rest)
    # Most rooms have one floor. The odd patch at another height is a box or a rug.
    for k in range(1, enclosed.max() + 1):
        cells = enclosed == k
        share = whole[cells].mean()
        if share > 0.8 or share < 0.2:
            whole[cells] = share > 0.8
    enclosed = enclosed > 0
    parts, count = ndimage.label(whole)
    size = np.bincount(parts.ravel()) * grid.cell**2
    whole &= size[parts] >= settings.min_level_area
    # What is seen beyond the walls is a drive or path, unless no walls were found at all.
    room = whole if whole.any() else room & ~enclosed
    here &= room
    area = float(here.sum() * grid.cell**2)
    if area < settings.min_level_area:
        return None

    heights = rooms.ceiling[room & ~np.isnan(rooms.ceiling)]
    found = len(heights) > 0.4 * room.sum()
    # Under a pitched roof the walls go up to the highest point.
    over = points[(points[:, 2] > z) & (points[:, 2] < z + settings.max_storey_height)]
    top = np.percentile(over[grid.sample(room, over[:, :2]), 2], 98)
    near = points[np.abs(points[:, 2] - z) < 0.15]
    near = near[grid.sample(here, near[:, :2])]
    near = near[np.abs(near[:, 2] - grid.sample(rooms.floor, near[:, :2])) < 0.04]
    middle = near.mean(axis=0)
    a, b = np.linalg.lstsq(near[:, :2] - middle[:2], near[:, 2] - middle[2], rcond=None)[0]
    return Storey(
        Surface(float(np.median(near[:, 2])), area, here),
        float(np.median(heights)) if found else max(main.ceiling_z, float(top)),
        bool(found and main.ceiling_found),
        None,
        room,
        elevation=storey.elevation,
        room=room,
        floor_plane=Plane(a, b, middle[2] - a * middle[0] - b * middle[1], near),
    )


def fit_to_rooms(annex, labels):
    """Use the outlines of the closed rooms that make up an annex, if there are any."""
    whole = np.zeros(annex.room.shape, bool)
    for k in np.unique(labels[annex.room]):
        if k and annex.room[labels == k].mean() > 0.5:
            whole |= labels == k
    if (annex.room & whole).sum() > 0.7 * annex.room.sum():
        annex.room = whole


def keep_enclosed(annex, enclosed, walls, grid, share):
    """Leave out the parts of an annex without walls around them. False if none is left.

    enclosed: plan cells already known to have walls all round, or None.
    """
    parts, count = ndimage.label(annex.room)
    kept = np.zeros(annex.room.shape, bool)
    for k in range(1, count + 1):
        part = parts == k
        known = enclosed is not None and enclosed[part].mean() > 0.5
        if known or enclosure(part, walls, grid) > share:
            kept |= part
    annex.room = kept
    annex.seen = annex.seen & kept
    annex.floor.mask &= kept
    return bool(kept.any())

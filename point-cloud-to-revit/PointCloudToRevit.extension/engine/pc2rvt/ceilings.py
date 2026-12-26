"""Finds the flat ceilings of each room, one outline for every height."""

from collections import Counter
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .geometry import Grid, polygon_area, simplify_loop, square_up, trace_loops
from .levels import SPLIT_LEVEL
from .rooms import wall_cells

SAME = 0.06  # heights this close are one ceiling
MAX_SLOPE = 0.03  # anything steeper is a raked ceiling, which counts as a roof
MIN_AREA = 1.0
MIN_SEEN = 0.25  # share of a ceiling that the scan must show
MAX_GAP = 0.5  # a larger area without a ceiling is a void, such as over a stair
DOORWAY = 1.3  # rooms that meet over no more than this have a wall between them
SLOPED = -1


@dataclass
class Ceiling:
    loops: list  # the outline, then any holes
    z: float
    seen: float


def find_ceilings(points, storey, rooms, labels, others, walls, roofs, axis):
    """Flat ceilings of one storey, as a list of Ceiling.

    rooms: height maps of the main storey that this one belongs to.
    labels: its rooms, 0 elsewhere.
    others: plan cells that belong to other storeys.
    """
    grid, cell = rooms.grid, rooms.grid.cell
    labels = np.where(others, 0, labels)
    if storey.room is not None:
        # An annex can be a room that is not closed.
        labels = np.where(storey.room, np.where(labels > 0, labels, labels.max() + 1), 0)
    near = points[
        (points[:, 2] > storey.floor.z + 1.8) & (points[:, 2] < storey.ceiling_z + 0.8)
    ]
    ij = grid.index(near[:, :2])
    height = rooms.ceiling[ij[:, 0], ij[:, 1]]
    on = np.abs(near[:, 2] - height) < 0.05  # False where no ceiling was seen
    everything, near, ij = near, near[on], ij[on]

    faces = []
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])
    for wall in walls:
        angle = (np.arctan2(wall.direction[1], wall.direction[0]) - axis) % np.pi
        for side in (-0.5, 0.5):
            offset = wall.normal @ wall.start + side * wall.thickness
            faces.append((angle, turn @ wall.normal, offset))

    def at_height(heights):
        """Plan cells with any points at these heights, however few."""
        close = np.min([np.abs(everything[:, 2] - z) for z in heights], axis=0) < 0.05
        return ndimage.binary_closing(grid.mask(everything[close, :2]), iterations=2)

    filled, seen, heights = np.zeros(grid.shape, int), np.zeros(grid.shape, bool), {}
    for k, box in enumerate(ndimage.find_objects(labels), 1):
        if box is None:
            continue
        room = labels[box] == k
        corner = np.array([box[0].start, box[1].start])
        here = ((ij >= corner) & (ij < corner + room.shape)).all(axis=1)
        here[here] = room[tuple((ij[here] - corner).T)]
        overhead = np.where(room, rooms.ceiling[box], np.nan)
        parts, own = _regions(overhead, near[here], ij[here] - corner, cell)
        if not own:
            continue
        # Lights, cupboards and gaps in the scan take the height of the closest part.
        _, (i, j) = ndimage.distance_transform_edt(parts == 0, return_indices=True)
        unseen = room & np.isnan(overhead) & ~at_height(own.values())[box]
        whole = np.where(room & ~_voids(unseen, cell), parts[i, j], 0)
        first = max(heights, default=0)
        filled[box][whole > 0] = whole[whole > 0] + first
        seen[box] |= parts > 0
        heights.update((number + first, z) for number, z in own.items())

    found = []
    for region, z in _joined(filled, heights, labels, cell):
        share = float(seen[region].mean())
        centres = grid.origin + (np.argwhere(region) + 0.5) * cell
        if share >= MIN_SEEN and not _is_roof(centres, z, roofs):
            for loops in _outlines(centres, grid, region, turn, faces):
                found.append(Ceiling(loops, z, round(share, 2)))
    return found


def _voids(unseen, cell):
    """The parts of an area that are too large to be a gap in the scan."""
    size = int(0.25 / cell)
    core = ndimage.distance_transform_edt(np.pad(unseen, 1))[1:-1, 1:-1] > size
    wide = ndimage.binary_dilation(core, iterations=size) & unseen
    parts, count = ndimage.label(wide)
    area = np.bincount(parts.ravel(), minlength=count + 1) * cell**2
    area[0] = 0
    return (area > MAX_GAP)[parts]


def _joined(filled, heights, labels, cell):
    """Plan cells and height of each ceiling, after joining parts of equal height that touch."""
    leader = {number: number for number in heights}

    def of(number):
        while leader[number] != number:
            number = leader[number]
        return number

    shared = Counter()
    for one, other in ((np.s_[1:], np.s_[:-1]), (np.s_[:, 1:], np.s_[:, :-1])):
        a, b = filled[one], filled[other]
        touch = (a != b) & (a > 0) & (b > 0)
        same_room = (labels[one] == labels[other])[touch]
        for low, high, inside in zip(np.minimum(a, b)[touch], np.maximum(a, b)[touch], same_room):
            shared[int(low), int(high)] += DOORWAY if inside else cell
    for (a, b), length in sorted(shared.items()):
        if length >= DOORWAY and abs(heights[a] - heights[b]) < SAME / 2:
            leader[of(a)] = of(b)
    size = np.bincount(filled.ravel(), minlength=max(heights, default=0) + 1)
    for number in heights:
        members = [other for other in heights if of(other) == number]
        if members and size[members].sum():
            z = np.average([heights[m] for m in members], weights=size[members])
            yield np.isin(filled, members), float(z)


def _regions(height, points, at, cell):
    """Split a room by ceiling height. Returns (part numbers on plan, {number: height})."""
    parts, heights, number = np.zeros(height.shape, int), {}, 0
    left = ~np.isnan(height)
    while left.sum() * cell**2 >= MIN_AREA:
        values, count = np.unique(np.round(height[left] / 0.02).astype(int), return_counts=True)
        same = left & (np.abs(height - values[count.argmax()] * 0.02) < SAME)
        left &= ~same
        same = ndimage.binary_opening(same, np.ones((3, 3)), iterations=max(1, int(0.1 / cell)))
        labels, n = ndimage.label(same)
        for k in range(1, n + 1):
            part = labels == k
            inside = points[part[at[:, 0], at[:, 1]]]
            if part.sum() * cell**2 < MIN_AREA or len(inside) < 20:
                continue
            middle = inside.mean(axis=0)
            off = inside - middle
            if np.hypot(*np.linalg.lstsq(off[:, :2], off[:, 2], rcond=None)[0]) > MAX_SLOPE:
                parts[part] = SLOPED
                continue
            number += 1
            parts[part] = number
            heights[number] = float(np.median(inside[:, 2]))
    return parts, heights


def _is_roof(centres, z, roofs):
    """True where a roof was already found at this height."""
    for roof in roofs:
        under = roof.covers(centres)
        if under.mean() > 0.5 and abs(np.median(roof.underside(centres[under])) - z) < 0.15:
            return True
    return False


def _outlines(centres, grid, region, turn, faces):
    """Outlines of one ceiling, straightened onto the wall faces: [[outer, hole, ...], ...]."""
    # Work square to the building, so that straight edges stay straight in the raster.
    cells = centres @ turn.T
    square = Grid(cells.min(axis=0), cells.max(axis=0), grid.cell, margin=0.3)
    places = np.stack(np.indices(square.shape), axis=-1).reshape(-1, 2)
    places = (square.origin + (places + 0.5) * square.cell) @ turn
    mask = grid.sample(region, places)
    mask = ndimage.binary_closing(mask.reshape(square.shape), np.ones((3, 3)), iterations=2)
    mask = ndimage.binary_opening(mask, np.ones((3, 3)), iterations=2)
    labels, count = ndimage.label(mask)
    result = []
    for k in range(1, count + 1):
        loops = []
        for loop in trace_loops(labels == k):
            loop = simplify_loop(loop * square.cell + square.origin, 0.08)
            if len(loop) >= 3:
                loop = square_up(loop, 0.0, faces)
                loops.append((polygon_area(loop), loop @ turn))
        loops.sort(key=lambda item: -item[0])
        if loops and loops[0][0] >= MIN_AREA:
            result.append([loops[0][1]] + [loop for area, loop in loops[1:] if area < -0.25])
    return result


def _with_open_areas(rooms, labels, walls):
    """Adds the places without walls all round that have both a floor and a ceiling."""
    area = ~np.isnan(rooms.floor) & ~np.isnan(rooms.ceiling) & (labels == 0)
    # Furniture hides parts of the floor.
    size = int(0.5 / rooms.grid.cell)
    area = ndimage.binary_closing(np.pad(area, size), iterations=size)[size:-size, size:-size]
    area &= (labels == 0) & ~wall_cells(walls, rooms.grid)
    area = ndimage.binary_opening(area, iterations=int(0.2 / rooms.grid.cell))
    parts, _ = ndimage.label(area)
    return np.where(parts > 0, parts + labels.max(), labels)


def ceilings_of_all(points, storeys, walls_of, mains, maps, labels, enclosed, roofs, axis):
    """Ceilings of every storey, in the same order.

    enclosed: for each main storey, True if its rooms are closed off well enough for a
    place outside them to be outdoors, such as a verandah.
    """
    result = []
    for k, storey in enumerate(storeys):
        near = [
            j
            for j, other in enumerate(storeys)
            if j != k and abs(other.floor.z - storey.floor.z) < SPLIT_LEVEL
        ]
        i = min(range(len(mains)), key=lambda i: abs(mains[i].floor.z - storey.floor.z))
        others = np.zeros(labels[i].shape, bool)
        if storey.room is None:
            for j in near:
                if storeys[j].room is not None:
                    others |= storeys[j].room
        walls = walls_of[k] + [wall for j in near for wall in walls_of[j]]
        places = labels[i] if enclosed[i] else _with_open_areas(maps[i], labels[i], walls)
        result.append(find_ceilings(points, storey, maps[i], places, others, walls, roofs, axis))
    return result

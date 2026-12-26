"""Finds free-standing columns: narrow things that run from the floor to what is overhead."""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .geometry import Grid

CELL = 0.05
LAYER = 0.10
SMALLEST, LARGEST = 0.08, 1.0  # width of a column
SLENDER = 0.25
CLEAR = 0.15  # open space all round it
ALONE = 1.2  # benches and tables beside it are lower
MIN_LAYERS = 0.75  # share of the height that must show it


@dataclass
class Column:
    centre: np.ndarray
    width: float  # across the building's main axis, or the diameter
    depth: float
    angle: float  # direction of `width`, in radians
    round: bool
    height: float
    confidence: float


def find_columns(points, storey, rooms, axis):
    """Columns of one storey, turned to the building axis given in radians."""
    floor = storey.floor.z if storey.ceiling_found else storey.elevation
    top = storey.ceiling_z
    band = points[(points[:, 2] > floor + 0.1) & (points[:, 2] < top + 0.1)]
    band = band[rooms.grid.sample(ndimage.binary_dilation(rooms.covered, iterations=4), band[:, :2])]
    if len(band) < 100:
        return []
    grid = Grid(band[:, :2].min(axis=0), band[:, :2].max(axis=0), CELL, 0.5)
    ij = grid.index(band[:, :2])
    cell = ij[:, 0] * grid.shape[1] + ij[:, 1]
    layer = np.floor((band[:, 2] - floor) / LAYER).astype(int)
    # Look above benches and tables, and below the lowest ceiling.
    alone = (layer >= ALONE / LAYER) & (layer <= 20)
    count = np.unique(cell[alone] * 32 + layer[alone]) // 32
    layers = np.bincount(count, minlength=grid.shape[0] * grid.shape[1]).reshape(grid.shape)
    # Points on one face can fall into two neighbouring cells.
    tall = (layers >= 2) & (ndimage.uniform_filter(layers.astype(float), 3) * 9 >= 7)
    labels, number = ndimage.label(ndimage.binary_dilation(tall, np.ones((3, 3))))
    found = []
    for k, box in enumerate(ndimage.find_objects(labels), 1):
        size = [(s.stop - s.start) * CELL for s in box]
        if max(size) > LARGEST * 1.5 + 0.1:
            continue
        near = band[
            (np.abs(band[:, 0] - grid.origin[0] - (box[0].start + box[0].stop) / 2 * CELL) < 1.0)
            & (np.abs(band[:, 1] - grid.origin[1] - (box[1].start + box[1].stop) / 2 * CELL) < 1.0)
        ]
        column = _column(near, labels[box] == k, box, grid, axis, floor, top)
        if column is not None:
            found.append(column)
    return found


def _turn(angle):
    return np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])


def _extent(xy, angle):
    return np.percentile(xy @ _turn(angle), [2, 98], axis=0)


def _column(near, mask, box, grid, axis, floor, top):
    at = grid.index(near[:, :2]) - [box[0].start, box[1].start]
    here = ((at >= 0) & (at < mask.shape)).all(axis=1)
    here[here] = mask[at[here, 0], at[here, 1]]
    own = near[here]
    if len(own) < 60:
        return None
    middle = (own[:, 2] > floor + ALONE) & (own[:, 2] < own[:, 2].max() - 0.15)
    if middle.sum() < 30:
        return None
    # Turn it off the building's axis only if that fits clearly better.
    xy = own[middle, :2]
    angles = axis + np.radians(np.arange(-42, 45, 3))
    areas = [np.prod(np.diff(_extent(xy, a), axis=0)) for a in angles]
    angle = angles[int(np.argmin(areas))]
    if min(areas) > 0.85 * np.prod(np.diff(_extent(xy, axis), axis=0)):
        angle = axis
    turn = _turn(angle)
    low, high = _extent(xy, angle)
    size = high - low
    if size.min() < SMALLEST or size.max() > LARGEST or size.max() > 3 * size.min():
        return None
    centre = (low + high) / 2
    offset = near[:, :2] @ turn - centre
    reach = np.abs(offset) - size / 2
    outside = reach.max(axis=1)
    ring = (outside > 0.05) & (outside < 0.05 + CLEAR)
    inside = outside < 0.05

    layers = np.unique(np.floor((near[inside, 2] - floor) / LAYER))
    head = near[inside, 2].max()
    # It holds something up: the ceiling, a beam or a roof all round its head.
    above = ring & (near[:, 2] > head - 0.15)
    sides = [offset[above, 0] > 0, offset[above, 0] < 0, offset[above, 1] > 0, offset[above, 1] < 0]
    height = head - floor
    if height < 2.0 or min(s.sum() for s in sides) < 2:
        return None
    seen = len(layers) / (height / LAYER)
    # Open space around it, or it is part of a wall, a cupboard or a curtain.
    body = ring & (near[:, 2] > floor + ALONE) & (near[:, 2] < head - 0.25)
    core = inside & (near[:, 2] > floor + ALONE) & (near[:, 2] < head - 0.25)
    if seen < MIN_LAYERS or body.sum() > 0.05 * core.sum():
        return None

    # Which outline the points follow: the sides of a box, or a circle.
    x, y = np.abs(offset[core]).T
    square = np.median(np.minimum(np.abs(x - size[0] / 2), np.abs(y - size[1] / 2)))
    circle = np.median(np.abs(np.hypot(x, y) - size.mean() / 2))
    is_round = size.max() < 1.15 * size.min() and circle < 0.7 * square
    if (circle if is_round else square) > (0.025 if is_round else 0.04):
        return None
    # How many of the sides were seen.
    faces = sum(
        (np.abs(offset[core, a] - s * size[a] / 2) < 0.03).sum() > 0.08 * core.sum()
        for a in (0, 1)
        for s in (-1, 1)
    )
    if faces < 3:
        return None
    if size.max() < SLENDER:
        # The flue of a stove is wider at its foot. A post is not.
        foot = ring & (near[:, 2] > floor + 0.2) & (near[:, 2] < floor + ALONE)
        if foot.sum() > 0.3 * (inside & (near[:, 2] < floor + ALONE)).sum():
            return None
    return Column(
        turn @ centre,
        float(size[0]),
        float(size[1]),
        float(angle),
        bool(is_round),
        float(min(head, top) - floor),
        round(float(min(1.0, seen) * (0.4 + 0.15 * faces)), 2),
    )

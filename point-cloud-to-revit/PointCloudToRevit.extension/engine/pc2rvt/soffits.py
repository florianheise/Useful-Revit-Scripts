"""Finds soffits: flat faces seen from below outside the rooms, under eaves, balconies and overhangs.

They are ceilings in Revit, marked as soffits. The underside of a carport or verandah
roof is not one, because it belongs to a roof that is found by itself.
"""

import numpy as np
from scipy import ndimage

from .ceilings import Ceiling
from .curves import distinct, traced_arcs
from .geometry import Grid, inside, polygon_area, trace_loops
from .tidy import choose_lines, paint, rough_sides, settle, tidy, without_arcs
from .walls import wall_arcs

CELL = 0.05
HEADROOM = 1.9  # lowest height over the floor or ground
ABOVE = 1.0  # how far over the storey's ceiling a soffit may lie
FLAT = 0.02  # spread of the points in one place
SAME = 0.05  # heights this close are one soffit
LARGEST_SLOPE = 0.03
MIN_AREA = 0.6
MIN_WIDTH = 0.20
NEAR = 0.45  # it starts within this distance of a wall or a room
PRICE = 0.07  # square metres that one metre of edge is worth, little because soffits are narrow
NARROW = 1.3  # a flat strip up to this wide beside a wall is a soffit rather than a roof


def find_soffits(points, storey, rooms_mask, plan, walls, below, axis):
    """Soffits around one storey, as a list of Ceiling.

    rooms_mask: plan cells of its rooms, on the grid plan.
    walls: walls of this storey and of those beside it.
    below: height above which a soffit belongs to this storey and not to the one under it.
    """
    low, high = max(storey.floor.z + HEADROOM, below), storey.ceiling_z + ABOVE
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])
    band = points[(points[:, 2] > low) & (points[:, 2] < high)]
    if len(band) < 200 or not (walls or rooms_mask.any()):
        return []
    # Cut out the rooms, and the walls with what is fixed to them.
    band = band[~plan.sample(rooms_mask, band[:, :2])]
    for wall in walls:
        along, across = wall.local(band[:, :2])
        band = band[(np.abs(across) > wall.thickness / 2 + 0.03) | (along < 0) | (along > wall.length)]
    if len(band) < 200:
        return []
    flat = np.column_stack([band[:, :2] @ turn.T, band[:, 2]])
    grid = Grid(flat[:, :2].min(axis=0), flat[:, :2].max(axis=0), CELL)

    height = _level_places(flat, grid)
    house = _house(grid, turn, plan, rooms_mask, walls)
    beside = ndimage.distance_transform_edt(~house) * CELL
    under = points[points[:, 2] < low - 0.3]
    ground = ndimage.binary_dilation(grid.mask(_within(under[:, :2] @ turn.T, grid)), iterations=4)
    found = []
    left = ~np.isnan(height)
    while left.sum() * CELL**2 >= MIN_AREA:
        values, count = np.unique(np.round(height[left] / 0.01).astype(int), return_counts=True)
        count = np.convolve(count, np.ones(3), "same") if len(count) > 2 else count
        z = values[int(count.argmax())] * 0.01
        same = left & (np.abs(height - z) < SAME)
        left &= ~same
        # It runs from the wall to the eaves, and the scan often misses the strip beside the wall.
        near = _closed(same, 5)
        filled = _closed(near | house, 8) & ~house
        filled &= near | ((ndimage.distance_transform_edt(~near) <= 14) & (beside <= 14 * CELL))
        # Leave out strips that are too narrow.
        filled = ~_closed(~filled, int(MIN_WIDTH / 2 / CELL)) if filled.any() else filled
        parts, _ = ndimage.label(filled)
        for k, box in enumerate(ndimage.find_objects(parts), 1):
            part = np.zeros(grid.shape, bool)
            part[box] = parts[box] == k
            if part.sum() * CELL**2 < MIN_AREA or beside[part].min() > NEAR:
                continue
            # The scanner looked up at it, so it saw the ground there as well.
            if ground[part].mean() < 0.4 or (same & part).sum() < max(0.45 * (near & part).sum(), 0.2 * part.sum()):
                continue
            on = grid.sample(part & same, flat[:, :2]) & (np.abs(flat[:, 2] - z) < SAME)
            spots = flat[on]
            off = spots - spots.mean(axis=0)
            if len(spots) < 50 or np.hypot(*np.linalg.lstsq(off[:, :2], off[:, 2], rcond=None)[0]) > LARGEST_SLOPE:
                continue
            found.append((part, float(np.median(spots[:, 2])), (same & part).sum() / part.sum()))
    if not found:
        return []
    return _shapes(found, grid, walls, turn, house)


def soffits_of_all(points, storeys, walls_of, floors_of, ceilings_of, groups, axis, plan):
    """Soffits of every storey, in the same order. They go to the first storey of each group."""
    result = [[] for _ in storeys]
    order = sorted(groups, key=lambda g: storeys[g[0]].floor.z)
    top = -np.inf
    for group in order:
        k = next((k for k in group if storeys[k].room is None), group[0])
        shapes = [[area] for j in group for area in floors_of[j]]
        shapes += [[ceiling.loops] for j in group for ceiling in ceilings_of[j]]
        if not shapes:
            continue
        mask = paint(shapes, plan) > 0
        walls = [w for j in group for w in walls_of[j] if w.confidence >= 0.4]
        result[k] = find_soffits(points, storeys[k], mask, plan, walls, top, axis)
        top = storeys[k].ceiling_z + ABOVE
    return result


def _within(xy, grid):
    high = grid.origin + np.array(grid.shape) * grid.cell
    return xy[((xy > grid.origin) & (xy < high)).all(axis=1)]


def _closed(mask, reach):
    """Closing with a disc, which keeps round shapes round."""
    padded = np.pad(mask, reach + 1, mode="edge" if mask.mean() > 0.5 else "constant")
    grown = ndimage.distance_transform_edt(~padded) <= reach
    return (ndimage.distance_transform_edt(grown) > reach)[reach + 1 : -reach - 1, reach + 1 : -reach - 1]


def _level_places(points, grid):
    """Height of the lowest level surface over each plan cell, NaN where there is none."""
    ij = grid.index(points[:, :2])
    cell = ij[:, 0] * grid.shape[1] + ij[:, 1]
    order = np.lexsort((points[:, 2], cell))
    cell, z = cell[order], points[order, 2]
    first = np.concatenate([[True], cell[1:] != cell[:-1]])
    lowest = np.maximum.accumulate(np.where(first, np.arange(len(z)), 0))
    layer = z - z[lowest] < 2.5 * FLAT
    # A wall or a leaf goes on upwards from its lowest point. A soffit has nothing just above it.
    size = int(np.prod(grid.shape))
    count = np.bincount(cell[layer], minlength=size)
    more = np.bincount(cell[~layer & (z - z[lowest] < 0.12)], minlength=size)
    total = np.bincount(cell[layer], weights=z[layer], minlength=size)
    height = np.full(size, np.nan)
    good = (count > 0) & (more == 0)
    height[good] = total[good] / count[good]
    height = height.reshape(grid.shape)
    # Most of its neighbours lie at the same height.
    known, padded = np.zeros(grid.shape), np.pad(height, 2, constant_values=np.nan)
    level = np.zeros(grid.shape)
    for i in range(5):
        for j in range(5):
            if (i, j) != (2, 2):
                other = padded[i : i + grid.shape[0], j : j + grid.shape[1]]
                known += ~np.isnan(other)
                level += np.abs(other - height) < FLAT
    return np.where((level >= 5) & (level > 0.6 * known), height, np.nan)


def _house(grid, turn, plan, rooms_mask, walls):
    """Raster of the rooms and walls."""
    places = grid.origin + (np.stack(np.indices(grid.shape), axis=-1).reshape(-1, 2) + 0.5) * CELL
    places = places @ turn
    house = plan.sample(rooms_mask, places)
    for wall in walls:
        along, across = wall.local(places)
        house |= (np.abs(across) <= wall.thickness / 2) & (along >= 0) & (along <= wall.length)
    return house.reshape(grid.shape)


def _shapes(found, grid, walls, turn, house):
    """Straight and curved outlines for the scanned areas."""
    labels = np.zeros(grid.shape, int)
    for number, (part, _, _) in enumerate(found, 1):
        labels[part & (labels == 0)] = number
    turned = [w.turned(turn) for w in walls]
    faces = [
        (w.at(0.0, side * w.thickness), w.at(w.length, side * w.thickness))
        for w in turned if not w.arc for side in (-0.5, 0.5)
    ]
    arcs, rough = wall_arcs(turned), []
    # Eaves around a curved wall keep the same distance from it.
    places = grid.origin + (np.argwhere(labels > 0) + 0.5) * CELL
    for wall in (w for w in turned if w.arc):
        along, across = wall.local(places)
        near = (along > 0) & (along < wall.length) & (np.abs(across) < 2.0)
        for side in (-1, 1):
            out = side * across[near & (side * across > 0)]
            columns = (along[near & (side * across > 0)] / 0.1).astype(int)
            if len(out) < 50:
                continue
            furthest = np.zeros(columns.max() + 1)
            np.maximum.at(furthest, columns, out)
            furthest = furthest[furthest > 0]
            if len(furthest) * 0.1 > 0.5 * wall.length and np.ptp(np.percentile(furthest, (20, 80))) < 0.12:
                arc = wall.arc.beside(side * (float(np.median(furthest)) + CELL / 2 - CELL / 4))
                arcs += [arc] if arc else []
    traced = [
        loop * CELL + grid.origin
        for number in range(1, len(found) + 1)
        for loop in trace_loops(labels == number)
        if len(loop) >= 8
    ]
    # The edge of a soffit is scanned from below at a flat angle, so it comes out rough.
    for loop in traced:
        arcs = distinct(arcs + traced_arcs(loop, noise=0.06, shortest=1.5), 0.15)
    # The line of the eaves goes on past walls and corners that part the soffits under it.
    for loop in trace_loops(_closed(house | (labels > 0), 6)):
        if len(loop) >= 40:
            arcs = distinct(arcs + traced_arcs(loop * CELL + grid.origin, noise=0.04, shortest=1.5), 0.25)
    for loop in traced:
        rough += without_arcs(rough_sides(loop, 0.15), arcs)
    near = [(a, b) for a, b in faces if _useful(a, b, labels, grid)]
    lines = choose_lines(rough, 0.12, choose_lines(near, 0.03, most=60), 0.12, most=100)
    tidied = tidy(labels, grid, lines, PRICE, smallest=MIN_AREA, arcs=arcs)
    tidied = settle(tidied, [near, rough], 0.12, arcs)
    result = []
    for areas, (_, z, seen) in zip(tidied, found):
        for area in areas:
            holes = [hole for hole in area[1:] if abs(polygon_area(hole)) > 0.1]
            result.append(Ceiling([loop @ turn for loop in area[:1] + holes], z, round(float(seen), 2), True))
    return result


def _useful(a, b, labels, grid):
    """True if there is a soffit along the line."""
    spots = np.linspace(a, b, 40)
    near = ndimage.binary_dilation(labels > 0, iterations=3)
    return grid.sample(near, spots).mean() > 0.1


def without_soffits(roofs, soffits_of):
    """The roofs without narrow flat strips along a wall that were found as soffits too."""
    kept = []
    for roof in roofs:
        if roof.scanned_face == "underside" and roof.plane.slope < LARGEST_SLOPE and _width(roof.outline) < NARROW:
            middle = roof.outline.mean(axis=0)
            if any(
                abs(soffit.z - roof.plane.z(middle)) < 0.08 and _shared(roof.outline, soffit.loops) > 0.5
                for soffits in soffits_of for soffit in soffits
            ):
                continue
        kept.append(roof)
    return kept


def roof_there(soffit, roofs):
    """True if a flat roof seen from below is the same thing as this soffit."""
    for roof in roofs:
        if roof.scanned_face == "underside":
            middle = soffit.loops[0].mean(axis=0)
            if abs(roof.plane.z(middle) - soffit.z) < 0.08 and _shared(soffit.loops[0], [roof.outline]) > 0.5:
                return True
    return False


def _spots(loop):
    x, y = np.meshgrid(*(np.arange(loop[:, k].min(), loop[:, k].max(), 0.1) + 0.05 for k in (0, 1)))
    xy = np.column_stack([x.ravel(), y.ravel()])
    return xy[inside(loop, xy)]


def _shared(loop, loops):
    """Share of an outline that lies in another one, which may have holes."""
    xy = _spots(np.asarray(loop))
    if not len(xy):
        return 0.0
    covered = inside(loops[0], xy)
    for hole in loops[1:]:
        covered &= ~inside(hole, xy)
    return float(covered.mean())


def _width(loop):
    """Width of the widest place in an outline."""
    grid = Grid(loop.min(axis=0), loop.max(axis=0), 0.05, 0.1)
    places = grid.origin + (np.stack(np.indices(grid.shape), axis=-1).reshape(-1, 2) + 0.5) * 0.05
    return 2 * float(ndimage.distance_transform_edt(inside(loop, places).reshape(grid.shape)).max()) * 0.05

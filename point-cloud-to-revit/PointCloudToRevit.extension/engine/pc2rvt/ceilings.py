"""Finds the flat ceilings of each room, one outline for every height."""

from collections import Counter
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .curves import distinct, on_arc, traced_arcs
from .geometry import Grid, is_simple, polygon_area, simplify_loop, square_up, trace_loops
from .levels import SPLIT_LEVEL
from .rooms import wall_cells
from .tidy import choose_lines, paint, raster_of, settle, sides, tidy, without_arcs
from .walls import straight_pieces, wall_arcs

SAME = 0.06  # heights this close are one ceiling
MAX_SLOPE = 0.03  # anything steeper is a raked ceiling, which counts as a roof
MIN_AREA = 1.0
MIN_SEEN = 0.25  # share of a ceiling that the scan must show
MAX_GAP = 0.5  # a larger area without a ceiling is a void, such as over a stair
DOORWAY = 1.3  # rooms that meet over no more than this have a wall between them
SLOPED = -1
LEVEL_WITH = 0.03  # ceilings of one storey this close in height were built level with each other
BUILT_UP = 0.25  # thicker roofs are framed, with a ceiling below
VOID = 1.5  # smaller openings are lights, hatches or gaps in the scan
PRICE = 0.25  # square metres that one metre of edge is worth


@dataclass
class Ceiling:
    loops: list  # the outline, then any holes
    z: float
    seen: float
    soffit: bool = False  # outside the rooms, see soffits.py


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
    arcs = [arc.turned(turn) for arc in wall_arcs(walls)]
    for wall in (w for w in walls if not w.arc):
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
            for loops in _outlines(centres, grid, region, turn, faces, arcs):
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
        if roof.scanned_face == "top" and not (roof.thickness and roof.thickness < BUILT_UP):
            continue  # its lower face was not seen, or a roof this thick has a ceiling of its own
        under = roof.covers(centres)
        if under.mean() > 0.5 and abs(np.median(roof.underside(centres[under])) - z) < 0.15:
            return True
    return False


def _outlines(centres, grid, region, turn, faces, arcs):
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
            loop = loop * square.cell + square.origin
            bent = distinct(arcs + traced_arcs(loop))
            loop = simplify_loop(loop, 0.08, bent)
            if len(loop) >= 3:
                loop = square_up(loop, 0.0, faces, arcs=bent)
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


def tidy_ceilings(ceilings_of, walls_of, floors_of, storeys, groups, axis, plan):
    """Give ceilings the shapes they are built in.

    They run straight from wall to wall, change height along straight lines, and lie level
    with each other where the scan shows a difference of a few centimetres at most. Under
    the floor of the next storey there is always a ceiling, and so there is over places
    the scanner did not see at all, such as cupboards. Where it saw the floor but no
    ceiling is a void. Narrow strips join the ceiling beside them.

    plan: the grid of the storeys' floor masks.
    """
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])
    result = [list(ceilings) for ceilings in ceilings_of]
    for group in groups:
        owners = [(k, ceiling) for k in group for ceiling in ceilings_of[k]]
        if not owners:
            continue
        heights = _level_heights([(ceiling.z, abs(polygon_area(ceiling.loops[0]))) for _, ceiling in owners])
        shapes = [[[loop @ turn.T for loop in ceiling.loops]] for _, ceiling in owners]
        curved = [w.turned(turn) for k in group for w in walls_of[k] if w.arc]
        straight = [
            (turn @ w.start, turn @ w.end, w.thickness) for k in group for w in walls_of[k] if not w.arc
        ]
        walls = straight + [(w.start, w.end, w.thickness) for w in straight_pieces(curved)]
        old, grid = raster_of(shapes, 0.05)
        labels = old.copy()

        # Work with ceilings that meet in the middle of the walls. That keeps edges on both sides in line.
        low = min(storeys[k].floor.z for k in group)
        higher = [k for other in groups if storeys[other[0]].floor.z > low + SPLIT_LEVEL for k in other]
        own = paint([[[loop @ turn.T for loop in area] for k in group for area in floors_of[k]]], grid) > 0
        room = paint([[[loop @ turn.T for loop in area] for k in higher for area in floors_of[k]]], grid) > 0
        # A ceiling of the next storey without its floor is over a room two storeys high.
        tall = paint([[[loop @ turn.T for loop in c.loops] for k in higher for c in ceilings_of[k]]], grid) > 0
        tall &= ~room
        gap, (i, j) = ndimage.distance_transform_edt(labels == 0, return_indices=True)
        gap = gap * grid.cell
        x, y = (grid.origin[n] + (np.arange(grid.shape[n]) + 0.5) * grid.cell for n in (0, 1))
        places = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1).reshape(-1, 2) @ turn
        scanned = np.zeros(plan.shape, bool)
        for k in group:
            scanned |= storeys[k].floor.mask
        scanned = plan.sample(ndimage.binary_dilation(scanned, iterations=2), places).reshape(grid.shape)
        inside_walls = np.zeros(grid.shape, bool)
        for a, b, thickness in walls:
            inside_walls |= _band(grid, a, b, thickness / 2 + 0.05)
        unseen = own & ~scanned & ~tall & ~inside_walls & (gap < 1.0) & (labels == 0)
        # Only what opens onto a room, not what lies behind a wall.
        parts, _ = ndimage.label(unseen)
        beside = np.unique(parts[ndimage.binary_dilation(labels > 0, iterations=2)])
        unseen &= np.isin(parts, beside[beside > 0])
        fill = (own & room & (gap < 3.0)) | unseen
        for a, b, thickness in walls:
            # From each side as far as the middle.
            fill |= _band(grid, a, b, thickness / 2 + 0.05) & (gap < thickness / 2 + 0.03)
        labels = np.where((labels == 0) & fill, labels[i, j], labels)
        # Close what is too small to be a void.
        holes, _ = ndimage.label(labels == 0)
        size = np.bincount(holes.ravel()) * grid.cell**2
        small = np.isin(holes, np.flatnonzero(size < VOID)) & (labels == 0) & own
        labels = np.where(small, labels[i, j], labels)

        centres = choose_lines([(a, b) for a, b, _ in straight], 0.12, most=50)
        rough = [side for areas in shapes for area in areas for loop in area for side in sides(loop)]
        # Edges that curve without a wall show in the raster.
        arcs = [w.arc for w in curved]
        faced = arcs + wall_arcs(curved)
        for number in range(1, len(owners) + 1):
            for loop in trace_loops(old == number):
                found = distinct(faced + traced_arcs(loop * grid.cell + grid.origin))[len(faced) :]
                arcs, faced = arcs + found, faced + found
        rough = without_arcs(rough, faced)
        lines = choose_lines(rough, 0.3, centres, 0.3, most=80)
        new = [[] for _ in group]
        tidied = tidy(labels, grid, lines, PRICE, smallest=MIN_AREA, arcs=arcs)
        tidied = settle(tidied, [[(a, b) for a, b, _ in straight], rough], 0.35, arcs)
        for number, areas in enumerate(tidied, 1):
            k, ceiling = owners[number - 1]
            for area in areas:
                loops = [_to_faces(loop, straight, curved) for loop in area]
                loops = [loops[0]] + [hole for hole in loops[1:] if abs(polygon_area(hole)) >= VOID]
                covered = paint([[loops]], grid) > 0
                if covered.sum() * grid.cell**2 < MIN_AREA:
                    continue
                seen = ceiling.seen * (covered & (old > 0)).sum() / covered.sum()
                new[group.index(k)].append(
                    Ceiling([loop @ turn for loop in loops], heights[number - 1], round(float(seen), 2))
                )
        for k, ceilings in zip(group, new):
            result[k] = ceilings
    return result


def _level_heights(found):
    """One height for all ceilings that lie almost level, weighted by their areas."""
    order = sorted(range(len(found)), key=lambda k: found[k][0])
    heights, together = [0.0] * len(found), []
    for k in order + [None]:
        if together and (k is None or found[k][0] - found[together[0]][0] > LEVEL_WITH):
            z = np.average([found[m][0] for m in together], weights=[found[m][1] for m in together])
            for m in together:
                heights[m] = float(z)
            together = []
        together.append(k)
    return heights


def _band(grid, a, b, reach):
    """Plan cells within reach of a line."""
    x, y = np.meshgrid(
        *(grid.origin[k] + (np.arange(grid.shape[k]) + 0.5) * grid.cell for k in (0, 1)), indexing="ij"
    )
    length = np.hypot(*(b - a))
    d = (b - a) / length
    t = (x - a[0]) * d[0] + (y - a[1]) * d[1]
    off = (y - a[1]) * d[0] - (x - a[0]) * d[1]
    return (t > -reach) & (t < length + reach) & (np.abs(off) < reach)


def _to_faces(loop, walls, curved=()):
    """Move the edges that lie in the middle of a wall to the face of the wall on their side."""
    lines, middles = [], [w.arc for w in curved]
    for a, b in sides(loop):
        length = np.hypot(*(b - a))
        along = (b - a) / length
        out = np.array([along[1], -along[0]])
        offset, best = out @ a, 0.25 * length
        arc = on_arc(a, b, middles, 0.02)
        if arc:
            lines.append((out, offset - curved[middles.index(arc)].thickness / 2, True))
            continue
        found = {}
        for p, q, thickness in walls:
            if abs((q - p) @ out) > 0.05 * np.hypot(*(q - p)):
                continue
            middle = (p + q) @ out / 2
            if abs(middle - out @ a) > thickness / 2 + 0.1:
                continue
            t = sorted((p @ along, q @ along))
            shared = min(t[1], b @ along) - max(t[0], a @ along)
            if shared > 0:
                face = round(float(middle - thickness / 2), 3)
                found[face] = found.get(face, 0) + shared
        for face, shared in found.items():
            if shared > best:
                offset, best = face, shared
        lines.append((out, offset, False))
    corners = []
    for k in range(len(loop)):
        (n, p, bent), (m, q, too) = lines[k - 1], lines[k]
        if (bent or too) and abs(n[0] * m[1] - n[1] * m[0]) < 0.35 and n @ m > 0:
            # Sides of an arc, or an arc that runs on into a straight side.
            corners.append(loop[k] + ((p - n @ loop[k]) * n + (q - m @ loop[k]) * m) / (1 + n @ m))
            continue
        if abs(n[0] * m[1] - n[1] * m[0]) < 0.05:
            return loop
        corners.append(np.linalg.solve(np.array([n, m]), [p, q]))
    corners = np.array(corners)
    if is_simple(corners) and polygon_area(corners) * polygon_area(loop) > 0:
        return corners
    return loop

"""Completes pitched roofs that were only partly scanned, the way roofs are built.

A house is covered. Where the scan shows some slopes of a pitched roof, the rest follows
from the building under it: eaves run level, a fixed distance outside the walls, each
eaves carries one slope, all slopes have about the same pitch, and they meet in ridges,
hips and valleys. An end is a gable if the scan shows the main slopes running up to it.
"""

import numpy as np
from scipy import ndimage

from .geometry import Grid, inside, is_simple, polygon_area
from .roofs import Plane, Roof
from .skeleton import slopes
from .tidy import choose_lines, cut_away, settle, sides, tidy

PITCHED = np.tan(np.radians(8))
OVERHANG = 0.5  # assumed where no eaves were scanned
MAX_OVERHANG = 1.2
CELL = 0.10
JOG = 0.8  # roofs run straight past smaller steps in the wall
PRICE = 0.6  # square metres that one metre of edge is worth
MAX_STEP = 2.5  # deeper steps in the walls are steps in the roof too
MAX_BAY = 4.0  # wider bays and recesses have a roof of their own shape
AGREE = 0.15  # metres between the scan and the framed roof
ENOUGH = 0.8  # share of the scanned slopes that must agree
CUT_OFF = 2.0  # what it costs to leave out a square metre of a scanned slope above the ridge
GUTTER = 1.0  # how far beyond the last scanned tiles a gutter is looked for
PORCH = 0.5  # the roof reaches this far past the walls, so only wider soffits make it larger


class _Eaves:
    """One side of the area to cover. n points outwards."""

    def __init__(self, a, b):
        self.a, self.b = a, b
        self.length = float(np.hypot(*(b - a)))
        self.along = (b - a) / self.length
        self.n = np.array([self.along[1], -self.along[0]])
        self.out = None  # overhang
        self.gable = False
        self.scanned = False

    def plane(self, pitch, eaves_z):
        """The slope that rises inwards from the eaves, as (a, b, c)."""
        edge = self.n @ self.a + self.out
        return np.array([*(-pitch * self.n), eaves_z + pitch * edge])


def _corner(p, q):
    """Where two sides (normal, offset) meet."""
    return np.linalg.solve(np.array([p[0], q[0]]), [p[1], q[1]])


def _faces(edges, higher):
    """(side, outline) of every slope, or None if they do not make a roof.

    higher: outlines of higher parts of the building, which stand in the way of the roof.
    """
    lines = [(e.n, e.n @ e.a + e.out) for e in edges]
    try:
        outline = np.array([_corner(lines[k - 1], lines[k]) for k in range(len(lines))])
    except np.linalg.LinAlgError:
        return None
    if not is_simple(outline) or polygon_area(outline) <= 0:
        return None
    # An eaves that ends up running backwards is a step narrower than the overhang.
    if any((b - a) @ e.along <= 0.05 for e, (a, b) in zip(edges, sides(outline))):
        return None
    parts = slopes(outline, [not e.gable for e in edges])
    if parts is None:
        return None
    faces = [(k, loop) for k, loop in enumerate(parts) if loop is not None]
    if not higher:
        return faces
    grid = Grid(outline.min(axis=0), outline.max(axis=0), CELL)
    x, y = (grid.origin[k] + (np.arange(grid.shape[k]) + 0.5) * CELL for k in (0, 1))
    xy = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1).reshape(-1, 2)
    clear = inside(outline, xy)
    for loop in higher:
        clear &= ~inside(loop, xy)
    # No strips of eaves along a wall that carries on upwards.
    clear = ndimage.binary_opening(
        clear.reshape(grid.shape), np.ones((3, 3)), iterations=int(0.4 / CELL)
    )
    # Cells at the edge of what is clear still belong to it.
    clear = ndimage.binary_dilation(clear)
    left = []
    for k, loop in faces:
        for piece in cut_away(loop, higher, lambda at: grid.sample(clear, at)):
            if polygon_area(piece) > 0.3:
                left.append((k, piece))
    return left


def _evidence(planes, outline):
    """The scanned slopes over an area."""
    found = []
    for plane in planes:
        xy = plane.points[:, :2]
        over = inside(outline, xy)
        for shift in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            over |= inside(outline, xy + np.array(shift) * 0.8)
        if over.mean() > 0.6:
            found.append(plane)
    return found


def _gutter(plane, points):
    """Height of a gutter in line with the slope but below where the scan of it ends, or None.

    The lowest tiles often lie out of line with the rest, or are covered with leaves, so the
    plane ends early. The edge of the gutter is then the next thing that lies in line with it.
    """
    down = -np.array([plane.a, plane.b]) / plane.slope
    along = np.array([-down[1], down[0]])
    own_t, own_v = plane.points[:, :2] @ down, plane.points[:, :2] @ along
    end = np.percentile(own_t, 99.5)
    # Only as wide as the slope is down there.
    bottom = own_v[own_t > end - 0.5]
    low, high = np.percentile(bottom, [2, 98])
    if high - low < 1.0:
        return None
    t, v = points[:, :2] @ down - end, points[:, :2] @ along
    here = (t > 0.1) & (t < GUTTER) & (v > low) & (v < high)
    t, v, off = t[here], v[here], points[here, 2] - plane.z(points[here, :2])
    step = 0.05
    shape = (int(np.ceil(GUTTER / step)), int(np.ceil((high - low) / 0.25)))

    def share(chosen):
        """Part of the width in which there is something, for each distance down the slope."""
        seen = np.zeros(shape, bool)
        seen[(t[chosen] / step).astype(int), ((v[chosen] - low) / 0.25).astype(int).clip(0, shape[1] - 1)] = True
        return seen.mean(axis=1)

    # What rises above the slope is a wall or another roof.
    edge = (share(np.abs(off) < 0.07) > 0.5) & (share((off > 0.15) & (off < 1.0)) < 0.3)
    if not edge.any():
        return None
    # The first such row. Further down, a lower roof or a fence can lie in line too.
    first = int(np.argmax(edge))
    last = first + int(np.argmin(np.append(edge[first:], False))) - 1
    return float(plane.z(down * (end + step * (last + 1)) + along * (low + high) / 2))


def frame(outline, planes, pitch=None, eaves_z=None, gables=False, higher=()):
    """The roof over one area, or None if the scan does not fit one.

    outline: the walls it stands on, anticlockwise, with the building along x and y.
    planes: the scanned slopes above it. Without any, pitch and eaves_z are needed.
    higher: outlines of the parts of the building that rise above this roof.
    gables: what to take for an end that the scan does not show.
    Returns (list of (plane, outline, share that was scanned), pitch, eaves_z, how well it fits).
    """
    edges = [_Eaves(a, b) for a, b in sides(outline)]
    weights = [len(p.points) for p in planes]
    if planes:
        pitch = _middle([p.slope for p in planes], weights)
    for e in edges:
        e.low = None
        for p in planes:
            down = -np.array([p.a, p.b]) / p.slope
            if down @ e.n < np.cos(np.radians(10)):
                continue
            t, off = (p.points[:, :2] - e.a) @ e.along, (p.points[:, :2] - e.a) @ e.n
            beside = (t > -1.5) & (t < e.length + 1.5)
            if beside.mean() < 0.3 or np.percentile(off[beside], 98) > MAX_OVERHANG + 0.2:
                continue
            if e.low is None or len(p.points) > e.low[3]:
                # Height at the wall, and how far down and out the scan goes.
                reach = float(np.percentile(off[beside], 99.5))
                at_wall = float(np.median(p.points[:, 2] + p.slope * off))
                e.low = (at_wall, reach, p.slope, len(p.points), p.gutter)
    known = [e for e in edges if e.low is not None]
    if planes and not known:
        return None
    if planes:
        # The eaves are where the scan of a slope ends, unless that is well inside the wall.
        outside = [e for e in known if e.low[1] > -0.3]
        gutters = [e for e in known if e.low[4] is not None]
        if gutters:
            eaves_z = _middle([e.low[4] for e in gutters], [e.low[3] for e in gutters])
        elif outside:
            # The lowest, so that every slope reaches it at or outside its wall.
            most = max(e.low[3] for e in outside)
            eaves_z = min(e.low[0] - e.low[2] * max(e.low[1], 0) for e in outside if e.low[3] > 0.2 * most)
        else:
            eaves_z = _middle([e.low[0] - e.low[2] * OVERHANG for e in known], [e.low[3] for e in known])
    usual = OVERHANG
    for e in edges:
        if e.low is not None:
            out = (e.low[0] - eaves_z) / pitch
            if -0.1 <= out <= MAX_OVERHANG:
                e.out, e.scanned = max(out, 0.0), True
    if any(e.scanned for e in edges):
        usual = _middle([e.out for e in edges if e.scanned], [e.length for e in edges if e.scanned])
    for e in edges:
        if e.out is None:
            e.out = usual

    points = np.vstack([p.points for p in planes]) if planes else np.zeros((0, 3))
    for k, e in enumerate(edges):
        if e.scanned:
            continue
        before, after = edges[k - 1], edges[(k + 1) % len(edges)]
        # Only an end between two parallel eaves can be a gable.
        if not (before.n @ e.along < -0.9 and after.n @ e.along > 0.9 ):
            continue
        if len(points):
            off = e.out - (points[:, :2] - e.a) @ e.n  # distance in from the edge
            t = (points[:, :2] - e.a) @ e.along
            above = points[:, 2] - (eaves_z + pitch * off)
            beyond = (above > 0.25) & (off > -0.3) & (t > -1) & (t < e.length + 1)
            if len(np.unique(np.floor(points[beyond, :2] / 0.25), axis=0)) / 16 > 1.0:
                e.gable = True
                reach = np.percentile((points[beyond, :2] - e.a) @ e.n, 99.5)
                if -0.1 < reach < MAX_OVERHANG:
                    e.out = float(max(reach, 0))
                continue
        if gables:
            e.gable = True

    faces = _faces(edges, higher)
    if not faces:
        return None
    result = []
    fits, missing = [], 0.0
    cells = np.unique(np.floor(points[:, :2] / 0.1), axis=0) if len(points) else np.zeros((0, 2))
    for k, loop in faces:
        a, b, c = edges[k].plane(pitch, eaves_z)
        plane = Plane(float(a), float(b), float(c), np.zeros((0, 3)))
        on = inside(loop, points[:, :2]) if len(points) else np.zeros(0, bool)
        good = np.abs(points[on, 2] - plane.z(points[on, :2])) < AGREE
        fits.append(good.sum())
        seen = np.unique(np.floor(points[on][good, :2] / 0.1), axis=0) if good.any() else cells[:0]
        if edges[k].scanned:
            missing += polygon_area(loop) - len(seen) * 0.01
        result.append((plane, loop, min(1.0, len(seen) * 0.01 / polygon_area(loop))))
    if len(points) and sum(fits) < ENOUGH * len(points):
        return None
    # A slope that was scanned ends where the scan of it ends, more or less.
    shown = len(cells) * 0.01
    agree = sum(fits) / max(len(points), 1)
    fit = agree * shown / max(shown + 0.5 * missing, 0.01) - 0.03 * len(edges)
    for p in planes:
        same = [
            float(plane.z(loop).max())
            for plane, loop, _ in result
            if plane.a * p.a + plane.b * p.b > 0.98 * plane.slope * p.slope
        ]
        # Where the scan goes on above the ridge, the ridge must be higher and further on.
        above = p.points[:, 2] > max(same, default=np.inf) + AGREE
        fit -= CUT_OFF * len(np.unique(np.floor(p.points[above, :2] / 0.1), axis=0)) * 0.01
    return result, pitch, eaves_z, fit


def _middle(values, weights):
    order = np.argsort(values)
    total = np.cumsum(np.asarray(weights, float)[order])
    return float(np.asarray(values)[order][int(np.searchsorted(total, total[-1] / 2))])



def _raster(loops, grid, xy):
    covered = np.zeros(len(xy), bool)
    for loop in loops:
        if polygon_area(loop) > 0:
            covered |= inside(loop, xy)
    return covered.reshape(grid.shape)


def _porches(soffits, storeys, turn, grid, xy, rooms):
    """Where the roof of the rooms goes on over porches and balconies, as far as a wall would."""
    # The soffit under a floor belongs to that floor and not to a roof.
    loops = [
        soffit.loops[0] @ turn.T
        for soffit in soffits
        if not any(-0.1 < storey.floor.z - soffit.z < 1.0 for storey in storeys)
    ]
    if not loops:
        return np.zeros(grid.shape, bool)
    # The outer part is the overhang that every wall has.
    whole = ndimage.binary_closing(rooms | _raster(loops, grid, xy), np.ones((3, 3)), iterations=int(0.4 / CELL))
    size = 2 * int(round(PORCH / CELL)) + 1
    return ndimage.binary_erosion(whole, np.ones((size, size))) & ~rooms


def complete(roofs, points, storeys, groups, floors_of, ceilings_of, axis, soffits_of=None):
    """Replace partly scanned pitched roofs by whole ones, and cover the rest of the building.

    groups lists the storeys that lie side by side. Roofs that do not fit the building
    under them stay as they were scanned. soffits_of lists the soffits of each storey.
    """
    pitched = []
    for roof in roofs:
        if roof.scanned_face == "top" and roof.plane.slope > PITCHED:
            if not any(roof.plane is other.plane for other in pitched):
                pitched.append(roof)
    if not pitched:
        return roofs
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])

    def turned(plane):
        a, b = turn @ [plane.a, plane.b]
        xy = plane.points[:, :2] @ turn.T
        return Plane(float(a), float(b), plane.c, np.column_stack([xy, plane.points[:, 2]]), _gutter(plane, points))

    planes = [turned(roof.plane) for roof in pitched]
    loops_of = [
        [area[0] @ turn.T for k in group for area in floors_of[k]]
        + [ceiling.loops[0] @ turn.T for k in group for ceiling in ceilings_of[k]]
        for group in groups
    ]
    every = [loop for loops in loops_of for loop in loops]
    if not every:
        return roofs
    every = np.vstack(every)
    grid = Grid(every.min(axis=0), every.max(axis=0), CELL, 2.0)
    x, y = (grid.origin[k] + (np.arange(grid.shape[k]) + 0.5) * CELL for k in (0, 1))
    xy = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1).reshape(-1, 2)
    flat = points[:, :2] @ turn.T
    framed, roofed, used, eaves, waiting = [], [], [], {}, []
    higher = []
    for group, loops in sorted(zip(groups, loops_of), key=lambda g: -storeys[g[0][0]].floor.z):
        covered = ndimage.binary_closing(_raster(loops, grid, xy), np.ones((3, 3)), iterations=int(0.4 / CELL))
        above = _raster(higher, grid, xy)
        rough = [side for loop in loops for side in sides(loop)]
        if soffits_of:
            covered |= _porches([s for k in group for s in soffits_of[k]], storeys, turn, grid, xy, covered)
        (areas,) = tidy(covered.astype(int), grid, choose_lines(rough, JOG), PRICE, smallest=8.0)
        outlines = [area[0] for area in settle([areas], rough, JOG)[0]]
        floor = min(storeys[k].floor.z for k in group)
        covered_by = []  # what stands above the lower roofs, up to where its own roof goes
        for outline in outlines:
            open_part = _raster([outline], grid, xy) & ~above
            open_part = ndimage.binary_opening(open_part, np.ones((3, 3)), iterations=int(0.4 / CELL))
            if open_part.sum() * CELL**2 < 8.0:
                covered_by.append(outline)
                continue
            free = [p for p in planes if not any(p is u for u in used)]
            found = [p for p in _evidence(free, outline) if np.median(p.points[:, 2]) > floor + 1.5]
            made, shape = _simplest(outline, found, higher) if found else (None, outline)
            if made:
                framed.append(made)
                roofed.append((shape, made[2]))
                used += found
                eaves[group[0]] = made[1:3]
                covered_by.append(shape)
                continue
            covered_by.append(outline)
            if not found:
                waiting.append((group, outline, list(higher)))
        higher += covered_by
    if not framed:
        return roofs
    usual = _middle([pitch for pitch, _ in eaves.values()], [1] * len(eaves))
    kept = [r for r in roofs if not any(r.plane is o.plane and any(p is u for u in used) for o, p in zip(pitched, planes))]
    for group, outline, above in waiting:
        pitch, height = eaves.get(group[0], (usual, None))
        if height is None:
            top = max(storeys[k].ceiling_z for k in group if storeys[k].ceiling_found) if any(
                storeys[k].ceiling_found for k in group
            ) else None
            if top is None:
                continue
            height = top + 0.2 - OVERHANG * pitch
        spot = np.array(np.meshgrid(*(np.arange(outline[:, k].min(), outline[:, k].max(), 0.3) for k in (0, 1))))
        spot = spot.reshape(2, -1).T
        spot = spot[inside(outline, spot)]
        for loop in above:
            spot = spot[~inside(loop, spot)]
        has_one = np.zeros(len(spot), bool)
        for roof in kept:
            has_one |= inside(roof.outline @ turn.T, spot)
        if has_one.mean() > 0.4:
            continue
        made = frame(outline, [], pitch, height, higher=above)
        if made:
            framed.append(made)
            roofed.append((outline, height))

    result = []
    for faces, _, eaves_z, _ in framed:
        if _open_to_the_sky(faces, points, flat):
            continue
        for plane, loop, _ in faces:
            # Count small scanned bits too, which were no evidence by themselves. Walls and
            # furniture that pass through the slope show above or below it as well.
            box = ((flat > loop.min(axis=0)) & (flat < loop.max(axis=0))).all(axis=1)
            box[box] = inside(loop, flat[box])
            off = np.abs(points[box, 2] - plane.z(flat[box]))
            place = np.floor(flat[box] / 0.1).astype(int)
            on, passing = ({tuple(c) for c in np.unique(place[near], axis=0)} for near in (off < 0.08, (off > 0.15) & (off < 0.5)))
            seen = min(1.0, len(on - passing) * 0.01 / polygon_area(loop))
            a, b = turn.T @ [plane.a, plane.b]
            whole = Plane(float(a), float(b), plane.c, plane.points)
            result.append(Roof(whole, loop @ turn, "top", None, seen, eaves_z))
    # A soffit or sloping ceiling right under a framed roof is not another roof.
    for roof in kept:
        spots = roof.plane.points
        under = np.zeros(len(spots), bool)
        for whole in result:
            over = inside(whole.outline, spots[:, :2])
            under |= over & (whole.plane.z(spots[:, :2]) > spots[:, 2] - AGREE)
        if under.mean() >= 0.7:
            continue
        # Neither does a verandah run on under it into the rooms.
        shape = roof.outline @ turn.T
        height = roof.plane.z(roof.outline).mean()
        rooms = [loop for loop, low in roofed if height < low + 0.3 and _touch(loop, shape)]
        if not rooms:
            result.append(roof)
            continue
        for piece in cut_away(shape, rooms, lambda at: np.ones(len(at), bool)):
            if polygon_area(piece) >= 3.0:
                result.append(Roof(roof.plane, piece @ turn, roof.scanned_face, roof.thickness, roof.seen))
    return result


def _touch(a, b):
    """True if the boxes around two outlines overlap."""
    return bool((a.min(axis=0) < b.max(axis=0)).all() and (b.min(axis=0) < a.max(axis=0)).all())


def _simplest(outline, planes, higher):
    """(roof, shape) that fit the scan best, over the outline with or without its steps.

    Roofs run straight past small steps in the walls, and the scan often shows where.
    """

    def judge(shape):
        found = [frame(shape, planes, gables=gables, higher=higher) for gables in (False, True)]
        found = [f for f in found if f]
        if not found:
            return None, -np.inf
        best = max(found, key=lambda f: f[3])
        # Rooms left without a roof are worse than a roof that covers a corner of the garden.
        spots = np.floor((np.vstack([outline, shape]).max(axis=0) - low) / 0.2).astype(int) + 1
        x, y = np.meshgrid(*(low[k] + (np.arange(spots[k]) + 0.5) * 0.2 for k in (0, 1)))
        xy = np.column_stack([x.ravel(), y.ravel()])
        old, new = inside(outline, xy), inside(shape, xy)
        change = (4 * (old & ~new).sum() + 2 * (new & ~old).sum()) / old.sum()
        return best, best[3] - change

    low = outline.min(axis=0) - 3
    shape = outline
    best, score = judge(shape)
    while True:
        trials = [judge(trial) + (trial,) for trial in _without_steps(shape)]
        trials = [t for t in trials if t[1] > score + 0.01]
        if not trials:
            return best, shape
        best, score, shape = max(trials, key=lambda t: t[1])


def _without_steps(outline):
    """The outline with each of its steps, bays and recesses taken out, one at a time."""
    n = len(outline)
    lines, lengths = [], []
    for a, b in sides(outline):
        lengths.append(np.hypot(*(b - a)))
        out = np.array([b[1] - a[1], a[0] - b[0]]) / lengths[-1]
        lines.append((out, out @ a))
    # A step is one side between two parallel ones, a bay is three.
    for span in (2, 4):
        for k in range(n):
            last = (k + span) % n
            between = [(k + 1 + i) % n for i in range(span - 1)]
            if n < span + 4 or lines[k][0] @ lines[last][0] < 0.99:
                continue
            if any(lengths[i] > MAX_STEP for i in between[::2]) or (span == 4 and lengths[between[1]] > MAX_BAY):
                continue
            for keep in (k, last):
                gone = set(between) | {k, last} - {keep}
                rest = [lines[i] for i in range(n) if i not in gone]
                try:
                    trial = np.array([_corner(rest[j - 1], rest[j]) for j in range(len(rest))])
                except np.linalg.LinAlgError:
                    continue
                trial = _plain(trial)
                if len(trial) >= 4 and is_simple(trial) and polygon_area(trial) > 0:
                    yield trial
    # A roof often runs on over a corner that is left out of the rooms, such as a porch.
    for k in range(n):
        after = (k + 1) % n
        if n < 6 or min(lengths[k], lengths[after]) > MAX_STEP or max(lengths[k], lengths[after]) > 2 * MAX_BAY:
            continue
        (p, _), (q, _) = lines[k], lines[after]
        if p[0] * q[1] - p[1] * q[0] > -0.9:
            continue  # not a square corner that points inwards
        a, b, c = outline[k], outline[after], outline[(k + 2) % n]
        trial = outline.copy()
        trial[after] = a + c - b
        trial = _plain(trial)
        if len(trial) >= 4 and is_simple(trial) and polygon_area(trial) > 0:
            yield trial


def _plain(loop):
    """The loop without sides of no length and corners that do not turn."""
    k = 0
    while k < len(loop) and len(loop) > 3:
        u, v = loop[k] - loop[k - 1], loop[(k + 1) % len(loop)] - loop[k]
        if np.hypot(*u) < 0.05 or abs(u[0] * v[1] - u[1] * v[0]) < 0.02 * np.hypot(*u) * np.hypot(*v):
            loop, k = np.delete(loop, k, axis=0), 0
        else:
            k += 1
    return loop


def _open_to_the_sky(faces, points, flat):
    """True if much was scanned above the roof, so that it cannot be there."""
    high, total = 0, 0.0
    for plane, loop, _ in faces:
        on = inside(loop, flat)
        above = on & (points[:, 2] > plane.z(flat) + 0.4)
        high += len(np.unique(np.floor(flat[above] / 0.25), axis=0)) / 16
        total += polygon_area(loop)
    return high > 0.3 * total

"""Finds fixed joinery along the face of a wall, and islands that stand free in a room.

Everything here works on points in the axes of one wall face: along the wall, out from its
face into the room, and above the floor. A cupboard is seen as a front, which is a rectangle
parallel to the wall. A bench has a level top above its front, and open shelves are level
boards of one length above each other. A table has a top too, but nothing below it.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

CELL = 0.05
NEAREST, DEEPEST = 0.18, 0.85  # distance of a front from the wall
HIGHEST = 2.75
SHORTEST = 0.30  # least width of a unit
SMALLEST_FRONT = 0.28  # least height of a front
BENCH = (0.55, 1.20)  # heights that a benchtop can have
KICK = 0.30  # a front that starts below this stands on the floor
LEVEL = 0.012  # half the height in which the points of a level board lie
OVERHEAD = 1.10  # wall units start above this
MOSTLY = 0.5  # share of a benchtop that must have a front below it
ISLAND = (0.80, BENCH[1])  # heights of an island. Tables are lower.
OVERHANG = 0.32  # a benchtop can reach this far past the fronts of an island
SHELF_GAP = 0.14
FLAT = 0.010  # typical distance of the points of a front from its plane, at most
LEAST = {"base": 0.45, "tall": 0.40, "overhead": 0.50, "shelves": 0.50}  # widths of units in a whole building


@dataclass
class Front:
    """A rectangle parallel to the wall. low and high are along the wall, bottom and top above the floor."""

    low: float
    high: float
    bottom: float
    top: float
    out: float
    fill: float

    @property
    def width(self):
        return self.high - self.low


@dataclass
class Board:
    """A level surface that starts near the wall."""

    low: float
    high: float
    z: float
    out: float  # its front edge
    fill: float

    @property
    def width(self):
        return self.high - self.low


@dataclass
class Unit:
    kind: str  # "base", "tall", "overhead", "shelves" or "island"
    low: float
    high: float
    bottom: float
    top: float
    depth: float
    confidence: float
    front: float  # how far the doors stand out from the wall
    shelves: list = field(default_factory=list)
    back: float = 0.0  # where it starts, which is the wall except for an island
    to_ceiling: bool = False

    @property
    def width(self):
        return self.high - self.low


def shared(a, b):
    """Length that two stretches have in common."""
    return max(0.0, min(a.high, b.high) - max(a.low, b.low))


def _runs(line, gap=0):
    """(first, end) of the stretches that are True, joined over gaps of up to this many cells."""
    edge = np.flatnonzero(np.diff(np.concatenate([[False], line, [False]]).astype(int)))
    runs = []
    for a, b in zip(edge[::2], edge[1::2]):
        if runs and a - runs[-1][1] <= gap:
            runs[-1] = (runs[-1][0], int(b))
        else:
            runs.append((int(a), int(b)))
    return runs


def find_fronts(p, length, ceiling, cell=CELL):
    """All rectangles parallel to the wall, at any distance at which there are enough points."""
    u, out, z = p.T
    chosen = (out > NEAREST) & (out < DEEPEST) & (z > 0.03) & (z < min(HIGHEST, ceiling - 0.03)) & (u > 0) & (u < length)
    u, out, z = u[chosen], out[chosen], z[chosen]
    if len(u) < 30:
        return []
    shape = int(np.ceil(length / cell)) + 1, int(np.ceil(HIGHEST / cell)) + 1
    count = np.convolve(np.bincount((out / 0.01).astype(int), minlength=90), np.ones(3), "same")
    fronts = []
    for k in np.argsort(-count, kind="stable"):
        at = (k + 0.5) * 0.01
        if count[k] < 15:
            break
        near = np.abs(out - at) < 0.03
        face = np.zeros(shape, bool)
        face[(u[near] / cell).astype(int), (z[near] / cell).astype(int)] = True
        full = np.pad(face, 2)
        full = ndimage.binary_opening(ndimage.binary_closing(full, np.ones((3, 3))), np.ones((3, 3)))[2:-2, 2:-2]
        for a, b, c, d in _rectangles(full, cell):
            fill = float(face[a:b, c:d].mean())
            on = near & (u >= a * cell) & (u < b * cell) & (z >= c * cell) & (z < d * cell)
            if fill < 0.5 or on.sum() < 20:
                continue
            front = Front(a * cell, b * cell, c * cell, d * cell, float(np.median(out[on])), fill)
            if not any(_same(front, other) for other in fronts):
                fronts.append(front)
    return fronts


def _same(a, b):
    """True if two fronts are mostly one, seen at two distances."""
    high = min(a.top, b.top) - max(a.bottom, b.bottom)
    common = shared(a, b) * max(high, 0.0)
    return abs(a.out - b.out) < 0.07 and common > 0.6 * min(a.width * (a.top - a.bottom), b.width * (b.top - b.bottom))


def _rectangles(face, cell):
    """(first column, end, first row, end) of the parts of a raster that keep their foot and their top."""
    least = int(round(SMALLEST_FRONT / cell))
    open_parts, done = [], []
    for i, column in enumerate(face):
        runs = [run for run in _runs(column, 1) if run[1] - run[0] >= least]
        for part in open_parts:
            c, d = np.median(part["rows"], axis=0)
            match = next((run for run in runs if abs(run[0] - c) <= 2 and abs(run[1] - d) <= 2), None)
            if match:
                part["rows"].append(match)
                part["end"] = i + 1
                runs.remove(match)
        done += [part for part in open_parts if i + 1 - part["end"] > 2]
        open_parts = [part for part in open_parts if i + 1 - part["end"] <= 2]
        open_parts += [{"first": i, "end": i + 1, "rows": [run]} for run in runs]
    found = []
    for part in done + open_parts:
        if (part["end"] - part["first"]) * cell >= SHORTEST - cell / 2:
            c, d = np.median(part["rows"], axis=0).round().astype(int)
            found.append((part["first"], part["end"], c, d))
    return found


def find_boards(p, length, ceiling, cell=CELL):
    """Level surfaces that start near the wall and reach at least 150 mm out from it."""
    u, out, z = p.T
    chosen = (out > 0.03) & (out < DEEPEST + 0.10) & (z > 0.06) & (z < min(HIGHEST, ceiling - 0.05)) & (u > 0) & (u < length)
    u, out, z = u[chosen], out[chosen], z[chosen]
    if len(u) < 30:
        return []
    shape = int(np.ceil(length / cell)) + 1, int(np.ceil((DEEPEST + 0.10) / cell)) + 1
    count = np.convolve(np.bincount((z / 0.01).astype(int), minlength=int(HIGHEST / 0.01) + 2), np.ones(3), "same")
    boards = []
    order = np.argsort(-count, kind="stable")
    used = np.zeros(len(count), bool)
    for k in order:
        if count[k] < 12:
            break
        if used[k]:
            continue
        level = (k + 0.5) * 0.01
        near = np.abs(z - level) < 2 * LEVEL
        top = np.zeros(shape, bool)
        top[(u[near] / cell).astype(int), (out[near] / cell).astype(int)] = True
        top = ndimage.binary_closing(np.pad(top, 2), np.ones((3, 3)))[2:-2, 2:-2]
        top = ndimage.binary_opening(np.pad(top, 2), np.ones((3, 3)))[2:-2, 2:-2]
        reach = np.where(top.any(axis=1), shape[1] - np.argmax(top[:, ::-1], axis=1), 0) * cell
        deep = top.sum(axis=1) * cell >= 0.15 - cell / 2
        # Past the usual depth it is another bench, which comes from the side.
        deep_enough = deep & (reach <= DEEPEST)
        for a, b in _runs(deep_enough, int(round(0.25 / cell))):
            if (b - a) * cell < SHORTEST - cell / 2:
                continue
            edge = float(np.median(reach[a:b][deep_enough[a:b]]))
            on = near & (u >= a * cell) & (u < b * cell) & (out < edge + cell)
            height = float(np.median(z[on]))
            fill = float(top[a:b, : int(round(edge / cell))].mean())
            if fill < 0.35 or (np.abs(z[on] - height) < LEVEL).mean() < 0.5:
                continue
            boards.append(Board(a * cell, b * cell, height, edge, fill))
            used[max(0, k - 4) : k + 5] = True
    return boards


def _solid(p, low, high, bottom, top, out, cell):
    """(share of a front behind which nothing shows, typical distance of its points from the plane).

    Doors hide what is behind them. Clothes, curtains and things on a shelf do not, and are not flat.
    The back itself does not count, as it can have been scanned from the next room.
    """
    u, away, z = p.T
    within = (u > low + 0.5 * cell) & (u < high - 0.5 * cell) & (z > bottom + cell) & (z < top - cell) & (away > 0.05)
    i, j = ((u[within] - low) / cell).astype(int), ((z[within] - bottom) / cell).astype(int)
    shape = int((high - low) / cell) + 2, int((top - bottom) / cell) + 2
    here, behind = np.zeros(shape, bool), np.zeros(shape, bool)
    d = away[within]
    here[i[np.abs(d - out) < 0.03], j[np.abs(d - out) < 0.03]] = True
    behind[i[d < out - 0.05], j[d < out - 0.05]] = True
    seen = here | behind
    if not seen.any():
        return 0.0, 1.0
    near = d[np.abs(d - out) < 0.03]
    spread = float(np.median(np.abs(near - np.median(near)))) if len(near) else 1.0
    return float((here & ~behind).sum() / seen.sum()), spread


def find_units(p, length, ceiling, cell=CELL, building=False):
    """The joinery along one wall face, as Units. length is that of the wall.

    In a whole building there is furniture as well, so there a unit must have a usual size.
    """
    boards = find_boards(p, length, ceiling, cell)
    units = []
    for f in find_fronts(p, length, ceiling, cell):
        height = f.top - f.bottom
        to_ceiling = f.top > ceiling - 0.12
        solid, spread = _solid(p, f.low, f.high, f.bottom, f.top, f.out, cell)
        if solid < 0.6 or spread > FLAT:
            continue
        sure = f.fill * solid
        if f.bottom <= KICK and BENCH[0] <= f.top + cell / 2 and f.top <= BENCH[1]:
            above = [
                b for b in boards
                if -0.08 < b.z - f.top < 0.12 and shared(f, b) > 0.5 * f.width and f.out - 0.08 < b.out < f.out + OVERHANG
            ]
            top = max(above, key=lambda b: shared(f, b), default=None)
            if top is None:
                units.append(Unit("base", f.low, f.high, 0.0, f.top, f.out, 0.4 * sure, f.out))
            else:
                units.append(
                    Unit("base", f.low, f.high, 0.0, top.z, max(top.out, f.out), 0.35 + 0.35 * sure + 0.3 * min(1.0, top.fill), f.out)
                )
        elif f.bottom <= KICK and f.top > BENCH[1]:
            units.append(
                Unit("tall", f.low, f.high, 0.0, f.top, f.out, (0.5 if to_ceiling else 0.95) * sure, f.out, to_ceiling=to_ceiling)
            )
        elif f.bottom >= OVERHEAD - cell and f.top > 1.6 and (height >= 0.38 or f.out >= 0.29):
            units.append(Unit("overhead", f.low, f.high, f.bottom, f.top, f.out, 0.6 * sure, f.out, to_ceiling=to_ceiling))
    units = _without_desks(units, boards)
    units += _benches(p, boards, units, cell)
    units = _joined(units)
    for unit in units:
        if unit.kind == "overhead":
            below = sum(shared(unit, o) for o in units if o.kind == "base")
            beside = any(o.kind == "tall" and -0.15 < max(o.low - unit.high, unit.low - o.high) < 0.15 for o in units)
            if below > 0.4 * unit.width or beside:
                unit.confidence *= 1.5
            elif unit.to_ceiling:
                unit.confidence *= 0.7  # more likely a bulkhead or a beam
    units += _shelves(boards, units)
    if building:
        units = [unit for unit in units if unit.width >= LEAST[unit.kind] and (unit.kind != "base" or unit.top >= 0.70)]
    units = one_each(units)
    for unit in units:
        unit.confidence = round(float(min(1.0, unit.confidence)), 2)
    return units


def _benches(p, boards, units, cell):
    """Tops with something below them that hides the wall: fronts that are hidden in part, or full shelves.

    The wall shows below a table, between its legs and the chairs.
    """
    u, out, z = p.T
    found = []
    for b in boards:
        if not (BENCH[0] + 0.1 <= b.z <= BENCH[1] + 0.2) or not (0.22 <= b.out <= DEEPEST) or b.width < 0.5:
            continue
        if sum(shared(b, unit) for unit in units if unit.kind in ("base", "tall")) > 0.4 * b.width:
            continue
        below = (z > 0.1) & (z < b.z - 0.06) & (u > b.low) & (u < b.high) & (out < b.out + 0.04) & (out > -0.06)
        shape = int(np.ceil(b.width / cell)) + 1, int(np.ceil((b.z - 0.06) / cell)) + 1
        i, j = ((u[below] - b.low) / cell).astype(int), (z[below] / cell).astype(int)
        nearest = np.full(shape, -1.0)
        np.maximum.at(nearest, (i, j), out[below])
        nearest = nearest[:-1, int(np.ceil(0.1 / cell)) : -1]
        if not nearest.size:
            continue
        hidden = float((nearest > 0.1).mean())
        if hidden < 0.6:
            continue
        fronts = nearest[nearest > b.out - 0.14]
        flat = len(fronts) / nearest.size
        spread = float(np.median(np.abs(fronts - np.median(fronts)))) if len(fronts) else 1.0
        if flat > 0.5 and spread < FLAT:
            front = float(np.median(fronts))
            found.append(Unit("base", b.low, b.high, 0.0, b.z, b.out, 0.3 + 0.4 * hidden * flat, front))
        else:
            # Open shelves with things on them. The boards that show tell their heights.
            inner = sorted(
                o.z for o in boards if o is not b and o.z < b.z - SHELF_GAP and shared(o, b) > 0.35 * b.width and o.out > 0.5 * b.out
            )
            shelves = []
            for level in inner:
                if not shelves or level - shelves[-1] >= SHELF_GAP:
                    shelves.append(level)
            kind = "shelves" if shelves else "base"
            found.append(Unit(kind, b.low, b.high, 0.0, b.z, b.out, (0.2 if shelves else 0.15) + 0.4 * hidden, b.out, shelves + [b.z] if shelves else []))
    return found


def _without_desks(units, boards):
    """Leave out drawers under a desk, whose top runs on over an open space."""
    kept = []
    for unit in units:
        if unit.kind == "base":
            top = next((b for b in boards if abs(b.z - unit.top) < 0.03 and shared(b, unit) > 0.5 * unit.width), None)
            if top is not None:
                below = sum(shared(top, o) for o in units if o.kind in ("base", "tall") and abs(o.depth - unit.depth) < 0.15)
                if below < MOSTLY * top.width:
                    continue
        kept.append(unit)
    return kept


def _joined(units):
    """Units of one height and depth that follow each other are one run."""
    units = sorted(units, key=lambda unit: unit.low)
    done = []
    for unit in units:
        for other in done:
            if (
                other.kind == unit.kind
                and abs(other.top - unit.top) < 0.04
                and abs(other.bottom - unit.bottom) < 0.06
                and abs(other.front - unit.front) < 0.04
                and -0.10 < unit.low - other.high < 0.12
            ):
                weight = other.width, unit.width
                other.confidence = float(np.average([other.confidence, unit.confidence], weights=weight))
                other.high = max(other.high, unit.high)
                break
        else:
            done.append(unit)
    return done


def _shelves(boards, units):
    """Sets of at least three boards above each other, without a front that hides them."""
    left = sorted((b for b in boards if 0.14 <= b.out <= 0.70), key=lambda b: b.z)
    found = []
    while left:
        first = left.pop(0)
        group = [first]
        for b in list(left):
            alike = shared(first, b) > 0.75 * max(first.width, b.width) and abs(b.out - first.out) <= 0.10
            if alike:
                left.remove(b)
                if b.z - group[-1].z >= SHELF_GAP:
                    group.append(b)
        gaps = np.diff([b.z for b in group])
        if len(group) < 3 or gaps.max() > 0.75:
            continue
        low, high = np.median([b.low for b in group]), np.median([b.high for b in group])
        unit = Unit(
            "shelves", float(low), float(high), 0.0 if group[0].z < 0.7 else group[0].z, group[-1].z,
            float(np.median([b.out for b in group])), min(0.9, 0.35 + 0.08 * len(group) + 0.25 * np.mean([b.fill for b in group])),
            float(np.median([b.out for b in group])), [b.z for b in group],
        )
        closed = sum(
            shared(unit, o) * max(0.0, min(o.top, unit.top) - max(o.bottom, unit.bottom)) for o in units
        )
        if closed < 0.4 * unit.width * (unit.top - unit.bottom):
            found.append(unit)
    return found


def one_each(units):
    """Keep the likelier of two units that take up the same place on a wall."""
    kept = []
    for unit in sorted(units, key=lambda unit: -unit.confidence * unit.width):
        area = unit.width * (unit.top - unit.bottom)
        common = sum(
            shared(unit, o) * max(0.0, min(o.top, unit.top) - max(o.bottom, unit.bottom)) for o in kept
        )
        if common < 0.3 * area:
            kept.append(unit)
    return kept


def _side_front(along, inward, z, length, top, cell):
    """(share of the side that one flat front covers, how far it lies in) for one side of an island."""
    chosen = (along > 0) & (along < length) & (inward > -0.05) & (inward < OVERHANG) & (z > 0.15) & (z < top - 0.08)
    if chosen.sum() < 20:
        return 0.0, 0.0
    along, inward, z = along[chosen], inward[chosen], z[chosen]
    count = np.convolve(np.bincount(((inward + 0.05) / 0.01).astype(int)), np.ones(3), "same")
    at = (int(np.argmax(count)) + 0.5) * 0.01 - 0.05
    near = np.abs(inward - at) < 0.03
    if np.median(np.abs(inward[near] - np.median(inward[near]))) > FLAT:
        return 0.0, 0.0
    shape = int(np.ceil(length / cell)), int(np.ceil((top - 0.08) / cell)) + 1
    seen = np.zeros((shape[0] + 1, shape[1] + 1), bool)
    seen[(along[near] / cell).astype(int), (z[near] / cell).astype(int)] = True
    first = int(np.ceil(0.15 / cell))
    return float(seen[: shape[0], first : max(first + 1, int((top - 0.08) / cell))].mean()), max(0.0, float(np.median(inward[near])))


def _stands_free(p, low, high, height, axis):
    """True if no wall goes on above the long sides of a bench, or the floor does beyond both of them."""

    def share(chosen):
        return len(np.unique(np.floor(chosen[:, 1 - axis] / 0.1))) * 0.1 / (high - low)[1 - axis]

    floor, above = p[np.abs(p[:, 2]) < 0.03], p[(p[:, 2] > height + 0.08) & (p[:, 2] < height + 0.6)]
    around = min(share(floor[floor[:, axis] < low[axis] - 0.03]), share(floor[floor[:, axis] > high[axis] + 0.03]))
    if around > 0.3:
        return True
    # A section box that ends above the bench shows no wall either.
    walls = max(share(above[np.abs(above[:, axis] - edge) < 0.07]) for edge in (low[axis], high[axis]))
    return p[:, 2].max() > height + 0.2 and walls < 0.3


def find_islands(p, taken, cell=CELL, free=False):
    """Benches that stand free: (low corner, high corner, height, confidence, how far the fronts lie in).

    p holds x and y along the walls, and the height above the floor. taken(x, y) tells which
    places belong to units and walls that were found before. With free, there must not be a wall
    above its long sides.
    """
    z = p[:, 2]
    band = p[(z > ISLAND[0]) & (z < BENCH[1])]
    if len(band) < 100:
        return []
    origin = p[:, :2].min(axis=0)
    shape = tuple(np.ceil((p[:, :2].max(axis=0) - origin) / cell).astype(int) + 1)
    wide = max(3, int(round(0.35 / cell)))
    found = []
    for level in np.arange(ISLAND[0] + 0.02, BENCH[1], 0.02):
        on = band[np.abs(band[:, 2] - level) < 0.02]
        if len(on) < 60:
            continue
        ij = ((on[:, :2] - origin) / cell).astype(int)
        top = np.zeros(shape, bool)
        top[ij[:, 0], ij[:, 1]] = True
        top = ndimage.binary_closing(np.pad(top, 4), np.ones((3, 3)), iterations=2)[4:-4, 4:-4]
        top = ndimage.binary_opening(top, np.ones((wide, wide)))
        label, _ = ndimage.label(top)
        for k, part in enumerate(ndimage.find_objects(label), 1):
            filled = label[part] == k
            size = np.array(filled.shape) * cell
            if size.min() < 0.45 or size.min() > 1.5 or size.max() < 0.9 or size.max() > 6 or filled.mean() < 0.75:
                continue
            first = np.array([part[0].start, part[1].start])
            middle = origin + (np.argwhere(filled) + first + 0.5) * cell
            if taken(middle[:, 0], middle[:, 1]).mean() > 0.3:
                continue
            mine = on[label[ij[:, 0], ij[:, 1]] == k]
            low, high = np.percentile(mine[:, :2], [1, 99], axis=0)
            height = float(np.median(mine[:, 2]))
            around = p[((p[:, :2] > low - 0.1) & (p[:, :2] < high + 0.1)).all(axis=1)]
            sides = []
            for axis in (0, 1):
                along = around[:, 1 - axis] - low[1 - axis]
                for inward in (around[:, axis] - low[axis], high[axis] - around[:, axis]):
                    sides.append(_side_front(along, inward, around[:, 2], high[1 - axis] - low[1 - axis], height, cell))
            long_axis = 1 - int(np.argmax(high - low))
            best_long = max(s[0] for s in sides[2 * long_axis : 2 * long_axis + 2])
            shown = sorted((s[0] for s in sides), reverse=True)
            if best_long < 0.6 or shown[1] < 0.5 or (free and not _stands_free(around, low, high, height, long_axis)):
                continue
            found.append((low, high, height, 0.25 + 0.3 * float(filled.mean()) + 0.4 * float(np.mean(shown[:2])), [s[1] for s in sides]))
    kept = []
    for item in sorted(found, key=lambda item: -item[3] * np.prod(item[1] - item[0])):
        if not any((np.minimum(item[1], o[1]) - np.maximum(item[0], o[0])).min() > 0 for o in kept):
            kept.append(item)
    return kept

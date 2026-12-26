"""Finds the wall round an isolated door, its two faces, and the edges of the opening."""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .geometry import surface_density

CELL = 0.01
ROW = 0.025
BAND = (0.30, 1.75)  # heights at which the sides of a door are looked for
ON_FACE = 0.012  # how far points of a face may lie from it
TRIM = 0.05  # how far an architrave or metal frame may stand out from the wall
LEAF = 0.035  # usual thickness of a leaf
QUIRK = 0.005  # usual step from the edge of the frame back to the architrave
SOLID = 0.45  # share of the rows that must show the wall


@dataclass
class Frame:
    """Axes of a wall on plan: u along it and v across it."""

    along: np.ndarray
    middle: np.ndarray

    @property
    def across(self):
        return np.array([-self.along[1], self.along[0]])

    def local(self, points, floor):
        offset = points[:, :2] - self.middle
        return np.column_stack([offset @ self.along, offset @ self.across, points[:, 2] - floor])

    def at(self, u, v):
        return self.middle + u * self.along + v * self.across


@dataclass
class Side:
    """One face of the wall. out is the direction away from the wall, 1 or -1."""

    face: float
    out: int
    score: float
    opening: tuple = None  # edges along the wall
    exact: tuple = (False, False)  # for each edge, True if the jamb was seen from its side
    borrowed: tuple = (False, False)  # for each edge, True if it was taken from the other side
    hidden: bool = False  # True if an open leaf hides one edge, which was worked out from the leaf
    flush: bool = False  # True if the leaf is level with this face, and only a frame marks its edge

    @property
    def reveal(self):
        return all(self.exact)

    def standing_out(self, v):
        """How far points lie in front of this face."""
        return self.out * (v - self.face)


def floor_of(points):
    """(height of the floor, True if it was seen). It covers more of the plan than anything near it."""
    z = points[:, 2]
    bottom = np.percentile(z, 0.05)
    low = points[z < bottom + 0.4]
    level = np.floor((low[:, 2] - bottom) / 0.01).astype(int)
    cells = np.floor((low[:, :2] - points[:, :2].min(axis=0)) / 0.05).astype(int)
    whole = len(np.unique(np.floor(points[:, :2] / 0.05).astype(int), axis=0))
    area = [len(np.unique(cells[np.abs(level - k) <= 1], axis=0)) for k in range(max(level.max(), 0) + 1)]
    best = int(np.argmax(area))
    if area[best] < max(20, 0.15 * whole):
        return float(bottom), False
    return float(np.median(low[np.abs(level - best) <= 1, 2])), True


def in_wall_frames(points, floor, count=3):
    """The likeliest directions of the wall, best first. An open leaf is a plane as well."""
    middle = points[:, :2].mean(axis=0)
    z = points[:, 2] - floor
    # Count each place on plan once per height, so that dense patches do not weigh more.
    upright = points[(z > 0.3)]
    xy = (upright[:, :2] - middle)[:: max(1, len(upright) // 60000)]

    def strength(angle):
        across = xy @ np.array([-np.sin(angle), np.cos(angle)])
        counts = np.bincount(np.floor((across - across.min()) / 0.01).astype(int))
        return float((counts.astype(float) ** 2).sum())

    angles = np.radians(np.arange(0, 180, 1.0))
    values = np.array([strength(a) for a in angles])
    frames = []
    for k in np.argsort(-values):
        if len(frames) == count:
            break
        gaps = [abs((angles[k] - f + np.pi / 2) % np.pi - np.pi / 2) for f in frames]
        if gaps and min(gaps) < np.radians(8):
            continue
        frames.append(angles[k])
    for angle in frames:
        near = angle + np.radians(np.arange(-1, 1.01, 0.1))
        angle = near[int(np.argmax([strength(a) for a in near]))]
        yield Frame(np.array([np.cos(angle), np.sin(angle)]), middle)


def _raster(u, z, u_range, z_range, cell=CELL, row=ROW):
    """Which cells of an elevation hold a point."""
    shape = (
        max(1, int(np.ceil((u_range[1] - u_range[0]) / cell))),
        max(1, int(np.ceil((z_range[1] - z_range[0]) / row))),
    )
    out = np.zeros(shape, bool)
    keep = (u >= u_range[0]) & (u < u_range[1]) & (z >= z_range[0]) & (z < z_range[1])
    i = np.minimum(((u[keep] - u_range[0]) / cell).astype(int), shape[0] - 1)
    j = np.minimum(((z[keep] - z_range[0]) / row).astype(int), shape[1] - 1)
    out[i, j] = True
    return out


def faces_of(p):
    """The faces of the wall that the door is in, as one or two sides. None if there is no wall.

    A face reaches from one end of the box to the other, and has a hole where the door is.
    """
    u, v, z = p.T
    ends = np.percentile(u, [0.3, 99.7])
    top = np.percentile(z, 99.7)
    if ends[1] - ends[0] < 0.6 or top < 1.8:
        return None
    tall = (z > 0.15) & (z < top - 0.02)
    start = v.min()
    counts = np.bincount(np.floor((v[tall] - start) / 0.004).astype(int)).astype(float)
    smooth = np.convolve(counts, np.ones(3), "same")
    peaks = [
        k
        for k in range(len(smooth))
        if smooth[k] == smooth[max(0, k - 2) : k + 3].max() and smooth[k] * 0.004**2 > 0.03
    ]
    planes = []
    for k in peaks:
        at = start + (k + 0.5) * 0.004
        at = float(np.median(v[tall & (np.abs(v - at) < 0.008)]))
        on = np.abs(v - at) < ON_FACE
        sides = _raster(u[on], z[on], ends, BAND, 0.04, 0.05).mean(axis=1)
        good = np.flatnonzero(sides > 0.5)
        # Above the door, where the leaf does not reach.
        above = _raster(u[on], z[on], ends, (max(1.8, top - 0.25), top), 0.04, 0.05)
        lintel = np.sort(above.mean(axis=0))[-2:].mean()
        if len(good) < 2:
            continue
        reach = (good[-1] - good[0] + 1) / len(sides)
        third = len(sides) // 3
        hole = 1 - sides[third:-third].mean()
        planes.append((reach + 0.5 * lintel + 0.5 * hole, reach, at, lintel))
    if not planes:
        return None
    planes.sort(reverse=True)
    score, reach, face, lintel = planes[0]
    if reach < 0.5 and lintel < 0.35:
        return None
    # An open leaf can hide much of the other face, but not what is above it.
    others = [q for q in planes[1:] if 0.055 < abs(q[2] - face) < 0.6 and q[1] > 0.3 and q[3] > 0.35]
    if others:
        other = others[0]
        front, back = (planes[0], other) if face > other[2] else (other, planes[0])
        return [Side(front[2], 1, front[0]), Side(back[2], -1, back[0])]
    return [Side(face, _open_side(u, v - face, z, ends), score)]


def _open_side(u, away, z, ends):
    """The side of a single face that the wall is not on, 1 or -1."""
    wide = 0.15 * (ends[1] - ends[0])
    beside = (u < ends[0] + wide) | (u > ends[1] - wide)
    floor = beside & (np.abs(z) < 0.03) & (np.abs(away) > 0.08)
    if floor.sum() > 100:
        # Next to the door, the floor shows only on the side that was scanned.
        return 1 if (away[floor] > 0).mean() > 0.5 else -1
    # Otherwise the jambs and a closed leaf show where the wall is.
    near = ~beside & (z > BAND[0]) & (z < BAND[1])
    behind = (near & (away < -0.02) & (away > -0.12)).sum()
    return 1 if behind >= (near & (away > 0.02) & (away < 0.12)).sum() else -1


def _runs(mask):
    """(start, end) of each run of True."""
    steps = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(int), [0]])))
    return list(zip(steps[::2], steps[1::2]))


def _fill(mask, longest):
    """Close gaps up to `longest` cells between True cells."""
    mask = mask.copy()
    for a, b in _runs(~mask):
        if a > 0 and b < len(mask) and b - a <= longest:
            mask[a:b] = True
    return mask


def find_sides(p, sides):
    """Set the opening of each side of the wall that shows one."""
    u, v, z = p.T
    ends = np.percentile(u, [0.3, 99.7])
    # In a scan with wide gaps between its points, whole columns can be empty by chance.
    apart = int(np.ceil(surface_density(p) ** -0.5 / CELL)) + 1

    def elevation(chosen):
        seen = _raster(u[chosen], z[chosen], ends, BAND)
        return ndimage.binary_closing(np.pad(seen, apart), np.ones((apart, 1)))[apart:-apart, apart:-apart] | seen

    for side in sides:
        out = side.standing_out(v)
        in_band = (z > BAND[0]) & (z < BAND[1])
        face = elevation(in_band & (np.abs(out) < ON_FACE))
        proud = elevation(in_band & (out >= ON_FACE) & (out < TRIM))
        beyond = elevation(in_band & (out > 0.10) & (out < 0.30))
        # An open leaf crosses the face, but is not part of the wall.
        crossing = beyond.mean(axis=1) > 0.3
        solid = ((face | proud).mean(axis=1) > SOLID) & ~crossing
        gap = _fill(~solid, 4)
        holes = [r for r in _runs(gap) if r[0] > 1 and r[1] < len(gap) - 1]
        hole = max(holes, key=lambda r: r[1] - r[0], default=None)
        if len(sides) == 1 and (hole is None or (hole[1] - hole[0]) * CELL < 0.5):
            hole = _up_to_leaf(u, out, in_band, gap, crossing, ends) or hole
            side.hidden = hole is not None and (hole[0] <= 1 or gap[max(hole[0] - 2, 0)] or gap[min(hole[1] + 1, len(gap) - 1)])
        strips = _runs(_fill((proud.mean(axis=1) > SOLID) & ~crossing, 2))
        strips = [r for r in strips if 2 <= r[1] - r[0] <= 22]
        portal = _portal(strips, len(solid))
        size = (hole[1] - hole[0]) * CELL if hole else 0
        if portal and (size < 0.5 or min(hole[0] - portal[0], portal[1] - hole[1]) > 4):
            # The leaf is level with the wall, so the frame round it shows where it is.
            side.flush, hole = True, portal
        elif size < 0.5:
            continue
        edges = [ends[0] + k * CELL for k in hole]
        near = proud if side.flush else face | proud
        kept = in_band & ((out >= ON_FACE) if side.flush else (out > -ON_FACE)) & (out < TRIM)
        rough = [_lip(u[kept], z[kept], edge, way) for edge, way in zip(edges, (-1, 1))]
        if near.any() and not side.flush:
            # Clear of a leaf that is just behind the face, the jambs are lines of points.
            slab = in_band & (out < -0.006) & (out > -0.04)
            exact = [_reveal(u[slab], z[slab], out[slab], edge) for edge in rough]
            side.exact = tuple(e is not None for e in exact)
            rough = [r if e is None else e for r, e in zip(rough, exact)]
        if side.flush:
            rough = [rough[0] + QUIRK, rough[1] - QUIRK]
        side.opening = tuple(float(e) for e in rough)
    if len(sides) == 2 and sides[0].opening and sides[1].opening:
        _agree(*sides)
    return sides


def _up_to_leaf(u, out, in_band, gap, crossing, ends):
    """The opening where an open leaf hides the wall next to it: from the seen edge to the hinge side of the leaf."""
    for first, last in _runs(gap):
        leaf = [r for r in _runs(_fill(crossing[first:last], 3)) if r[1] - r[0] >= 1]
        at_start, at_end = first <= 1, last >= len(gap) - 1
        if at_start == at_end or not leaf:
            continue
        run = leaf[0] if at_start else leaf[-1]
        low, high = (ends[0] + (first + k) * CELL for k in (run[0] - 1, run[1] + 1))
        near = in_band & (u > low) & (u < high) & (out > 0.08) & (out < 0.35)
        if near.sum() < 100:
            continue
        # Follow the leaf back to the wall. Only its face towards the opening is seen.
        lean, foot = np.polyfit(out[near], u[near], 1)
        rest = u[near] - lean * out[near] - foot
        good = np.abs(rest) < max(0.006, 2 * np.median(np.abs(rest)))
        lean, foot = np.polyfit(out[near][good], u[near][good], 1)
        way = -1 if at_start else 1
        edge = int(round((foot + way * LEAF * np.hypot(1, lean) - ends[0]) / CELL))
        hole = (edge, last) if at_start else (first, edge)
        if (hole[1] - hole[0]) * CELL >= 0.5:
            return hole
    return None


def _agree(a, b):
    """Where an open leaf hides the edge of the opening on one side, use the edge of the other side."""
    for k, inner in ((0, max), (1, min)):
        if abs(a.opening[k] - b.opening[k]) <= 0.045:
            continue
        if a.exact[k] != b.exact[k]:
            edge = (a if a.exact[k] else b).opening[k]
        else:
            edge = inner(a.opening[k], b.opening[k])
        for side in (a, b):
            if side.opening[k] != edge:
                side.opening = tuple(edge if i == k else side.opening[i] for i in (0, 1))
                side.exact = tuple(i != k and side.exact[i] for i in (0, 1))
                side.borrowed = tuple(i == k or side.borrowed[i] for i in (0, 1))


def _portal(strips, size):
    """Inner edges of the two upright strips of an architrave, or None."""
    best = None
    for a in strips:
        for b in strips:
            wide = (b[0] - a[1]) * CELL
            off_centre = abs((a[1] + b[0]) / 2 - size / 2) * CELL
            alike = abs((a[1] - a[0]) - (b[1] - b[0])) * CELL
            if 0.5 < wide < 2.6 and alike < 0.06:
                if best is None or off_centre + alike < best[0]:
                    best = (off_centre + alike, (a[1], b[0]))
    return best and best[1]


def _lip(x, other, edge, way):
    """Where a face stops at an edge: the middle of the last points of each row. way is the side the face is on."""
    near = np.abs(x - edge) < 0.03
    x, rows = x[near] * -way, np.floor(other[near] / 0.02).astype(int)
    if len(x) < 10:
        return edge
    order = np.lexsort((x, rows))
    last = np.append(np.flatnonzero(np.diff(rows[order])), len(order) - 1)
    return float(np.median(x[order][last]) * -way)


def _reveal(x, other, depth, edge):
    """Position of a surface that is seen from its side near an edge, or None.

    Such a surface shows at the same place at many depths. The leaf is at one depth only.
    """
    near = np.abs(x - edge) < 0.035
    if near.sum() < 30:
        return None
    x, other, depth = x[near], other[near], depth[near]
    row = np.floor(other / 0.05).astype(int)
    row -= row.min()
    layer = np.floor((depth - depth.min()) / 0.007).astype(int)
    layers = layer.max() + 1
    if layers < 3:
        return None
    cell = np.floor((x - edge + 0.035) / 0.004).astype(int)
    seen = np.zeros((cell.max() + 3, row.max() + 1, layers), bool)
    seen[cell + 1, row, layer] = True
    wide = seen[:-2] | seen[1:-1] | seen[2:]
    # At most two layers can hold the leaf.
    cover = np.sort(wide.mean(axis=1), axis=1)[:, : max(1, layers - 2)].mean(axis=1)
    best = int(np.argmax(cover))
    if cover[best] < 0.35:
        return None
    middle = edge - 0.035 + (best + 0.5) * 0.004
    return float(np.median(x[np.abs(x - middle) < 0.006]))


def find_heads(p, sides, low, high):
    """Height of the top of the opening on each side of the wall, None where it does not show."""
    u, v, z = p.T
    top = np.percentile(z, 99.7)
    heads, exact = [None] * len(sides), [None] * len(sides)
    if top < 1.85:
        return heads
    middle = (u > low + 0.10) & (u < high - 0.10)
    span = (low + 0.10, high - 0.10)
    for k, side in enumerate(sides):
        if not side.opening:
            continue
        out = side.standing_out(v)
        kept = middle & (z > 1.7) & (out < TRIM) & (out > (ON_FACE if side.flush else -ON_FACE))
        rows = _raster(u[kept], z[kept], span, (1.7, top), 0.03, CELL).mean(axis=0) > SOLID
        runs = [r for r in _runs(_fill(rows, 1)) if r[1] - r[0] >= 3]
        if not runs:
            continue
        heads[k] = _lip(z[kept], u[kept], 1.7 + runs[0][0] * CELL, 1) - (QUIRK if side.flush else 0)
        if not side.flush:
            slab = middle & (out < -0.006) & (out > -0.04)
            exact[k] = _reveal(z[slab], u[slab], out[slab], heads[k])
            if exact[k] is not None:
                heads[k] = exact[k]
    for k, other in enumerate(exact[::-1] if len(sides) == 2 else []):
        if heads[k] is not None and exact[k] is None and other is not None and heads[k] - other > 0.018:
            heads[k] = None  # not the frame, but the gap above a leaf that hides it
    return heads


def trim_of(p, side, low, high, head):
    """Width and projection of the architrave on one side of the wall, or None if there is none."""
    u, v, z = p.T
    out = side.standing_out(v)
    near = (z > BAND[0]) & (z < BAND[1]) & (out > -ON_FACE) & (out < TRIM)
    found = []
    for edge, way in ((low, -1), (high, 1)):
        away = way * (u - edge)
        here = near & (away > 0) & (away < 0.25)
        column = np.floor(away[here] / CELL).astype(int)
        depth = out[here]
        levels = np.full(25, np.nan)
        for k in range(25):
            if (column == k).sum() >= 15:
                levels[k] = np.median(depth[column == k])
        proud = _runs(_fill(np.nan_to_num(levels) > 0.006, 1))
        if not proud or proud[0][0] > 3 or proud[0][1] - proud[0][0] < 2 or proud[0][1] >= 24:
            continue
        first, last = proud[0]
        found.append(((last - first) * CELL, float(np.nanmedian(levels[first:last])), first * CELL))
    if not found:
        return None
    return {"width": float(np.mean([f[0] for f in found])), "projection": float(np.mean([f[1] for f in found]))}

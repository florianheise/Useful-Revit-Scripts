"""Finds door and window openings in walls that were found before.

An opening is a rectangle in which a wall face is missing, with points inside the
thickness of the wall along its edges: the reveals, the frame, or the door itself.
The shadow of a cupboard or a picture leaves a gap in the face too, but nothing
is ever scanned inside the wall there.
"""

from dataclasses import dataclass, replace

import numpy as np
from scipy import ndimage

CELL = 0.05  # raster of a wall face
BEYOND = 24  # columns searched past each end, for a door between two walls
REACH = 0.09  # how far the edges may be off in the raster
SILL = 0.25  # an opening that starts below this height is a door
MIN_DOOR = (0.55, 1.80)  # width and height
MIN_WINDOW = (0.40, 0.40)
MAX_HEIGHT = 3.2
LONGEST = 5.0  # width of a window over its height, at most
CLUTTER = 0.20  # share of a wall that may hold points behind its face
BLOCKED = 0.15  # share of an opening that may show the wall face
MIN_EDGE = 0.75  # share of the outline that must show points inside the wall


@dataclass
class Opening:
    kind: str  # "door" or "window"
    low: float  # along the wall, from its start
    high: float
    sill: float  # above the foot of the wall
    head: float
    confidence: float

    @property
    def width(self):
        return self.high - self.low


def add_openings(points, walls, foot_of):
    """Find the openings of all walls of a storey, and put them on the walls.

    foot_of gives the base and height of a wall. A wall is made longer where a door
    was found just past its end.
    """
    for wall in walls:
        if wall.surveyed:
            continue  # nothing was scanned there
        base, height = foot_of(wall)
        kept = []
        for opening in find_openings(points, wall, base, height):
            if opening.low < 0 or opening.high > wall.length:
                part = (min(opening.low, 0.0), 0.0) if opening.low < 0 else (wall.length, opening.high)
                if part[1] - part[0] > 0.3 and any(_runs_along(o, wall, *part) for o in walls):
                    continue  # that wall has the door
            kept.append(opening)
        start = min([0.0] + [o.low - 0.02 for o in kept if o.low < 0])
        end = max([wall.length] + [o.high + 0.02 for o in kept if o.high > wall.length])
        if start < 0 or end > wall.length:
            longer = wall.part(start, end)
            wall.start, wall.end, wall.arc = longer.start, longer.end, longer.arc
        for opening in kept:
            opening.low, opening.high = opening.low - start, opening.high - start
        wall.openings = kept


def _runs_along(other, wall, low, high):
    """True if another wall already fills most of this stretch of the wall's line."""
    if wall.arc or other.arc:
        if other is wall:
            return False
        along, across = other.local(wall.at(np.linspace(low, high, 9)))
        on = (np.abs(across) < 0.15) & (along > 0) & (along < other.length)
        return bool(on.mean() > 0.5)
    if other is wall or abs(other.direction @ wall.normal) > 0.1:
        return False
    offset = np.array([other.start, other.end]) - wall.start
    along = np.sort(offset @ wall.direction)
    shared = min(along[1], high) - max(along[0], low)
    return abs((offset @ wall.normal).mean()) < 0.15 and shared > 0.5 * (high - low)


def find_openings(points, wall, base, height):
    """Openings of one wall, whose foot is at height `base`."""
    if wall.arc:
        # Unroll the scan along the wall, and look at it as at a straight one.
        along, across = wall.local(points[:, :2])
        near = (np.abs(across) < wall.thickness / 2 + 0.2) & (np.abs(across) < 0.9 * wall.arc.radius)
        points = np.column_stack([along[near], across[near], points[near, 2]])
        flat = replace(wall, start=np.zeros(2), end=np.array([wall.length, 0.0]), arc=None)
        return find_openings(points, flat, base, height)
    margin = BEYOND * CELL + wall.thickness
    corners = np.array([wall.start, wall.end])
    box = (points[:, :2] > corners.min(axis=0) - margin) & (points[:, :2] < corners.max(axis=0) + margin)
    points = points[box.all(axis=1)]
    offset = points[:, :2] - wall.start
    along, across, z = offset @ wall.direction, offset @ wall.normal, points[:, 2] - base
    half = wall.thickness / 2
    # One row of margin at the top and bottom.
    first = -BEYOND * CELL
    shape = (int(np.ceil(wall.length / CELL)) + 2 * BEYOND, int(np.ceil(height / CELL)) + 2)
    near = (
        (np.abs(across) < half + 0.10)
        & (along > first)
        & (along < first + shape[0] * CELL)
        & (z > -CELL)
        & (z < (shape[1] - 1) * CELL)
    )
    along, across, z = along[near], across[near], z[near]
    if len(along) < 50 or shape[1] < 12:
        return []
    ij = (np.floor(along / CELL).astype(int) + BEYOND, np.floor(z / CELL).astype(int) + 1)

    def raster(chosen):
        out = np.zeros(shape, bool)
        out[ij[0][chosen], ij[1][chosen]] = True
        return out

    skin = min(0.035, half / 2)
    core = np.abs(across) < half - skin
    planes = [-half, half]
    if wall.is_sheet:
        # The scanned face is in the middle, and which side the wall is on is not known.
        core, planes = (np.abs(across) > 0.03) & (np.abs(across) < 0.15), [0.0, 0.0]
    within = raster(core)
    faces = [_filled(raster(np.abs(across - plane) < max(skin, 0.02))) for plane in planes]
    if not wall.is_sheet and (within & (faces[0] | faces[1]))[BEYOND:-BEYOND].mean() > CLUTTER:
        return []  # these are two separate things, such as a wall and a cupboard
    seen = [face[BEYOND:-BEYOND, 1:-1].mean() for face in faces]
    found = []
    for k in (0,) if wall.is_sheet else (0, 1):
        # A face that was hardly scanned shows gaps everywhere.
        if seen[k] < 0.08:
            continue
        other = faces[1 - k] if seen[1 - k] >= 0.25 and not wall.is_sheet else None
        found += _rectangles(faces[k], within, other)
    found.sort(key=lambda item: -item[0])
    kept = []
    for score, i0, i1, j0, j1, closed in found:
        # A piece of wall between two doors, closed at the back, is no third door.
        spare = -3 if closed else 1
        if all(
            min(i1, b) - max(i0, a) <= spare or min(j1, d) - max(j0, c) <= 1 for _, a, b, c, d in kept
        ):
            kept.append((score, i0, i1, j0, j1))
    out = []
    for score, i0, i1, j0, j1 in sorted(kept, key=lambda item: item[1]):
        low, high, sill, head = _refine(
            along[core], z[core], [(i - BEYOND) * CELL for i in (i0, i1)], [(j - 1) * CELL for j in (j0, j1)]
        )
        door = sill < SILL
        if door and head < MIN_DOOR[1] - CELL:
            continue
        if not door and wall.confidence < 0.25:
            continue  # more likely a hedge or a trellis
        inside = min(high, wall.length) - max(low, 0.0)
        # Past the end of the wall, only a door that is next to it counts.
        if inside < 0.8 * (high - low) and (not door or inside < -0.15):
            continue
        out.append(
            Opening(
                "door" if door else "window",
                float(low),
                float(high),
                0.0 if door else float(sill),
                float(min(head, height)),
                round(float(min(1.0, score)), 2),
            )
        )
    return out


def _filled(face):
    """Close single missing cells, which are gaps between the scan points."""
    return ndimage.binary_closing(np.pad(face, 1), np.ones((2, 2)))[1:-1, 1:-1] | face


def _rectangles(face, within, other):
    """Candidate openings as (score, first column, end column, first row, end row, closed behind)."""
    n, m = face.shape
    # Points inside the wall within a cell of each grid line, and the step in the face there.
    # upright[i, j] belongs to the line between columns i - 1 and i.
    pad = np.pad(within, 2)
    upright = pad[1 : n + 2, 2:-2] | pad[2 : n + 3, 2:-2]
    level = pad[2:-2, 1 : m + 2] | pad[2:-2, 2 : m + 3]
    solid = np.pad(face, 2)
    left = (solid[0 : n + 1, 2:-2] | solid[1 : n + 2, 2:-2]) & ~solid[3:, 2:-2][: n + 1]
    right = (solid[2 : n + 3, 2:-2] | solid[3 : n + 4, 2:-2]) & ~solid[: n + 1, 2:-2]
    above = (solid[2:-2, 2 : m + 3] | solid[2:-2, 3 : m + 4]) & ~solid[2:-2, : m + 1]
    below = (solid[2:-2, 0 : m + 1] | solid[2:-2, 1 : m + 2]) & ~solid[2:-2, 3:][:, : m + 1]

    def summed(raster, axis):
        return np.insert(np.cumsum(raster, axis=axis, dtype=float), 0, 0, axis=axis)

    U, L, R = (summed(r, 1) for r in (upright, left, right))
    V, A, B = (summed(r, 0) for r in (level, above, below))
    area = summed(summed(face, 0), 1)
    both = None if other is None else summed(summed(other, 0), 1)

    # Rows to try: the floor, and wherever a sill or head shows for the width of a small window.
    longest = lambda r: ndimage.uniform_filter1d(r.astype(float), 7, axis=0).max(axis=0)
    marks = longest(level) + longest(above | below)
    peak = marks >= 0.9 * ndimage.maximum_filter1d(marks, 3)
    rows = [j for j in range(2, m) if marks[j] >= 0.9 and peak[j]]
    found = []
    for j1 in rows:
        if j1 - 1 > MAX_HEIGHT / CELL:
            continue
        for j0 in [1] + rows:
            tall = j1 - j0
            door = (j0 - 1) * CELL < SILL
            size = MIN_DOOR if door else MIN_WINDOW
            if tall * CELL < size[1] - CELL / 2:
                continue
            up = (U[:, j1] - U[:, j0]) / tall
            step_l, step_r = [(S[:, j1] - S[:, j0]) / tall for S in (L, R)]
            lefts = np.flatnonzero((up + step_l > 0.7) & (np.arange(n + 1) < n))
            rights = np.flatnonzero((up + step_r > 0.7) & (np.arange(n + 1) > 1))
            if not len(lefts) or not len(rights):
                continue
            i0, i1 = np.meshgrid(lefts, rights, indexing="ij")
            wide = i1 - i0
            ok = wide * CELL >= size[0] - CELL / 2
            i0, i1, wide = i0[ok], i1[ok], wide[ok]
            if not len(i0):
                continue

            def share(total, a, b, c, d):
                inside = total[b, d] - total[a, d] - total[b, c] + total[a, c]
                return inside / np.maximum((b - a) * (d - c), 1)

            blocked = share(area, i0 + 1, i1 - 1, j0 + 1, j1 - 1)
            # The wall must go on above it. The edge of the ceiling alone is not enough.
            lintel = share(area, i0, i1, j1, min(j1 + 4, m - 1)) * (min(j1 + 4, m - 1) - j1) / 4
            head = (V[i1, j1] - V[i0, j1]) / wide
            step_h = (A[i1, j1] - A[i0, j1]) / wide
            foot = (V[i1, j0] - V[i0, j0]) / wide
            step_f = (B[i1, j0] - B[i0, j0]) / wide
            edges = [up[i0], up[i1], head] + ([] if door else [foot])
            steps = [step_l[i0], step_r[i1], step_h] + ([] if door else [step_f])
            weight = np.stack([np.full(len(i0), tall)] * 2 + [wide] * (len(edges) - 2))
            shown = (np.stack(edges) * weight).sum(axis=0) / weight.sum(axis=0)
            stepped = (np.stack(steps) * weight).sum(axis=0) / weight.sum(axis=0)
            good = (blocked < BLOCKED) & (np.maximum(up[i0], up[i1]) > 0.3) & (lintel > 0.6) & (stepped > 0.4)
            # A clean hole in the face needs less to be seen inside the wall.
            clean = (stepped > 0.7) & (blocked < 0.03)
            good &= shown + 0.5 * stepped > MIN_EDGE - 0.1 * clean
            closed = 0 * shown if both is None else share(both, i0 + 1, i1 - 1, j0 + 1, j1 - 1)
            if not door:
                good &= (foot + step_f > 0.7) & (wide < LONGEST * tall)
                # Closed off at the back, it is a niche or a shelf.
                good &= closed < 0.85
            # The whole window counts, not each of its panes.
            score = 0.6 * shown + 0.4 * stepped - 0.5 * blocked + 0.08 * np.log(wide * tall * CELL**2)
            found += [
                (score[k], int(i0[k]), int(i1[k]), j0, j1, closed[k] > 0.6) for k in np.flatnonzero(good)
            ]
    return found


def _refine(along, z, columns, rows):
    """Move the edges of an opening from the raster onto the scanned reveals."""
    (low, high), (sill, head) = columns, rows
    out = []
    for edge, values, other, a, b in (
        (low, along, z, sill, head),
        (high, along, z, sill, head),
        (sill, z, along, low, high),
        (head, z, along, low, high),
    ):
        # Seen from its side, a reveal is a line of points.
        close = values[(np.abs(values - edge) < REACH) & (other > a + 0.1) & (other < b - 0.1)]
        count, limits = np.histogram(close, int(2 * REACH / 0.01), (edge - REACH, edge + REACH))
        count = np.convolve(count, np.ones(3), "same")
        best = int(np.argmax(count))
        if count[best] >= max(8, 0.35 * len(close)):
            line = limits[best] + 0.005
            edge = np.median(close[np.abs(close - line) < 0.02])
        out.append(edge)
    return out

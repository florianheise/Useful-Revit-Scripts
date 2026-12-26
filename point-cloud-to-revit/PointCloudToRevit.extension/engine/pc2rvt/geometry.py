"""Small geometry helpers shared by the floor and wall detectors."""

import numpy as np
from scipy.spatial import cKDTree

from .curves import on_arc, polygon_area  # noqa: F401, used from here by the others


def thin(points, size):
    """Average the points in each cube of the given size.

    This evens out the density, so a surface close to the scanner does not
    outweigh one further away.
    """
    keys = np.floor((points - points.min(axis=0)) / size).astype(np.int64)
    dims = keys.max(axis=0) + 1
    flat = (keys[:, 0] * dims[1] + keys[:, 1]) * dims[2] + keys[:, 2]
    _, inverse, counts = np.unique(flat, return_inverse=True, return_counts=True)
    return np.stack(
        [np.bincount(inverse, weights=points[:, k]) / counts for k in range(3)], axis=1
    )


def surface_density(points, sample=20000):
    """Points per square metre of scanned surface, typical for the cloud."""
    chosen = points[np.linspace(0, len(points) - 1, min(sample, len(points))).astype(int)]
    reach = cKDTree(points).query(chosen, 9)[0][:, 8]
    return float(8 / np.pi / np.median(reach) ** 2)


class Grid:
    """A plan-view raster. Index order is [ix, iy]."""

    def __init__(self, low, high, cell, margin=1.0):
        self.cell = cell
        self.origin = np.asarray(low, float) - margin
        size = np.asarray(high, float) + margin - self.origin
        self.shape = tuple(np.ceil(size / cell).astype(int) + 1)

    def index(self, xy):
        ij = np.floor((np.asarray(xy) - self.origin) / self.cell).astype(int)
        return np.clip(ij, 0, np.array(self.shape) - 1)

    def mask(self, xy):
        out = np.zeros(self.shape, bool)
        ij = self.index(xy)
        out[ij[:, 0], ij[:, 1]] = True
        return out

    def sample(self, raster, xy):
        ij = self.index(xy)
        return raster[ij[:, 0], ij[:, 1]]


def angle_between(a, b):
    """Smallest angle between undirected directions, in radians (works on arrays)."""
    d = np.abs(a - b) % np.pi
    return np.minimum(d, np.pi - d)


def trace_loops(mask):
    """Boundary loops of a raster mask, as cell-corner coordinates.

    Outer loops run counter-clockwise and holes clockwise.
    """
    padded = np.pad(mask, 1)
    edges = {}

    def add(cells, start, end):
        for i, j in np.argwhere(cells):
            i, j = int(i) - 1, int(j) - 1
            edges.setdefault((i + start[0], j + start[1]), []).append(
                (i + end[0], j + end[1])
            )

    def without(shift, axis):
        return padded & ~np.roll(padded, shift, axis)

    add(without(1, 1), (0, 0), (1, 0))   # nothing below
    add(without(-1, 0), (1, 0), (1, 1))  # nothing to the right
    add(without(-1, 1), (1, 1), (0, 1))  # nothing above
    add(without(1, 0), (0, 1), (0, 0))   # nothing to the left

    loops = []
    while edges:
        start = next(iter(edges))
        loop, here, heading = [], start, None
        while True:
            options = edges[here]
            pick = 0
            if len(options) > 1 and heading is not None:
                # Two cells touch at a corner: turn left to keep them separate.
                pick = max(
                    range(len(options)),
                    key=lambda k: heading[0] * (options[k][1] - here[1])
                    - heading[1] * (options[k][0] - here[0]),
                )
            there = options.pop(pick)
            if not options:
                del edges[here]
            loop.append(here)
            heading = (there[0] - here[0], there[1] - here[1])
            here = there
            if here == start:
                break
        loops.append(np.array(loop, float))
    return loops


def simplify_loop(loop, tolerance, arcs=()):
    """Douglas-Peucker on a closed loop. The ends of arcs along it are always kept."""

    def reduce(points):
        keep = np.zeros(len(points), bool)
        keep[0] = keep[-1] = True
        stack = [(0, len(points) - 1)]
        while stack:
            a, b = stack.pop()
            if b - a < 2:
                continue
            chord = points[b] - points[a]
            length = np.hypot(*chord)
            offset = points[a + 1 : b] - points[a]
            if length < 1e-9:
                distance = np.hypot(offset[:, 0], offset[:, 1])
            else:
                distance = np.abs(chord[0] * offset[:, 1] - chord[1] * offset[:, 0]) / length
            k = int(distance.argmax())
            if distance[k] > tolerance:
                keep[a + 1 + k] = True
                stack += [(a, a + 1 + k), (a + 1 + k, b)]
        return points[keep]

    # Start from a corner, so the seam does not leave an extra vertex.
    first = int(np.hypot(*(loop - loop.mean(axis=0)).T).argmax())
    loop = np.roll(loop, -first, axis=0)
    far = int(np.hypot(*(loop - loop[0]).T).argmax())
    closed = np.vstack([loop, loop[:1]])
    stops = {0, far, len(loop)}
    for arc in arcs:
        for tip in (arc.start, arc.end):
            away = np.hypot(*(loop - tip).T)
            if away.min() < 0.2:
                stops.add(int(away.argmin()))
    stops = sorted(stops)
    return np.vstack([reduce(closed[a : b + 1])[:-1] for a, b in zip(stops, stops[1:])])


def inside(loop, xy):
    """Which points lie inside a closed loop."""
    x, y = np.asarray(xy, float).T
    result = np.zeros(len(x), bool)
    for (x0, y0), (x1, y1) in zip(loop, np.roll(loop, -1, axis=0)):
        crosses = (y0 > y) != (y1 > y)
        if crosses.any():
            result ^= crosses & (x < (x1 - x0) * (y - y0) / (y1 - y0 if y1 != y0 else 1) + x0)
    return result


def is_simple(loop):
    """True when no two edges of the closed loop cross or touch out of turn."""
    p = np.asarray(loop, float)
    n = len(p)
    if n < 3:
        return False

    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    for i in range(n):
        a, b = p[i], p[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            c, d = p[j], p[(j + 1) % n]
            # Two sides on one line, such as either side of a porch, need not meet.
            if (np.maximum(a, b) < np.minimum(c, d)).any() or (np.maximum(c, d) < np.minimum(a, b)).any():
                continue
            if side(a, b, c) * side(a, b, d) <= 0 and side(c, d, a) * side(c, d, b) <= 0:
                return False
    return True


def square_up(loop, axis, snap_lines=(), angle_tolerance=np.radians(12), snap=0.15,
              snap_angle=np.radians(3), arcs=()):
    """Straighten a traced outline.

    Edges close to the building axes are aligned to them, and moved onto a
    line in snap_lines that is within `snap` and nearly parallel. Corners are recomputed from the edges.
    snap_lines holds (angle, normal, offset) for each line, such as a wall face.
    If the result would cross itself, it tries without the wall faces, then gives
    up and returns the traced outline. Edges along one of the arcs stay as they were traced.
    """
    n = len(loop)
    lines = []
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        angle = np.arctan2(b[1] - a[1], b[0] - a[0]) % np.pi
        bent = bool(arcs) and on_arc(a, b, arcs, 0.12) is not None
        for candidate in () if bent else (axis, axis + np.pi / 2):
            turn = angle_between(angle, candidate)
            # A long edge that is really skewed must keep its angle.
            if turn < angle_tolerance and np.sin(turn) * np.hypot(*(b - a)) < 0.2:
                angle = candidate % np.pi
        normal = np.array([-np.sin(angle), np.cos(angle)])
        offset = float(normal @ (a + b) / 2)
        best, middle = snap, (a + b) / 2
        for line_angle, line_normal, line_offset in () if bent else snap_lines:
            if angle_between(angle, line_angle) > snap_angle:
                continue
            # Compare at the middle of this edge.
            gap = float(line_normal @ middle - line_offset)
            if abs(gap) < best:
                best = abs(gap)
                snapped = line_angle, middle - gap * line_normal
        if best < snap:
            angle = snapped[0]
            normal = np.array([-np.sin(angle), np.cos(angle)])
            offset = float(normal @ snapped[1])
        lines.append((angle, normal, offset, np.hypot(*(b - a)), a))

    # Join neighbouring edges that now lie on the same line.
    merged = []
    for line in lines:
        if merged and _same_line(merged[-1], line):
            if line[3] > merged[-1][3]:
                merged[-1] = line[:4] + (merged[-1][4],)
        else:
            merged.append(line)
    if len(merged) > 1 and _same_line(merged[0], merged[-1]):
        merged.pop()

    corners = []
    for i in range(len(merged)):
        a, b = merged[i - 1], merged[i]
        traced = b[4]
        corner = None
        if angle_between(a[0], b[0]) > np.radians(5):
            corner = np.linalg.solve(np.array([a[1], b[1]]), [a[2], b[2]])
        if corner is not None and np.hypot(*(corner - traced)) < 2 * snap:
            corners.append(corner)
        else:
            # Near-parallel edges meet far away, so join them with a short step.
            corners += [traced - (line[1] @ traced - line[2]) * line[1] for line in (a, b)]
    # Drop repeated points left where a step has no height.
    corners = np.array(corners)
    corners = corners[np.hypot(*(corners - np.roll(corners, 1, axis=0)).T) > 0.01]
    if len(corners) >= 3 and is_simple(corners):
        before, after = polygon_area(loop), polygon_area(corners)
        if before * after > 0 and abs(after - before) < 0.15 * abs(before) + 0.5:
            return corners
    if snap_lines:
        return square_up(loop, axis, (), angle_tolerance, snap, snap_angle, arcs)
    return loop


def _same_line(a, b):
    return angle_between(a[0], b[0]) < np.radians(1) and abs(a[2] - b[2] * np.sign(a[1] @ b[1])) < 0.06

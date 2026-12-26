"""Turns freehand strokes on the page for corrections into clean shapes."""

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from .curves import Arc, arcs_in, distinct, fit_circle, neat, redraw, split_stroke, traced_arcs
from .geometry import Grid, angle_between, inside, polygon_area, simplify_loop, square_up, trace_loops

REACH = 0.40  # how far beside a stroke its wall is looked for
BIN = 0.01
COVERAGE = 0.35  # share of the stroke along which a wall face must show
THINNEST, THICKEST = 0.06, 0.60
CELL = 0.03


def parts_of(stroke, wobble):
    """A freehand stroke as straight and curved walls, for the page."""
    return [
        {"start": a.tolist(), "middle": None if m is None else m.tolist(), "end": b.tolist()}
        for a, m, b in split_stroke(stroke, wobble)
    ]


def trace_curved(points, arc, low, high, default):
    """The same as trace_wall for a wall drawn as an arc."""
    drawn = {
        "start": arc.start.tolist(),
        "middle": arc.middle.tolist(),
        "end": arc.end.tolist(),
        "thickness": default,
        "thickness_measured": True,
        "found": False,
    }
    along, across = arc.local(points[:, :2])
    near = (np.abs(across) < REACH) & (along > 0) & (along < arc.length)
    near &= (points[:, 2] > low + 0.2) & (points[:, 2] < high - 0.2)
    xyz, along = points[near], along[near]
    rng = np.random.default_rng(0)
    if len(xyz) > 6000:
        few = rng.choice(len(xyz), 6000, replace=False)
        xyz, along = xyz[few], along[few]
    third = np.minimum((along / arc.length * 3).astype(int), 2)
    groups = [np.flatnonzero(third == k) for k in range(3)]
    if min(len(g) for g in groups) < 10:
        return drawn
    columns, rows = max(3, int(arc.length / 0.1)), max(1, int((high - low) / 0.2))
    place = np.minimum((along / arc.length * columns).astype(int), columns - 1) * rows
    place += np.clip(((xyz[:, 2] - low) / (high - low) * rows).astype(int), 0, rows - 1)
    best = None
    for picks in zip(*(rng.choice(g, 400) for g in groups)):
        try:
            trial = Arc(*xyz[list(picks), :2])
        except ValueError:
            continue
        if not 0.6 * arc.radius < trial.radius < 1.7 * arc.radius or trial.left != arc.left:
            continue
        on = np.abs(np.hypot(*(xyz[:, :2] - trial.centre).T) - trial.radius) < 0.02
        # Count places, not points. Of equal faces the one closest to the stroke wins.
        share = len(np.unique(place[on])) / (columns * rows)
        share -= 0.3 * abs(np.median(arc.local(xyz[on, :2])[1])) if on.any() else 0
        if best is None or share > best[0]:
            best = share, on
    if best is None or best[0] < COVERAGE:
        return drawn
    circle = fit_circle(xyz[best[1], :2])
    if circle is None:
        return drawn
    centre, radius = circle

    def onto(p):
        return centre + (p - centre) * radius / np.hypot(*(p - centre))

    try:
        face = Arc(onto(arc.start), onto(arc.middle), onto(arc.end))
    except ValueError:
        return drawn
    # Unrolled along this face, the wall is straight.
    along, across = face.local(points[:, :2])
    near = np.abs(across) < min(1.2, 0.8 * face.radius)
    flat = np.column_stack([along[near], across[near], points[near, 2]])
    found = trace_wall(flat, [0, 0], [face.length, 0], low, high, default)
    if not found["found"]:
        return drawn
    try:
        line = face.part(0, face.length, (found["start"][1] + found["end"][1]) / 2)
    except ValueError:
        return drawn
    return dict(found, start=line.start.tolist(), middle=line.middle.tolist(), end=line.end.tolist())


def trace_wall(points, start, end, low, high, default, middle=None):
    """Move a roughly drawn wall onto the scan. middle is a point on the way if it is curved.

    low and high are the heights to look between. Returns a dictionary with start, end and
    thickness, thickness_measured, and found: False if the scan shows no wall there.
    """
    if middle is not None:
        return trace_curved(points, Arc(start, middle, end), low, high, default)
    start, end = np.array(start, float), np.array(end, float)
    drawn = {
        "start": start.tolist(),
        "end": end.tolist(),
        "thickness": default,
        "thickness_measured": True,
        "found": False,
    }
    length = np.hypot(*(end - start))
    if length < 0.2:
        return drawn
    margin = REACH + 0.6
    box = (points[:, :2] >= np.minimum(start, end) - margin) & (points[:, :2] <= np.maximum(start, end) + margin)
    points = points[box.all(axis=1)]
    upright = points[(points[:, 2] > low + 0.2) & (points[:, 2] < high - 0.2)]

    # A stroke is seldom quite parallel to its wall, so try other directions around its middle.
    middle, best = (start + end) / 2, None
    heading = np.arctan2(*(end - start)[::-1])
    for tilt in np.radians(np.arange(-9, 9.1, 0.5)):
        direction = np.array([np.cos(heading + tilt), np.sin(heading + tilt)])
        t = (upright[:, :2] - middle) @ direction + length / 2
        off = (upright[:, :2] - middle) @ [-direction[1], direction[0]]
        near = (t > 0) & (t < length) & (np.abs(off) < REACH)
        for shift, share in _faces(t[near], off[near], upright[near, 2], length, high - low):
            score = share - 0.5 * abs(shift) - abs(tilt)
            if best is None or score > best[0]:
                best = score, shift, direction, t[near], off[near]
    if best is None:
        return drawn
    _, shift, direction, t, off = best
    close = np.abs(off - shift) < 0.03
    lean, shift = np.polyfit(t[close] - length / 2, off[close], 1) if close.sum() > 10 else (0.0, shift)
    normal = np.array([-direction[1], direction[0]])
    direction, middle = direction + lean * normal, middle + shift * normal
    direction /= np.hypot(*direction)
    start, end = middle - length / 2 * direction, middle + length / 2 * direction

    # The face just found is at 0 now. Its other face is a wall's thickness away, with
    # nothing in between.
    normal = np.array([-direction[1], direction[0]])
    t, off = (points[:, :2] - start) @ direction, (points[:, :2] - start) @ normal
    along = (t > 0) & (t < length)
    t, off, z = t[along], off[along], points[along, 2]
    wall = (z > low + 0.2) & (z < high - 0.2)
    count = lambda a, b: int(((off[wall] > a) & (off[wall] < b)).sum())  # noqa: E731
    pairs = []
    for other, share in _faces(t[wall], off[wall], z[wall], length, high - low, THICKEST + 0.02):
        gap = abs(other)
        if THINNEST <= gap <= THICKEST:
            a, b = sorted((0.0, other))
            between = count(a + 0.025, b - 0.025) / max(gap - 0.05, 0.02)
            faced = (count(-0.02, 0.02) + count(other - 0.02, other + 0.02)) / 0.08
            if between < 0.12 * faced:
                pairs.append((share - gap, other))
    if pairs:
        middle, thickness, measured = max(pairs)[1] / 2, abs(max(pairs)[1]), True
    else:
        # Only one face was scanned. The room, with its floor and ceiling, is in front of it.
        front = ((off > 0.08) & (off < 0.6)).sum()
        behind = ((off < -0.08) & (off > -0.6)).sum()
        thickness, measured = default, False
        middle = -thickness / 2 if front >= behind else thickness / 2
    return {
        "start": (start + middle * normal).tolist(),
        "end": (end + middle * normal).tolist(),
        "thickness": round(float(thickness), 4),
        "thickness_measured": measured,
        "found": True,
    }


def _faces(t, off, z, length, height, reach=REACH):
    """[(distance from the line, share of the line that shows it)] of the upright faces."""
    edges = np.arange(-reach, reach + BIN, BIN)
    if not len(off):
        return []
    # Count places on the face, not points, so that a dense patch of clutter does not win.
    columns, rows = max(1, int(length / 0.1)), max(1, int(height / 0.2))
    place = np.minimum((t / length * columns).astype(int), columns - 1) * rows
    place += np.clip(((z - z.min()) / height * rows).astype(int), 0, rows - 1)
    bins = np.digitize(off, edges) - 1
    seen = np.zeros((len(edges) + 1, columns * rows), bool)
    seen[bins, place] = True
    share = (seen | np.roll(seen, 1, axis=0) | np.roll(seen, -1, axis=0)).mean(axis=1)
    found = []
    for k in np.argsort(-share):
        if share[k] < COVERAGE:
            break
        middle = edges[min(k, len(edges) - 1)] + BIN / 2
        close = np.abs(off - middle) < 1.5 * BIN
        if close.any() and all(abs(middle - other) > 0.05 for other, _ in found):
            found.append((float(np.median(off[close])), float(share[k])))
    return found


def paint(shapes, stroke, radius, erase, axis, lines=(), arcs=()):
    """Add a brush stroke to an area, or rub it out.

    shapes: [[outline, hole, ...], ...]. lines: (start, end) that edges are drawn to, such
    as wall faces. arcs: (start, middle, end) in the same way. Returns the new shapes, largest first.
    """
    stroke = np.array(stroke, float)
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])
    turned = stroke @ turn.T
    old = [[np.array(loop, float) @ turn.T for loop in shape] for shape in shapes]
    corners = np.vstack([turned - radius, turned + radius] + [shape[0] for shape in old])
    cell = max(CELL, float(np.ptp(corners, axis=0).max()) / 2500)
    grid = Grid(corners.min(axis=0), corners.max(axis=0), cell, margin=4 * cell)
    places = grid.origin + (np.stack(np.indices(grid.shape), axis=-1).reshape(-1, 2) + 0.5) * cell

    area = np.zeros(len(places), bool)
    for shape in old:
        own = inside(shape[0], places)
        for hole in shape[1:]:
            own &= ~inside(hole, places)
        area |= own
    path = [turned[:1]]
    for a, b in zip(turned, turned[1:]):
        steps = max(1, int(np.hypot(*(b - a)) / cell))
        path.append(a + np.arange(1, steps + 1)[:, None] / steps * (b - a))
    brushed = np.isfinite(cKDTree(np.vstack(path)).query(places, distance_upper_bound=radius)[0])
    area = (area & ~brushed if erase else area | brushed).reshape(grid.shape)
    if not erase:
        area = ndimage.binary_closing(area, np.ones((3, 3)), iterations=2) | area
    area = ndimage.binary_opening(area, np.ones((3, 3)))

    # Keep the old edges where the brush did not touch them.
    edges = [(a, b) for shape in old for loop in shape for a, b in zip(loop, np.roll(loop, -1, axis=0))]
    edges += [(turn @ np.array(a, float), turn @ np.array(b, float)) for a, b in lines]
    guides = []
    for a, b in edges:
        size = np.hypot(*(b - a))
        if size > 0.05:
            along = (b - a) / size
            normal = np.array([-along[1], along[0]])
            guides.append((a, b, (np.arctan2(along[1], along[0]) % np.pi, normal, float(normal @ a))))
    curves = [Arc(*(turn @ np.array(p, float) for p in arc)) for arc in arcs]
    for loop in (loop for shape in old for loop in shape):
        curves += [Arc(loop[run[0]], loop[run[len(run) // 2]], loop[run[-1]]) for run in arcs_in(loop) if run[0] != run[-1]]
    rough = min(0.12, max(0.06, radius / 3))
    result = []
    parts, count = ndimage.label(area)
    for k in range(1, count + 1):
        loops = []
        for loop in trace_loops(parts == k):
            loop = loop * cell + grid.origin
            # The round end of the brush is not meant as a curve.
            bent = [a for a in traced_arcs(loop, 0.03) if a.radius > 1.8 * radius] if len(loop) > 40 else []
            bent = distinct(curves + bent, 0.1)
            loop = simplify_loop(loop, rough, bent)
            if len(loop) < 3 or abs(polygon_area(loop)) < 0.05:
                continue
            beside = [line for a, b, line in guides if _near(loop, a, b)]
            loop = square_up(loop, 0.0, beside, snap=0.10 + rough / 2, arcs=bent)
            loop = neat(redraw(loop, bent, 0.15))
            loops.append((polygon_area(loop), (loop @ turn).tolist()))
        loops.sort(key=lambda item: -item[0])
        if loops and loops[0][0] > 0.1:
            result.append((loops[0][0], [loops[0][1]] + [loop for size, loop in loops[1:] if size < 0]))
    return [shape for _, shape in sorted(result, key=lambda item: -item[0])]


def _near(loop, a, b):
    """True if some side of the loop runs along the line from a to b."""
    along = (b - a) / np.hypot(*(b - a))
    heading = np.arctan2(along[1], along[0])
    for p, q in zip(loop, np.roll(loop, -1, axis=0)):
        d = q - p
        if angle_between(np.arctan2(d[1], d[0]), heading) > np.radians(8):
            continue
        t = np.sort([(p - a) @ along, (q - a) @ along])
        off = abs(((p + q) / 2 - a) @ [-along[1], along[0]])
        if off < 0.2 and min(t[1], np.hypot(*(b - a))) - max(t[0], 0) > -0.2:
            return True
    return False

"""Builds roof planes from lines drawn over an aerial picture: gutters, ridges, hips and valleys.

The lines divide the roof into slopes. An aerial picture shows no heights, so these come from
the scan wherever it shows a slope. The rest follows from how roofs are built: slopes meet
along the drawn lines, gutters run level, and all slopes have about the same pitch.
"""

from dataclasses import replace

import numpy as np

from .geometry import inside, polygon_area, surface_density
from .roofs import find_planes
from .settings import Settings

JOIN = 0.25  # metres. Ends this close to each other or to a line belong together.
SMALLEST = 0.5  # square metres of a slope
USUAL_PITCH = 0.4  # rise over run, where neither the scan nor the old roof tells
CELL = 0.1
MEET, LEVEL, SCAN, SURVEY, PITCH, EAVES, OLD = 2.0, 3.0, 10.0, 4.0, 3.0, 1.0, 0.1  # weights
SHIFT = 0.5  # metres that a corner may move to where its slopes really meet


def rebuild(scanned, lines, roofs, heights=()):
    """New roof planes for the drawn lines.

    scanned: what scanned_slopes gives. lines: pairs of points on plan. roofs: the present ones, as in result.json.
    heights: surveyed points of the roof edges, if any. They count if they fit the scan, and it goes before them.
    Returns {"roofs": [...], "replaced": indexes of present roofs, "open": ends that lead nowhere}.
    """
    nodes, edges = _network(lines)
    edges, loose = _without_ends(edges)
    faces = [loop for loop in _faces(nodes, edges) if polygon_area(nodes[loop]) >= SMALLEST]
    if not faces:
        raise ValueError(
            "The lines do not close off any roof slope yet. Draw the gutters all the way round "
            "as well, and let every line end on another one."
        )
    old = [_Old(roof) for roof in roofs]
    spots = [_spots(nodes[loop]) for loop in faces]
    pitch, eaves = _usual(old, spots)
    planes, seen = _solve(nodes, faces, scanned, pitch, eaves)
    known = _surveyed(nodes, faces, planes, seen, heights)
    if known:
        trial = _solve(nodes, faces, scanned, pitch, eaves, known)
        # Heights that pull a slope off the scan are wrong.
        if all(after >= 0.7 * before for after, before in zip(trial[1], seen)):
            planes, seen = trial
    nodes = _met(nodes, faces, planes)
    made = []
    for loop, plane, share in zip(faces, planes, seen):
        outline = _plain(nodes[loop])
        slope = float(np.hypot(*plane[:2]))
        flat = slope < 0.026
        z = np.full(len(outline), outline.mean(axis=0) @ plane[:2] + plane[2]) if flat else outline @ plane[:2] + plane[2]
        below = [o for o in old if o.covers(outline.mean(axis=0))]
        made.append(
            {
                "outline": np.column_stack([outline, z]).tolist(),
                "slope": 0.0 if flat else slope,
                "downhill": None if flat else (-plane[:2] / slope).tolist(),
                "scanned_face": "top",
                "thickness": below[0].thickness if below else None,
                "eaves": None,
                "seen": round(float(share), 2),
            }
        )
    lowest = min(p[2] for roof in made for p in roof["outline"])
    for roof in made:
        roof["eaves"] = float(lowest)
    return {
        "roofs": made,
        "replaced": _replaced(old, spots, planes),
        "open": [nodes[k].tolist() for k in loose],
    }


class _Old:
    """One of the present roof planes."""

    def __init__(self, roof):
        corners = np.array(roof["outline"], float)
        self.outline = corners[:, :2]
        down = np.array(roof["downhill"] or (0.0, 0.0), float)
        self.slope, self.thickness, self.face = roof["slope"], roof["thickness"], roof["scanned_face"]
        self.gradient = -self.slope * down
        self.level = float(np.mean(corners[:, 2] - self.outline @ self.gradient))
        self.lowest = float(corners[:, 2].min())

    def z(self, xy):
        return xy @ self.gradient + self.level

    def covers(self, xy):
        return bool(inside(self.outline, np.atleast_2d(xy))[0])


def _network(lines):
    """(nodes, edges) of the lines, joined where they nearly meet and cut where they cross."""
    ends = [np.array(p, float) for line in lines for p in line]
    nodes = []

    def node(p):
        near = [k for k, q in enumerate(nodes) if np.hypot(*(q - p)) < JOIN]
        if near:
            return min(near, key=lambda k: np.hypot(*(nodes[k] - p)))
        nodes.append(p)
        return len(nodes) - 1

    pairs = [(node(ends[k]), node(ends[k + 1])) for k in range(0, len(ends), 2)]
    pairs = [pair for pair in pairs if pair[0] != pair[1]]
    for i, (a, b) in enumerate(pairs):
        for c, d in pairs[:i]:
            if len({a, b, c, d}) == 4:
                at = _crossing(nodes[a], nodes[b], nodes[c], nodes[d])
                if at is not None:
                    node(at)
    edges = set()
    for a, b in pairs:
        p, q = nodes[a], nodes[b]
        long = np.hypot(*(q - p))
        u = (q - p) / long
        on = []
        for k, r in enumerate(nodes):
            t, off = (r - p) @ u, abs((r - p) @ [-u[1], u[0]])
            if k not in (a, b) and off < JOIN and 0 < t < long:
                on.append((t, k))
        chain = [a] + [k for _, k in sorted(on)] + [b]
        edges |= {(min(e), max(e)) for e in zip(chain, chain[1:]) if e[0] != e[1]}
    return np.array(nodes), edges


def _crossing(a, b, c, d):
    u, v = b - a, d - c
    turn = u[0] * v[1] - u[1] * v[0]
    if abs(turn) < 0.05 * np.hypot(*u) * np.hypot(*v):
        return None
    w = c - a
    s, t = (w[0] * v[1] - w[1] * v[0]) / turn, (w[0] * u[1] - w[1] * u[0]) / turn
    return a + s * u if 0 < s < 1 and 0 < t < 1 else None


def _without_ends(edges):
    """(edges, loose nodes) without the lines that lead nowhere, which bound no slope."""
    edges, loose = set(edges), []
    while True:
        count = {}
        for edge in edges:
            for k in edge:
                count[k] = count.get(k, 0) + 1
        single = {k for k, n in count.items() if n == 1}
        if not single:
            return edges, loose
        loose += sorted(single)
        edges = {e for e in edges if not single & set(e)}


def _faces(nodes, edges):
    """Areas between the lines, as lists of nodes, anticlockwise."""
    around = {}
    for a, b in edges:
        around.setdefault(a, []).append(b)
        around.setdefault(b, []).append(a)
    for k, others in around.items():
        others.sort(key=lambda j: np.arctan2(*(nodes[j] - nodes[k])[::-1]))
    left = {(a, b) for a, b in edges} | {(b, a) for a, b in edges}
    faces = []
    while left:
        a, b = first = min(left)
        loop = []
        while True:
            left.discard((a, b))
            loop.append(a)
            others = around[b]
            a, b = b, others[(others.index(a) - 1) % len(others)]
            if (a, b) == first:
                break
        if len(set(loop)) == len(loop) and polygon_area(nodes[loop]) > 0:
            faces.append(loop)
    return faces


def _spots(outline):
    """Middles of the plan cells of a slope."""
    low, high = np.floor(outline.min(axis=0) / CELL), np.ceil(outline.max(axis=0) / CELL)
    x, y = (np.arange(low[k], high[k]) * CELL + CELL / 2 for k in (0, 1))
    xy = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1).reshape(-1, 2)
    return xy[inside(outline, xy)]


def _usual(old, spots):
    """(pitch, eaves height) that the present roofs have where the new slopes come."""
    top = [o for o in old if o.face == "top"] or old
    weight = np.zeros(len(top))
    for xy in spots:
        over = [inside(o.outline, xy) for o in top]
        # An aerial picture shows the upper of two roofs.
        z = np.array([np.where(on, o.z(xy), -np.inf) for o, on in zip(top, over)])
        if len(z):
            best = z.argmax(axis=0)[np.isfinite(z.max(axis=0))]
            weight += np.bincount(best, minlength=len(top))
    pitched = [k for k in range(len(top)) if weight[k] and top[k].slope > 0.05]
    pitch = float(np.average([top[k].slope for k in pitched], weights=weight[pitched])) if pitched else USUAL_PITCH
    if not weight.any():
        return pitch, max((o.lowest for o in top), default=0.0)
    return pitch, top[int(weight.argmax())].lowest


def scanned_slopes(points):
    """The planes in a scan that can be roof slopes. Takes some seconds on a whole house."""
    if len(points) < 1000:
        return []
    shift = np.floor(points.min(axis=0))
    settings = Settings()
    planes = find_planes(points - shift, replace(settings, density=surface_density(points)))
    for plane in planes:
        plane.points = plane.points + shift
        plane.c += shift[2] - plane.a * shift[0] - plane.b * shift[1]
    return planes


def _surveyed(nodes, faces, planes, seen, heights):
    """Height of the nodes that were surveyed, or nothing if the scan does not bear them out.

    Many drawings are flat, or measure heights from another zero.
    """
    heights = np.asarray(heights, float).reshape(-1, 3)
    if len(heights) < 3 or np.ptp(heights[:, 2]) < 0.3:
        return {}
    known, off = {}, []
    for k, node in enumerate(nodes):
        near = heights[np.hypot(*(heights[:, :2] - node).T) < JOIN, 2]
        if len(near) and np.ptp(near) < 0.1:
            known[k] = float(np.median(near))
            off += [node @ p[:2] + p[2] - known[k] for loop, p, share in zip(faces, planes, seen) if k in loop and share > 0.2]
    if len(off) < 3 or np.ptp([known[k] for k in known]) < 0.3:
        return {}
    zero = float(np.median(off))
    if np.mean(np.abs(np.array(off) - zero) < 0.15) < 0.8:
        return {}
    return {k: z + zero for k, z in known.items()}


def _solve(nodes, faces, scanned, pitch, eaves, known=None):
    """([a, b, c] of every slope, share of it that was scanned)."""
    owners = {}
    for f, loop in enumerate(faces):
        for a, b in zip(loop, loop[1:] + loop[:1]):
            owners.setdefault((min(a, b), max(a, b)), []).append(f)
    middle = nodes.mean(axis=0)
    at = nodes - middle
    gutters = [_gutters(at, loop, owners) for loop in faces]
    # Three numbers for each slope, then the height of the eaves that they share.
    unknown = 3 * len(faces) + 1

    def row(f, x, y, one, shared=0):
        values = np.zeros(unknown)
        values[3 * f : 3 * f + 3] = x, y, one
        values[-1] = shared
        return values

    fixed = [(OLD * row(0, 0, 0, 0, 1), OLD * eaves)]
    for k, z in (known or {}).items():
        fixed += [(SURVEY * row(f, *at[k], 1), SURVEY * z) for f, loop in enumerate(faces) if k in loop]
    uphill = []
    for (a, b), of in owners.items():
        if len(of) == 2:
            for k in (a, b):
                fixed.append((MEET * (row(of[0], *at[k], 1) - row(of[1], *at[k], 1)), 0.0))
    for f, edges in enumerate(gutters):
        for n, (a, b) in enumerate(edges):
            along = (at[b] - at[a]) / np.hypot(*(at[b] - at[a]))
            fixed.append((LEVEL * row(f, *along, 0), 0.0))
            fixed.append((EAVES * row(f, *((at[a] + at[b]) / 2), 1, -1), 0.0))
            if n == 0:
                uphill.append(PITCH * row(f, -along[1], along[0], 0))

    planes, on = None, [np.zeros((0, 3))] * len(faces)
    # First as the old roof suggests, then as scanned.
    for reach in (None, 1.5, 0.6, 0.3):
        equations = list(fixed)
        if reach is not None:
            on = [_on_slope(at[loop], middle, scanned, planes[f], reach) for f, loop in enumerate(faces)]
            steep = [np.hypot(*_gradient(spots)) for spots in on if len(spots)]
            steep = [slope for slope in steep if slope > 0.05]
            if steep:
                pitch = float(np.mean(steep))
            for f, spots in enumerate(on):
                if len(spots):
                    # In few rows, and with the same say for each slope however many points it has.
                    q, r = np.linalg.qr(np.column_stack([spots[:, :2], np.ones(len(spots))]))
                    scale = SCAN / len(spots) ** 0.5
                    for values, z in zip(r, q.T @ spots[:, 2]):
                        equations.append((scale * row(f, *values), scale * z))
        equations += [(values, PITCH * pitch) for values in uphill]
        a, b = np.array([r for r, _ in equations]), np.array([v for _, v in equations])
        planes = np.linalg.lstsq(a, b, rcond=None)[0][:-1].reshape(-1, 3)
    share = [
        min(1.0, len(np.unique(np.floor(spots[:, :2] / CELL), axis=0)) * CELL**2 / polygon_area(at[loop]))
        for loop, spots in zip(faces, on)
    ]
    planes[:, 2] -= planes[:, :2] @ middle
    return planes, share


def _gradient(spots):
    off = spots - spots.mean(axis=0)
    return np.linalg.lstsq(off[:, :2], off[:, 2], rcond=None)[0]


def _met(nodes, faces, planes):
    """The nodes, each moved to where its slopes meet, because lines are drawn by hand."""
    moved = nodes.copy()
    for k in range(len(nodes)):
        own = np.array([plane for loop, plane in zip(faces, planes) if k in loop])
        if len(own) < 2:
            continue
        z = own[:, :2] @ nodes[k] + own[:, 2]
        # The shortest way there. Slopes that hardly differ do not tell where to go.
        step = np.linalg.lstsq(own[1:, :2] - own[0, :2], z[0] - z[1:], rcond=0.1)[0]
        if np.hypot(*step) < SHIFT:
            moved[k] += step
    return moved


def _on_slope(outline, middle, scanned, plane, reach):
    """Points of the scanned plane that a slope was drawn over, or none."""
    best = np.zeros((0, 3))
    for other in scanned:
        # The ceiling under a slope is level.
        if np.hypot(other.a - plane[0], other.b - plane[1]) > 0.05 + 0.6 * np.hypot(*plane[:2]):
            continue
        spots = other.points - [*middle, 0]
        spots = spots[inside(outline, spots[:, :2])]
        if len(spots) < 30 or abs(np.median(spots[:, 2] - spots[:, :2] @ plane[:2] - plane[2])) > reach:
            continue
        if len(spots) > len(best):
            best = spots
    return best


def _gutters(at, loop, owners):
    """Sides at the outer edge from which a slope rises, the main one first."""
    outer, inner = [], []
    for a, b in zip(loop, loop[1:] + loop[:1]):
        side = (at[b] - at[a]) / max(np.hypot(*(at[b] - at[a])), 1e-9)
        (outer if len(owners[min(a, b), max(a, b)]) == 1 else inner).append((a, b, side, np.hypot(*(at[b] - at[a]))))
    if not outer or not inner:
        return []
    # The end of a gable runs uphill. The gutter lies opposite to a ridge that runs along it,
    # or, under a hip or in a pyramid, it is the only outer side.
    def score(side):
        ridge = max((n for _, _, v, n in inner if side[2] @ v < -0.94), default=0.0)
        return ridge > 0.3, side[3] + ridge

    main = max(outer, key=score)
    return [main[:2]] + [s[:2] for s in outer if s is not main and s[2] @ main[2] > 0.94]


def _plain(outline):
    """The outline without corners that hardly turn."""
    keep = list(range(len(outline)))
    k = 0
    while k < len(keep) and len(keep) > 3:
        a, b, c = (outline[keep[j % len(keep)]] for j in (k - 1, k, k + 1))
        u, v = b - a, c - b
        if abs(u[0] * v[1] - u[1] * v[0]) < 0.01 * np.hypot(*u) * np.hypot(*v):
            del keep[k]
            k = 0
        else:
            k += 1
    return outline[keep]


def _replaced(old, spots, planes):
    """Present roofs whose place the new slopes take."""
    result = []
    for k, roof in enumerate(old):
        own = _spots(roof.outline)
        if not len(own):
            continue
        z = roof.z(own)
        free = np.ones(len(own), bool)
        for other in old:
            if other is not roof:
                free &= ~(inside(other.outline, own) & (other.z(own) > z + 1.0))
        if not free.any():
            continue
        where = {tuple(c) for c in np.floor(own[free] / CELL + 0.01).astype(int)}
        taken = 0
        for xy, plane in zip(spots, planes):
            same = np.abs(xy @ plane[:2] + plane[2] - roof.z(xy)) < 1.5
            taken += len(where & {tuple(c) for c in np.floor(xy[same] / CELL + 0.01).astype(int)})
        if taken > 0.4 * len(where):
            result.append(k)
    return result

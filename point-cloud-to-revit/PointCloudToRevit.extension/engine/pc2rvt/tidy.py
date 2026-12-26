"""Straight outlines for areas that were scanned with ragged edges.

A few long lines are taken from the ragged outline, and from walls or ridges. They
divide the plan into cells, and every cell goes to one area or to none. The choice
keeps close to the scan, but each metre of edge has a price, so small jogs are not
worth keeping. Every edge of the result lies on one of the lines, and areas side by
side share their edge exactly.

Arcs can be given besides the lines. They divide the plan in the same way, drawn with
short sides, and only as far as they reach.
"""

import numpy as np
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import breadth_first_order, connected_components, maximum_flow
from scipy.spatial import cKDTree

from .curves import distinct, on_arc
from .geometry import Grid, angle_between, inside, is_simple, polygon_area, simplify_loop

MAX_LINES = 40
FLOOR_PRICE = 0.3  # square metres that one metre of edge is worth
FLOOR_STEP = 0.3  # parallel edges closer than this become one
MADE_UP = 4  # times the price for an edge along no line or arc
LONG = 3.0  # a skewed side needs this length to be believed


def sides(loop):
    """The sides of an outline as (start, end) pairs."""
    return list(zip(loop, np.roll(loop, -1, axis=0)))


def rough_sides(loop, tolerance):
    """Sides of a traced outline, each moved to the middle of the trace along it."""
    found = []
    for a, b in sides(simplify_loop(loop, tolerance)):
        length = np.hypot(*(b - a))
        if length < 1e-6:
            continue
        along = (b - a) / length
        normal = np.array([-along[1], along[0]])
        t, off = (loop - a) @ along, (loop - a) @ normal
        near = (t > 0.1 * length) & (t < 0.9 * length) & (np.abs(off) <= tolerance)
        shift = np.median(off[near]) * normal if near.any() else 0
        found.append((a + shift, b + shift))
    return found


def choose_lines(segments, step, fixed=(), snap=0.35, most=MAX_LINES):
    """Few lines (angle, normal, offset) from many segments, for a plan whose axes are x and y.

    fixed holds lines that are known well, such as ridges. A segment near one gives way to it.
    """
    lines, spans = list(fixed), [(-np.inf, np.inf)] * len(fixed)
    for a, b in sorted(segments, key=lambda s: -np.hypot(*(s[1] - s[0]))):
        length = np.hypot(*(b - a))
        if length < 0.4:
            continue
        angle, middle = np.arctan2(*(b - a)[::-1]) % np.pi, (a + b) / 2
        square = min((0, np.pi / 2), key=lambda straight: angle_between(angle, straight))
        if angle_between(angle, square) < np.radians(4) or (
            length < 2 * LONG and angle_between(angle, square) < np.radians(12)
        ):
            angle = square
        elif length < LONG and not any(angle_between(angle, f[0]) < np.radians(8) for f in fixed):
            continue
        normal = np.array([-np.sin(angle), np.cos(angle)])
        along = np.array([normal[1], -normal[0]])
        span = tuple(sorted((float(a @ along), float(b @ along))))
        for k, (other, across, offset) in enumerate(lines):
            if angle_between(angle, other) > np.radians(8 if k < len(fixed) else 2):
                continue
            near = snap if k < len(fixed) else step
            if abs(across @ middle - offset) < near and (
                spans[k][0] - 1.5 < span[1] and span[0] < spans[k][1] + 1.5
            ):
                spans[k] = min(spans[k][0], span[0]), max(spans[k][1], span[1])
                break
        else:
            if len(lines) < most:
                lines.append((angle, normal, float(normal @ middle)))
                spans.append(span)
    return lines


def without_arcs(segments, arcs, reach=0.12):
    """The segments that do not run along an arc."""
    return [(a, b) for a, b in segments if on_arc(a, b, arcs, reach) is None] if arcs else segments


def _halves(piece, normal, offset):
    """The parts of a convex piece above and below a line. None for one that is empty."""
    side = piece @ normal - offset
    side[np.abs(side) < 1e-7] = 0
    if (side >= 0).all():
        return piece, None
    if (side <= 0).all():
        return None, piece
    parts = []
    for sign in (1, -1):
        corners = []
        for k, (p, s) in enumerate(zip(piece, side * sign)):
            q, r = piece[(k + 1) % len(piece)], side[(k + 1) % len(piece)] * sign
            if s >= 0:
                corners.append(p)
            if s * r < 0:
                corners.append(p + s / (s - r) * (q - p))
        parts.append(np.array(corners))
    return parts


def _cells(low, high, lines):
    """Convex pieces of a rectangle cut along all lines."""
    pieces = [np.array([low, [high[0], low[1]], high, [low[0], high[1]]], float)]
    for _, normal, offset in lines:
        pieces = [part for piece in pieces for part in _halves(piece, normal, offset) if part is not None]
    return pieces


def _caps(arcs):
    """The areas between arcs and their chords, as [(normals pointing out, offsets)]."""
    caps = []
    for arc in arcs:
        # A little longer, so that it reaches the lines it ends on.
        past = min(0.2, (2 * np.pi - arc.sweep) * arc.radius / 2.1)
        points = np.vstack([arc.at(-past), arc.points(), arc.at(arc.length + past)])
        for ring in np.array_split(np.arange(len(points) - 1), int(np.ceil(arc.sweep / np.radians(100)))):
            corners = points[ring[0] : ring[-1] + 2]
            if arc.left < 0:
                corners = corners[::-1]
            along = np.roll(corners, -1, axis=0) - corners
            normals = np.column_stack([along[:, 1], -along[:, 0]]) / np.hypot(*along.T)[:, None]
            caps.append((normals, (normals * corners).sum(axis=1)))
    return caps


def _cut_caps(pieces, caps):
    """Cut convex pieces along caps. Returns (new pieces, the old piece that each comes from)."""
    items = list(zip(pieces, range(len(pieces))))
    for normals, offsets in caps:
        cut = []
        for piece, old in items:
            left, parts = piece, []
            for normal, offset in zip(normals, offsets):
                out, left = _halves(left, normal, offset)
                if out is not None:
                    parts.append((out, old))
                if left is None:
                    break
            cut += [(piece, old)] if left is None else parts + [(left, old)]
        items = cut
    return [piece for piece, _ in items], np.array([old for _, old in items])


def _made_up(places, lines, caps):
    """Which positions on the sides of pieces lie on none of the lines and arcs.

    Those sides come from cuts that only keep the pieces convex.
    """
    if not caps:
        return np.zeros(len(places), bool)
    real = np.zeros(len(places), bool)
    for _, normal, offset in lines:
        real |= np.abs(places @ normal - offset) < 1e-5
    for normals, offsets in caps:
        out = places @ normals.T - offsets
        # The last side of a cap is its chord.
        real |= (np.abs(out.max(axis=1)) < 1e-5) & (out.argmax(axis=1) < len(offsets) - 1)
    return ~real


def _cheapest(cost, pairs, price):
    """Label for each cell with the lowest total of its own cost and the price of the edges.

    This is alpha expansion: for each label in turn, a minimum cut decides which cells change to it.
    """
    n, count = cost.shape
    label = cost.argmin(axis=1)

    def total(label):
        return cost[np.arange(n), label].sum() + price[label[pairs[:, 0]] != label[pairs[:, 1]]].sum()

    best = total(label)
    for _ in range(4):
        before = best
        for new in range(count):
            i, j = pairs[:, 0], pairs[:, 1]
            stay = price * (label[i] != label[j])
            first, second = price * (label[i] != new), price * (label[j] != new)
            # Written so that x = 1 means a change. first and second are for one cell changing.
            unary = cost[:, new] - cost[np.arange(n), label]
            unary = unary + np.bincount(i, second - stay, n) - np.bincount(j, second, n)
            link = first + second - stay
            source, sink = n, n + 1
            rows = np.concatenate([np.full(n, source), np.arange(n), j])
            columns = np.concatenate([np.arange(n), np.full(n, sink), i])
            capacity = np.concatenate([np.maximum(-unary, 0), np.maximum(unary, 0), link])
            graph = csr_matrix(
                (np.round(capacity * 1000).astype(np.int32), (rows, columns)), shape=(n + 2, n + 2)
            )
            graph.sum_duplicates()
            left = graph - maximum_flow(graph, source, sink).flow
            left.data[left.data < 0] = 0
            left.eliminate_zeros()
            reached = breadth_first_order(left, source, return_predecessors=False)
            trial = label.copy()
            trial[reached[reached < n]] = new
            if total(trial) < best - 1e-6:
                label, best = trial, total(trial)
        if best >= before - 1e-6:
            break
    return label


def _joined(pieces, hanging=False):
    """(corner numbers of each piece, place of each corner), with shared corners counted once.

    hanging: corners of one piece may lie along a side of another, which then gets them as well.
    """
    corners = np.vstack(pieces)
    near = cKDTree(corners).query_pairs(1e-5, output_type="ndarray")
    graph = csr_matrix((np.ones(len(near)), (near[:, 0], near[:, 1])), shape=(len(corners),) * 2)
    total, same = connected_components(graph, directed=False)
    where = np.zeros((total, 2))
    where[same] = corners
    cells = np.split(same, np.cumsum([len(p) for p in pieces])[:-1])
    if hanging:
        tree, between = cKDTree(where), {}

        def on_side(i, j):
            if (i, j) in between:
                return between[i, j]
            a, side = where[i], where[j] - where[i]
            length = np.hypot(*side)
            if length < 1e-6:
                return []
            close = np.array(tree.query_ball_point(a + side / 2, length / 2 + 1e-6), int)
            t = (where[close] - a) @ side / length
            off = np.abs((where[close] - a) @ [-side[1], side[0]]) / length
            on = (off < 1e-5) & (t > 2e-6) & (t < length - 2e-6)
            found = [int(k) for k in close[on][np.argsort(t[on])]]
            between[i, j], between[j, i] = found, found[::-1]
            return found

        cells = [
            np.array([k for i, j in zip(ring, np.roll(ring, -1)) for k in [i] + on_side(i, j)]) for ring in cells
        ]
    return cells, where


def cut_away(loop, others, keep):
    """The outlines left of an area without the other areas.

    keep tells for positions whether that place may stay, for leaving out narrow strips.
    """
    lines = []
    for ring in [loop] + list(others):
        for a, b in sides(ring):
            along = (b - a) / np.hypot(*(b - a))
            normal = np.array([-along[1], along[0]])
            lines.append((np.arctan2(along[1], along[0]) % np.pi, normal, float(normal @ a)))
    pieces = _cells(loop.min(axis=0) - 0.1, loop.max(axis=0) + 0.1, lines)
    middles = np.array([piece.mean(axis=0) for piece in pieces])
    chosen = inside(loop, middles)
    for other in others:
        chosen &= ~inside(other, middles)
    chosen &= keep(middles)
    cells, where = _joined(pieces)
    return _outlines(cells, where, chosen)


def _outlines(cells, corners, chosen):
    """Loops around the chosen cells, the inside on their left."""
    edges = {}
    for k in np.flatnonzero(chosen):
        ring = cells[k]
        for a, b in zip(ring, np.roll(ring, -1)):
            if a != b:
                edges[a, b] = True
    follow = {}
    for a, b in edges:
        if (b, a) not in edges:
            follow.setdefault(a, []).append(b)
    loops = []
    while follow:
        start = next(iter(follow))
        loop, here = [start], follow[start].pop()
        if not follow[start]:
            del follow[start]
        while here != start and here in follow:
            came = corners[here] - corners[loop[-1]]
            loop.append(here)

            def turn(there):
                go = corners[there] - corners[loop[-1]]
                return np.arctan2(came[0] * go[1] - came[1] * go[0], came @ go)

            # Where two parts of an area touch in a corner, stay with this part.
            there = max(follow[here], key=turn)
            follow[here].remove(there)
            if not follow[here]:
                del follow[here]
            here = there
        points = corners[loop]
        # Corners that lines crossed on the way are not corners of the area.
        while len(points) >= 3:
            u, v = points - np.roll(points, 1, axis=0), np.roll(points, -1, axis=0) - points
            bend = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
            straight = bend < 1e-3 * np.hypot(*u.T) * np.hypot(*v.T) + 1e-9
            if not straight.any():
                break
            points = np.delete(points, np.flatnonzero(straight)[0], axis=0)
        if len(points) >= 3:
            loops.append(points)
    return loops


def tidy(labels, grid, lines, price, fill=1.0, smallest=1.0, arcs=()):
    """Straight outlines for each area in a raster of labels, in which 0 is nothing.

    price is what a metre of edge costs, in square metres of disagreement with the raster.
    fill is the cost of covering a square metre where there was nothing.
    arcs: edges may run along these as well.
    Returns, for each label from 1, a list of areas. Each is a list of loops, holes after the outside.
    """
    count = int(labels.max()) + 1
    filled = np.argwhere(labels > 0)
    if not len(filled) or not (lines or arcs):
        return [[] for _ in range(1, count)]
    low = grid.origin + (filled.min(axis=0) - 2) * grid.cell
    high = grid.origin + (filled.max(axis=0) + 3) * grid.cell
    pieces = _cells(low, high, lines)

    normals, offsets = np.array([l[1] for l in lines]).reshape(-1, 2), np.array([l[2] for l in lines])
    a, b = np.maximum(filled.min(axis=0) - 2, 0), filled.max(axis=0) + 3
    part = labels[a[0] : b[0], a[1] : b[1]]
    x, y = (grid.origin[k] + (a[k] + np.arange(part.shape[k]) + 0.5) * grid.cell for k in (0, 1))
    xy = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1).reshape(-1, 2)

    def side(points):
        return np.packbits(points @ normals.T > offsets, axis=1)

    keys = np.vstack([side(np.array([p.mean(axis=0) for p in pieces])), side(xy)])
    _, place = np.unique(keys, axis=0, return_inverse=True)
    place = place.ravel()
    cell_of = np.full(place.max() + 1, -1)
    cell_of[place[: len(pieces)]] = np.arange(len(pieces))
    owner = cell_of[place[len(pieces) :]]
    caps = _caps(arcs)
    if caps:
        pieces, old = _cut_caps(pieces, caps)
        again = np.full(len(owner), -1)
        for k in np.unique(owner[owner >= 0]):
            own, new = np.flatnonzero(owner == k), np.flatnonzero(old == k)
            for piece in new:
                again[own if len(new) == 1 else own[inside(pieces[piece], xy[own])]] = piece
        owner = again
    known = owner >= 0
    area = np.bincount(
        owner[known] * count + part.ravel()[known], minlength=len(pieces) * count
    ).reshape(-1, count) * grid.cell**2
    cost = area[:, 1:].sum(axis=1, keepdims=True) - area + fill * area[:, :1]
    cost[:, 0] = area[:, 1:].sum(axis=1)

    cells, where = _joined(pieces, hanging=bool(arcs))
    seen, pairs, lengths, middles = {}, [], [], []
    for k, ring in enumerate(cells):
        for i, j in zip(ring, np.roll(ring, -1)):
            if i == j:
                continue
            seen[i, j] = k
            if (j, i) in seen:
                pairs.append((seen[j, i], k))
                lengths.append(np.hypot(*(where[i] - where[j])))
                middles.append((where[i] + where[j]) / 2)
    # The rim of the plan has a price as well.
    for (i, j), k in seen.items():
        if (j, i) not in seen:
            cost[k, 1:] += price * np.hypot(*(where[i] - where[j]))
    pairs = np.array(pairs, int).reshape(-1, 2)
    lengths = np.array(lengths)
    lengths[_made_up(np.array(middles).reshape(-1, 2), lines, caps)] *= MADE_UP
    label = _cheapest(cost, pairs, price * lengths)

    result = []
    for k in range(1, count):
        loops = _outlines(cells, where, label == k)
        outer = [loop for loop in loops if polygon_area(loop) >= smallest]
        areas = [[loop] for loop in sorted(outer, key=lambda loop: -polygon_area(loop))]
        for hole in loops:
            if polygon_area(hole) < 0:
                for loops_of in areas:
                    middle = (hole[0] + hole[1]) / 2
                    out = np.array([hole[1][1] - hole[0][1], hole[0][0] - hole[1][0]])
                    if inside(loops_of[0], (middle - 1e-3 * out / np.hypot(*out))[None])[0]:
                        loops_of.append(hole)
                        break
        result.append(areas)
    return result


def settle(areas_of, segments, reach, arcs=()):
    """Move each straight run of edges onto the original sides along it, in all areas at once.

    One line serves edges in different places, and may be a little off in some of them.
    segments can be several lists, such as walls and then traced sides. The first with
    sides along a third of the run or more is used. Sides along one of the arcs stay in place.
    """
    choices = segments if segments and isinstance(segments[0], list) else [segments]
    loops = [loop for areas in areas_of for area in areas for loop in area]
    edges = [(n, k, a, b) for n, loop in enumerate(loops) for k, (a, b) in enumerate(sides(loop))]
    if not edges:
        return areas_of
    spans = []
    for _, _, a, b in edges:
        along = (b - a) / np.hypot(*(b - a))
        if (along[0], along[1]) < (0, 0):
            along = -along
        normal = np.array([-along[1], along[0]])
        spans.append((along, normal, normal @ a, *sorted((a @ along, b @ along))))
    curved = np.array([on_arc(a, b, arcs, 0.01) is not None for _, _, a, b in edges])
    links = [
        (i, j)
        for i, p in enumerate(spans)
        for j, q in enumerate(spans[:i])
        if abs(p[0] @ q[1]) < 1e-3 and abs(p[2] - q[2]) < 1e-3 and p[3] < q[4] + 0.1 and q[3] < p[4] + 0.1
    ]
    links = np.array(links, int).reshape(-1, 2)
    graph = csr_matrix((np.ones(len(links)), (links[:, 0], links[:, 1])), shape=(len(edges),) * 2)
    count, run_of = connected_components(graph, directed=False)
    offset = np.zeros(count)
    for run in range(count):
        members = np.flatnonzero(run_of == run)
        along, normal, here = spans[members[0]][:3]
        low, high = min(spans[m][3] for m in members), max(spans[m][4] for m in members)
        offset[run] = here
        if curved[members].all():
            continue
        for choice in choices:
            found = _along(choice, along, normal, here, low, high, reach)
            shared = sum(share for _, share in found)
            if found and (len(choices) == 1 or shared > 0.3 * (high - low)):
                found.sort()
                total = np.cumsum([share for _, share in found])
                offset[run] = found[int(np.searchsorted(total, total[-1] / 2))][0]
                break
    moved, start = [], 0
    for loop in loops:
        n = len(loop)
        lines = [(spans[start + k][1], offset[run_of[start + k]]) for k in range(n)]
        corners = []
        for k in range(n):
            (p, u), (q, v) = lines[k - 1], lines[k]
            bent = [curved[start + (k - 1) % n], curved[start + k]]
            if all(bent):
                corners.append(loop[k])
            elif any(bent) and abs(p[0] * q[1] - p[1] * q[0]) < 0.35:
                # An arc that runs on into a straight side.
                normal, offset_there = (p, u) if bent[1] else (q, v)
                corners.append(loop[k] + (offset_there - normal @ loop[k]) * normal)
            else:
                corners.append(np.linalg.solve(np.array([p, q]), [u, v]))
        moved.append(np.array(corners))
        start += n
    if any(not is_simple(new) or polygon_area(new) * polygon_area(old) <= 0 for new, old in zip(moved, loops)):
        return areas_of
    each = iter(moved)
    return [[[next(each) for _ in area] for area in areas] for areas in areas_of]


def raster_of(areas_of, cell):
    """(raster of labels, grid) for lists of areas, one list per label from 1."""
    loops = [loop for areas in areas_of for area in areas for loop in area]
    every = np.vstack(loops)
    grid = Grid(every.min(axis=0), every.max(axis=0), cell)
    return paint(areas_of, grid), grid


def _along(segments, along, normal, here, low, high, reach):
    """(offset, shared length) of the segments that run beside part of a line."""
    found = []
    for a, b in segments:
        length = np.hypot(*(b - a))
        if length < 0.3 or abs((b - a) @ normal) > 0.07 * length:
            continue
        t = sorted((a @ along, b @ along))
        shared = min(t[1], high) - max(t[0], low)
        at = (a + b) @ normal / 2
        if shared > 0.2 and abs(at - here) <= reach:
            found.append((float(at), float(shared)))
    return found


def paint(areas_of, grid):
    """Raster of labels from 1, one for each list of areas."""
    x, y = (grid.origin[k] + (np.arange(grid.shape[k]) + 0.5) * grid.cell for k in (0, 1))
    xy = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1).reshape(-1, 2)
    labels = np.zeros(len(xy), int)
    for number, areas in enumerate(areas_of, 1):
        for area in areas:
            covered = inside(area[0], xy)
            for hole in area[1:]:
                covered &= ~inside(hole, xy)
            labels[covered] = number
    return labels.reshape(grid.shape)


def tidy_floors(floors_of, groups, axis, smallest, arcs_of=None):
    """Give floors long straight edges.

    groups lists the storeys whose floors lie side by side, so that they keep a common edge.
    A gap less than a metre wide is filled: it is a cupboard or a wall that was not seen.
    arcs_of: for each storey, the arcs that its floors may end on.
    """
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])
    result = list(floors_of)
    for group in groups:
        turned = [[[loop @ turn.T for loop in area] for area in floors_of[k]] for k in group]
        if not any(turned):
            continue
        labels, grid = raster_of(turned, 0.05)
        reach = int(0.5 / grid.cell)
        far = ndimage.distance_transform_edt(np.pad(labels, reach + 1) == 0)
        grown = ndimage.distance_transform_edt(far <= reach)[reach + 1 : -reach - 1, reach + 1 : -reach - 1]
        gaps = (labels == 0) & (grown > reach)
        nearest = ndimage.distance_transform_edt(labels == 0, return_distances=False, return_indices=True)
        labels[gaps] = labels[tuple(nearest)][gaps]
        edges = [side for areas in turned for area in areas for loop in area for side in sides(loop)]
        arcs = distinct([arc.turned(turn) for k in group for arc in arcs_of[k]]) if arcs_of else []
        edges = without_arcs(edges, arcs)
        tidied = tidy(labels, grid, choose_lines(edges, FLOOR_STEP), FLOOR_PRICE, smallest=smallest, arcs=arcs)
        tidied = settle(tidied, edges, FLOOR_STEP + 0.05, arcs)
        for k, areas in zip(group, tidied):
            result[k] = [[loop @ turn for loop in area] for area in areas]
    return result

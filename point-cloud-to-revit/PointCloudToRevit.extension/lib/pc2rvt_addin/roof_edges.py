"""Sorts the edges of roofs into eaves, rakes, ridges, hips and valleys. Nothing here depends on Revit.

Lengths are in metres. A face is a top face of a roof: {"normal": (x, y, z), "loops": loops}, each loop a list of
edges {"key": anything, "points": corners in 3D}, one after the other. A curved edge has more than two points.
"""
from __future__ import division

import math

SHORTEST = 0.3  # shorter edges get nothing
LEVEL = 0.02  # rise over run up to which an edge counts as level
FLAT = 0.01  # rise over run up to which a face counts as flat
TOUCH = 0.05  # edges this close lie on each other
SAME_PLANE = 0.03  # rise over run by which two faces must differ to make a ridge or valley
HIGHER = 1.0  # a roof this far above an edge stands on a wall beside it
REACH = 0.35  # how far from the edge of a roof a wall may stand


def _along(a, b):
    """(unit vector, length) of a line in 3D."""
    d = [q - p for p, q in zip(a, b)]
    length = math.sqrt(sum(c * c for c in d))
    return ([c / length for c in d] if length else d), length


def _height(face, x, y):
    """Height of the plane of a face at a place in plan."""
    a, b, c = face["normal"]
    ox, oy, oz = face["loops"][0][0]["points"][0]
    return oz - (a * (x - ox) + b * (y - oy)) / c


def _inside(face, x, y):
    result = False
    for loop in face["loops"]:
        corners = [p for edge in loop for p in edge["points"][:-1]]
        for p, q in zip(corners, corners[1:] + corners[:1]):
            if (p[1] > y) != (q[1] > y) and x < p[0] + (y - p[1]) * (q[0] - p[0]) / (q[1] - p[1]):
                result = not result
    return result


def _middle(points):
    """The middle of the longest straight piece, and its level direction."""
    a, b = max(zip(points, points[1:]), key=lambda pair: _along(*pair)[1])
    level = math.hypot(b[0] - a[0], b[1] - a[1])
    if level < 0.01:
        return None
    return [(p + q) / 2 for p, q in zip(a, b)], ((b[0] - a[0]) / level, (b[1] - a[1]) / level)


def _outward(face, points):
    """True if the roof lies left of the edge, so that outside is on its right. None if neither side is clear."""
    found = _middle(points)
    if found is None:
        return None
    (x, y, _), (dx, dy) = found
    for step in (0.02, 0.005):
        left, right = _inside(face, x - dy * step, y + dx * step), _inside(face, x + dy * step, y - dx * step)
        if left != right:
            return left
    return None


def _shared(edge, other):
    """How much of an edge another one covers, as (from, to) along it, or None."""
    if edge["face"] is other["face"] or len(edge["points"]) > 2 or len(other["points"]) > 2:
        return None
    a, b = edge["points"]
    way, length = _along(a, b)
    ends = []
    for p in other["points"]:
        d = [m - n for m, n in zip(p, a)]
        t = sum(m * n for m, n in zip(d, way))
        if math.sqrt(max(sum(m * m for m in d) - t * t, 0.0)) > TOUCH:
            return None
        ends.append(t)
    low, high = max(0.0, min(ends)), min(length, max(ends))
    return (low, high) if high - low > 0.1 else None


def _total(parts):
    """Length covered by parts that may overlap."""
    total, end = 0.0, None
    for low, high in sorted(parts):
        if end is None or low > end:
            total += high - low
            end = high
        elif high > end:
            total += high - end
            end = high
    return total


def _free_kind(edge):
    """What an edge is that belongs to one slope only."""
    points, face = edge["points"], edge["face"]
    a, b, c = face["normal"]
    if math.hypot(a, b) / c < FLAT:
        return "flat"
    run = math.hypot(points[-1][0] - points[0][0], points[-1][1] - points[0][1])
    if run and abs(points[-1][2] - points[0][2]) / run > LEVEL:
        return "rake"
    ox, oy = edge["out"]
    # The normal of a slope leans downhill.
    return "eaves" if a * ox + b * oy > 0 else "head"


def sort_edges(faces):
    """The edges that can carry a gutter, barge or flashing.

    Each is {"key", "points", "length", "kind", "own", "other", "shared", "below"}. The roof lies left of it. kind is eaves,
    rake, head (the high end of a slope), flat, ridge, hip or valley. own and other are the normals of
    the faces that meet there, and shared is the part of a free edge that another roof covers. below is
    True where a higher roof begins beside the edge, so that there must be a wall.
    """
    edges = []
    for face in faces:
        for loop in face["loops"]:
            for edge in loop:
                points = [tuple(p) for p in edge["points"]]
                left = _outward(face, points)
                length = sum(_along(p, q)[1] for p, q in zip(points, points[1:]))
                if left is None or length < SHORTEST:
                    continue
                if not left:
                    points.reverse()
                dx, dy = _middle(points)[1]
                edges.append(
                    {"key": edge["key"], "points": points, "length": length, "face": face, "out": (dy, -dx)}
                )
    # Short ones first, so that a long edge along several others is split the way the others are.
    edges.sort(key=lambda edge: edge["length"])
    taken = dict((id(edge), []) for edge in edges)
    result = []

    def add(edge, kind, other=None, shared=0.0):
        result.append({
            "key": edge["key"], "points": [list(p) for p in edge["points"]], "length": edge["length"], "kind": kind,
            "own": list(edge["face"]["normal"]), "other": other and list(other["face"]["normal"]), "shared": shared,
            "below": other is None and _below_another(edge, faces),
        })

    for edge in edges:
        partners = [(other, _shared(edge, other)) for other in edges if other is not edge]
        partners = [(other, part) for other, part in partners if part]
        covered = _total([part for _, part in partners]) / edge["length"]
        if covered <= 0.5:
            add(edge, _free_kind(edge), shared=covered)
            continue
        if _total(taken[id(edge)]) > 0.5 * edge["length"]:
            continue  # its partners have been dealt with already
        other = max(partners, key=lambda item: item[1][1] - item[1][0])[0]
        back = _shared(other, edge)
        if back:
            taken[id(other)].append(back)
        taken[id(edge)].append((0.0, edge["length"]))
        x, y, _ = _middle(edge["points"])[0]
        ox, oy = edge["out"]
        inner = (x - ox, y - oy)
        turn = _height(other["face"], *inner) - _height(edge["face"], *inner)
        if abs(turn) < SAME_PLANE:
            continue
        a, b = edge["points"]
        level = abs(b[2] - a[2]) <= LEVEL * math.hypot(b[0] - a[0], b[1] - a[1])
        add(edge, ("ridge" if level else "hip") if turn > 0 else "valley", other)
    return result


def _below_another(edge, faces):
    """True if most of an edge runs into a higher part of the building, which has a roof of its own."""
    ox, oy = edge["out"]
    hits, count = 0, 0
    for a, b in zip(edge["points"], edge["points"][1:]):
        for k in range(5):
            x, y, z = [p + (k + 0.5) / 5 * (q - p) for p, q in zip(a, b)]
            x, y = x + REACH * ox, y + REACH * oy
            count += 1
            hits += any([
                face is not edge["face"] and _inside(face, x, y) and _height(face, x, y) > z + HIGHER for face in faces
            ])
    return hits > 0.5 * count


def beside_wall(edge, walls):
    """True if a wall that rises above the roof stands along the outside of most of an edge.

    walls is [(start, end, thickness, bottom, top)], with start and end as (x, y).
    """
    hits, count = 0, 0
    for a, b in zip(edge["points"], edge["points"][1:]):
        (dx, dy, _), length = _along((a[0], a[1], 0), (b[0], b[1], 0))
        if not length:
            continue
        for k in range(5):
            x, y, z = [p + (k + 0.5) / 5 * (q - p) for p, q in zip(a, b)]
            count += 1
            hits += any([
                bottom < z + 0.1 and top > z + 0.25 and any([
                    _in_strip(x + dy * out, y - dx * out, start, end, thickness)
                    for out in (0.02, REACH / 2, REACH)
                ])
                for start, end, thickness, bottom, top in walls
            ])
    return count > 0 and hits > 0.5 * count


def _in_strip(x, y, start, end, thickness):
    (dx, dy, _), length = _along((start[0], start[1], 0), (end[0], end[1], 0))
    if not length:
        return False
    along = (x - start[0]) * dx + (y - start[1]) * dy
    return 0 <= along <= length and abs((y - start[1]) * dx - (x - start[0]) * dy) <= thickness / 2


def frame_of(a, b):
    """(along, out, up) of a straight piece whose roof lies on its left. out, along and up are a right-handed set.

    out is level. up is square to the piece, so it leans on a rake.
    """
    along = _along(a, b)[0]
    level = math.hypot(along[0], along[1])
    out = (along[1] / level, -along[0] / level, 0.0)
    up = (out[1] * along[2], -out[0] * along[2], out[0] * along[1] - out[1] * along[0])
    return tuple(along), out, up


def chains(edges, reach=0.02):
    """Groups of edges that follow each other end to end, so that Revit mitres their corners. Lists of indexes."""
    left, result = list(range(len(edges))), []

    def near(p, q):
        return math.sqrt(sum((m - n) ** 2 for m, n in zip(p, q))) < reach

    while left:
        group = [left.pop(0)]
        for forward in (True, False):
            while True:
                tip = edges[group[-1 if forward else 0]]["points"]
                tip = (tip[-1], tip[0]) if forward else (tip[0], tip[-1])
                # Rakes on both sides of a gable run up and down, but always with the roof on the left.
                following = [k for k in left if near(edges[k]["points"][0 if forward else -1], tip[0])]
                if not following:
                    break
                left.remove(following[0])
                group.insert(len(group) if forward else 0, following[0])
        result.append(group)
    return result


def _boundary(p, outline):
    """Distance of a point from the line round an outline."""
    best = None
    for a, b in zip(outline, outline[1:] + outline[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        size = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size)) if size else 0.0
        off = math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)
        best = off if best is None else min(best, off)
    return best


def in_section(point, piece):
    """(out, up) of a 3D point, seen along a straight piece."""
    a, b = piece
    _, out, up = frame_of(a, b)
    d = [m - n for m, n in zip(point, a)]
    return sum(m * n for m, n in zip(d, out)), sum(m * n for m, n in zip(d, up))


def misplaced(vertices, pieces, outline, corners=None):
    """How far, in metres, a sweep is from where it should be.

    vertices are the 3D corners that Revit gave it, pieces the straight edges it follows, and outline is its
    section as (out, up) from the edge. corners are those of the outline that Revit has too, so without the
    points along arcs.
    """
    if not vertices:
        return float("inf")
    seen = [[in_section(v, piece) for piece in pieces] for v in vertices]
    stray = max(min(_boundary(p, outline) for p in places) for places in seen)
    missing = max(
        min(math.hypot(p[0] - q[0], p[1] - q[1]) for places in seen for p in places) for q in corners or outline
    )
    return max(stray, missing)


def drawn_as(outline, move):
    """The outline moved the opposite way from how Revit moved the last one.

    move is one of those that fit_moves found.
    """
    mirror, angle, (mx, my) = move
    c, s = math.cos(angle), math.sin(angle)
    result = []
    for x, y in outline:
        x, y = x - mx, y - my
        x, y = x * c + y * s, y * c - x * s
        result.append((-x if mirror else x, y))
    return result[::-1] if mirror else result


def fit_moves(drawn, seen, close=0.002):
    """How Revit may have moved a profile: [(mirrored first, turned by, shifted by)], best first.

    There are several for a symmetrical profile, which looks the same after more than one of them.

    drawn holds the corners as they were drawn, and seen those of the finished sweep in its section.
    """
    pairs = [(math.hypot(p[0] - q[0], p[1] - q[1]), p, q) for p in drawn for q in drawn]
    size, p, q = max(pairs, key=lambda item: item[0])
    found = []
    for mirror in (False, True):
        side = -1 if mirror else 1
        for a in seen:
            for b in seen:
                if abs(math.hypot(a[0] - b[0], a[1] - b[1]) - size) > close:
                    continue
                angle = math.atan2(b[1] - a[1], b[0] - a[0]) - math.atan2(q[1] - p[1], side * (q[0] - p[0]))
                c, s = math.cos(angle), math.sin(angle)
                shift = (a[0] - (side * p[0] * c - p[1] * s), a[1] - (side * p[0] * s + p[1] * c))
                worst = 0.0
                for x, y in drawn:
                    x, y = side * x * c - y * s + shift[0], side * x * s + y * c + shift[1]
                    worst = max(worst, min(math.hypot(x - m, y - n) for m, n in seen))
                if worst <= close:
                    found.append((worst, (mirror, angle, shift)))
    result = []
    found.sort(key=lambda item: item[0])
    for worst, move in found:
        if worst > found[0][0] + 0.0005:
            break
        if not any([
            move[0] == other[0] and abs((move[1] - other[1] + math.pi) % (2 * math.pi) - math.pi) < 0.01
            for other in result
        ]):
            result.append(move)
    return result

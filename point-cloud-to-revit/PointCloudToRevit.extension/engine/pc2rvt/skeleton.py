"""Divides a plan into roof slopes that all rise at the same pitch from level eaves.

The outline shrinks inwards at one speed, and the corners draw the hips, valleys and
ridges as they move. This is known as the straight skeleton. A gable end stands still.
"""

import numpy as np
from scipy.spatial import cKDTree

from .geometry import is_simple, polygon_area

TINY = 1e-6


class _Side:
    def __init__(self, a, b, moves):
        self.along = (b - a) / np.hypot(*(b - a))
        self.n = np.array([self.along[1], -self.along[0]])  # outwards
        self.speed = 1.0 if moves else 0.0


def _drift(before, after):
    """Speed and direction of the corner between two sides, or None if they are parallel."""
    matrix = np.array([before.n, after.n])
    if abs(np.linalg.det(matrix)) < 1e-3:
        return None
    return np.linalg.solve(matrix, [-before.speed, -after.speed])


def slopes(outline, moves):
    """Outline of the slope over each side of an anticlockwise outline, or None if it fails.

    moves tells for each side whether a slope starts there. Gables give None.
    """
    outline = np.asarray(outline, float)
    n = len(outline)
    own = [_Side(outline[k], outline[(k + 1) % n], moves[k]) for k in range(n)]
    arcs = [[(outline[k], outline[(k + 1) % n])] for k in range(n)]
    alias = list(range(n))

    def draw(a, b, *owners):
        if np.hypot(*(b - a)) > TINY:
            for k in owners:
                arcs[k].append((a, b))

    waiting = [[(k, outline[k]) for k in range(n)]]
    for _ in range(40 * n):
        if not waiting:
            break
        loop = _settled(waiting.pop(), own, alias, draw)
        if loop is None:
            return None
        if len(loop) < 3:
            continue
        m = len(loop)
        at = np.array([p for _, p in loop])
        drift = [_drift(own[loop[k - 1][0]], own[loop[k][0]]) for k in range(m)]
        if any(d is None for d in drift):
            return None
        soonest, event = np.inf, None
        for k in range(m):
            side = own[loop[k][0]]
            length = (at[(k + 1) % m] - at[k]) @ side.along
            closing = -(drift[(k + 1) % m] - drift[k]) @ side.along
            if closing > TINY and length / closing < soonest - TINY:
                soonest, event = length / closing, None
        for k in range(m):
            before, after = own[loop[k - 1][0]], own[loop[k][0]]
            if before.along[0] * after.along[1] - before.along[1] * after.along[0] > -TINY:
                continue  # only corners that point inwards can run into another side
            for j in range(m):
                if j in (k, (k - 1) % m):
                    continue
                side = own[loop[j][0]]
                gap = side.n @ (at[j] - at[k])  # how far the side is ahead
                closing = drift[k] @ side.n + side.speed
                if closing < TINY or gap < -TINY:
                    continue
                time = max(gap, 0) / closing
                if time > soonest - TINY:
                    continue
                here = at[k] + time * drift[k]
                start, end = at[j] + time * drift[j], at[(j + 1) % m] + time * drift[(j + 1) % m]
                if -TINY < (here - start) @ side.along and (here - end) @ side.along < TINY:
                    soonest, event = time, (k, j)
        if not np.isfinite(soonest):
            return None
        soonest = max(soonest, 0.0)
        moved = []
        for k in range(m):
            new = at[k] + soonest * drift[k]
            draw(at[k], new, loop[k - 1][0], loop[k][0])
            moved.append((loop[k][0], new))
        if event is None:
            waiting.append(moved)
            continue
        k, j = event
        corner = moved[k][1]
        # The corner k meets side j, which goes on in both halves.
        first = [(moved[j][0], corner)] + [moved[(j + 1 + i) % m] for i in range((k - j - 1) % m)]
        second = [moved[(k + i) % m] for i in range((j - k) % m + 1)]
        waiting += [first, second]
    if waiting:
        return None

    faces = [[] for _ in range(n)]
    for k in range(n):
        root = k
        while alias[root] != root:
            root = alias[root]
        faces[root] += arcs[k]
    result = []
    for k in range(n):
        if not moves[k] or alias[k] != k:
            result.append(None)
            continue
        loop = _chain(faces[k])
        if loop is None:
            return None
        result.append(loop)
    covered = sum(polygon_area(loop) for loop in result if loop is not None)
    if abs(covered - polygon_area(outline)) > 0.01 * covered + 0.05:
        return None
    return result


def _settled(loop, own, alias, draw):
    """The loop without sides that have shrunk to nothing or that meet in a ridge."""
    loop = list(loop)
    k = 0
    while k < len(loop) and len(loop) >= 2:
        m = len(loop)
        here, there = loop[k][1], loop[(k + 1) % m][1]
        if np.hypot(*(there - here)) < 1e-4:
            del loop[k]
            k = 0
            continue
        k += 1
    k = 0
    while k < len(loop) and len(loop) >= 3:
        m = len(loop)
        (i, before), (j, here), (_, after) = loop[k - 1], loop[k], loop[(k + 1) % m]
        p, q = own[i], own[j]
        if abs(p.along[0] * q.along[1] - p.along[1] * q.along[0]) > 1e-3:
            k += 1
            continue
        if p.along @ q.along > 0:
            if p.speed != q.speed:
                return None
            # Both have come onto one line and go on as one slope.
            alias[j] = i
            del loop[k]
        else:
            # Two opposite slopes meet in a ridge as far as the shorter one reaches.
            back, on = np.hypot(*(before - here)), np.hypot(*(after - here))
            if abs(back - on) < 1e-4:
                draw(here, after, i, j)
                loop[k] = None
                loop[k - 1] = None
                loop = [item for item in loop if item is not None]
                # The next side now starts where both ended.
            elif back < on:
                draw(here, before, i, j)
                loop[k] = (j, before)
                del loop[(k - 1) % m]
            else:
                draw(here, after, i, j)
                del loop[k]
        k = 0
    if len(loop) == 2:
        draw(loop[0][1], loop[1][1], loop[0][0], loop[1][0])
    return loop


def _chain(segments, near=0.02):
    """The closed outline made of segments in any order."""
    ends = np.array([p for segment in segments for p in segment])
    place = np.arange(len(ends))
    for a, b in sorted(cKDTree(ends).query_pairs(near)):
        place[place == place[b]] = place[a]
    follow = {}
    for k in range(len(segments)):
        a, b = place[2 * k], place[2 * k + 1]
        if a != b:
            # What was drawn twice, once from each side, lies inside the slope.
            if b in follow.get(a, ()):
                follow[a].remove(b)
                follow[b].remove(a)
            else:
                follow.setdefault(a, []).append(b)
                follow.setdefault(b, []).append(a)
    follow = {k: v for k, v in follow.items() if v}
    if not follow or any(len(v) != 2 for v in follow.values()):
        return None
    start = next(iter(follow))
    loop, here, last = [start], follow[start][0], start
    while here != start:
        loop.append(here)
        a, b = follow[here]
        here, last = (b if a == last else a), here
        if len(loop) > len(follow):
            return None
    if len(loop) != len(follow) or len(loop) < 3:
        return None
    points = ends[loop]
    if polygon_area(points) < 0:
        points = points[::-1]
    k = 0
    while k < len(points) and len(points) > 3:
        u, v = points[k] - points[k - 1], points[(k + 1) % len(points)] - points[k]
        if abs(u[0] * v[1] - u[1] * v[0]) < 1e-3 * np.hypot(*u) * np.hypot(*v):
            points, k = np.delete(points, k, axis=0), 0
        else:
            k += 1
    return points if is_simple(points) else None

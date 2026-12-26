"""Circular arcs: fitting them, finding them in outlines, and working along them.

Outlines stay lists of points everywhere. An arc in one is a run of short sides whose
corners lie on a circle, and `arcs_in` tells such runs from ordinary corners. The add-on
and the page for corrections use the same rule (see plan.py and markup.html).
"""

import numpy as np

STEP = np.radians(7.5)  # turn from one side of a drawn arc to the next
FEWEST = 4  # sides in a drawn arc
SMALLEST, LARGEST = 0.4, 60.0  # radius
FULLEST = np.radians(200)  # larger arcs are split, as Revit has no closed wall


class Arc:
    """An arc from start to end through a point on the way.

    Positions along it are measured from its start, and across it to its left, as for a wall.
    """

    def __init__(self, start, middle, end):
        self.start, self.middle, self.end = (np.array(p, float) for p in (start, middle, end))
        u, v = self.middle - self.start, self.end - self.start
        cross = u[0] * v[1] - u[1] * v[0]
        if abs(cross) < 1e-9:
            raise ValueError("The points of an arc lie on a line.")
        a, b = u @ u, v @ v
        off = np.array([v[1] * a - u[1] * b, u[0] * b - v[0] * a]) / (2 * cross)
        self.centre = self.start + off
        self.radius = float(np.hypot(*off))
        self.left = 1.0 if cross > 0 else -1.0  # 1 when it turns to the left
        first, way, last = (np.arctan2(*(p - self.centre)[::-1]) for p in (self.start, self.middle, self.end))
        self.sweep = float((self.left * (last - first)) % (2 * np.pi))
        self._heading = first + self.left * self.sweep / 2
        self.length = self.radius * self.sweep

    def at(self, along, across=0.0):
        """Plan positions at these distances along and across."""
        angle = self._heading + self.left * (np.asarray(along, float) - self.length / 2) / self.radius
        radius = self.radius - self.left * np.asarray(across, float)
        return self.centre + np.stack([radius * np.cos(angle), radius * np.sin(angle)], axis=-1)

    def local(self, xy):
        """(along, across) of plan positions. The seam is opposite the middle of the arc."""
        off = np.asarray(xy, float) - self.centre
        angle = self.left * (np.arctan2(off[..., 1], off[..., 0]) - self._heading)
        angle = (angle + np.pi) % (2 * np.pi) - np.pi
        return self.length / 2 + self.radius * angle, self.left * (self.radius - np.hypot(off[..., 0], off[..., 1]))

    def heading(self, along):
        """Direction of travel, in radians, at distances along the arc."""
        return self._heading + self.left * ((np.asarray(along) - self.length / 2) / self.radius + np.pi / 2)

    @property
    def sagitta(self):
        """Height of the arc over the line between its ends."""
        return self.radius * (1 - np.cos(min(self.sweep, np.pi) / 2))

    def part(self, low, high, across=0.0):
        return Arc(*self.at(np.array([low, (low + high) / 2, high]), across))

    def beside(self, across):
        """The arc at this distance to its left, with the same ends. None if there is none."""
        if self.radius - self.left * across < 0.05:
            return None
        return self.part(0.0, self.length, across)

    def turned(self, turn):
        return Arc(turn @ self.start, turn @ self.middle, turn @ self.end)

    def points(self, step=STEP):
        """Corners of the arc drawn with short sides."""
        count = max(FEWEST, int(np.ceil(self.sweep / step - 1e-6)))
        return self.at(np.linspace(0, self.length, count + 1))

    def near(self, xy, reach, past=0.0):
        """Which positions lie on the arc, or within reach of it."""
        along, across = self.local(xy)
        return (np.abs(across) <= reach) & (along >= -past) & (along <= self.length + past)


class Straight:
    """A straight line that can be used like an arc."""

    def __init__(self, start, end):
        self.start, self.end = np.array(start, float), np.array(end, float)
        off = self.end - self.start
        self.length = float(np.hypot(*off))
        self.direction = off / max(self.length, 1e-9)
        self.normal = np.array([-self.direction[1], self.direction[0]])

    def at(self, along, across=0.0):
        along, across = np.asarray(along, float)[..., None], np.asarray(across, float)[..., None]
        return self.start + along * self.direction + across * self.normal

    def local(self, xy):
        off = np.asarray(xy, float) - self.start
        return off @ self.direction, off @ self.normal

    def heading(self, along):
        return np.arctan2(self.direction[1], self.direction[0]) + np.zeros(np.shape(along))


def line_of(wall):
    """The centre line of a wall in a result, straight or curved."""
    if wall.get("middle"):
        return Arc(wall["start"], wall["middle"], wall["end"])
    return Straight(wall["start"], wall["end"])


def fit_circle(xy):
    """(centre, radius) by least squares, or None for points on a line."""
    middle = xy.mean(axis=0)
    x, y = (xy - middle).T
    a = np.column_stack([x, y, np.ones(len(x))])
    solved, _, rank, _ = np.linalg.lstsq(a, x**2 + y**2, rcond=1e-9)
    if rank < 3:
        return None
    centre = solved[:2] / 2
    radius = np.sqrt(max(solved[2] + centre @ centre, 0))
    for _ in range(5):
        # The fit above favours small circles, so finish with the true distances.
        off = np.column_stack([x, y]) - centre
        far = np.maximum(np.hypot(*off.T), 1e-9)
        j = np.column_stack([-off / far[:, None], -np.ones(len(far))])
        change = np.linalg.lstsq(j, -(far - radius), rcond=None)[0]
        if not np.isfinite(change).all() or np.hypot(*change[:2]) > 10 * radius:
            return None
        centre, radius = centre + change[:2], radius + change[2]
        if np.abs(change).max() < 1e-6:
            break
    return (centre + middle, float(radius)) if radius > 0 else None


def arc_through(xy, circle):
    """The arc of a circle that spans points given in order along it, or None."""
    centre, radius = circle
    angle = np.unwrap(np.arctan2(*(xy - centre).T[::-1]))
    low, high = (angle[0], angle[-1])
    if abs(high - low) < 1e-3 or abs(high - low) > 2 * np.pi - 1e-3:
        return None
    return Arc(*(centre + radius * np.array([np.cos(t), np.sin(t)]) for t in (low, (low + high) / 2, high)))


def _even(loop, step):
    """Points at even distances round a loop, which takes the raster steps out of it."""
    closed = np.vstack([loop, loop[:1]])
    far = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(closed, axis=0).T))])
    count = int(np.clip(far[-1] / step, 12, 600))
    fine = np.linspace(0, far[-1], count * 6, endpoint=False)
    points = np.column_stack([np.interp(fine, far, closed[:, k]) for k in (0, 1)])
    # Average over about 0.25 m.
    reach = max(1, int(0.125 / (far[-1] / len(fine))))
    total = np.cumsum(np.vstack([points[-reach - 1 :], points, points[:reach]]), axis=0)
    return ((total[2 * reach + 1 :] - total[: -2 * reach - 1]) / (2 * reach + 1))[::6], far[-1] / count


def _divide(xy, noise, prices=(10.0, 16.0)):
    """The cheapest division of a line of points into sides and arcs: [(first, end, is an arc)].

    Each side and each arc has its price, and so has the distance to the points.
    """
    n = len(xy)
    middle = xy.mean(axis=0)
    x, y = (xy - middle).T
    w = x**2 + y**2
    terms = np.column_stack([np.ones(n), x, y, x * x, x * y, y * y, w, w * x, w * y, w * w])
    sums = np.vstack([np.zeros(10), np.cumsum(terms, axis=0)])

    best, came, kind = np.full(n + 1, np.inf), np.zeros(n + 1, int), np.zeros(n + 1, int)
    best[0] = 0
    for j in range(3, n + 1):
        i = np.arange(0, j - 2)
        m, sx, sy, sxx, sxy, syy, sw, swx, swy, sww = (sums[j] - sums[i]).T
        cxx, cxy, cyy = sxx - sx * sx / m, sxy - sx * sy / m, syy - sy * sy / m
        line = (cxx + cyy) / 2 - np.sqrt(((cxx - cyy) / 2) ** 2 + cxy**2)
        px, py, pw = swx - sw * sx / m, swy - sw * sy / m, sww - sw * sw / m
        area = np.maximum(cxx * cyy - cxy**2, 1e-9)
        a, b = (px * cyy - py * cxy) / area, (py * cxx - px * cxy) / area
        size = (a / 2 - sx / m) ** 2 + (b / 2 - sy / m) ** 2 + (cxx + cyy) / m  # radius squared
        arc = np.maximum(pw - a * px - b * py, 0) / (4 * size)
        arc[(size > LARGEST**2) | (size < SMALLEST**2) | (m < 8)] = np.inf
        for number, (error, price) in enumerate(zip((line, arc), prices)):
            cost = best[i] + np.maximum(error, 0) / noise**2 + price
            k = int(cost.argmin())
            if cost[k] < best[j]:
                best[j], came[j], kind[j] = cost[k], k, number
    pieces, j = [], n
    while j > 0:
        pieces.insert(0, (came[j], j, kind[j]))
        j = came[j]
    return pieces


def traced_arcs(loop, noise=0.02, shortest=1.5, least_sweep=np.radians(35), least_rise=0.25):
    """Arcs in an outline traced from a raster, best explained with straight sides and arcs.

    noise is the usual distance between the trace and the true outline. The other limits
    keep out ragged edges that only look round.
    """
    xy, step = _even(np.asarray(loop, float), 0.08)
    # Start in a corner, or else anywhere.
    first = int(np.hypot(*(xy - xy.mean(axis=0)).T).argmax())
    xy = np.roll(xy, -first, axis=0)
    n = len(xy)
    pieces = _divide(xy, noise)
    runs = [np.arange(i, j) for i, j, curved in pieces if curved]
    if len(runs) > 1 and pieces[0][2] and pieces[-1][2]:
        # One arc may lie on either side of the place where the outline was cut open.
        whole = np.concatenate([runs[-1], runs[0]])
        circle = fit_circle(xy[whole])
        if circle and np.abs(np.hypot(*(xy[whole] - circle[0]).T) - circle[1]).mean() < 1.5 * noise:
            runs = [whole] + runs[1:-1]
    found = []
    for run in runs:
        circle = fit_circle(xy[run])
        if circle is None or not SMALLEST <= circle[1] <= LARGEST:
            continue
        arc = arc_through(xy[run], circle)
        off = np.abs(np.hypot(*(xy[run] - circle[0]).T) - circle[1])
        if arc and arc.length >= shortest and arc.sweep >= least_sweep and arc.sagitta > least_rise:
            if np.sqrt((off**2).mean()) < 1.5 * noise:
                found.append(_full_length(arc, np.asarray(loop, float), 2 * noise))
    return found


def _full_length(arc, loop, reach):
    """The arc, with its ends moved on as far as the outline follows its circle."""
    on = np.abs(arc.local(loop)[1]) < reach
    ends = []
    for tip in (arc.start, arc.end):
        k = int(np.hypot(*(loop - tip).T).argmin())
        best = None
        for step in (-1, 1):
            walk = (k + step * np.arange(len(loop))) % len(loop)
            off = np.flatnonzero(~on[walk])
            last = loop[walk[max(int(off[0]) - 1, 0)]] if len(off) else tip
            past = arc.local(last)[0]
            past = -past if tip is arc.start else past - arc.length
            if 0 < past < 0.25 * arc.length and (best is None or past > best):
                best = float(past)
        ends.append(best or 0.0)
    if sum(ends) + arc.length > 1.98 * np.pi * arc.radius:
        return arc
    return arc.part(-ends[0], arc.length + ends[1])


def split_stroke(stroke, wobble):
    """A freehand stroke as straight and curved parts: [(start, middle or None, end)]."""
    points = np.asarray(stroke, float)
    far = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
    if far[-1] < 0.1:
        return []
    even = np.linspace(0, far[-1], int(np.clip(far[-1] / max(0.05, wobble / 2), 12, 400)))
    xy = np.column_stack([np.interp(even, far, points[:, k]) for k in (0, 1)])
    parts = []
    for i, j, bent in _divide(xy, wobble, (6.0, 9.0)):
        own = xy[i:j]
        circle = fit_circle(own) if bent else None
        arc = arc_through(own, circle) if circle else None
        if arc and arc.sweep > np.radians(20) and arc.sagitta > 2 * wobble:
            parts.append(arc)
            continue
        middle = own.mean(axis=0)
        _, vectors = np.linalg.eigh((own - middle).T @ (own - middle))
        along = vectors[:, 1] * np.sign(vectors[:, 1] @ (own[-1] - own[0]) or 1)
        parts.append(Straight(*(middle + ((tip - middle) @ along) * along for tip in (own[0], own[-1]))))
    result = []
    for part in parts:
        middle = part.middle if isinstance(part, Arc) else None
        result.append([part.start, middle, part.end])
    # Parts that follow each other meet in a corner.
    for before, after in zip(result, result[1:]):
        corner = None
        if before[1] is None and after[1] is None:
            u, v, gap = before[2] - before[0], after[2] - after[0], after[0] - before[0]
            cross = u[0] * v[1] - u[1] * v[0]
            if abs(cross) > 0.2 * np.hypot(*u) * np.hypot(*v):
                corner = before[0] + (gap[0] * v[1] - gap[1] * v[0]) / cross * u
        if corner is None or np.hypot(*(corner - before[2])) > 0.5 + 4 * wobble:
            corner = (before[2] + after[0]) / 2
        before[2] = after[0] = corner
    return [tuple(part) for part in result]


def redraw(loop, arcs, reach=0.12):
    """The outline with the sides that run along an arc drawn as that arc."""
    loop = np.asarray(loop, float)
    for arc in arcs:
        n = len(loop)
        along, across = arc.local(loop)
        on = (np.abs(across) < reach) & (along > -reach) & (along < arc.length + reach)
        sides = np.array([on[k] and on[(k + 1) % n] and on_arc(loop[k], loop[(k + 1) % n], [arc], reach) is not None for k in range(n)])
        if not sides.any() or sides.all():
            continue
        start = next(k for k in range(n) if sides[k] and not sides[k - 1])
        count = next(m for m in range(1, n) if not sides[(start + m) % n])
        first, last = along[start], along[(start + count) % n]
        if count < 2 or abs(last - first) < max(0.3, 0.2 * arc.length):
            continue
        a, b = loop[start], loop[(start + count) % n]
        try:
            points = Arc(a, arc.at((first + last) / 2), b).points()
        except ValueError:
            continue
        rest = [loop[(start + count + m) % n] for m in range(1, n - count)]
        loop = np.vstack([points] + ([np.array(rest)] if rest else []))
    return loop


def distinct(arcs, reach=0.06):
    """The arcs without those that run along an earlier one."""
    kept = []
    for arc in arcs:
        spots = arc.at(np.linspace(0, arc.length, 15))
        if not any(other.near(spots, reach, 0.1).mean() > 0.7 for other in kept):
            kept.append(arc)
    return kept


def on_arc(a, b, arcs, reach):
    """The first arc that the side from a to b runs along, or None."""
    spots = np.array([a, (np.asarray(a) + b) / 2, b])
    for arc in arcs:
        if arc.near(spots, reach, 0.05).all():
            # A long side that only crosses a flat arc has another direction.
            along, _ = arc.local(spots)
            if abs(along[2] - along[0]) > 0.8 * np.hypot(*(spots[2] - spots[0])):
                return arc
    return None


def arcs_in(loop, slack=0.004):
    """Runs of corners in an outline that draw an arc, as lists of corner numbers.

    A whole circle comes as one run that ends where it starts.
    """
    p = np.asarray(loop, float)[:, :2]
    n = len(p)
    if n < FEWEST + 1:
        return []
    side = np.roll(p, -1, axis=0) - p
    size = np.hypot(*side.T)
    before = np.roll(side, 1, axis=0)
    turn = np.arctan2(before[:, 0] * side[:, 1] - before[:, 1] * side[:, 0], (before * side).sum(axis=1))
    gentle = (np.abs(turn) > np.radians(1)) & (np.abs(turn) < np.radians(16))

    def fits(run):
        if len(run) > n:
            return False
        inner = [turn[k] for k in run[1:-1]]
        if not all(gentle[k] for k in run[1:-1]) or min(inner) * max(inner) <= 0:
            return False
        a, m, b = p[run[0]], p[run[len(run) // 2]], p[run[-1]]
        if np.hypot(*(b - a)) < 1e-6:
            return False
        try:
            arc = Arc(a, m, b)
        except ValueError:
            return False
        spots = p[run]
        return bool((np.abs(np.hypot(*(spots - arc.centre).T) - arc.radius) < slack + 0.0005 * arc.radius).all())

    # Start where no arc can pass, if there is such a place.
    start = next((k for k in range(n) if not gentle[k]), 0)
    runs, k = [], 0
    while k + FEWEST <= n:
        run = [(start + k + i) % n for i in range(FEWEST + 1)]
        if not fits(run) or size[run[:-1]].max() > 4 * size[run[:-1]].min():
            k += 1
            continue
        while k + len(run) <= n and fits(run + [(run[-1] + 1) % n]):
            run.append((run[-1] + 1) % n)
        if len(run) == n and gentle.all():
            return [run + run[:1]]  # a whole circle
        runs.append(run)
        k += len(run) - 1
    return runs


def neat(loop, reach=0.1):
    """The outline with every arc drawn evenly, from corner to corner.

    Lines that crossed an arc leave extra corners on it, and a corner that belongs at the
    end of an arc can be a little past it.
    """
    loop = np.asarray(loop, float)
    runs = arcs_in(loop, 0.01)
    if not runs or runs[0][0] == runs[0][-1]:
        return loop
    apart = np.hypot(*(loop - np.roll(loop, 1, axis=0)).T) > 0.03
    if not apart.all():
        return neat(loop[apart], reach)
    n, items = len(loop), []
    for run in runs:
        arc = Arc(loop[run[0]], loop[run[len(run) // 2]], loop[run[-1]])
        last = items[-1] if items else None
        # A corner that lines left beside the arc does not end it.
        gap = (run[0] - last[1]) % n if last else n
        stray = [loop[(last[1] + k) % n] for k in range(1, gap)] if gap <= 2 else []
        if gap <= 2 and all(abs(arc.local(p)[1]) < 0.05 for p in stray) and (
            np.hypot(*(last[2].centre - arc.centre)) < 0.03 * arc.radius
        ):
            joined = Arc(last[2].start, last[2].end if last[2].length > arc.length / 3 else arc.start, arc.end)
            if joined.sweep > last[2].sweep:
                items[-1] = (last[0], run[-1], joined)
                continue
        items.append((run[0], run[-1], arc))
    free = set(range(n))
    for first, last, _ in items:
        free -= {(first + k) % n for k in range((last - first) % n + 1)}
    result = []
    for k, (first, last, arc) in enumerate(items):
        before, after = (first - 1) % n, (last + 1) % n
        start, end = arc.start, arc.end
        if before in free and np.hypot(*(loop[before] - start)) < reach:
            start = loop[before]
            free.discard(before)
        if after in free and np.hypot(*(loop[after] - end)) < reach:
            end = loop[after]
            free.discard(after)
        items[k] = (first, last, Arc(start, arc.at(arc.length / 2), end))
    for k, (first, last, arc) in enumerate(items):
        points = arc.points()
        if result and np.hypot(*(result[-1] - points[0])) < 1e-6:
            points = points[1:]
        result += list(points)
        there = items[(k + 1) % len(items)][0]
        result += [loop[(last + m) % n] for m in range(1, (there - last - 1) % n + 1) if (last + m) % n in free]
    if np.hypot(*(result[0] - result[-1])) < 1e-6:
        result.pop()
    result = np.array(result)
    before, after = polygon_area(loop), polygon_area(result)
    return result if before * after > 0 and abs(after - before) < 0.05 * abs(before) + 0.1 else loop


def polygon_area(loop):
    x, y = np.asarray(loop, float).T
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))

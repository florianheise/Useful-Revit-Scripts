"""Finds stairs: straight flights, winders, curved flights and the landings between them.

A chain of treads from treads.py starts each flight. A straight flight is then fitted as a
whole, with one rise and one going, to all points around it. That finds treads which are
hardly scanned, and shows where the flight begins and ends.
"""

import json
import os
import sys
from dataclasses import dataclass, field, replace

import numpy as np
from scipy.spatial import ConvexHull, cKDTree

from .geometry import surface_density, thin, trace_loops
from .job import load_points
from .stairs_page import write_stairs_page
from .treads import HIGHEST_RISE, LOWEST_RISE, find_chains

NARROWEST = 0.50  # stairs narrower than this are shelves or ladders
SMALLEST_GOING, LARGEST_GOING = 0.16, 0.50
MOST_HIDDEN = 3  # treads in a row that may be missing from the scan
FEWEST_RISERS = 3
UNEVEN = 0.015  # a step that differs more than this from the others is mentioned
LARGEST_LANDING = 14.0  # m2. Anything larger is a floor.
AT_LEVEL = 0.06  # a landing this close to a level of the model ends the stair there
TURNED = np.radians(8)  # between two risers that are not parallel
LEAST_TURN = np.radians(25)  # of a whole flight with winders or on a curve


@dataclass
class Flight:
    """Risers from the bottom up. Riser k leads to surface k, whose height is heights[k].

    heights[0] is the floor or landing below. lines[k - 1] holds the two ends of riser k,
    left and right as seen when going up.
    """

    heights: np.ndarray
    lines: np.ndarray  # risers x 2 x 2
    kind: str  # straight, curved or winding
    seen: list  # per surface, whether it was scanned
    details: dict = field(default_factory=dict)

    @property
    def risers(self):
        return len(self.lines)

    @property
    def width(self):
        return float(np.median(np.hypot(*(self.lines[:, 0] - self.lines[:, 1]).T)))

    def direction(self, last):
        """The way up at the first or the last riser."""
        left, right = self.lines[-1 if last else 0]
        across = (right - left) / np.hypot(*(right - left))
        return np.array([-across[1], across[0]])


def _right_of(up):
    return np.array([up[1], -up[0]])


def _slope(points):
    """The way up over treads: the fall line of the plane through them."""
    offset = points - points.mean(axis=0)
    fall = np.linalg.lstsq(offset[:, :2], offset[:, 2], rcond=None)[0]
    return fall / max(np.hypot(*fall), 1e-9)


def _turn(direction, angle):
    c, s = np.cos(angle), np.sin(angle)
    return np.array([c * direction[0] - s * direction[1], s * direction[0] + c * direction[1]])


def _front(points, up, spacing):
    """Front edge of a tread in bins across it: (position across, position along)."""
    along, across = points[:, :2] @ up, points[:, :2] @ _right_of(up)
    size = max(0.06, 2 * spacing)
    bins = np.floor((across - across.min()) / size).astype(int)
    order = np.lexsort((along, bins))
    first = np.flatnonzero(np.r_[True, np.diff(bins[order]) > 0])
    counts = np.diff(np.r_[first, len(order)])
    # Not the very first point, which can be noise.
    pick = order[first + np.minimum(counts // 12, 1)]
    good = counts >= max(2, 0.3 * np.median(counts))
    return across[pick][good], along[pick][good]


def _square_to(treads, up, spacing, sweep):
    """Turns the way up until the front edges of the treads run square to it."""
    best = None
    for step in (np.radians(2), np.radians(0.4)):
        middle = up if best is None else best[1]
        reach = sweep if best is None else np.radians(2)
        for angle in np.arange(-reach, reach + 1e-9, step):
            way = _turn(middle, angle)
            uneven, count = 0.0, 0
            for points in treads:
                along = _front(points, way, spacing)[1]
                if len(along) > 2:
                    uneven += np.minimum(np.abs(along - np.median(along)), 0.08).sum()
                    count += len(along)
            if count and (best is None or uneven / count < best[0] - 1e-6):
                best = uneven / count, way
    return up if best is None else best[1]


def _line_fit(k, values, tolerance):
    """(start, step) of a line through values at whole numbers k, without outliers."""
    k, values = np.asarray(k, float), np.asarray(values, float)
    i, j = np.triu_indices(len(k), 1)
    step = float(np.median((values[j] - values[i]) / (k[j] - k[i])))
    start = float(np.median(values - step * k))
    near = np.abs(values - start - step * k) < tolerance
    if near.sum() >= 3:
        step, start = np.polyfit(k[near], values[near], 1)
    return float(start), float(step)


class _Steps:
    """A straight flight as a repeating pattern: surface k has height base + k * rise, and
    its front edge lies at front + k * going along the way up."""

    def __init__(self, points, spacing, up, treads, numbers):
        self.points, self.spacing, self.up = points, spacing, up
        self.base, self.rise = _line_fit(numbers, [np.median(t[:, 2]) for t in treads], 0.02)
        fronts = [np.median(_front(t, up, spacing)[1]) for t in treads]
        self.front, self.going = _line_fit(numbers, fronts, 0.05)
        ends = np.array([np.percentile(t[:, :2] @ _right_of(up), (2, 98)) for t in treads])
        self.left, self.right = float(np.percentile(ends[:, 0], 25)), float(np.percentile(ends[:, 1], 75))
        self._project()

    def _project(self):
        along, across = self.points[:, :2] @ self.up, self.points[:, :2] @ _right_of(self.up)
        near = (across > self.left - 0.8) & (across < self.right + 0.8)
        self.along, self.across, self.z = along[near], across[near], self.points[near, 2]

    @property
    def sound(self):
        return (
            LOWEST_RISE <= self.rise <= HIGHEST_RISE
            and SMALLEST_GOING <= self.going <= LARGEST_GOING
            and self.right - self.left >= NARROWEST - 0.1
        )

    def _between(self, low, high):
        return (
            (self.along > low) & (self.along < high)
            & (self.across > self.left + 0.06) & (self.across < self.right - 0.06)
        )

    def _covered(self, low, high, height, slack):
        """Share of a strip of the plan that has points at the height."""
        near = self._between(low, high)
        near[near] = np.abs(self.z[near] - height) < slack
        cell = 1.5 * self.spacing
        cells = np.unique(np.floor(np.column_stack([self.along[near], self.across[near]]) / cell), axis=0)
        return len(cells) * cell**2 / max((high - low) * (self.right - self.left - 0.12), 1e-6)

    def has_tread(self, k):
        """Whether the points show surface k, rather than a wall or clutter at that height."""
        height, start = self.base + k * self.rise, self.front + k * self.going
        if self._covered(start, start + self.going, height, 0.02) < 0.12:
            return False
        near = self._between(start + 0.04, start + self.going - 0.03)
        off = self.z[near] - height
        around = np.abs(off) < 0.6 * self.rise
        return bool(around.any()) and (np.abs(off[around]) < 0.025).mean() > 0.4

    def floor_at(self, k, above):
        """Height of a floor or landing that is surface k, or None if it is a tread or nothing.

        above tells whether it would lie at the upper end of the flight. A tread is one going
        deep. A floor runs on.
        """
        height = self.base + k * self.rise
        if above:
            low = self.front + k * self.going + 1.15 * self.going
        else:
            low = self.front + (k + 1) * self.going - 2.2 * self.going
        high = low + 1.05 * self.going
        off = self.z[self._between(low, high)] - height
        # The first and the last step often differ, because floors get another finish later.
        reach = 0.4 * self.rise
        around = (np.abs(off) < 0.6 * self.rise).sum()
        off = off[np.abs(off) < reach]
        if len(off) < 4:
            return None
        counts, edges = np.histogram(off, np.arange(-reach, reach + 0.01, 0.01))
        peak = edges[np.convolve(counts, np.ones(3), "same").argmax()] + 0.005
        level = np.abs(off - peak) < 0.02
        # A wall has points at every height.
        if level.sum() < 0.4 * around:
            return None
        found = height + float(np.median(off[level]))
        covered = self._covered(low, high, found, 0.02)
        # Where the next tread should be, there must be more of a floor than of that tread.
        tread = self._covered(low, high, height + (self.rise if above else -self.rise), 0.02)
        return found if covered > max(0.14, tread) else None

    def search_going(self, numbers):
        """Look for the going and front edge that explain most points at the heights of the steps.

        For flights of which only pieces of a few treads were recognised at first.
        """
        size = 0.02
        near = (self.across > self.left) & (self.across < self.right)
        step = np.round((self.z - self.base) / self.rise)
        near &= (np.abs(self.z - self.base - step * self.rise) < 0.02) & (np.abs(step) <= 16)
        if not near.any():
            return
        low = self.along[near].min() - 1.0
        length = int((np.ptp(self.along[near]) + 2.0) / size) + 1
        cells = np.zeros((33, length + 1))
        np.add.at(cells, (step[near].astype(int) + 16, ((self.along[near] - low) / size).astype(int) + 1), 1)
        sums = np.cumsum(cells, axis=1)
        k = np.arange(-16, 17)
        middle = numbers[len(numbers) // 2]
        centre = self.front + (middle + 0.5) * self.going

        def count(start, going):
            return sums[k + 16, np.clip(((start + going - low) / size).astype(int), 0, length)] - sums[
                k + 16, np.clip(((start - low) / size).astype(int), 0, length)]

        best = None
        for going in np.arange(0.20, 0.38, 0.01):
            for shift in np.arange(-0.6, 0.61, 0.1) * going:
                front = centre + shift - (middle + 0.5) * going
                start = front + k * going
                on = count(start, going)
                # A wall or a floor has as many points beside the tread as on it.
                worth = np.maximum(on - np.maximum(count(start - going, going), count(start + going, going)), 0)
                score = np.minimum(worth, 2 * np.median(on[on > 0]) if (on > 0).any() else 0).sum()
                if best is None or score > best[0]:
                    best = score, front, going
        self.front, self.going = best[1:]

    def refit(self, treads):
        """Fit again to all points on the treads with these numbers."""
        if self.spacing < 0.035:
            self._straighten(sorted(treads))
        fronts, heights, numbers = [], [], []
        for k in treads:
            start, height = self.front + k * self.going, self.base + k * self.rise
            near = self._between(start - 0.09, start + self.going)
            near[near] = np.abs(self.z[near] - height) < 0.02
            if near.sum() < 4:
                continue
            numbers.append(k)
            heights.append(np.median(self.z[near]))
            fronts.append(np.percentile(self.along[near], 4))
        if len(numbers) >= 2:
            self.base, self.rise = _line_fit(numbers, heights, 0.015)
            self.front, self.going = _line_fit(numbers, fronts, 0.03)
        self.measure_width(numbers)

    def _straighten(self, treads):
        """Turn a little until the front edges run exactly square to the way up."""
        across, off = [], []
        for k in treads:
            start = self.front + k * self.going
            near = self._between(start - 0.09, start + self.going - 0.03)
            near[near] = np.abs(self.z[near] - self.base - k * self.rise) < 0.02
            size = max(0.06, 2 * self.spacing)
            bins = np.floor((self.across[near] - self.left) / size).astype(int)
            along = self.along[near]
            edge = np.array([[b, along[bins == b].min()] for b in np.unique(bins) if (bins == b).sum() > 2])
            if len(edge) > 4:
                across.append((edge[:, 0] - edge[:, 0].mean()) * size)
                off.append(edge[:, 1] - np.median(edge[:, 1]))
        if not across:
            return
        across, off = np.concatenate(across), np.concatenate(off)
        good = np.abs(off) < 0.05
        tilt = float((across[good] * off[good]).sum() / max((across[good] ** 2).sum(), 1e-9))
        if abs(tilt) > 0.05:
            return
        # Keep the middle of the flight in place.
        k = float(np.mean(treads))
        middle = (self.front + k * self.going) * self.up + (self.left + self.right) / 2 * _right_of(self.up)
        half = (self.right - self.left) / 2
        self.up = _turn(self.up, tilt)
        self.front = float(middle @ self.up) - k * self.going
        self.left, self.right = middle @ _right_of(self.up) - half, middle @ _right_of(self.up) + half
        self._project()

    def measure_width(self, treads, last=False):
        """From wall to edge. Part of a tread is often hidden, so the wider ones count."""
        size = max(0.02, self.spacing)
        edges = np.arange(self.left - 0.7, self.right + 0.7 + size, size)
        filled = np.zeros(len(edges) - 1)
        for k in treads:
            start = self.front + k * self.going
            near = (self.along > start + 0.02) & (self.along < start + self.going - 0.02)
            near[near] = np.abs(self.z[near] - self.base - k * self.rise) < 0.015
            filled += np.histogram(self.across[near], edges)[0] > 0
        middle = slice(np.searchsorted(edges, self.left), np.searchsorted(edges, self.right))
        usual = np.median(filled[middle]) if filled[middle].size else 0
        # In a coarse scan a wall beside the stair blurs into the treads.
        coarse = last and self.spacing >= 0.035
        wide = filled >= max(1, (0.6 if coarse else 0.3) * usual)
        gap = max(1, int(0.12 / size))
        at = np.searchsorted(edges, (self.left + self.right) / 2)
        ends = []
        for way in (-1, 1):
            last, empty, k = at, 0, at
            while 0 <= k < len(wide) and empty <= gap:
                last, empty = (k, 0) if wide[k] else (last, empty + 1)
                k += way
            ends.append(last)
        left, right = edges[ends[0]], edges[ends[1] + 1]
        tips, noise = [], 2 if self.spacing < 0.035 else 1
        for k in treads:
            start = self.front + k * self.going
            near = (self.along > start + 0.02) & (self.along < start + self.going - 0.02)
            near[near] = np.abs(self.z[near] - self.base - k * self.rise) < 0.015
            near &= (self.across >= left) & (self.across <= right)
            if near.sum() > 8:
                found = np.sort(self.across[near])
                tips.append((found[noise], found[-1 - noise]))
        if tips:
            tips = np.array(tips)
            share = 50 if coarse else 15
            left = max(left, np.percentile(tips[:, 0], share))
            right = min(right, np.percentile(tips[:, 1], 100 - share))
        if right - left >= NARROWEST - 0.1:
            self.left, self.right = float(left), float(right)

    def riser(self, k):
        along = self.front + k * self.going
        side = _right_of(self.up)
        return [along * self.up + self.left * side, along * self.up + self.right * side]


def _straight(points, chain, surfaces, spacing, levels):
    """The straight flight that a chain belongs to, or None if its treads turn."""
    numbers = [n for n, k in enumerate(chain) if surfaces[k].is_tread]
    best = None
    # A strip of a landing can look like a tread. So also try without the first or the last.
    for some in (numbers, numbers[1:], numbers[:-1]):
        if len(some) < 2:
            continue
        treads = [surfaces[chain[n]].points for n in some]
        slope = _slope(np.vstack(treads))
        ways = [_square_to(treads, slope, spacing, np.radians(24))]
        # Pieces of treads show the way up badly, but most stairs run along a wall.
        along_wall = _wall_direction(points, np.vstack(treads), slope)
        if along_wall is not None:
            ways.append(_square_to(treads, along_wall, spacing, np.radians(3)))
        for up in ways:
            for search in (False, True) if len(some) <= 4 else (False,):
                steps = _Steps(points, spacing, up, treads, some)
                if search:
                    steps.search_going(some)
                if not steps.sound or not _all_on(steps, treads, some):
                    continue
                flight = _whole_flight(steps, {n for n in some if steps.has_tread(n)}, levels)
                if flight and (best is None or sum(flight.seen) > sum(best.seen)):
                    best = flight
        if best and some is numbers:
            break
    return best


def _wall_direction(points, treads, up):
    """The direction of the walls near a stair that is closest to the way up, or None."""
    middle = np.median(treads, axis=0)
    near = points[(np.abs(points - middle) < (2.5, 2.5, 1.5)).all(axis=1)]
    # Cells of the plan with points at many heights are walls.
    cells, heights = np.floor(near[:, :2] / 0.05).astype(int), np.floor(near[:, 2] / 0.1)
    columns = np.unique(np.column_stack([cells, heights]), axis=0)[:, :2]
    columns, counts = np.unique(columns, axis=0, return_counts=True)
    walls = columns[counts >= 8] * 0.05
    if len(walls) < 20:
        return None
    best = None
    for angle in np.radians(np.arange(-45, 45, 1)):
        way = _turn(up, angle)
        lined = 0
        for side in (way, _right_of(way)):
            rows = np.bincount(np.floor((walls @ side - (walls @ side).min()) / 0.05).astype(int))
            lined += (rows.astype(float) ** 2).sum()
        if best is None or lined > best[0]:
            best = lined, way
    return best[1]


def _all_on(steps, treads, numbers):
    """Whether the treads lie in their places in the pattern. Those of a winder do not."""
    fitting = total = 0
    for n, tread in zip(numbers, treads):
        place = (tread[:, :2] @ steps.up - steps.front - n * steps.going) / steps.going
        fitting += ((place > -0.3) & (place < 1.3)).sum()
        total += len(tread)
    return fitting > (0.93 if len(treads) > 4 else 0.85) * total


def _reach_ends(steps, seen):
    """Follows the flight up and down to its floors. Returns (treads seen, ends, floor heights),
    or None if the pattern breaks down. Both dicts have the keys 1 for the top and -1 for the foot."""
    seen = set(seen)
    middle = sorted(seen)[len(seen) // 2]
    ends, floors = {}, {}
    for way in (1, -1):
        k, hidden = middle, 0
        ends[way] = middle
        while hidden <= MOST_HIDDEN:
            floor = steps.floor_at(k, way > 0)
            if floor is not None:
                ends[way], floors[way] = k, floor
                break
            if k in seen or steps.has_tread(k):
                hidden, ends[way] = 0, k
                if k not in seen:
                    seen.add(k)
                    steps.refit(sorted(seen))
                    if not steps.sound:
                        return None
            else:
                hidden += 1
            k += way
    treads = {
        k for k in seen
        if ends[-1] - (-1 not in floors) < k < ends[1] + (1 not in floors)
    }
    return treads, ends, floors


def _whole_flight(steps, seen, levels):
    for _ in range(2):  # the second time with the better fit from the first
        if len(seen) < 2:
            return None
        found = _reach_ends(steps, seen)
        if found is None or len(found[0]) < 2:
            return None
        seen, ends, floors = found
        steps.refit(sorted(seen))
        if not steps.sound:
            return None
        seen = {k for k in seen if steps.has_tread(k)}
    steps.measure_width(sorted(seen), last=True)
    if steps.right - steps.left < NARROWEST:
        return None
    for way in (1, -1):
        if way not in floors:
            ends[way] += _one_more(steps.base + ends[way] * steps.rise, way * steps.rise, levels)
    first, last = ends[-1], ends[1]
    heights = steps.base + steps.rise * np.arange(first, last + 1)
    heights[0] = floors.get(-1, heights[0])
    heights[-1] = floors.get(1, heights[-1])
    scanned = [-1 in floors, *[k in seen for k in range(first + 1, last)], 1 in floors]
    if last - first < FEWEST_RISERS or sum(scanned[1:-1]) < max(2, 0.4 * (last - first - 1)):
        return None
    lines = np.array([steps.riser(k) for k in range(first + 1, last + 1)])
    return Flight(heights, lines, "straight", scanned, {"going": steps.going, "rise": steps.rise})


def _one_more(height, step, levels):
    """Steps from the last scanned surface to the end: none if it lies at a level, else one."""
    return 0 if any(abs(height - level) < AT_LEVEL for level in levels) else int(np.sign(step))


def _riser_line(low, high, spacing):
    """Both ends of the front edge of the higher of two surfaces, left and right going up."""
    def beside(a, b):
        """Points of a that are close to b, so that a floor does not outweigh a tread."""
        if a.is_tread:
            return a.points
        away = cKDTree(b.points[:, :2]).query(a.points[:, :2], distance_upper_bound=0.4)[0]
        return a.points[np.isfinite(away)]

    lower, upper = beside(low, high), beside(high, low)
    up = _slope(np.vstack([lower, upper]))
    up = _square_to([upper], up, spacing, np.radians(20))
    side = _right_of(up)
    across, along = _front(upper, up, spacing)
    place = float(np.median(along))
    # The width comes from a tread, because a floor runs on at the sides.
    tread = upper if high.is_tread else lower
    strip = np.abs(tread[:, :2] @ up - place) < (0.12 if high.is_tread else 0.3)
    if strip.sum() < 3:
        return None
    left, right = np.sort(tread[strip, :2] @ side)[[1, -2]]
    return np.array([place * up + left * side, place * up + right * side])


def _angles(lines):
    """The way up at each riser, as angles without jumps."""
    across = lines[:, 1] - lines[:, 0]
    return np.unwrap(np.arctan2(across[:, 0], -across[:, 1]))


def _curved(heights, lines, seen, points):
    """A flight on a circle, or None if the treads do not fit one."""
    if len(lines) < 5:
        return None
    across = lines[:, 1] - lines[:, 0]
    normals = np.column_stack([-across[:, 1], across[:, 0]]) / np.hypot(*across.T)[:, None]
    offsets = (normals * lines[:, 0]).sum(axis=1)
    centre = np.linalg.lstsq(normals, offsets, rcond=None)[0]
    if np.median(np.abs(normals @ centre - offsets)) > 0.08:
        return None
    outward = lines.mean(axis=1) - centre
    angles = np.unwrap(np.arctan2(outward[:, 1], outward[:, 0]))
    k = np.arange(len(lines))
    start, step = _line_fit(k, angles, 0.12)
    if abs(step) < np.radians(2) or np.abs(angles - start - step * k).max() > 0.35 * abs(step) + 0.02:
        return None
    ends = np.hypot(*(lines - centre).transpose(2, 0, 1))
    inner, outer = np.median(ends.min(axis=1)), np.median(ends.max(axis=1))
    # In a square corner the treads reach further out than their risers do.
    reach = np.percentile(np.hypot(*(points[:, :2] - centre).T), 98)
    if reach - outer > 0.07 or outer - inner < NARROWEST:
        return None
    angles = start + step * k
    rays = np.column_stack([np.cos(angles), np.sin(angles)])
    # Going up anticlockwise, the centre is on the left.
    left, right = (inner, outer) if step > 0 else (outer, inner)
    lines = centre + np.stack([left * rays, right * rays], axis=1)
    details = {
        "centre": centre.tolist(), "inner": float(inner), "outer": float(outer),
        "start": float(start), "turn": float(step * (len(lines) - 1)),
        "going": float(abs(step) * (inner + outer) / 2),
    }
    return Flight(heights, lines, "curved", seen, details)


def _cross(p, d, q, e):
    """Where the line through p along d meets the line through q along e."""
    s = np.linalg.solve(np.column_stack([d, -np.asarray(e)]), np.asarray(q) - p)[0]
    return p + s * d


def _sections(lines, points):
    """Straight stretches of a turning flight, as (way up, left point, right point) of each."""
    angles = _angles(lines)
    breaks = np.flatnonzero(np.abs(np.diff(angles)) > TURNED) + 1
    groups = np.split(np.arange(len(lines)), breaks)
    sections = []
    for number, group in enumerate(groups):
        if len(group) == 1 and 0 < number < len(groups) - 1:
            continue
        angle = float(np.mean(angles[group]))
        up = np.array([np.cos(angle), np.sin(angle)])
        side = _right_of(up)
        left, right = np.median(lines[group, 0] @ side), np.median(lines[group, 1] @ side)
        sections.append([angle, up, left * side, right * side, group])
    # Stairs turn by right angles nearly always. The first section is the most reliable.
    for section in sections[1:]:
        quarter = sections[0][0] + np.pi / 2 * round((section[0] - sections[0][0]) / (np.pi / 2))
        if abs(section[0] - quarter) < np.radians(10):
            up = np.array([np.cos(quarter), np.sin(quarter)])
            side = _right_of(up)
            middle = lines[section[4]]
            section[:4] = [quarter, up, np.median(middle[:, 0] @ side) * side, np.median(middle[:, 1] @ side) * side]
    result = [sections[0]]
    for section in sections[1:]:
        before = result[-1]
        turn = section[0] - before[0]
        if abs(turn) > np.radians(120):
            # Half a turn in one go: the stretch in between has no parallel risers to show it.
            angle = before[0] + turn / 2
            up = np.array([np.cos(angle), np.sin(angle)])
            along = points[:, :2] @ before[1]
            far = np.percentile(along, 99.5)
            near = max((lines[before[4][-1]] @ before[1]).mean(), (lines[section[4][0]] @ before[1]).mean())
            outer, inner = far * before[1], near * before[1]
            left, right = (inner, outer) if turn > 0 else (outer, inner)
            # The two inner sides need some room between them.
            index = 2 if turn > 0 else 3
            apart = (section[index] - before[index]) @ up
            if apart < 0.04:
                before[index] = before[index] - up * (0.02 - apart / 2)
                section[index] = section[index] + up * (0.02 - apart / 2)
            result.append([angle, up, left, right, section[4][:0]])
        result.append(section)
    return result


def _along_chain(chain, place):
    """The point at a distance along a chain of lines."""
    sizes = np.hypot(*np.diff(chain, axis=0).T)
    for k, size in enumerate(sizes):
        if place <= size or k == len(sizes) - 1:
            return chain[k] + (chain[k + 1] - chain[k]) * min(place / size, 1.0)
        place -= size


def _on_chain(chain, line, end):
    """Distance along a chain where a riser meets it, closest to the end that was measured."""
    best, before = None, 0.0
    across = line[1] - line[0]
    for a, b in zip(chain, chain[1:]):
        size = np.hypot(*(b - a))
        way = (b - a) / size
        if abs(way[0] * across[1] - way[1] * across[0]) > 0.05 * np.hypot(*across):
            meet = _cross(a, way, line[0], across)
            place = float(np.clip((meet - a) @ way, 0, size))
            away = np.hypot(*(a + place * way - end)) + np.hypot(*(a + place * way - meet))
            if best is None or away < best[0]:
                best = away, before + place
        before += size
    return best[1]


def _winding(heights, lines, seen, points):
    """A flight whose treads turn a corner, or None if its sides cannot be drawn."""
    sections = _sections(lines, points)
    if len(sections) < 2:
        return None
    lines = lines.copy()
    for _, up, _, _, group in sections:
        for k in group:  # risers of a straight stretch are parallel
            lines[k] += ((lines[k].mean(axis=0) - lines[k]) @ up)[:, None] * up
    chains = []
    for index in (2, 3):
        end = index - 2
        first, last = sections[0], sections[-1]
        chain = [first[index] + (lines[0, end] @ first[1]) * first[1]]
        for a, b in zip(sections, sections[1:]):
            if abs(np.sin(b[0] - a[0])) < 0.17:
                return None
            chain.append(_cross(a[index], a[1], b[index], b[1]))
        chain.append(last[index] + (lines[-1, end] @ last[1]) * last[1])
        chains.append(np.array(chain))
    placed = np.empty_like(lines)
    for end, chain in enumerate(chains):
        size = float(np.hypot(*np.diff(chain, axis=0).T).sum())
        places = np.array([_on_chain(chain, line, line[end]) for line in lines])
        places[0], places[-1] = 0.0, size
        # Winders often meet in one point at the newel. Revit needs them a little apart.
        apart = min(0.01, size / (2 * len(lines)))
        for k in range(1, len(places)):
            places[k] = max(places[k], places[k - 1] + apart)
        for k in range(len(places) - 1, 0, -1):
            places[k - 1] = min(places[k - 1], places[k] - apart)
        placed[:, end] = [_along_chain(chain, p) for p in places]
    going = np.median(np.hypot(*np.diff(placed.mean(axis=1), axis=0).T))
    details = {"left": chains[0].tolist(), "right": chains[1].tolist(), "going": float(going)}
    return Flight(heights, placed, "winding", seen, details)


def _to_the_edges(surface, points, spacing):
    """The surface with the points along its edges, which do not look level by themselves."""
    near = points[np.abs(points[:, 2] - surface.z) < 0.012]
    away = cKDTree(surface.points[:, :2]).query(near[:, :2], distance_upper_bound=2.2 * spacing)[0]
    return replace(surface, points=near[np.isfinite(away)])


def _turning(points, chain, surfaces, spacing, levels):
    """A curved flight or one with winders, from the treads of a chain. All must have been scanned."""
    treads = [k for k in chain if surfaces[k].is_tread]
    if len(treads) < 3:
        return None
    surfaces = {k: _to_the_edges(surfaces[k], points, spacing) for k in chain}
    heights = np.array([surfaces[k].z for k in chain])
    rise = float(np.median(np.diff(heights)))
    if np.abs(np.diff(heights)[1:-1] - rise).max(initial=0) > 0.04:
        return None
    lines = [_riser_line(surfaces[a], surfaces[b], spacing) for a, b in zip(chain, chain[1:])]
    if any(line is None for line in lines):
        return None
    lines = np.array(lines)
    if np.median(np.hypot(*(lines[:, 0] - lines[:, 1]).T)) < NARROWEST:
        return None
    angles = _angles(lines)
    if abs(angles[-1] - angles[0]) < LEAST_TURN:
        return None
    seen = [True] * len(chain)
    points = np.vstack([surfaces[k].points for k in treads])
    flight = _curved(heights, lines, seen, points) or _winding(heights, lines, seen, points)
    if flight is None:
        return None
    if not SMALLEST_GOING * 0.8 <= flight.details["going"] <= LARGEST_GOING:
        return None
    flight.details["rise"] = rise
    return _with_ends(flight, surfaces[chain[0]].is_tread, surfaces[chain[-1]].is_tread, rise, levels)


def _with_ends(flight, below, above, rise, levels):
    """Adds the riser to a floor that was not scanned, below the first or above the last tread."""
    if below and _one_more(flight.heights[0], -rise, levels):
        # Its first tread was taken for the floor, and its front edge is not known.
        flight.heights = np.r_[flight.heights[0] - rise, flight.heights]
        flight.lines = np.concatenate([flight.lines[:1] - flight.details["going"] * flight.direction(False), flight.lines])
        flight.seen = [False] + flight.seen
    elif below:
        flight.seen[0] = True
    if above and _one_more(flight.heights[-1], rise, levels):
        flight.heights = np.r_[flight.heights, flight.heights[-1] + rise]
        flight.lines = np.concatenate([flight.lines, flight.lines[-1:] + flight.details["going"] * flight.direction(True)])
        flight.seen = flight.seen + [False]
    if flight.kind == "curved" and len(flight.lines) > 1:
        _curve_on(flight)
    elif flight.kind == "winding":
        flight.details["left"][0], flight.details["right"][0] = flight.lines[0].tolist()
        flight.details["left"][-1], flight.details["right"][-1] = flight.lines[-1].tolist()
    return flight


def _curve_on(flight):
    """Puts all risers of a curved flight back on its circle, after one was added at an end."""
    d = flight.details
    step = d["turn"] / (len(flight.lines) - 1 - (not flight.seen[0]) - (not flight.seen[-1]))
    d["start"] -= step * (not flight.seen[0])
    d["turn"] = step * (len(flight.lines) - 1)
    angles = d["start"] + step * np.arange(len(flight.lines))
    rays = np.column_stack([np.cos(angles), np.sin(angles)])
    left, right = (d["inner"], d["outer"]) if step > 0 else (d["outer"], d["inner"])
    flight.lines = np.array(d["centre"]) + np.stack([left * rays, right * rays], axis=1)


def _same_place(a, b):
    """Whether two flights are the same one, or partly so."""
    for k, line in enumerate(a.lines):
        middle = line.mean(axis=0)
        near = np.hypot(*(b.lines.mean(axis=1) - middle).T) < 0.5 * min(a.width, b.width)
        if (np.abs(b.heights[1:][near] - a.heights[k + 1]) < 0.06).any():
            return True
    return False


def find_flights(points, spacing, levels=(), log=print):
    surfaces, chains = find_chains(points, spacing)
    log("%d level surfaces, %d rows of treads" % (len(surfaces), len(chains)))
    found = []
    for chain in chains:
        flight = _straight(points, chain, surfaces, spacing, levels) or _turning(points, chain, surfaces, spacing, levels)
        if flight is not None:
            found.append(flight)
    # Two broken chains of one flight both lead to all of it. Keep the better one.
    flights = []
    for flight in sorted(found, key=lambda f: -sum(f.seen)):
        if not any(_same_place(flight, other) for other in flights):
            flights.append(flight)
    return surfaces, flights


@dataclass
class Landing:
    height: float
    outline: np.ndarray


def _landing(low, high, surfaces, spacing):
    """The landing between the top of one flight and the foot of the next, or None."""
    height = (low.heights[-1] + high.heights[0]) / 2
    arrive, leave = low.lines[-1], high.lines[0]
    up, onward = low.direction(True), high.direction(False)
    side = _right_of(up)
    # The second flight leaves from where the first arrives, or from further on.
    if (leave.mean(axis=0) - arrive.mean(axis=0)) @ up < -0.35:
        return None
    if (arrive.mean(axis=0) - leave.mean(axis=0)) @ onward > 0.35:
        return None
    ends = np.vstack([arrive, leave])
    reach = 1.5 * max(low.width, high.width) + 0.3
    if cKDTree(arrive).query(leave)[0].min() > 2 * reach:
        return None
    parts = [ends]
    tree = cKDTree(np.vstack([np.linspace(*arrive, 9), np.linspace(*leave, 9)]))
    for surface in surfaces:
        if abs(surface.z - height) > 0.03:
            continue
        near = tree.query(surface.points[:, :2], distance_upper_bound=reach)[0]
        if np.isfinite(near).any():
            parts.append(surface.points[:, :2])
    found = np.vstack(parts)
    along, across = found @ up, found @ side
    # Behind the first riser there can be a floor at the same height, but no landing.
    start = min((arrive @ up).mean(), (leave @ up).min())
    ahead = along > start - 0.05
    if (ahead[4:]).sum() < 4:
        return None
    along, across = along[ahead], across[ahead]
    far = max(np.percentile(along, 99.5), (ends @ up).max())
    left, right = min(np.percentile(across, 0.5), (ends @ side).min()), max(np.percentile(across, 99.5), (ends @ side).max())
    if (far - start) * (right - left) > LARGEST_LANDING:
        return None
    turn = up @ onward
    if min(abs(turn), abs(up[0] * onward[1] - up[1] * onward[0])) > 0.09:
        # The flights are not square to each other.
        outline = ConvexHull(found[ahead]).points[ConvexHull(found[ahead]).vertices]
        return Landing(height, outline)
    return Landing(height, _stepped(low, high, up, side, (start, far, left, right)))


def _stepped(low, high, up, side, box):
    """The rectangle of a landing without the parts that its two flights take up."""
    start, far, left, right = box
    cuts = []
    for line, way in ((low.lines[-1], -low.direction(True)), (high.lines[0], high.direction(False))):
        # The part of the plan on the far side of the riser belongs to the flight.
        along, across = line @ up, line @ side
        ahead, beside = way @ up, way @ side
        if abs(ahead) > abs(beside):
            place = along.mean()
            cuts.append([place, np.inf] if ahead > 0 else [-np.inf, place])
            cuts[-1] += [across.min(), across.max()]
        else:
            place = across.mean()
            cuts.append([along.min(), along.max()] + ([place, np.inf] if beside > 0 else [-np.inf, place]))

    def grid(low_end, high_end, values):
        """Sorted lines, without any that would leave a sliver."""
        kept = [low_end]
        for value in sorted(v for v in values if low_end < v < high_end):
            if value - kept[-1] > 0.06 and high_end - value > 0.06:
                kept.append(value)
        return np.array(kept + [high_end])

    rows = grid(start, far, [v for cut in cuts for v in cut[:2]])
    columns = grid(left, right, [v for cut in cuts for v in cut[2:]])
    t, w = np.meshgrid((rows[1:] + rows[:-1]) / 2, (columns[1:] + columns[:-1]) / 2, indexing="ij")
    keep = np.ones(t.shape, bool)
    for t0, t1, w0, w1 in cuts:
        keep &= ~((t > t0) & (t < t1) & (w > w0) & (w < w1))
    loops = trace_loops(keep)
    loop = max(loops, key=lambda p: abs(np.ptp(p[:, 0]) * np.ptp(p[:, 1]))).astype(int)
    before, after = loop - np.roll(loop, 1, axis=0), np.roll(loop, -1, axis=0) - loop
    loop = loop[before[:, 0] * after[:, 1] != before[:, 1] * after[:, 0]]
    return rows[loop[:, 0], None] * up + columns[loop[:, 1], None] * side


def join_flights(flights, surfaces, spacing, levels=()):
    """Stairs from the bottom up, as (flights, landings between them)."""
    joins = []
    for i, low in enumerate(flights):
        for j, high in enumerate(flights):
            height = low.heights[-1]
            if i == j or abs(height - high.heights[0]) > 0.04:
                continue
            if any(abs(height - level) < AT_LEVEL for level in levels):
                continue
            landing = _landing(low, high, surfaces, spacing)
            if landing is not None:
                away = np.hypot(*(low.lines[-1].mean(axis=0) - high.lines[0].mean(axis=0)))
                joins.append((away, i, j, landing))
    after, before = {}, {}
    for _, i, j, landing in sorted(joins, key=lambda join: join[0]):
        if i not in after and j not in before:
            after[i], before[j] = (j, landing), i
    stairs = []
    for k in range(len(flights)):
        if k in before:
            continue
        parts, landings = [flights[k]], []
        while k in after:
            k, landing = after[k]
            parts.append(flights[k])
            landings.append(landing)
        stairs.append((parts, landings))
    for parts, landings in stairs:
        _square_up(parts)
    return stairs


def _square_up(flights):
    """Makes straight flights exactly parallel or square to the longest one if they nearly are."""
    straight = [f for f in flights if f.kind == "straight"]
    if len(straight) < 2:
        return
    way = max(straight, key=lambda f: f.risers).direction(False)
    for flight in straight:
        own = flight.direction(False)
        off = np.arctan2(way[0] * own[1] - way[1] * own[0], way @ own)
        off -= np.pi / 2 * round(off / (np.pi / 2))
        if abs(off) < np.radians(1.5):
            middle = flight.lines.mean(axis=(0, 1))
            c, s = np.cos(-off), np.sin(-off)
            flight.lines = (flight.lines - middle) @ np.array([[c, s], [-s, c]]) + middle


def _describe(flights, landings):
    """One stair for stairs.json."""
    risers = sum(f.risers for f in flights)
    base, top = float(flights[0].heights[0]), float(flights[-1].heights[-1])
    rise = (top - base) / risers
    notes, first = [], 0
    result = {"base": base, "top": top, "risers": risers, "rise": rise, "flights": [], "landings": []}
    for number, flight in enumerate(flights):
        steps = np.diff(flight.heights)
        for k in np.flatnonzero(np.abs(steps - rise) > UNEVEN):
            notes.append("Riser %d was scanned %.0f mm high. Revit makes all of them %.0f mm."
                         % (first + k + 1, steps[k] * 1000, rise * 1000))
        hidden = [first + k for k, seen in enumerate(flight.seen) if not seen and 0 < k < flight.risers]
        if hidden:
            notes.append("Hidden in the scan and filled in: tread %s." % ", ".join("%d" % k for k in hidden))
        if not flight.seen[0] and number == 0:
            notes.append("The floor at the foot was not scanned. One riser down to it is assumed.")
        if not flight.seen[-1] and number == len(flights) - 1:
            notes.append("The floor at the top was not scanned. One riser up to it is assumed.")
        result["flights"].append(dict(
            flight.details, kind=flight.kind, first=first, risers=flight.risers, width=flight.width,
            lines=flight.lines.tolist(), scanned=[bool(s) for s in flight.seen],
        ))
        first += flight.risers
        if number < len(landings):
            result["landings"].append(
                {"step": first, "height": landings[number].height, "outline": landings[number].outline.tolist()}
            )
    result["notes"] = notes
    return result


def detect_stairs(points, levels=(), log=print):
    """All stairs in the points, as in stairs.json. levels are heights of levels in the model."""
    coarse = float(1 / np.sqrt(surface_density(thin(points, 0.02))))
    spacing = float(np.clip(1.1 * coarse, 0.02, 0.05))
    points = thin(points, spacing)
    surfaces, flights = find_flights(points, spacing, levels, log)
    stairs = [_describe(*stair) for stair in join_flights(flights, surfaces, spacing, levels)]
    stairs.sort(key=lambda s: (round(s["base"], 1), -s["risers"]))
    notes = []
    if coarse > 0.03:
        notes.append("The scan is coarse, with about %.0f mm between points, so sizes can be off by as much."
                     % (coarse * 1000))
    log("%d stairs" % len(stairs))
    return {"stairs": stairs, "notes": notes}


def run_stairs(folder, log=print):
    """Reads a job folder and writes stairs.json and stairs.html into it."""
    with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    points = load_points(folder)
    log("%d points read" % len(points))
    result = detect_stairs(points, job.get("levels") or (), log)
    write_stairs_page(os.path.join(folder, "stairs.html"), points, result)
    with open(os.path.join(folder, "stairs.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    return result


if __name__ == "__main__":
    run_stairs(sys.argv[1])

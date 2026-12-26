"""Finds the opening, bars and panes of a window from how far things lie behind the face of the wall.

A laser goes through glass, or comes back from it a little deeper than from the bars that hold
it. So a pane is an area with a closed edge all round, inside which there is nothing at the depth
of that edge. The opening in the wall is the same thing one step nearer: its edge is the wall.
Cutting the depths at one level after another therefore gives rectangles inside rectangles.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

from .door_wall import _fill, _lip, _raster, _runs

CELL = 0.01
STEP = 0.004  # between the depths at which the picture is cut
NEAREST, DEEPEST = -0.05, 0.30  # depths behind the face that can belong to a window
SMALLEST = 0.12  # least width and height of a pane
FULLNESS = 0.80  # least share of its rectangle that a pane must cover
EDGED = 0.65  # least share of each side that must be closed
SPECK = 40  # cells
SAME = 0.012  # rectangles this close are one
WIDEST_BAR = 0.20


@dataclass
class Hole:
    """A rectangle with a closed edge. Depths are behind the face, and count for its edge."""

    low: np.ndarray
    high: np.ndarray
    first: float  # the depths between which it was seen
    last: float
    cuts: int = 1
    inner: list = field(default_factory=list)

    @property
    def size(self):
        return self.high - self.low

    @property
    def area(self):
        return float(np.prod(self.size))

    def holds(self, other):
        return bool((other.low > self.low - SAME).all() and (other.high < self.high + SAME).all())

    def is_like(self, other):
        reach = 1.5 * CELL
        return bool(np.abs(other.low - self.low).max() < reach and np.abs(other.high - self.high).max() < reach)

    def panes(self):
        return [pane for hole in self.inner for pane in hole.panes()] or [self]


class Elevation:
    """The window as seen from one side of the wall: the nearest depth in every cell."""

    def __init__(self, across, up, depth, apart):
        self.origin = np.array([across.min(), up.min()])
        self.shape = tuple(np.ceil(np.array([np.ptp(across), np.ptp(up)]) / CELL).astype(int) + 1)
        kept = depth < DEEPEST
        self.x = np.column_stack([across, up])[kept]
        self.depth = depth[kept]
        ij = ((self.x - self.origin) / CELL).astype(int)
        # A cell in which things in front of the wall hide it counts as closed at every depth.
        self.front = np.full(self.shape, np.inf)
        np.minimum.at(self.front, (ij[:, 0], ij[:, 1]), self.depth)
        # In a scan with wide gaps between its points, whole cells can be empty by chance.
        self.gap = np.ones((apart, apart))
        self.apart = apart

    def closed(self, level):
        seen = self.front <= level
        if self.apart > 1:
            pad = self.apart
            seen |= ndimage.binary_closing(np.pad(seen, pad), self.gap)[pad:-pad, pad:-pad]
        return seen

    def holes(self):
        """All rectangles with a closed edge, one inside the other. Returns the outer ones."""
        found, before, cut = [], None, []
        for level in np.arange(NEAREST, DEEPEST, STEP):
            closed = self.closed(level)
            if before is None or (closed != before).any():
                before, cut = closed, self._cut(closed, level)
            else:
                # Nothing more came into view, so these are the same rectangles again.
                cut = [Hole(hole.low, hole.high, level, level) for hole in cut]
            for hole in cut:
                for other in found:
                    if other.is_like(hole):
                        other.last, other.cuts = level, other.cuts + 1
                        break
                else:
                    found.append(hole)
        # What shows at one or two depths only is noise.
        return _nest([hole for hole in found if hole.cuts >= 3])

    def _cut(self, closed, level):
        """The rectangles at one depth."""
        # Specks are dirt on the glass, or something behind it.
        label, _ = ndimage.label(closed)
        clear = ~closed | (np.bincount(label.ravel()) < SPECK)[label]
        holes = []
        # Something in front can hide a part of the edge, so that a pane is joined to what is
        # beside it. Taking away ever wider connections separates them.
        for wide in (3, 11, 25):
            kept = ndimage.minimum_filter(clear, wide, mode="constant", cval=0)
            label, _ = ndimage.label(ndimage.maximum_filter(kept, wide, mode="constant", cval=0))
            for k, where in enumerate(ndimage.find_objects(label), 1):
                hole = self._hole(closed, label[where] == k, where, level)
                if hole is not None and not any(other.is_like(hole) for other in holes):
                    holes.append(hole)
        return holes

    def _hole(self, closed, area, where, level):
        i0, i1, j0, j1 = where[0].start, where[0].stop, where[1].start, where[1].stop
        if min(i1 - i0, j1 - j0) * CELL < SMALLEST or min(i0, j0) < 2 or i1 > self.shape[0] - 2 or j1 > self.shape[1] - 2:
            return None
        # A few stray points at the rim must not decide the size.
        i, j = np.flatnonzero(area.mean(axis=1) > 0.5), np.flatnonzero(area.mean(axis=0) > 0.5)
        if not len(i) or not len(j):
            return None
        i0, i1, j0, j1 = i0 + i[0], i0 + i[-1] + 1, j0 + j[0], j0 + j[-1] + 1
        if min(i1 - i0, j1 - j0) * CELL < SMALLEST or area[i[0] : i[-1] + 1, j[0] : j[-1] + 1].mean() < FULLNESS:
            return None
        sides = (
            closed[i0 - 2 : i0, j0:j1].any(axis=0),
            closed[i1 : i1 + 2, j0:j1].any(axis=0),
            closed[i0:i1, j0 - 2 : j0].any(axis=1),
            closed[i0:i1, j1 : j1 + 2].any(axis=1),
        )
        if min(side.mean() for side in sides) < EDGED:
            return None
        low = self.origin + np.array([i0, j0]) * CELL
        return Hole(low, self.origin + np.array([i1, j1]) * CELL, level, level)

    def sharpen(self, hole):
        """Move the sides of a hole from the cells to the points at its edge."""
        near = self.depth <= hole.first + STEP
        x, other = self.x[near], self.x[near]
        low, high = hole.low.copy(), hole.high.copy()
        for k in (0, 1):
            beside = (other[:, 1 - k] > hole.low[1 - k] + 0.02) & (other[:, 1 - k] < hole.high[1 - k] - 0.02)
            for ends, way in ((low, -1), (high, 1)):
                ends[k] = _lip(x[beside, k], other[beside, 1 - k], ends[k], way)
        hole.low, hole.high = low, high
        for inner in hole.inner:
            self.sharpen(inner)

    def ring_depth(self, low, high, start, end):
        """Depth of the nearest surface start to end metres outside a rectangle, or None. Negative is inside it."""
        x = self.x
        outer = ((x > low - end) & (x < high + end)).all(axis=1)
        inner = ((x > low - start) & (x < high + start)).all(axis=1)
        chosen = self.depth[outer & ~inner]
        if len(chosen) < 30:
            return None
        # Scanned from both sides, bars show their front and their back.
        # Less than that is a neighbour.
        return surfaces(chosen, 0.3)[0]

    def ring_seen(self, low, high, reach=0.06, level=0.012):
        """Share of the edge just outside a rectangle that is level with the face of the wall."""
        shares = []
        a = np.round((low - self.origin) / CELL).astype(int)
        b = np.round((high - self.origin) / CELL).astype(int)
        wide = int(reach / CELL)
        face = np.abs(self.front) < level
        for k in (0, 1):
            grid = face if k == 0 else face.T
            along = slice(max(a[1 - k], 0), b[1 - k])
            for part in (slice(max(a[k] - wide, 0), max(a[k], 0)), slice(b[k], b[k] + wide)):
                strip = grid[part, along]
                shares.append(float(strip.any(axis=0).mean()) if strip.size else 0.0)
        return shares


def surfaces(depth, least=0.15):
    """Depths at which at least this share of the points lie, the nearest first."""
    row = np.floor((depth - depth.min()) / 0.004).astype(int)
    share = np.convolve(np.bincount(row), np.ones(3), "same") / len(depth)
    found = []
    for k in np.argsort(-share):
        middle = depth.min() + (k + 0.5) * 0.004
        if share[k] > least and all(abs(middle - other) > 0.02 for other in found):
            found.append(middle)
    return sorted(float(np.median(depth[np.abs(depth - middle) < 0.008])) for middle in found) or [float(np.median(depth))]


def _nest(holes):
    """Put every hole into the smallest one that holds it, and drop those that do not make a window."""
    holes = sorted(holes, key=lambda hole: -hole.area)
    outer = []
    for k, hole in enumerate(holes):
        around = [other for other in holes[:k] if other.holds(hole)]
        (around[-1].inner if around else outer).append(hole)
    for hole in reversed(holes):
        if hole.inner and not _fills(hole):
            hole.inner = []
    return outer


def _fills(hole):
    """True if the inner holes and bars between them take up the whole hole.

    Otherwise they are gaps in what came back from the glass, or from a blind.
    """
    clear = np.zeros(np.maximum(np.round(hole.size / CELL).astype(int), 1), bool)
    for inner in hole.inner:
        a = np.maximum(np.round((inner.low - hole.low) / CELL).astype(int), 0)
        b = np.round((inner.high - hole.low) / CELL).astype(int)
        clear[a[0] : b[0], a[1] : b[1]] = True
    # Every place must be within a bar's width of a pane, and bars must not take up most of it.
    far = ndimage.distance_transform_edt(np.pad(~clear, 1, constant_values=True))[1:-1, 1:-1] * CELL
    return bool(clear.mean() > 0.35 and far.max() < WIDEST_BAR * 1.2)


def groups(holes):
    """Holes that are only a bar apart belong to one window. Returns lists, the largest window first."""
    left, found = list(holes), []
    while left:
        group = [left.pop(0)]
        grown = True
        while grown:
            grown = False
            for hole in list(left):
                if any(_beside(hole, other) for other in group):
                    group.append(hole)
                    left.remove(hole)
                    grown = True
        found.append(group)
    return sorted(found, key=lambda group: -sum(hole.area for hole in group))


def _beside(a, b):
    """True if two holes lie side by side or one above the other, with at most a bar between them."""
    gap = np.maximum(a.low, b.low) - np.minimum(a.high, b.high)
    for k in (0, 1):
        shared = -gap[1 - k] / min(a.size[1 - k], b.size[1 - k])
        if -0.02 < gap[k] < 0.12 and shared > 0.8:
            return True
    return False


def grow(view, low, high):
    """Take the frame round panes that have no opening round them into the window.

    That is so when the frame is level with the wall. Returns (low, high, True for each side
    whose end was seen), sides in the order left, bottom, right, top.
    """
    ends, seen = [low.copy(), high.copy()], [[False, False], [False, False]]
    x, depth = view.x, view.depth
    for k in (0, 1):
        beside = (x[:, 1 - k] > low[1 - k]) & (x[:, 1 - k] < high[1 - k])
        for e, way in ((0, -1), (1, 1)):
            away = way * (x[:, k] - (low, high)[e][k])
            here = beside & (away > 0) & (away < 0.2)
            row = np.floor(away[here] / 0.005).astype(int)
            level = np.full(40, np.nan)
            for r in range(40):
                if (row == r).sum() >= 10:
                    level[r] = np.median(depth[here][row == r])
            # Each part of the frame ends with a step. After the last one comes the wall.
            steps = [
                r
                for r in range(2, 35)
                if abs(level[r : r + 2].mean() - level[r - 2 : r].mean()) > 0.002 and np.abs(level[r + 1 : r + 5]).max() < 0.006
            ]
            if steps:
                first = _runs(np.isin(np.arange(40), steps))[-1]
                ends[e][k] += way * 0.005 * np.mean([first[0], first[1] - 1])
                seen[e][k] = True
    return ends[0], ends[1], (*seen[0], *seen[1])


def trim_round(view, low, high):
    """Width and projection of the architrave round an opening, or None.

    "bottom" tells if it runs on below the opening, like a picture frame.
    """
    x, depth = view.x, view.depth
    found, bottom = [], False
    for k, edge, way in ((1, high[1], 1), (0, low[0], -1), (0, high[0], 1), (1, low[1], -1)):
        beside = (x[:, 1 - k] > low[1 - k]) & (x[:, 1 - k] < high[1 - k])
        away = way * (x[:, k] - edge)
        here = beside & (away > 0) & (away < 0.25) & (depth > -0.05) & (depth < 0.012)
        column = np.floor(away[here] / CELL).astype(int)
        level = np.array([np.median(depth[here][column == c]) if (column == c).sum() >= 10 else np.nan for c in range(25)])
        runs = _runs(_fill(np.nan_to_num(level) < -0.006, 1))
        if runs and runs[0][0] <= 2 and 2 <= runs[0][1] - runs[0][0] and runs[0][1] < 24:
            size = (runs[0][1] - runs[0][0]) * CELL, float(-np.nanmedian(level[slice(*runs[0])]))
            if k == 1 and way < 0:
                bottom = bool(found) and abs(size[0] - found[0][0]) < 0.025
            else:
                found.append(size)
        elif k == 1 and way > 0:
            return None  # an architrave has a top, but things that hang beside a window do not
    if len(found) < 2:
        return None
    return {
        "width": float(np.median([f[0] for f in found])),
        "projection": float(np.median([f[1] for f in found])),
        "bottom": bottom,
    }


def coverage(across, up, low, high):
    """Share of a rectangle in which there are points."""
    return float(_raster(across, up, (low[0], high[0]), (low[1], high[1]), 0.04, 0.04).mean())

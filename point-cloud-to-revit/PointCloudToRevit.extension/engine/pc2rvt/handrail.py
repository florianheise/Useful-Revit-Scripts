"""Finds out what kind of handrail an isolated piece of scan shows, and measures its parts.

The scan should hold one straight run: a handrail on a wall, or a balustrade, level or on a
stair. Parts that run along it, such as rails, panels and the wall behind, stay in the same
place when looked at along the run. That is how they are told from posts, balusters and
brackets, which only show up here and there.

Positions across the run are (u, v): u is level, positive to the left when looking along
the run, and v is square to both. Heights are measured straight up, as Revit does.

Usage: python -m pc2rvt.handrail <job folder>
"""

import json
import os
import sys

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from . import __version__
from .geometry import thin
from .handrail_page import notes, write_page
from .section import fit_section

CELL = 0.005  # across the run, when looking along it
SLICE = 0.010  # along the run
LARGEST = 0.17  # a rail is no wider or higher than this
SHORTEST = 0.5  # length of a run that can be measured
STEEPEST = 0.75  # upward part of the direction of a rail, about 48 degrees
MOST_POINTS = 60000  # used to find the direction


def _shapes(points, reach):
    """The surface around each of the thinned points: (points, sizes, axes), smallest first."""
    size = reach / 6
    sparse = thin(points, size)
    while len(sparse) > MOST_POINTS:
        size *= 1.25
        sparse = thin(points, size)
    i, j = cKDTree(sparse).query_pairs(reach, output_type="ndarray").T
    count = len(sparse)
    near = 1 + np.bincount(i, minlength=count) + np.bincount(j, minlength=count)

    def total(values):
        return (values + np.bincount(i, values[j], count) + np.bincount(j, values[i], count)) / near

    local = sparse - sparse.mean(axis=0)
    mean = np.stack([total(local[:, k]) for k in range(3)], axis=1)
    spread = np.empty((count, 3, 3))
    for a in range(3):
        for b in range(a + 1):
            spread[:, a, b] = spread[:, b, a] = (
                total(local[:, a] * local[:, b]) - mean[:, a] * mean[:, b]
            )
    sizes, axes = np.linalg.eigh(spread)
    keep = near >= 6
    return sparse[keep], sizes[keep], axes[keep]


def _directions(points):
    """Likely directions of the run, best first, each with the points that suggest it."""
    found, ways = [], []
    for reach in (0.06, 0.10, 0.15):
        sparse, sizes, axes = _shapes(points, reach)
        along = axes[:, :, 2]
        line = (sizes[:, 2] > 2.2 * sizes[:, 1]) & (np.abs(along[:, 2]) < STEEPEST)
        found.append(sparse[line])
        ways.append(along[line])
    found, ways = np.vstack(found), np.vstack(ways)
    left = np.ones(len(found), bool)
    result = []
    while len(result) < 5 and left.sum() >= 20:
        index = np.flatnonzero(left)
        trial = ways[index[np.linspace(0, len(index) - 1, min(len(index), 800)).astype(int)]]
        votes = (np.abs(trial @ ways[index].T) > np.cos(np.radians(5))).sum(axis=1)
        best = trial[votes.argmax()]
        members = index[np.abs(ways[index] @ best) > np.cos(np.radians(6))]
        way = np.linalg.eigh(ways[members].T @ ways[members])[1][:, 2]
        result.append((way, found[members]))
        left &= np.abs(ways @ way) < np.cos(np.radians(10))
    return result


def _frame(way):
    """Rows: along the run and up it, level across, and square to both."""
    way = way / np.linalg.norm(way)
    # Keep one sense, so that the same scan always gives the same left and right.
    if way[2] < -0.02 or (abs(way[2]) <= 0.02 and tuple(way[:2]) < (0, 0)):
        way = -way
    across = np.array([-way[1], way[0], 0]) / np.hypot(way[0], way[1])
    return np.array([way, across, np.cross(way, across)])


def _longest(t, gap):
    """Ends of the longest stretch without a gap."""
    t = np.sort(t)
    cuts = np.flatnonzero(np.diff(t) > gap)
    starts, ends = np.append(0, cuts + 1), np.append(cuts, len(t) - 1)
    k = (t[ends] - t[starts]).argmax()
    return float(t[starts[k]]), float(t[ends[k]])


def _line_up(way, members):
    """Turn the direction until it follows the straightest thing among these points."""
    for reach in (0.05, 0.03, 0.03):
        frame = _frame(way)
        local = members @ frame.T
        tree = cKDTree(local[:, 1:])
        tight = tree.query_ball_point(local[:, 1:], reach, return_length=True)
        near = np.hypot(*(local[:, 1:] - local[tight.argmax(), 1:]).T) < 1.5 * reach
        chosen = members[near]
        low, high = _longest(chosen @ frame[0], 0.3)
        chosen = chosen[(chosen @ frame[0] >= low) & (chosen @ frame[0] <= high)]
        if high - low < 0.3 or len(chosen) < 10:
            return None
        way = np.linalg.eigh(np.cov(chosen.T))[1][:, 2]
    return _frame(way), low, high


def _coverage(local, low, high):
    """How much of the run is filled at each place across it: (raster, origin)."""
    inside = (local[:, 0] >= low) & (local[:, 0] <= high)
    local = local[inside]
    origin = local[:, 1:].min(axis=0) - 3 * CELL
    cells = np.floor((local[:, 1:] - origin) / CELL).astype(int)
    slices = np.floor((local[:, 0] - low) / SLICE).astype(int)
    shape = tuple(cells.max(axis=0) + 4)
    count = slices.max() + 1
    filled = np.unique((slices * shape[0] + cells[:, 0]) * shape[1] + cells[:, 1])
    raster = np.zeros(shape, np.int32)
    # A cell counts as filled if it or a neighbour is. Once in each slice.
    for start in range(0, count, 50):
        part = filled[(filled >= start * shape[0] * shape[1]) & (filled < (start + 50) * shape[0] * shape[1])]
        stack = np.zeros((min(50, count - start),) + shape, bool)
        stack.reshape(-1)[part - start * shape[0] * shape[1]] = True
        raster += ndimage.maximum_filter(stack, size=(1, 3, 3)).sum(axis=0)
    return raster / count, origin


def _split_off_cap(mask):
    """A rail that lies on a panel or wall, as (cap, rest). None if the top is not wider."""
    rows = np.flatnonzero(mask.any(axis=0))
    widths = np.array([np.ptp(np.flatnonzero(mask[:, r])) + 1 for r in rows])
    top = rows[-1]
    for k in range(len(rows) - 1, -1, -1):
        depth = (top - rows[k]) * CELL
        if depth > LARGEST:
            return None
        below = widths[max(0, k - 12) : k + 1]
        if depth >= 0.015 and len(below) >= 6 and widths[k:].max() > 1.25 * np.median(below):
            if widths[k] <= 1.1 * np.median(below):
                cap = mask.copy()
                cap[:, : rows[k] + 2] = False  # the panel shows in the row above it as well
                return cap, mask & ~cap
    return None


def _stands_free(raster, part):
    """True if there is clearly less around a part than in it. A scrap of a thinly scanned
    wall or floor fails this, because the surface goes on at both ends."""
    near = ndimage.binary_dilation(part, iterations=2)
    around = ndimage.binary_dilation(near, iterations=3) & ~near
    # Balusters below a rail or a panel under it touch one side. Look at what is left.
    beyond = np.sort(raster[around])
    return beyond[int(0.97 * (len(beyond) - 1))] < 0.6 * np.quantile(raster[part], 0.75)


def _parts(raster, origin):
    """Things that run along: (kind, mask, low corner, high corner). Kind is rail or large."""
    found = []

    def add(mask, limit):
        # Two cells touching at a corner still belong together.
        labels, count = ndimage.label(mask & (raster >= limit), np.ones((3, 3)))
        for k in range(1, count + 1):
            part = labels == k
            index = np.argwhere(part)
            size = (np.ptp(index, axis=0) + 1) * CELL
            if len(index) < 4:
                continue
            if (size <= LARGEST).all():
                if not _stands_free(raster, part):
                    continue
                found.append(("rail", part, origin + index.min(axis=0) * CELL,
                              origin + (index.max(axis=0) + 1) * CELL))
                continue
            before = len(found)
            if limit < 0.8:
                add(part, limit + 0.15)
                # Rails joined by dense balusters come apart, a wall or a panel does not.
                if any(kind == "rail" for kind, *_ in found[before:]) and not any(
                    kind == "large" for kind, *_ in found[before:]
                ):
                    continue
                del found[before:]
            cap = _split_off_cap(part)
            for kind, piece in (("rail", cap[0]), ("large", cap[1])) if cap else (("large", part),):
                index = np.argwhere(piece)
                found.append((kind, piece, origin + index.min(axis=0) * CELL,
                              origin + (index.max(axis=0) + 1) * CELL))

    add(np.ones(raster.shape, bool), 0.45)
    return found


def _in_mask(uv, mask, origin):
    cells = np.floor((uv - origin) / CELL).astype(int)
    fits = ((cells >= 0) & (cells < mask.shape)).all(axis=1)
    result = np.zeros(len(uv), bool)
    result[fits] = mask[cells[fits, 0], cells[fits, 1]]
    return result


def _straighten(points, frame, low, high, mask, origin, level=True):
    """Turn the frame a little, so that one rail stays in the same place from end to end.

    level keeps the second axis horizontal.
    """
    for _ in range(2):
        local = points @ frame.T
        inside = (local[:, 0] >= low) & (local[:, 0] <= high) & _in_mask(local[:, 1:], mask, origin)
        local = local[inside]
        slices = np.floor((local[:, 0] - low) / 0.05).astype(int)
        rows = [
            np.append(np.median(local[slices == k, 0]), np.median(local[slices == k, 1:], axis=0))
            for k in np.unique(slices) if (slices == k).sum() >= 8
        ]
        if len(rows) < 5:
            return frame
        rows = np.array(rows)
        middle = rows[:, 0].mean()
        turn = []
        for k in (1, 2):
            keep = np.ones(len(rows), bool)
            for _ in range(3):
                line = np.polyfit(rows[keep, 0] - middle, rows[keep, k], 1)
                off = np.abs(rows[:, k] - np.polyval(line, rows[:, 0] - middle))
                keep = off <= max(0.002, 2 * np.median(off))
            turn.append(line[0])
        way = frame[0] + turn[0] * frame[1] + turn[1] * frame[2]
        if level:
            turned = _frame(way)
            # Positions along the run stay valid only if it keeps pointing the same way.
            frame = turned if turned[0] @ frame[0] > 0 else turned * [[-1], [-1], [1]]
        else:
            way = way / np.linalg.norm(way)
            across = np.cross(frame[2], way)
            across = across / np.linalg.norm(across)
            frame = np.array([way, across, np.cross(way, across)])
    return frame


def _split_large(parts, local, origin, rail):
    """(walls, panels) among the large upright parts, each as (mask, points across, low, high).

    A panel stands right below the rail. A wall is beside it, and usually goes on above it. The
    shadow of the rail can cut a wall in two, so its lower half alone counts as well.
    """
    walls, panels = [], []
    centre, half = rail["centre"][0], rail["width"] / 2
    for kind, mask, corner, far in parts:
        if kind != "large" or far[1] - corner[1] < 0.25:
            continue
        across = local[_in_mask(local[:, 1:], mask, origin), 1]
        if len(across) < 20 or np.ptp(np.quantile(across, [0.05, 0.95])) > 0.4:
            continue  # a floor or a flight of stairs
        beside = min(abs(np.quantile(across, q) - centre) for q in (0.05, 0.5, 0.95))
        if far[1] > rail["centre"][1] + rail["height"] / 2 + 0.08 or beside > half + 0.025:
            walls.append((mask, across, corner[1], far[1]))
        else:
            panels.append((mask, across, corner[1], far[1]))
    return walls, panels


def _without_sag(local):
    """Move each short piece of a rail to where the middle of the whole rail is."""
    pieces = np.floor((local[:, 0] - local[:, 0].min()) / 0.12).astype(int)
    usual = np.median(local[:, 1:], axis=0)
    moves = np.zeros((pieces.max() + 1, 2))
    for k in range(len(moves)):
        inside = pieces == k
        if inside.sum() >= 15:
            moves[k] = np.median(local[inside, 1:], axis=0) - usual
    moves = ndimage.median_filter(moves, size=(3, 1), mode="nearest")
    result = local.copy()
    result[:, 1:] -= np.clip(moves, -0.01, 0.01)[pieces]
    return result


def _section_of(local, mask, raster, origin):
    """Section of a rail, from the points around its cells.

    Each rail is straightened by itself first. A rail that is a few millimetres out of line with
    the others would otherwise be smeared into a thicker one.
    """
    wide = ndimage.binary_dilation(mask, iterations=2)
    columns, rows = np.nonzero(mask)
    lowest = rows.min()
    under = raster[columns.min() : columns.max() + 1, max(0, lowest - 5) : max(0, lowest - 2)]
    if under.size and under.max() > 0.3:
        wide[:, :lowest] = False  # a panel or close balusters go on below
    points = local[_in_mask(local[:, 1:], wide, origin)]
    low, high = local[:, 0].min(), local[:, 0].max()
    own = _straighten(points, np.eye(3), low, high, wide, origin, level=False)
    turned = points @ own.T
    raster, corner = _coverage(turned, turned[:, 0].min(), turned[:, 0].max())
    # Posts, balusters and brackets that touch it fill only a part of the length.
    chosen = _in_mask(turned[:, 1:], raster > 0.4 * raster.max(), corner)
    section = fit_section(turned[chosen, 1:])
    # A rail that sags between its posts is thicker than it should be, so try it without the sag.
    level = _without_sag(turned)
    raster, corner = _coverage(level, level[:, 0].min(), level[:, 0].max())
    chosen = _in_mask(level[:, 1:], raster > 0.4 * raster.max(), corner)
    other = fit_section(level[chosen, 1:])
    if other is not None and (section is None or other["error"] < 0.8 * section["error"]):
        section, turned = other, level
    if section is not None:
        # Back to the common frame, at the middle of the run.
        middle = own.T @ np.array([(low + high) / 2] + section["centre"])
        section["points"] = turned[:, 1:] - section["centre"]
        section["centre"] = [float(middle[1]), float(middle[2])]
    return section


def _top_of(section):
    """Height of the top of a section above the origin of (u, v), square to the run."""
    return section["centre"][1] + max(y for _, y in section["outline"])


def _uprights(s, u, w, start, span, bottom, top, skip):
    """Posts and balusters: [(position along, section, foot, head)], and how much of the run is solid.

    s is measured level along the run from start over span, u across, and w straight up from the line of the
    top rail. skip holds the heights between which other rails run.
    """
    chosen = (w > bottom) & (w < top)
    for low, high in skip:
        chosen &= (w < low) | (w > high)
    if chosen.sum() < 50:
        return [], 0.0, None
    s, u, w = s[chosen], u[chosen], w[chosen]
    step, rise = 0.005, 0.02
    columns = np.floor((s - start) / step).astype(int)
    length = int(span / step) + 1
    rows = np.floor((w - bottom) / rise).astype(int)
    filled = np.zeros((length, int(np.ceil((top - bottom) / rise)) + 1), bool)
    filled[columns, rows] = True
    filled = ndimage.maximum_filter(filled, size=(3, 1))
    heights = bottom + (np.arange(filled.shape[1]) + 0.5) * rise
    usable = (heights > bottom) & (heights < top)
    for low, high in skip:
        usable &= (heights < low - rise / 2) | (heights > high + rise / 2)
    share = filled[:, usable].mean(axis=1)
    solid = float((share > 0.5).mean())
    labels, count = ndimage.label(ndimage.binary_closing(np.pad(share > 0.5, 2), np.ones(3))[2:-2])
    found = []
    for k in range(1, count + 1):
        index = np.flatnonzero(labels == k)
        low, high = start + index[0] * step - 0.005, start + (index[-1] + 1) * step + 0.005
        if not 0.012 <= high - low <= 0.32:
            continue
        near = (s >= low) & (s <= high)
        # Leave out what only touches it at one height, such as a bracket.
        middle = np.median(u[near])
        near &= np.abs(u - middle) < 0.16
        section = fit_section(np.column_stack([s[near], u[near]]))
        if section is None or max(section["width"], section["height"]) > 0.3:
            continue
        found.append((section["centre"][0], section, float(np.quantile(w[near], 0.01)),
                      float(np.quantile(w[near], 0.99))))
    return found, solid, (s, u, w)


def _summary(uprights):
    """One description for uprights that look alike."""
    sections = [section for _, section, _, _ in uprights]
    shapes = ["round" if s["shape"] == "round" else "rectangle" for s in sections]
    shape = max(("rectangle", "round"), key=shapes.count)
    alike = [s for s, kind in zip(sections, shapes) if kind == shape]
    places = np.array(sorted(place for place, *_ in uprights))
    gaps = np.diff(places)
    spacing = None
    if len(gaps):
        # A baluster that was missed leaves a double gap.
        spacing = float(np.median(gaps[gaps < 1.5 * np.median(gaps)]))
    return {
        "shape": shape,
        "width": float(np.median([s["width"] for s in alike])),
        "depth": float(np.median([s["height"] for s in alike])),
        "count": len(uprights),
        "spacing": spacing,
        "offset": float(np.median([s["centre"][1] for s in sections])),
        "places": [float(p) for p in places],
        "foot": float(np.median([foot for _, _, foot, _ in uprights])),
        "seen": float(np.median([s["seen"] for s in alike])),
    }


def _sort_uprights(found):
    """(posts, balusters), either of which can be None."""
    if not found:
        return None, None
    sizes = np.array([max(s["width"], s["height"]) for _, s, _, _ in found])
    usual = np.median(sizes)
    wide = sizes > max(1.5 * usual, usual + 0.012)
    if wide.any():
        thin_ones = [f for f, w in zip(found, wide) if not w]
        thick = [f for f, w in zip(found, wide) if w]
        rest = _summary(thin_ones)
        if rest["spacing"] is not None and rest["spacing"] < 0.35:
            return _summary(thick), rest
    every = _summary(found)
    if every["spacing"] is not None and every["spacing"] < 0.35:
        return None, every
    return every, None


def _faces(u):
    """(thickness, middle) of a panel from the points on it. Thickness is None if only one side shows."""
    low, high = np.quantile(u, [0.03, 0.97])
    if high - low < 0.008:
        return None, float(np.median(u))
    low, high = (np.median(u[np.abs(u - edge) < 0.006]) for edge in (low, high))
    return float(high - low), float((low + high) / 2)


def _floor(points, s_of, w_of, near, top):
    """Height of the floor or of the line over the nosings of a stair, from the rail line."""
    sparse, sizes, axes = _shapes(points[near], 0.06)
    level = (np.abs(axes[:, 2, 0]) > 0.96) & (sizes[:, 0] < 0.008 ** 2) & (sizes[:, 1] > 0.25 * sizes[:, 2])
    s, w = s_of(sparse[level]), w_of(sparse[level])
    below = (w < top - 0.35) & (w > top - 1.5)
    s, w = s[below], w[below]
    if len(s) < 20:
        return None
    # The nosing is the highest point of each tread, seen along the slope of the rail.
    bins = np.floor((s - s.min()) / 0.32).astype(int)
    highest = []
    for k in np.unique(bins):
        heights = w[bins == k]
        if len(heights) >= 8:
            low, middle, high = np.quantile(heights, [0.03, 0.5, 0.97])
            highest.append(middle if high - low < 0.012 else high)
    return float(np.median(highest)) if highest else None


def _extent(local, mask, origin):
    """Where along the scan this rail starts and ends."""
    on_it = _in_mask(local[:, 1:], mask, origin)
    return _longest(local[on_it, 0], 0.12) if on_it.sum() > 1 else (0.0, 0.0)


def _measure(points, frame, low, high):
    """Everything about the run in this direction, or None if no rail runs along it."""
    raster, origin = _coverage(points @ frame.T, low, high)
    rails = [p for p in _parts(raster, origin) if p[0] == "rail"]
    if not rails:
        return None
    # The rail with the most points steers the rest.
    best = max(rails, key=lambda p: (raster * p[1]).sum())
    frame = _straighten(points, frame, low, high, ndimage.binary_dilation(best[1], iterations=2), origin)
    local = points @ frame.T
    # Turning moves the raster, so look for the rail again before following it to its ends.
    raster, origin = _coverage(local, low, high)
    rails = [p for p in _parts(raster, origin) if p[0] == "rail"]
    if not rails:
        return None
    best = max(rails, key=lambda p: (raster * p[1]).sum())
    low, high = _extent(local, best[1], origin)
    if high - low < 0.3:
        return None
    raster, origin = _coverage(local, low, high)
    parts = _parts(raster, origin)
    rails = [p for p in parts if p[0] == "rail"]
    if not rails:
        return None
    return frame, local, raster, origin, parts, rails, low, high


def detect_handrail(points, log=print):
    """What kind of handrail the points show. See the keys of the result at the end.

    Raises ValueError with a hint for the user if no handrail is found.
    """
    points = np.asarray(points, float)
    if len(points) < 500:
        raise ValueError("There are too few points in the section box to recognise a handrail.")
    shift = points.mean(axis=0)
    points = points - shift
    best, score = None, 0.0
    for way, members in _directions(points):
        lined = _line_up(way, members)
        if lined is None:
            continue
        frame, low, high = lined
        measured = _measure(points, frame, low, high)
        if measured is None:
            continue
        raster, rails, low, high = measured[2], measured[5], measured[6], measured[7]
        # The longest rail decides. Across a stair, every tread and riser gives a short one.
        value = (high - low) * max(raster[p[1]].max() for p in rails)
        if value > score:
            best, score = measured, value
    if best is None:
        raise ValueError(
            "No rail was found. Set the section box around one straight piece of the handrail, at "
            "least 1 m long, and leave out as much of the surroundings as you can."
        )
    frame, local, raster, origin, parts, rails, low, high = best
    if high - low < SHORTEST:
        raise ValueError(
            "Only {:.0f} mm of the rail could be followed. Make the section box longer.".format((high - low) * 1000)
        )
    log("A rail runs along %.2f m of the section box" % (high - low))
    slope = frame[0, 2] / np.hypot(*frame[0, :2])
    upright = np.hypot(*frame[0, :2])  # cosine of the slope
    inside = (local[:, 0] >= low) & (local[:, 0] <= high)
    local, points = local[inside], points[inside]

    measured = []
    for _, mask, corner, far in rails:
        section = _section_of(local, mask, raster, origin)
        if section is None or max(section["width"], section["height"]) < 0.008:
            continue
        measured.append((section, mask, corner, far))
    if not measured:
        raise ValueError("The rail has too few points to measure its cross-section.")
    measured.sort(key=lambda item: -_top_of(item[0]))
    top = measured[0][0]

    way = frame[0, :2] / upright
    level_of = lambda p: p[:, :2] @ way  # noqa: E731
    zero = top["centre"][1] / upright  # straight up from the origin to the middle of the rail
    height_of = lambda p: p[:, 2] - level_of(p) * slope - zero  # noqa: E731

    def height(section):
        return _top_of(section) / upright - zero

    walls, panels = _split_large(parts, local, origin, top)
    centre = top["centre"][0]
    s, u, w = level_of(points), local[:, 1], height_of(points)
    floor = _floor(points, level_of, height_of, np.abs(u - centre) < 0.7, height(top))
    if floor is not None:
        # Skirtings, strings and nosings are not rails.
        measured = [m for m in measured if m[0] is top or height(m[0]) > floor + 0.06]

    # Everything between the floor and the top rail, close to the plane of the rail.
    bottom = (floor if floor is not None else height(top) - 0.9) + 0.05
    near = np.abs(u - centre) < 0.12
    wall = None
    for mask, across, *_ in walls:
        # Only the part near the rail counts, because walls are seldom quite upright.
        close = u[_in_mask(local[:, 1:], mask, origin) & (np.abs(w) < 0.4)]
        face = float(np.median(close if len(close) >= 20 else across)) - centre
        if abs(face) < 0.35 and (wall is None or abs(face) < wall["distance"]):
            wall = {"side": "left" if face > 0 else "right", "distance": abs(face)}
    if wall:
        near &= (u - centre) * (1 if wall["side"] == "left" else -1) < wall["distance"] - 0.015
    skip = []
    for section, *_ in measured:
        # The points of a rail reach a little further than its shape.
        middle = section["centre"][1] / upright - zero
        half = section["height"] / 2 / upright + 0.012
        skip.append((middle - half, middle + half))
    found, solid, _ = _uprights(s[near], u[near], w[near], s.min(), np.ptp(s), bottom, skip[0][0], skip[1:])
    posts, balusters = _sort_uprights(found)

    panel = None
    for mask, across, foot, head in panels:
        if panel is None or head - foot > panel["top"] - panel["foot"]:
            thickness, middle = _faces(across)
            panel = {"thickness": thickness, "offset": middle,
                     "top": float(head / upright - zero), "foot": float(foot / upright - zero)}
    if panel is None and solid > 0.8:
        band = near & (w > bottom) & (w < skip[0][0])
        thickness, middle = _faces(u[band])
        panel = {"thickness": thickness, "offset": middle,
                 "top": float(skip[0][0]), "foot": float(bottom)}
    if panel:
        posts = balusters = None

    on_wall = wall is not None and not (posts or balusters or panel)
    if on_wall:
        kind = "wall"
    elif balusters:
        kind = "balusters"
    elif panel:
        kind = "panel"
    elif posts:
        kind = "posts"
    else:
        kind = "rail"

    # The plane of a balustrade is that of its posts, balusters or panel.
    plane = centre
    for part in (panel, balusters, posts):
        if part:
            plane = part["offset"]
            break
    if abs(plane - centre) < 0.012:
        plane = centre
    base = floor if floor is not None else height(top) - 0.9
    listed = []
    for k, (section, *_) in enumerate(measured):
        offset = section["centre"][0] - plane
        beside = section["width"] / 2 + 0.02
        role = "handrail" if on_wall else "top" if k == 0 else "handrail" if abs(offset) > beside else "rail"
        rail = {name: section[name] for name in
                ("shape", "width", "height", "radius", "outline", "seen", "sides", "error")}
        rail.update(role=role, offset=float(offset), top=float(height(section) - base))
        if on_wall:
            rail["clearance"] = max(0.0, wall["distance"] - (section["width"] / 2)
                                    + (section["centre"][0] - centre) * (-1 if wall["side"] == "left" else 1))
        listed.append(rail)
    for part in (posts, balusters):
        if part:
            part["offset"] -= plane
            part["foot"] -= base
            part["places"] = [p - level_of(points).min() for p in part["places"]]
    if panel:
        panel["offset"] -= plane
        panel["top"] -= base
        panel["foot"] -= base

    pictures = {
        "sections": [m[0]["points"] for m in measured],
        "side": np.column_stack([s - s.min(), w - base])[np.abs(u - centre) < 0.35],
    }
    result = {
        "engine": __version__,
        "kind": kind,
        "length": float(high - low),
        "slope": float(np.degrees(np.arctan(slope))),
        "floor_found": floor is not None,
        "rails": listed,
        "posts": posts,
        "balusters": balusters,
        "panel": panel,
        "wall": wall,
    }
    result["notes"] = notes(result)
    return result, pictures


def run(folder, log=print):
    from .job import load_points

    points = load_points(folder)
    log("%d points read" % len(points))
    result, pictures = detect_handrail(points, log)
    write_page(os.path.join(folder, "preview.html"), result, pictures)
    # Written last and moved into place, so a result file is always complete.
    target = os.path.join(folder, "result.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    os.replace(target + ".tmp", target)
    return result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))

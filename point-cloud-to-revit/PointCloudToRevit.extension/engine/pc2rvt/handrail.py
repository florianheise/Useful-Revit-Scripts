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
COARSE = 0.015  # with points further apart than this, a section cannot be measured
USUAL_TUBE = 0.042  # diameter taken for a rail in such a scan
USUAL_POST = 0.05  # and the width of a post


def _spacing(points):
    """Usual distance from a point to the next."""
    some = points[np.linspace(0, len(points) - 1, min(len(points), 4000)).astype(int)]
    return float(np.median(cKDTree(points).query(some, 2)[0][:, 1]))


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


def _directions(points, spacing):
    """Likely directions of the run, best first, each with the points that suggest it."""
    found, ways = [], []
    for reach in (0.06, 0.10, 0.15) if spacing < COARSE else (3.5 * spacing, 5 * spacing, 7 * spacing):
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


def _coverage(local, low, high, spacing):
    """How much of the run is filled at each place across it: (raster, origin)."""
    # In a coarse scan, a slice has to be long enough to hold a few points of every rail.
    size = SLICE if spacing < COARSE else 5 * spacing
    inside = (local[:, 0] >= low) & (local[:, 0] <= high)
    local = local[inside]
    origin = local[:, 1:].min(axis=0) - 3 * CELL
    cells = np.floor((local[:, 1:] - origin) / CELL).astype(int)
    slices = np.floor((local[:, 0] - low) / size).astype(int)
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


def _usual_section(points, size=USUAL_TUBE, shape="round"):
    """A tube or post of a usual size around the points, for a scan too coarse to show its shape."""
    centre = np.median(points, axis=0)
    angle = np.linspace(0, 2 * np.pi, 36, endpoint=False)
    half = size / 2
    return {
        "shape": shape, "width": size, "height": size, "radius": half if shape == "round" else 0.0,
        "outline": [[float(half * np.cos(a)), float(half * np.sin(a))] for a in angle],
        "centre": [float(c) for c in centre], "points": points - centre,
        "seen": 0.0, "sides": [], "error": 0.0, "assumed": True,
    }


def _section_of(local, mask, raster, origin, spacing):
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
    if spacing >= COARSE:
        return _usual_section(points[:, 1:])
    low, high = local[:, 0].min(), local[:, 0].max()
    own = _straighten(points, np.eye(3), low, high, wide, origin, level=False)
    turned = points @ own.T
    raster, corner = _coverage(turned, turned[:, 0].min(), turned[:, 0].max(), spacing)
    # Posts, balusters and brackets that touch it fill only a part of the length.
    chosen = _in_mask(turned[:, 1:], raster > 0.4 * raster.max(), corner)
    section = fit_section(turned[chosen, 1:])
    # A rail that sags between its posts is thicker than it should be, so try it without the sag.
    level = _without_sag(turned)
    raster, corner = _coverage(level, level[:, 0].min(), level[:, 0].max(), spacing)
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


def _coarse_posts(s, u, w, bands, foot):
    """Posts in a coarse scan, as _uprights gives them: places with points between most of the rails.

    Balusters cannot be told from noise in such a scan.
    """
    if not bands:
        return []
    starts = np.arange(s.min(), s.max(), 0.02)
    filled = np.zeros(len(starts), int)
    between = np.zeros(len(s), bool)
    for low, high in bands:
        inside = (w > low) & (w < high)
        between |= inside
        places = np.sort(s[inside])
        filled += np.searchsorted(places, starts + 0.06) > np.searchsorted(places, starts)
    labels, count = ndimage.label(ndimage.binary_closing(np.pad(2 * filled >= len(bands), 3), np.ones(5))[3:-3])
    found = []
    for k in range(1, count + 1):
        index = np.flatnonzero(labels == k)
        near = between & (s >= starts[index[0]]) & (s <= starts[index[-1]] + 0.06)
        if len(index) * 0.02 > 0.25 or near.sum() < 2 * len(bands):
            continue
        section = _usual_section(np.column_stack([s[near], u[near]]), USUAL_POST, "rectangle")
        found.append((section["centre"][0], section, foot, float(w[near].max())))
    places = [place for place, *_ in found]
    return found if len(found) < 2 or min(np.diff(places)) > 0.35 else []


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
        "assumed": any(s.get("assumed") for s in sections),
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
    if high - low < 0.008 or len(u) < 20:
        return None, float(np.median(u))
    low, high = (np.median(u[np.abs(u - edge) <= max(0.006, np.abs(u - edge).min())]) for edge in (low, high))
    return float(high - low), float((low + high) / 2)


def _brackets(s, u, w, section, middle, reach, spacing):
    """Places along the run where something holds the rail from the side or from below, or [].

    s is level along the run, and u and w are square to it. middle is the height of the rail
    at w. reach is how far it is from the middle of the rail to the wall or the plane of the
    posts, positive to the left.
    """
    half = max(section["width"], section["height"]) / 2
    side = 1 if reach > 0 else -1
    across, up = (u - section["centre"][0]) * side, w - middle
    # Between the rail and the wall, or below the rail. The rail itself and the wall are left out.
    chosen = (np.hypot(across, up) > half + 0.012) & (across > -half) & (across < abs(reach) - 0.012)
    chosen &= (up > -half - 0.10) & (up < half)
    if spacing >= COARSE or chosen.sum() < 8:
        return []
    s, across, up = s[chosen], across[chosen], up[chosen]
    step = 0.005
    columns = np.floor((s - s.min()) / step).astype(int)
    # How many different spots across the run are filled in each slice along it.
    spots = np.unique(np.column_stack([columns, np.floor(across / 0.006), np.floor(up / 0.006)]), axis=0)
    filled = np.bincount(spots[:, 0].astype(int), minlength=columns.max() + 1)
    filled = ndimage.maximum_filter1d(filled, 3)
    # Stray points along the whole rail are no brackets.
    usual = np.median(np.append(filled, np.zeros(max(0, int(0.5 / step) - len(filled)))))
    labels, count = ndimage.label(ndimage.binary_closing(np.pad(filled >= max(2, 2 * usual + 1), 3), np.ones(5))[3:-3])
    places = []
    for k in range(1, count + 1):
        index = np.flatnonzero(labels == k)
        inside = (columns >= index[0]) & (columns <= index[-1])
        size = np.hypot(np.ptp(across[inside]), np.ptp(up[inside])) if inside.any() else 0
        if len(index) * step <= 0.15 and inside.sum() >= 6 and size > 0.018:
            places.append(float(np.median(s[inside])))
    # Two parts of one bracket.
    joined = []
    for place in places:
        if joined and place - joined[-1][-1] < 0.15:
            joined[-1].append(place)
        else:
            joined.append([place])
    return [float(np.mean(group)) for group in joined]


def _supports(places, s):
    """How the brackets are spaced: None if there are none."""
    if not places:
        return None
    gaps = np.diff(places)
    # A bracket that was missed leaves a double gap.
    spacing = float(np.median(gaps[gaps < 1.5 * gaps.min()])) if len(gaps) else None
    return {"count": len(places), "spacing": spacing, "places": [float(p - s.min()) for p in places]}


def _low_wall(s, u, w, bottom, rail, spacing):
    """Height of the top of a solid low wall that starts at the bottom, or None.

    It has to end well below the lowest rail above it. A thin one is a panel, not a wall.
    """
    chosen = (w > bottom) & (w < rail)
    if rail - bottom < 0.2 or chosen.sum() < 50:
        return None
    s, u, w = s[chosen], u[chosen], w[chosen]
    step, rise = max(0.02, 1.6 * spacing), max(0.03, 1.6 * spacing)
    columns, rows = np.floor((s - s.min()) / step).astype(int), np.floor((w - bottom) / rise).astype(int)
    filled = np.zeros((columns.max() + 1, int((rail - bottom) / rise) + 2), bool)
    filled[columns, rows] = True
    share = filled.mean(axis=0)
    if spacing < COARSE:
        solid = share > 0.6
    else:  # many cells stay empty even on a solid wall
        solid = ndimage.uniform_filter1d(share, 3, mode="nearest") > 0.35
    if not solid[0]:
        return None
    count = len(solid) if solid.all() else int(np.argmin(solid))
    if count * rise < 0.15:
        return None
    body = w < bottom + count * rise
    top = float(np.quantile(w[body], 0.99))
    thickness, _ = _faces(u[body])
    if rail - top < 0.08 or (thickness is not None and thickness < 0.06 and spacing < COARSE):
        return None
    return top


def _floor(points, s_of, w_of, near, top, spacing):
    """Height of the floor or of the line over the nosings of a stair, from the rail line."""
    sparse, sizes, axes = _shapes(points[near], max(0.06, 3.5 * spacing))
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


def _extent(local, mask, origin, spacing):
    """Where along the scan this rail starts and ends."""
    on_it = _in_mask(local[:, 1:], mask, origin)
    return _longest(local[on_it, 0], max(0.12, 8 * spacing)) if on_it.sum() > 1 else (0.0, 0.0)


def _without_scraps(parts):
    """Leave out strips of a wall that a gap in the scan has cut off, if a real rail is there too."""
    walls = [(corner, far) for kind, _, corner, far in parts if kind == "large" and far[1] - corner[1] > 0.25]

    def scrap(part):
        kind, _, corner, far = part
        return kind == "rail" and far[0] - corner[0] < 0.03 and any(
            corner[0] > low[0] - 1.5 * CELL and far[0] < high[0] + 1.5 * CELL
            and (corner[1] - high[1] < 0.1 and low[1] - far[1] < 0.1)
            for low, high in walls
        )

    kept = [part for part in parts if not scrap(part)]
    return kept if any(kind == "rail" for kind, *_ in kept) else parts


def _coarse_rails(local, low, high, shape, origin, spacing):
    """Rails in a scan with a few points per section, in the form that _parts gives them.

    A rail is where points follow each other from end to end, with little beside them. Walls and
    floors fail this, because there the points go on to the sides.
    """
    inside = (local[:, 0] >= low) & (local[:, 0] <= high)
    slices = np.floor((local[inside, 0] - low) / (4 * spacing)).astype(int)
    points = local[inside, 1:]
    tree = cKDTree(points)
    near = tree.query_ball_point(points, 0.03)
    share = np.array([len(np.unique(slices[index])) for index in near]) / (slices.max() + 1)
    count = np.array([len(index) for index in near])
    beside = tree.query_ball_point(points, 0.095, return_length=True)
    beside = beside - tree.query_ball_point(points, 0.045, return_length=True)
    good = (share >= 0.6) & (count > 2 * beside)
    centres = origin + (np.indices(shape).reshape(2, -1).T + 0.5) * CELL
    found = []
    for k in np.argsort(-count):
        if not good[k]:
            continue
        good &= np.hypot(*(points - points[k]).T) > 0.08
        middle = np.median(points[near[k]], axis=0)
        mask = (np.hypot(*(centres - middle).T) < 0.035).reshape(shape)
        found.append(("rail", mask, middle - 0.03, middle + 0.03))
    return found


def _measure(points, frame, low, high, spacing):
    """Everything about the run in this direction, or None if no rail runs along it."""

    def look(local):
        """(raster, origin, parts, rails) along the run"""
        raster, origin = _coverage(local, low, high, spacing)
        parts = _parts(raster, origin)
        if spacing >= COARSE:
            parts = [p for p in parts if p[0] != "rail"]
            parts += _coarse_rails(local, low, high, raster.shape, origin, spacing)
        else:
            parts = _without_scraps(parts)
        return raster, origin, parts, [p for p in parts if p[0] == "rail"]

    raster, origin, _, rails = look(points @ frame.T)
    if not rails:
        return None
    # The rail with the most points steers the rest.
    best = max(rails, key=lambda p: (raster * p[1]).sum())
    frame = _straighten(points, frame, low, high, ndimage.binary_dilation(best[1], iterations=2), origin)
    local = points @ frame.T
    # Turning moves the raster, so look for the rail again before following it to its ends.
    raster, origin, _, rails = look(local)
    if not rails:
        return None
    best = max(rails, key=lambda p: (raster * p[1]).sum())
    low, high = _extent(local, best[1], origin, spacing)
    if high - low < 0.3:
        return None
    raster, origin, parts, rails = look(local)
    if not rails:
        return None
    return frame, local, raster, origin, parts, rails, low, high


def detect_handrail(points, log=print):
    """What kind of handrail the points show. See the keys of the result at the end.

    Raises ValueError with a hint for the user if no handrail is found.
    """
    points = np.asarray(points, float)
    if len(points) < 100:
        raise ValueError("There are too few points in the section box to recognise a handrail.")
    shift = points.mean(axis=0)
    points = points - shift
    spacing = _spacing(points)
    best, score = None, 0.0
    for way, members in _directions(points, spacing):
        lined = _line_up(way, members)
        if lined is None:
            continue
        frame, low, high = lined
        measured = _measure(points, frame, low, high, spacing)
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
        section = _section_of(local, mask, raster, origin, spacing)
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
    square = local[:, 2]
    floor = None
    # Beside the rail first, because the top of a low wall under it is level too.
    for close in (0.2, 0.0):
        if floor is None:
            around = (np.abs(u - centre) >= close) & (np.abs(u - centre) < 0.7)
            floor = _floor(points, level_of, height_of, around, height(top), spacing)
    if floor is not None:
        # Skirtings, strings and nosings are not rails.
        measured = [m for m in measured if m[0] is top or height(m[0]) > floor + 0.06]
    else:
        measured = [m for m in measured if height(m[0]) > height(top) - 1.15]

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
        half = section["height"] / 2 / upright + (0.012 if spacing < COARSE else 0.03)
        skip.append((middle - half, middle + half))
    low_wall = None
    for limit, _ in reversed(skip):
        if low_wall is None:
            low_wall = _low_wall(s[near], u[near], w[near], bottom, limit, spacing)
    if low_wall is not None:
        # The coping of the wall is no rail.
        standing = [k for k, m in enumerate(measured) if height(m[0]) > low_wall + 0.04]
        measured, skip = [measured[k] for k in standing], [skip[k] for k in standing]
        bottom = low_wall + max(0.03, spacing)
        panels = []
    if spacing >= COARSE:
        bands = [(low, high) for (low, _), (_, high) in zip(skip, skip[1:])]
        bands = [(high, low) for low, high in bands if low - high > 0.05]
        found, solid = _coarse_posts(s[near], u[near], w[near], bands, bottom), 0.0
    else:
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
        if band.sum() >= 50:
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
    if abs(plane - centre) < (0.012 if spacing < COARSE else 0.05):
        plane = centre
    # How far posts, balusters or a panel come out of that plane.
    thick = max([part["depth"] / 2 for part in (posts, balusters) if part]
                + [(panel and panel["thickness"] or 0.0) / 2])
    base = floor if floor is not None else height(top) - 0.9
    listed = []
    for k, (section, *_) in enumerate(measured):
        offset = section["centre"][0] - plane
        beside = section["width"] / 2 + 0.02
        role = "handrail" if on_wall else "top" if k == 0 else "handrail" if abs(offset) > beside else "rail"
        rail = {name: section[name] for name in
                ("shape", "width", "height", "radius", "outline", "seen", "sides", "error")}
        rail["assumed"] = bool(section.get("assumed"))
        rail["supports"] = None
        rail.update(role=role, offset=float(offset), top=float(height(section) - base))
        if on_wall:
            rail["supports"] = _supports(
                _brackets(s, u, square, section, section["centre"][1],
                          wall["distance"] * (1 if wall["side"] == "left" else -1), spacing), s)
            rail["clearance"] = max(0.0, wall["distance"] - (section["width"] / 2)
                                    + (section["centre"][0] - centre) * (-1 if wall["side"] == "left" else 1))
        elif role == "handrail":
            rail["supports"] = _supports(
                _brackets(s, u, square, section, section["centre"][1], np.sign(-offset) * (abs(offset) - thick), spacing), s)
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
        "low_wall": None if low_wall is None else float(low_wall - base),
    }
    result["point_spacing"] = spacing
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

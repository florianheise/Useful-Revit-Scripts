"""Finds gutters, barges and flashings along the edges of the roofs in the model, and draws their profiles.

The add-on sends each roof edge with the points around it. Looked at along the edge, a gutter or a barge stays in the
same place from end to end, while brackets, downpipes and leaves show up here and there. What stays is
measured. Metal flashings are so thin that a scan often cannot show them, and valleys lie under the roofing. These
get usual sizes instead, and so do edges that were not scanned. Every type says which it is.

Positions in a section are (u, v): u is level and points away from the roof, v is square to the edge and points up.
The edge itself, on the top face of the roof in the model, is at (0, 0).

Usage: python -m pc2rvt.trim <job folder>

job.json holds "transform", and "edges" with what roof_edges.py of the add-on found, plus "wall" (the model
has a wall there) and "count" (points of this edge in points.f32, one edge after the other).
"""

import json
import os
import sys

import numpy as np
from scipy.spatial import cKDTree

from . import __version__
from .job import load_points
from .trim_page import write_page

METAL = 0.002  # sheets are drawn thicker than they are, because Revit refuses lines under 0.8 mm
BOARD = 0.025  # thickness of a barge board, which a scan does not show
CELL = 0.005
LASTING = 0.45  # share of the scanned length in which something must show
ENOUGH = 0.15  # share of an edge that must be scanned to say anything about it
COARSE = 0.012  # with points further apart than this, sizes are not measured
STANDS_OUT = 0.004  # a flashing is seen where it stands this far off the wall or roof
ALIKE = 0.013  # sizes this close are the same product, measured twice

# Used where the scan does not show the size. 115 mm quad is the common house gutter in Australia.
GUTTER = {"shape": "quad", "width": 0.115, "height": 0.090, "top": -0.020}
BARGE = {"shape": "board", "height": 0.190, "top": 0.0, "cap": 0.0}
COVER, UPSTAND = 0.150, 0.100  # of a wall flashing, over the roof and up the wall
CAP_LEG, VALLEY_LEG = 0.150, 0.200

GUTTER_NAMES = {"quad": "Quad", "half round": "Half round", "square": "Square", "ogee": "Ogee"}


# Sections, as lines through the middle or one face of the sheet

def thicken(line, gap, thickness):
    """Closed outline of a sheet that lies to the left of a line, gap away from it."""
    line = np.asarray(line, float)
    way = np.diff(line, axis=0)
    way = way / np.hypot(*way.T)[:, None]
    normal = np.column_stack([-way[:, 1], way[:, 0]])
    # At a corner, both faces move along the bisector.
    joint = np.vstack([normal[:1], normal[:-1] + normal[1:], normal[-1:]])
    joint = joint / (joint**2).sum(axis=1)[:, None]
    joint[1:-1] *= 2
    return np.vstack([line + gap * joint, (line + (gap + thickness) * joint)[::-1]])


def _arc(centre, radius, start, end, step=12):
    """Points on an arc, close enough together for the add-on to turn them into a real arc."""
    count = max(4, int(np.ceil(abs(end - start) / step)))
    angle = np.radians(np.linspace(start, end, count + 1))
    return [(centre[0] + radius * np.cos(a), centre[1] + radius * np.sin(a)) for a in angle]


def gutter_line(shape, width, height):
    """The sheet of a gutter from the top of its back, down and round to the lip. The top is at v = 0."""
    if shape == "half round":
        radius = min(width / 2, height)
        line = [(0, 0)] if height - radius > 0.002 else []
        middle = (width / 2, radius - height)
        line += _arc(middle, width / 2, 180, 360) if radius == width / 2 else [
            (width / 2 + (x - width / 2), middle[1] + (y - middle[1]) * radius * 2 / width)
            for x, y in _arc(middle, width / 2, 180, 360)
        ]
        return line + ([(width, 0)] if height - radius > 0.002 else [])
    if shape == "square":
        return [(0, 0), (0, -height), (width, -height), (width, 0)]
    if shape == "ogee":
        foot = 0.6 * width
        rise, out = 0.7 * height, width - foot
        # Two equal arcs, first hollow and then full, from the bottom out to the lip.
        half = (out / 2, rise / 2)
        chord = np.hypot(*half)
        lean = np.degrees(np.arctan2(half[1], half[0]))
        turn = 2 * (90 - lean) if lean > 45 else 2 * lean
        turn = min(turn, 80)
        radius = chord / 2 / np.sin(np.radians(turn / 2))
        line = [(0, 0), (0, -height), (foot, -height)]
        for k, side in enumerate((1, -1)):
            a = np.array([foot, -height]) + k * np.array(half)
            reach = radius * np.cos(np.radians(turn / 2))
            along = np.array(half) / chord
            centre = a + chord / 2 * along + side * reach * np.array([along[1], -along[0]])
            first = np.degrees(np.arctan2(*(a - centre)[::-1]))
            line += _arc(centre, radius, first, first - side * turn)[1:]
        return line + [(width, 0)]
    radius = min(0.55 * height, 0.5 * width)
    return [(0, 0), (0, -height)] + _arc((width - radius, radius - height), radius, 270, 360) + [(width, 0)]


def gutter_outline(size):
    line = np.array(gutter_line(size["shape"], size["width"], size["height"]))
    return thicken(line + [0, size["top"]], 0.0, METAL)


def barge_outline(size):
    """A board on the edge. With a capping, a leg lies on the roof as well."""
    top, low = size["top"], size["top"] - size["height"]
    if not size["cap"]:
        return np.array([(0, low), (BOARD, low), (BOARD, top), (0, top)])
    # The leg must stay above the roof, or it would run through it.
    top = max(top, METAL + 0.001)
    return np.array([(0, low), (BOARD, low), (BOARD, top), (-size["cap"], top), (-size["cap"], top - METAL), (0, top - METAL)])


def _legs(first, second, a, b, gap):
    """A folded sheet that lies on two surfaces which meet at the edge."""
    return thicken([np.multiply(first, a), (0.0, 0.0), np.multiply(second, b)], gap, METAL)


# What the scan shows

class Edge:
    """An edge with its points in section, seen along it."""

    def __init__(self, data, points):
        self.data = data
        self.kind = data["kind"]
        self.pieces = [np.array(p, float) for p in zip(data["points"], data["points"][1:])]
        parts, start = [], 0.0
        for a, b in self.pieces:
            along = (b - a) / np.linalg.norm(b - a)
            out = np.array([along[1], -along[0], 0]) / np.hypot(*along[:2])
            frame = np.array([along, out, np.cross(out, along)])
            local = (points - a) @ frame.T
            length = np.linalg.norm(b - a)
            on = (local[:, 0] >= 0) & (local[:, 0] <= length)
            parts.append(local[on] + [start, 0, 0])
            start += length
        self.length = start
        self.points = np.vstack(parts)
        # The slopes as seen in the section, away from the edge.
        self.own = self._slope(data["own"], frame, -1)
        self.other = self._slope(data["other"], frame, 1) if data.get("other") else None
        self._keep_lasting()

    @staticmethod
    def _slope(normal, frame, side):
        way = np.cross(normal, frame[0])
        way = np.array([way @ frame[1], way @ frame[2]])
        return way / np.hypot(*way) * (1 if way[0] * side > 0 else -1)

    def _keep_lasting(self):
        """Leave only what shows up along most of the scanned length."""
        self.seen, self.spacing, self.uv = 0.0, np.inf, np.zeros((0, 2))
        near = self.points[(np.abs(self.points[:, 1:]) < 0.35).all(axis=1)]
        if len(near) < 50:
            return
        some = near[np.linspace(0, len(near) - 1, min(len(near), 3000)).astype(int)]
        self.spacing = float(np.median(cKDTree(near).query(some, 2)[0][:, 1]))
        size = max(0.05, 5 * self.spacing)
        count = max(1, int(np.ceil(self.length / size)))
        scanned = np.bincount((near[:, 0] / size).astype(int).clip(0, count - 1), minlength=count) >= 5
        self.seen = float(scanned.mean())
        if not scanned.any():
            return
        self.cell = max(CELL, 0.8 * self.spacing)
        slices = (self.points[:, 0] / size).astype(int).clip(0, count - 1)
        use = scanned[slices]
        uv, slices = self.points[use, 1:], slices[use]
        cells = np.floor(uv / self.cell).astype(int)
        low = cells.min(axis=0) - 1
        cells -= low
        wide = cells.max(axis=0) + 2
        spots = []
        for du in (-1, 0, 1):
            for dv in (-1, 0, 1):
                spots.append(((cells[:, 0] + du) * wide[1] + cells[:, 1] + dv) * count + slices)
        filled = np.unique(np.concatenate(spots))
        share = np.bincount(filled // count, minlength=wide[0] * wide[1]) / scanned.sum()
        self.uv = uv[share[cells[:, 0] * wide[1] + cells[:, 1]] >= LASTING]

    @property
    def scanned(self):
        return self.seen >= ENOUGH and len(self.uv) >= 50

    @property
    def fine(self):
        return self.scanned and self.spacing < COARSE


def _stretch(values, start, gap):
    """Ends of the run of values around start that has no gap in it."""
    values = np.sort(values)
    if not len(values):
        return None
    k = int(np.abs(values - start).argmin())
    cuts = np.flatnonzero(np.diff(values) > gap)
    before, after = cuts[cuts < k], cuts[cuts >= k]
    return (float(values[before[-1] + 1 if len(before) else 0]), float(values[after[0] if len(after) else -1]))


def _ends(values):
    """Ends of evenly spread values, without the stray ones beyond them."""
    low, high = np.quantile(values, (0.03, 0.97))
    more = 0.03 / 0.94 * (high - low)
    return float(low - more), float(high + more)


def _front(edge, shortest, depth):
    """The outermost upright face: (u, low, high), or None. Things further out than 0.35 m are something else.

    depth is how far the lower part of the face may curve or lean inwards.
    """
    uv = edge.uv[(np.abs(edge.uv[:, 0]) < 0.35) & (edge.uv[:, 1] < 0.15)]
    gap = 5 * edge.cell
    step = np.floor(uv[:, 0] / edge.cell).astype(int)
    for k in np.unique(step)[::-1]:
        column = uv[np.abs(step - k) <= 1]
        rows = np.unique(np.floor(column[:, 1] / edge.cell))
        if len(rows) * edge.cell < shortest:
            continue
        low, high = _stretch(column[:, 1], np.median(column[:, 1]), gap)
        if high - low >= shortest:
            # Follow it on over its lean or curve.
            u = (k + 0.5) * edge.cell
            wide = uv[(uv[:, 0] > u - depth) & (uv[:, 0] < u + 3 * edge.cell)]
            low, high = _stretch(wide[:, 1], (low + high) / 2, gap)
            wide = wide[(wide[:, 1] >= low) & (wide[:, 1] <= high)]
            low, _ = _ends(wide[:, 1])
            _, high = _ends(wide[wide[:, 0] > u - 3 * edge.cell, 1])
            # The face is where most of it stands furthest out.
            row = np.floor(wide[:, 1] / 0.01).astype(int)
            faces = [np.median(wide[(row == n) & (wide[:, 0] > u - 3 * edge.cell), 0]) for n in np.unique(row)
                     if ((row == n) & (wide[:, 0] > u - 3 * edge.cell)).sum() >= 5]
            return float(np.quantile(faces, 0.8)) if faces else u, low, high
    return None


def _above(edge, uv):
    """Height of points over the own slope."""
    return edge.own[0] * -uv[:, 1] + edge.own[1] * uv[:, 0]


def _wall(edge):
    """Where a wall stands that goes on up from this edge, or None."""
    high = edge.uv[(edge.uv[:, 1] > 0.08) & (np.abs(edge.uv[:, 0]) < 0.4)]
    if len(high) < 50:
        return None
    step = np.floor(high[:, 0] / edge.cell).astype(int)
    for k in np.unique(step):  # the face on the side of the roof comes first
        column = high[np.abs(step - k) <= 1, 1]
        if len(np.unique(np.floor(column / 0.02))) * 0.02 >= 0.25:
            return float(np.median(high[np.abs(step - k) <= 1, 0]))
    return None


def _gutter(edge):
    """What hangs at a low edge: a dict with "found" (gutter, bare or unclear), and its size if it is a gutter."""
    face = _front(edge, 0.035, 0.065)
    if face is None:
        return {"found": "unclear"}
    front, low, high = face
    height = high - low
    if not 0.045 <= height <= 0.24:
        return {"found": "bare", "height": height}
    uv = edge.uv
    behind = uv[(uv[:, 0] < front - 0.04) & (uv[:, 0] > front - 0.35)]
    # The fascia goes on below the gutter.
    lower = behind[(behind[:, 1] < low - 0.015)]
    back = None
    for u in np.unique(np.floor(lower[:, 0] / edge.cell))[::-1] * edge.cell:
        column = lower[np.abs(lower[:, 0] - u - edge.cell / 2) <= 1.5 * edge.cell]
        if len(np.unique(np.floor(column[:, 1] / edge.cell))) * edge.cell >= 0.03:
            # The bin that is met first holds only the outer points of the face.
            back = float(np.median(lower[(lower[:, 0] < u + 2 * edge.cell) & (lower[:, 0] > u - 4 * edge.cell), 0]))
            break
    # The curve at the front hides where the bottom starts, so begin a little further in.
    bottom = uv[(np.abs(uv[:, 1] - low) < 2.5 * edge.cell) & (uv[:, 0] < front) & (uv[:, 0] > front - 0.45)]
    inner = _stretch(bottom[:, 0], front - 0.05, 5 * edge.cell) if len(bottom) else None
    depth = front - inner[0] if inner else 0.0
    flat = bottom[(bottom[:, 0] < front - 0.05) & (bottom[:, 0] > front - 0.10), 1]
    if len(flat) >= 20:
        low = float(np.median(flat))
        height = high - low
    inside = behind[(behind[:, 1] < high - 0.03) & (behind[:, 1] > low - 0.01) & (behind[:, 0] > front - 0.22)]
    trough = len(inside) and np.ptp(np.quantile(inside[:, 0], (0.02, 0.98)))
    width = None
    if back is not None and 0.07 <= front - back <= 0.26 and depth < 0.3:
        width = front - back
    elif 0.06 <= depth <= 0.26:
        width = depth
    elif depth > 0.26 or not (trough > 0.04 or height <= 0.125):
        # A soffit starts at the bottom of a fascia, and goes on to the wall.
        return {"found": "bare", "height": height}
    size = {"found": "gutter", "height": height, "width": width, "front": front}
    size["shape"], size["misfit"] = _gutter_shape(uv, front, low, high, width or GUTTER["width"])
    inner = front - (width or GUTTER["width"])
    size["back"] = inner
    # The model may end its roof further in or out than the real one does, but on the same slope.
    size["top"] = high - edge.own[1] / edge.own[0] * inner
    return size


def _gutter_shape(uv, front, low, high, width):
    """The known shape that lies closest to the points of the front and the bottom."""
    near = uv[(uv[:, 0] > front - 0.9 * width) & (uv[:, 0] < front + 0.015) & (uv[:, 1] > low - 0.01) & (uv[:, 1] < high + 0.005)]
    # What was scanned densely should not count for more.
    near = np.unique(np.round(near / 0.004), axis=0) * 0.004
    # What was seen of the inside lies close to the outside, as the sheet is thin. The roof ends over the gutter.
    near = near[(near[:, 0] > front - 0.02) | (near[:, 1] < (low + high) / 2)]
    best = ("quad", np.inf)
    for shape in GUTTER_NAMES:
        height = high - low
        if shape == "half round" and not 0.35 * width < height < 0.8 * width:
            continue
        line = np.array(gutter_line(shape, width, height)) + [front - width, high]
        spots = np.vstack([
            a + np.linspace(0, 1, max(2, int(np.hypot(*(b - a)) / 0.002)))[:, None] * (b - a)
            for a, b in zip(line, line[1:])
        ])
        there = np.minimum(cKDTree(spots).query(near)[0], 0.02).mean() if len(near) else 0.02
        # The corner of a square gutter is seen, so an empty one counts against it.
        out = spots[spots[:, 0] > front - 0.6 * width]
        missing = np.minimum(cKDTree(near).query(out)[0], 0.02).mean() if len(near) else 0.02
        misfit = float(there + 0.5 * missing)
        if misfit < best[1]:
            best = (shape, misfit)
    return best


def _barge(edge):
    """The board or capping on a raked or high edge, in the same form as _gutter."""
    face = _front(edge, 0.06, 0.02)
    if face is None:
        return {"found": "unclear"}
    front, low, high = face
    height = high - low
    if not 0.09 <= height <= 0.42 or low < -0.46:
        return {"found": "bare", "height": height}
    uv = edge.uv
    # Its place is measured to the roof beside it, which can lie a little off the one in the model.
    beside = uv[(uv[:, 0] < front - 0.25) & (np.abs(_above(edge, uv)) < 0.08)]
    base = float(np.median(_above(edge, beside))) if len(beside) > 20 else 0.0
    cap = None
    if high - base > 0.015:  # lower ones cannot be told from the roofing
        top = uv[(np.abs(uv[:, 1] - high) < 2.5 * edge.cell) & (uv[:, 0] < front) & (_above(edge, uv) > base + 0.01)]
        cap = _stretch(top[:, 0], front - 0.02, 5 * edge.cell) if len(top) else None
    cap = BOARD - (front - cap[0]) if cap else 0.0
    return {
        "found": "barge", "height": height, "front": front, "back": front - BOARD, "top": high - base,
        "cap": -cap if 0.04 <= -cap <= 0.25 else 0.0,
    }


def _rise(edge, distance, height, longest):
    """How far a sheet reaches along a surface: (reach, how much it stands out), or None if it cannot be told.

    distance is from the fold along the surface, and height is square to it.
    """
    far = (distance > longest + 0.05) & (distance < longest + 0.22)
    if far.sum() < 30:
        return None
    base = np.median(height[far])
    step = 2 * edge.cell
    rows = np.floor(distance / step).astype(int)
    off = {}
    for k in range(1, int(longest / step) + 4):
        on = rows == k
        if on.sum() >= 8:
            off[k] = np.median(height[on]) - base
    # The last row that stands out, where all those before it do too.
    reach, rises = 0, []
    for k in sorted(off):
        if off[k] < STANDS_OUT or k - max(reach, 1) > 4:
            break
        reach = k
        rises.append(off[k])
    reach = (reach + 1) * step
    if not rises or not 0.04 <= reach <= longest:
        return None
    return reach, float(np.median(rises))


def _along_slope(edge, way):
    """(distance from the edge, height square to it) of the points near a slope that leaves the edge that way."""
    up = np.array([-way[1], way[0]]) if way[0] > 0 else np.array([way[1], -way[0]])
    distance, height = edge.uv @ way, edge.uv @ up
    near = (np.abs(height) < 0.09) & (distance > 0)
    return distance[near], height[near]


def _wall_flashing(edge, wall):
    """(cover over the roof, upstand), each None if the scan does not show it."""
    cover = _rise(edge, *_along_slope(edge, edge.own), 0.28)
    upstand = None
    if wall is not None:
        near = np.abs(edge.uv[:, 0] - wall) < 0.05
        upstand = _rise(edge, edge.uv[near, 1], -edge.uv[near, 0], 0.24)
    return cover and cover[0], upstand and upstand[0]


def _cap(edge):
    """(length of the legs, how far they lie above the slopes), or None."""
    legs = [_rise(edge, *_along_slope(edge, way), 0.26) for way in (edge.own, edge.other)]
    legs = [leg for leg in legs if leg]
    if not legs:
        return None
    return float(np.mean([a for a, _ in legs])), float(np.clip(np.mean([r for _, r in legs]), 0.001, 0.08))


# From measurements to types

def _whole(value, step=0.005):
    return float(round(value / step) * step)


def _products(found, keys):
    """Give edges that carry the same product the same size, and return the most common one.

    found is [(edge, size)]. The scan of a long edge counts for more.
    """
    left = sorted(found, key=lambda item: -item[0].length * item[0].seen)
    result = []
    while left:
        first = left[0][1]
        same = [item for item in left if all(abs(item[1][k] - first[k]) <= ALIKE for k in keys)]
        left = [item for item in left if not any(item is other for other in same)]
        weight = np.array([edge.length * edge.seen for edge, _ in same])
        size = {}
        for key in keys:
            values = np.array([s[key] for _, s in same])
            order = np.argsort(values)
            middle = int(np.searchsorted(np.cumsum(weight[order]), weight.sum() / 2))
            size[key] = _whole(values[order][middle])
        shapes = {}
        for (_, s), w in zip(same, weight):
            shapes[s["shape"]] = shapes.get(s["shape"], 0) + w
        size["shape"] = max(shapes, key=shapes.get)
        for _, s in same:
            s["product"] = size
        result.append((weight.sum(), size))
    return max(result, key=lambda item: item[0])[1] if result else None


def _mm(metres):
    return "%d" % round(metres * 1000)


def _angle(way):
    """Slope of a surface in the section, to half a degree."""
    return round(2 * np.degrees(np.arctan2(way[1], abs(way[0])))) / 2


def _toward(angle, side):
    return np.array([side * np.cos(np.radians(angle)), np.sin(np.radians(angle))])


class _Types:
    """The Revit types that are needed, each once."""

    def __init__(self):
        self.all = []

    def add(self, tool, name, source, outline, **more):
        for number, made in enumerate(self.all):
            if made["name"] == name + " (%s)" % source:
                return number
        self.all.append(dict(
            tool=tool, name=name + " (%s)" % source, source=source, outline=[[float(x), float(y)] for x, y in outline], **more
        ))
        return len(self.all) - 1


def _up_or_down(top):
    """Part of a name that says where the top is, so that no two sections share a name."""
    return "" if not round(top * 1000) else ", %s mm %s" % (_mm(abs(top)), "up" if top > 0 else "down")


def find_trim(edges):
    """What goes on each edge. Returns {"types": ..., "edges": ...}, with one entry for each edge given."""
    types, results, gutters, barges = _Types(), [], [], []
    for edge in edges:
        wall = _wall(edge) if edge.scanned else None
        # Where the scan shows the edge, it decides about the wall. Otherwise the model does.
        has_wall = wall is not None or (bool(edge.data.get("wall")) and not edge.fine)
        result = {
            "kind": edge.kind, "trim": None, "source": None, "type": None, "seen": round(edge.seen, 2),
            "length": edge.length, "note": "",
        }
        results.append(result)
        if edge.kind in ("ridge", "hip", "valley"):
            _folded(edge, result, types)
            continue
        if has_wall:
            if edge.kind in ("eaves", "flat"):
                result["note"] = "low edge against a wall, perhaps with a box gutter"
            else:
                _against_wall(edge, wall, result, types)
            continue
        if edge.data.get("shared", 0) > 0.1:
            result["note"] = "another roof covers %d%% of this edge" % round(100 * edge.data["shared"])
        if edge.kind in ("eaves", "flat"):
            size = _gutter(edge) if edge.scanned else {"found": "unclear"}
            result["trim"] = "gutter"
            gutters.append((edge, size, result))
        else:
            size = _barge(edge) if edge.scanned else {"found": "unclear"}
            result["trim"] = "barge"
            barges.append((edge, size, result))
    _gutters(gutters, types)
    _barges(barges, types)
    return {"engine": __version__, "types": types.all, "edges": results}


def _settle(items, usual, keys, missing, add):
    """Turn measured sizes into types, and decide about edges that were not seen."""
    measured = [(edge, size) for edge, size, _ in items if size["found"] in ("gutter", "barge") and edge.fine and size.get(keys[0])]
    common = _products(measured, keys)
    for edge, size, result in items:
        if size["found"] == "bare":
            result["trim"], result["note"] = None, missing
        elif size.get("product"):
            result["source"], result["type"] = "scan", add(size["product"], "scan")
            if abs(size["back"]) > 0.03:
                result["shift"] = size["back"]
        elif size["found"] == "unclear" and edge.kind in ("flat", "head"):
            # A flat roof can drain anywhere, and a high edge often has nothing.
            result["trim"], result["note"] = None, "nothing seen in the scan"
        else:
            result["source"] = "assumed"
            if size["found"] != "unclear":
                result["note"] = "seen in the scan, but not its size"
            result["type"] = add(common or usual, "scan" if common else "assumed")
            if common:
                result["note"] = (result["note"] + ", " if result["note"] else "") + "size as elsewhere on the building"


def _gutters(items, types):
    def add(size, source):
        name = "%s gutter %s x %s mm%s" % (
            GUTTER_NAMES[size["shape"]], _mm(size["width"]), _mm(size["height"]), _up_or_down(size["top"]))
        return types.add("gutter", name, source, gutter_outline(size), trim="gutter")

    for _, size, _ in items:
        if size["found"] == "gutter":
            size["top"] = float(np.clip(size["top"], -0.12, 0.05))
    _settle(items, GUTTER, ("width", "height", "top"), "the scan shows this edge without a gutter", add)


def _barges(items, types):
    def add(size, source):
        what = "Barge capping" if size["cap"] else "Barge board"
        leg = ", %s mm over the roof" % _mm(size["cap"]) if size["cap"] else ""
        name = "%s %s x %s mm%s%s" % (what, _mm(size["height"]), _mm(BOARD), leg, _up_or_down(size["top"]))
        return types.add("fascia", name, source, barge_outline(size), trim="barge")

    for _, size, _ in items:
        if size["found"] == "barge":
            size["shape"] = "capping" if size["cap"] else "board"
            size["top"] = float(np.clip(size["top"], -0.10, 0.12))
    _settle(items, BARGE, ("height", "top", "cap"), "the scan shows this edge without a barge", add)


def _source(*parts):
    return "scan" if all(parts) else "partly assumed" if any(parts) else "assumed"


def _against_wall(edge, wall, result, types):
    cover, upstand = _wall_flashing(edge, wall) if edge.fine else (None, None)
    source = _source(cover, upstand)
    slope = _angle(edge.own)
    a, b = _whole(cover or COVER, 0.01), _whole(upstand or UPSTAND, 0.01)
    name = "%s %s x %s mm, %g deg" % ("Apron flashing" if edge.kind == "head" else "Side wall flashing", _mm(a), _mm(b), abs(slope))
    # The upright leg stands on the side of the roof, clear of the wall.
    outline = _legs(_toward(slope, -1), (0.0, 1.0), a, b, 0.001)
    result.update(trim="wall flashing", source=source, type=types.add("fascia", name, source, outline, trim="wall flashing"))
    if wall is None:
        result["note"] = "wall taken from the model"
    elif abs(wall) > 0.03:
        result["shift"] = wall


def _folded(edge, result, types):
    left, right = _angle(edge.own), _angle(edge.other)
    ways = _toward(left, -1), _toward(right, 1)
    if edge.kind == "valley":
        name, source, leg, gap = "Valley flashing", "assumed", VALLEY_LEG, 0.001
    else:
        cap = _cap(edge) if edge.fine else None
        name, source = edge.kind.capitalize() + " capping", _source(cap)
        leg, gap = (_whole(cap[0], 0.01), _whole(cap[1])) if cap else (CAP_LEG, 0.001)
        gap = max(gap, 0.001)
    name = "%s %s mm legs, %g and %g deg" % (name, _mm(leg), abs(left), abs(right))
    if gap >= 0.005:
        name += ", %s mm up" % _mm(gap)
    trim = "valley flashing" if edge.kind == "valley" else "ridge or hip capping"
    result.update(trim=trim, source=source, type=types.add("fascia", name, source, _legs(*ways, leg, leg, gap), trim=trim))


def run(folder):
    with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    points = load_points(folder)
    ends = np.cumsum([0] + [edge["count"] for edge in job["edges"]])
    if ends[-1] != len(points):
        raise ValueError("points.f32 does not belong to these edges. Run it again.")
    edges = [Edge(data, points[a:b]) for data, a, b in zip(job["edges"], ends, ends[1:])]
    result = find_trim(edges)
    write_page(os.path.join(folder, "preview.html"), edges, result)
    target = os.path.join(folder, "result.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    os.replace(target + ".tmp", target)
    return result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m pc2rvt.trim <job folder>")
    try:
        found = run(sys.argv[1])
    except ValueError as error:
        sys.exit(str(error))
    print("%d edges, %d types" % (len(found["edges"]), len(found["types"])))

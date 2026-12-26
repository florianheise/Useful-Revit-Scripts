"""Choices made before creating elements. Nothing here depends on Revit."""
from __future__ import division

import math


def nearest(value, options, key):
    """The option whose key is closest to value, or None if there are none."""
    best = None
    for option in options:
        if best is None or abs(key(option) - value) < abs(key(best) - value):
            best = option
    return best


def height_groups(heights, reach):
    """Heights that can share a level, as [(lowest, indexes)], from the bottom up."""
    groups = []
    for k in sorted(range(len(heights)), key=lambda k: heights[k]):
        if groups and heights[k] - groups[-1][0] <= reach:
            groups[-1][1].append(k)
        else:
            groups.append((heights[k], [k]))
    return groups


def unused_name(name, taken):
    """The name itself, or with the first free number behind it."""
    number, result = 1, name
    while result in taken:
        number += 1
        result = "{} {}".format(name, number)
    return result


def wall_type_name(thickness):
    return "Existing {:.0f} mm".format(thickness * 1000)


def size_name(name, sizes):
    """Name of a type made to size, such as "Single 920 x 2040 mm (scan)"."""
    return "{} {} mm (scan)".format(name, " x ".join("{:.0f}".format(s * 1000) for s in sizes))


def round_size(metres, step=0.01):
    """To the nearest 10 mm, so that equal doors share one type."""
    return round(metres / step) * step


def column_outline(column):
    """Four points round a column: its corners, or the ends of two diameters if it is round."""
    a, b = column["width"] / 2, column["depth"] / 2
    if column["round"]:
        a = b = (a + b) / 2
        points = [(a, 0), (0, a), (-a, 0), (0, -a)]
    else:
        points = [(-a, -b), (a, -b), (a, b), (-a, b)]
    c, s = math.cos(column["angle"]), math.sin(column["angle"])
    x, y = column["centre"]
    return [(x + p * c - q * s, y + p * s + q * c) for p, q in points]


def clean_loop(loop, shortest):
    """Drop points closer together than Revit's shortest allowed line."""
    out = []
    for point in loop:
        if not out or math.hypot(point[0] - out[-1][0], point[1] - out[-1][1]) > shortest:
            out.append(point)
    while len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= shortest:
        out.pop()
    return out if len(out) >= 3 else None


FEWEST = 4  # sides in a drawn arc


def circle_through(a, b, c):
    """(x, y, radius) of the circle through three points, or None if they lie on a line."""
    ux, uy, vx, vy = b[0] - a[0], b[1] - a[1], c[0] - a[0], c[1] - a[1]
    cross = ux * vy - uy * vx
    if abs(cross) < 1e-9:
        return None
    p, q = ux * ux + uy * uy, vx * vx + vy * vy
    x, y = (vy * p - uy * q) / (2 * cross), (ux * q - vx * p) / (2 * cross)
    return a[0] + x, a[1] + y, math.hypot(x, y)


def _arc_runs(points):
    """Runs of corners that draw an arc, as in curves.py of the engine."""
    n = len(points)
    if n < FEWEST + 1:
        return []
    turns, sizes = [], []
    for k in range(n):
        (x0, y0), (x1, y1), (x2, y2) = [points[(k + i) % n][:2] for i in (-1, 0, 1)]
        ux, uy, vx, vy = x1 - x0, y1 - y0, x2 - x1, y2 - y1
        turns.append(math.degrees(math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)))
        sizes.append(math.hypot(vx, vy))
    gentle = [1 < abs(turn) < 16 for turn in turns]

    def fits(run):
        if len(run) > n:
            return False
        inner = [turns[k] for k in run[1:-1]]
        if not all([gentle[k] for k in run[1:-1]]) or min(inner) * max(inner) <= 0:
            return False
        circle = circle_through(points[run[0]], points[run[len(run) // 2]], points[run[-1]])
        if circle is None:
            return False
        x, y, radius = circle
        slack = 0.004 + 0.0005 * radius
        return all([abs(math.hypot(points[k][0] - x, points[k][1] - y) - radius) < slack for k in run])

    start = ([k for k in range(n) if not gentle[k]] + [0])[0]
    runs, k = [], 0
    while k + FEWEST <= n:
        run = [(start + k + i) % n for i in range(FEWEST + 1)]
        lengths = [sizes[i] for i in run[:-1]]
        if not fits(run) or max(lengths) > 4 * min(lengths):
            k += 1
            continue
        while k + len(run) <= n and fits(run + [(run[-1] + 1) % n]):
            run.append((run[-1] + 1) % n)
        if len(run) == n and all(gentle):
            return [run + run[:1]]
        runs.append(run)
        k += len(run) - 1
    return runs


def outline_parts(points):
    """An outline as lines and arcs: [(number of the first corner, start, middle, end)].

    middle is None for a line. A run of short sides along a circle becomes one arc.
    """
    n = len(points)
    parts, inside = [], set()
    for run in _arc_runs(points):
        half = len(run) // 2
        # A whole circle, or nearly, is made in two.
        halves = [run] if len(run) < 28 else [run[: half + 1], run[half:]]
        for part in halves:
            first, last = points[part[0]], points[part[-1]]
            middle = points[part[len(part) // 2]]
            parts.append((part[0], first, middle, last))
        inside.update(run[:-1])
    for k in range(n):
        if k not in inside:
            parts.append((k, points[k], None, points[(k + 1) % n]))
    return sorted(parts, key=lambda part: part[0])


def along_wall(wall, distance):
    """(x, y) at a distance from the start of a straight or curved wall, along its centre line."""
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    if not wall.get("middle"):
        length = math.hypot(x1 - x0, y1 - y0)
        return x0 + distance * (x1 - x0) / length, y0 + distance * (y1 - y0) / length
    xm, ym = wall["middle"]
    x, y, radius = circle_through((x0, y0), (xm, ym), (x1, y1))
    left = 1 if (xm - x0) * (y1 - y0) - (ym - y0) * (x1 - x0) > 0 else -1
    angle = math.atan2(y0 - y, x0 - x) + left * distance / radius
    return x + radius * math.cos(angle), y + radius * math.sin(angle)


def fraction_inside(points, low, high, slack):
    """Share of the points inside a box grown by slack."""
    if not points:
        return 0.0
    inside = sum(
        1 for p in points if all(low[k] - slack <= p[k] <= high[k] + slack for k in range(3))
    )
    return inside / len(points)


def slope_edge(outline, downhill, shortest=0.3, cut=0.1):
    """Footprint of a pitched roof and the level side that sets its slope.

    outline is [(x, y, z)] in metres. Returns (points, index, z), where side index
    runs from points[index] to the next point and lies at height z. Without a level
    side at its foot, the lowest corner is cut off a little to make one.
    """
    points = [tuple(p) for p in outline]
    n = len(points)

    def drop(p):
        return p[0] * downhill[0] + p[1] * downhill[1]

    turning = sum(
        points[i - 1][0] * points[i][1] - points[i][0] * points[i - 1][1] for i in range(n)
    )  # positive when the outline runs anticlockwise
    best = None
    bent = set(k for run in _arc_runs(points) for k in run[:-1])
    for i in range(n):
        if i in bent:
            continue  # a curved eaves would turn the plane into a cone
        a, b = points[i], points[(i + 1) % n]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        level = length >= shortest and abs(drop(b) - drop(a)) <= 0.02 * length
        # Revit slopes the roof up from this side, so the roof must lie uphill of it.
        outward = turning * ((b[1] - a[1]) * downhill[0] - (b[0] - a[0]) * downhill[1])
        if level and outward > 0:
            if best is None or drop(a) + drop(b) > best[0]:
                best = (drop(a) + drop(b), i)
    if best is not None:
        i = best[1]
        return points, i, (points[i][2] + points[(i + 1) % n][2]) / 2

    k = max(range(n), key=lambda i: drop(points[i]))
    corner = points[k]

    def towards(other):
        part = min(0.5, cut / (drop(corner) - drop(other)))
        return tuple(corner[m] + part * (other[m] - corner[m]) for m in range(3))

    a, b = towards(points[k - 1]), towards(points[(k + 1) % n])
    return points[:k] + [a, b] + points[k + 1 :], k, (a[2] + b[2]) / 2


def decimals(value):
    """The same data with whole numbers as floats.

    The browser saves 1.0 as 1. IronPython then refuses formats such as {:.2f}, and
    version 2.7 would round divisions down.
    """
    if isinstance(value, dict):
        # The numbers of the roofs over a wall are places in a list, not sizes.
        return dict((k, v if k == "under_roof" else decimals(v)) for k, v in value.items())
    if isinstance(value, list):
        return [decimals(v) for v in value]
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


WALL_WORDS = ("wall", "build", "bldg", "house", "dwelling", "residence", "brick", "outline")
ROOF_WORDS = ("roof", "gutter", "eave", "ridge", "hip", "valley", "fascia", "parapet")
OTHER_WORDS = ("retain", "text", "height", "level", "dim", "hatch", "fence", "contour", "bound")


def guess_layers(names, words):
    """Layers of a survey drawing that by their names show the walls, or the roof."""
    picked = []
    for name in names:
        plain = name.lower()
        if any(word in plain for word in words) and not any(word in plain for word in OTHER_WORDS):
            picked.append(name)
    return picked


STANDARD_LEAVES = (0.42, 0.47, 0.52, 0.57, 0.62, 0.67, 0.72, 0.77, 0.82, 0.87, 0.92, 1.02)
STANDARD_HEIGHTS = (2.04, 2.34, 2.40)
CLEARANCE = 0.005  # the frame is about this much wider than the leaf


def standard_door(width, height, leaves=1):
    """The Australian standard leaf size (width of the opening, height) that a door was made for, or None."""
    leaf = (width - CLEARANCE) / leaves
    near = nearest(leaf, STANDARD_LEAVES, lambda v: v)
    tall = nearest(height, STANDARD_HEIGHTS, lambda v: v)
    if abs(near - leaf) > 0.015 or abs(tall - height) > 0.020:
        return None
    return near * leaves, tall


def turned_window(window):
    """The same measurements for someone on the other side of the wall, see window.py of the engine.

    For when the side that was taken for the inside of the building is the outside.
    """
    width, wall = window["width"], window["wall_thickness"]
    panes = []
    for pane in window["panes"]:
        panes.append(
            dict(
                pane,
                low=[width - pane["high"][0], pane["low"][1]],
                high=[width - pane["low"][0], pane["high"][1]],
                front=wall - pane["back"],
                back=wall - pane["front"],
                glass=wall - pane["glass"],
            )
        )
    return dict(
        window,
        panes=panes,
        seen_from="outside" if window["seen_from"] == "inside" else "inside",
        trim_inside=window["trim_outside"],
        trim_outside=window["trim_inside"],
    )


def fit_panes(window, width, height, step=0.005, near=0.015):
    """The panes for an opening of this size, with edges that nearly line up put in one line.

    Edges are rounded to `step`, and stay at least one step inside the opening.
    """
    panes = [dict(pane, low=list(pane["low"]), high=list(pane["high"])) for pane in window["panes"]]
    for k, size, measured in ((0, width, window["width"]), (1, height, window["height"])):
        # The frame keeps its width, so both ends move by half of the difference.
        shift = (size - measured) / 2
        for end in ("low", "high"):
            line = []
            for pane in sorted(panes, key=lambda p: p[end][k]) + [None]:
                if line and (pane is None or pane[end][k] - line[-1][end][k] > near):
                    at = sum(p[end][k] for p in line) / len(line) + shift
                    at = min(max(round(at / step) * step, step), size - step)
                    for p in line:
                        p[end][k] = at
                    line = []
                line.append(pane)
    return panes


def split_panes(panes, low, high):
    """How the panes divide a rectangle, as nested parts from the outside in.

    A part is ("pane", pane, low, high), or ("split", axis, a, b, first, second) with a bar from a
    to b between its two parts. Panes that no straight bar divides give ValueError.
    """
    if len(panes) == 1:
        return ("pane", panes[0], tuple(low), tuple(high))
    # The widest bar comes first, and an upright one before a level one.
    bars = []
    for axis in (0, 1):
        ordered = sorted(panes, key=lambda p: p["low"][axis])
        for n in range(1, len(ordered)):
            a, b = max(p["high"][axis] for p in ordered[:n]), min(p["low"][axis] for p in ordered[n:])
            if b - a > 0.001:
                bars.append((-(b - a) if axis else -(b - a) - 0.01, axis, a, b, ordered[:n], ordered[n:]))
    if not bars:
        raise ValueError("no straight bar divides the panes")
    _, axis, a, b, first, second = min(bars, key=lambda bar: bar[:4])
    if abs(_front(first) - _front(second)) > 0.008:
        # Sashes one behind the other: each has its own bar there, as wide as the gap.
        inner, outer = b, a
    else:
        inner, outer = a, b
    end, start = list(high), list(low)
    end[axis], start[axis] = inner, outer
    return ("split", axis, a, b, split_panes(first, low, end), split_panes(second, start, high))


def _front(panes):
    return sum(pane["front"] for pane in panes) / len(panes)


def sill_above(bottom, levels):
    """Height of a sill above the nearest level below it, or None if that is unlikely to be its floor."""
    below = [bottom - level for level in levels if 0.02 < bottom - level < 3.0]
    return min(below) if below else None

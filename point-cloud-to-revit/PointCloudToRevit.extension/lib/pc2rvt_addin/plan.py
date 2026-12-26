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
    for i in range(n):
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

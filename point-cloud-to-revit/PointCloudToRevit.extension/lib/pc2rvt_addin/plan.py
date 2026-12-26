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

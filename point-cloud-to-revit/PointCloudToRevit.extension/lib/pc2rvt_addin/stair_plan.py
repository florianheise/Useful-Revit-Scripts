# -*- coding: utf-8 -*-
"""Works out how to build a scanned stair, without needing Revit. Lengths are in metres."""
from __future__ import division

import math

RUN_ERROR = 0.02  # a flight whose length would be off by more is sketched with its own going
LEVEL_REACH = 0.60  # the top of a stair is tied to a level this close to it


def stair_label(number, stair):
    kinds = [flight["kind"] for flight in stair["flights"]]
    extra = " with winders" if "winding" in kinds else ", curved" if "curved" in kinds else ""
    return "Stair {}: {:.0f} risers, {:.2f} m high, {} flight{}{}".format(
        number, stair["risers"], stair["top"] - stair["base"], len(kinds), "" if len(kinds) == 1 else "s", extra
    )


def usual_going(stair):
    """The tread depth for the whole stair, which Revit uses for all runs that are not sketched."""
    flights = [f for f in stair["flights"] if f["kind"] == "straight"]
    flights = flights or [f for f in stair["flights"] if f["kind"] == "curved"] or stair["flights"]
    treads = sum(f["risers"] - 1 for f in flights)
    return sum(f["going"] * (f["risers"] - 1) for f in flights) / treads


def is_regular(flight, going):
    """Whether Revit's own straight or spiral run gives this flight."""
    return flight["kind"] != "winding" and abs(flight["going"] - going) * (flight["risers"] - 1) < RUN_ERROR


def choose_levels(base, top, heights):
    """(number of the base level, number of the top level, whether the top is tied to it).

    heights are those of the levels in the model. Revit needs a higher level to start a stair,
    even if the stair then gets a height of its own.
    """
    order = sorted(range(len(heights)), key=lambda k: heights[k])
    if len(order) < 2 or heights[order[-1]] - heights[order[0]] < 0.001:
        raise ValueError("Revit needs two levels at different heights to make a stair. Add one and try again.")
    foot = min(order, key=lambda k: abs(heights[k] - base))
    higher = [k for k in order if heights[k] > heights[foot] + 0.001]
    if not higher:
        # The stair stands on the highest level, so measure it from the one below.
        foot = [k for k in order if heights[k] < heights[foot] - 0.001][-1]
        higher = [k for k in order if heights[k] > heights[foot] + 0.001]
    head = min(higher, key=lambda k: abs(heights[k] - top))
    return foot, head, abs(heights[head] - top) <= LEVEL_REACH


def middle_of(line):
    (x0, y0), (x1, y1) = line
    return (x0 + x1) / 2, (y0 + y1) / 2


def run_line(flight, going):
    """Both ends of the path of a straight run, from its first to its last riser.

    The path has the length that gives the right number of risers. Any difference is
    shared between both ends.
    """
    (x0, y0), (x1, y1) = middle_of(flight["lines"][0]), middle_of(flight["lines"][-1])
    length = math.hypot(x1 - x0, y1 - y0)
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    half = going * (flight["risers"] - 1) / 2
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    return (x - half * ux, y - half * uy), (x + half * ux, y + half * uy)


def outline_of(flight):
    """The four corners from the first to the last riser of a straight flight."""
    (a, b), (c, d) = flight["lines"][0], flight["lines"][-1]
    return [a, b, d, c]


def off_place(expected, made):
    """The largest distance between two outlines, measured along and across the first one."""
    (x0, y0), (x1, y1) = expected[0], expected[1]
    length = math.hypot(x1 - x0, y1 - y0)
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    worst = 0.0
    for vx, vy in ((ux, uy), (-uy, ux)):
        spans = []
        for points in (expected, made):
            places = [p[0] * vx + p[1] * vy for p in points]
            spans.append((min(places), max(places)))
        worst = max(worst, abs(spans[0][0] - spans[1][0]), abs(spans[0][1] - spans[1][1]))
    return worst

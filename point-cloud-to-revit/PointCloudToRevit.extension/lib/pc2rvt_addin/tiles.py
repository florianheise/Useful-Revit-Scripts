"""Splits a region into boxes small enough for Revit's point limit.

PointCloudInstance.GetPoints returns no more points than asked for, and an
arbitrary subset when more would qualify. So a box that comes back full is halved and read
again. Nothing here depends on Revit.
"""
from __future__ import division

import math


def make_tiles(low, high, size):
    """Boxes of about the given size covering low..high, as (low, high) tuples."""
    counts = [max(1, int(math.ceil((high[k] - low[k]) / size))) for k in range(3)]
    steps = [(high[k] - low[k]) / counts[k] for k in range(3)]
    tiles = []
    for i in range(counts[0]):
        for j in range(counts[1]):
            for k in range(counts[2]):
                index = (i, j, k)
                start = tuple(low[n] + steps[n] * index[n] for n in range(3))
                tiles.append((start, tuple(start[n] + steps[n] for n in range(3))))
    return tiles


def halve(low, high):
    """Cut a box in two across its longest side."""
    axis = max(range(3), key=lambda k: high[k] - low[k])
    middle = (low[axis] + high[axis]) / 2
    cut_high = tuple(middle if k == axis else high[k] for k in range(3))
    cut_low = tuple(middle if k == axis else low[k] for k in range(3))
    return (low, cut_high), (cut_low, high)


def read_tile(low, high, read, limit, smallest):
    """Yield the complete contents of a box, halving it while it comes back full.

    read(low, high) returns (count, points). Raises ValueError if a box of the
    smallest size is still full, because its points would be incomplete.
    """
    pending = [(low, high)]
    while pending:
        low, high = pending.pop()
        count, points = read(low, high)
        if count < limit:
            if count:
                yield low, high, count, points
        elif max(high[k] - low[k] for k in range(3)) <= smallest:
            raise ValueError("Too many points in one small area. Use a larger point spacing.")
        else:
            pending.extend(halve(low, high))

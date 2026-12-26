"""Measures the parts of one unit of joinery: ends, front, benchtop and kickboard."""

import numpy as np

KICK_HEIGHT, KICK_SETBACK = 0.10, 0.05  # used where the kickboard was not seen
BENCHTOP, BENCH_OVERHANG = 0.033, 0.02
SHELF = 0.018


def measure(p, unit):
    """A dictionary of sizes. p holds the points along the wall, out from it, and above the floor."""
    u, out, z = p.T
    low, high = unit.low, unit.high
    wide = (u > low - 0.12) & (u < high + 0.12)
    u, out, z = u[wide], out[wide], z[wide]
    within = (u > low + 0.05) & (u < high - 0.05)
    front, top, bottom, depth = unit.front, unit.top, unit.bottom, unit.depth
    measured = {"kick": False, "benchtop": False, "ends": False}

    face = within & (np.abs(out - front) < 0.025) & (z > bottom + 0.12) & (z < top - 0.08)
    if unit.kind != "shelves" and face.sum() > 20:
        front = _peak(out[face], 0.005)
    on_front = np.abs(out - front) < 0.012

    benchtop = None
    if unit.kind in ("base", "island") or (unit.kind == "shelves" and unit.bottom == 0.0):
        level = within & (np.abs(z - top) < 0.03) & (out > 0.08) & (out < depth + 0.02)
        if level.sum() > 20:
            top = _peak(z[level], 0.004)
        edge = within & (np.abs(z - top) < 0.012) & (out < depth + 0.12)
        if edge.sum() > 20:
            depth = _end(out[edge], u[edge], 1, share=0.8)  # things on it can hide its edge
            strip = out[within & (z < top - 0.006) & (z > top - 0.08) & (out > front + 0.008) & (np.abs(out - depth) < 0.02)]
            if len(strip) > 60 and unit.kind != "shelves":
                depth = _peak(strip, 0.003)
        if unit.kind != "shelves":
            overhang = depth - front
            if overhang > 0.008:
                # Its front edge is a narrow upright strip that stands out past the doors.
                strip = z[within & (np.abs(out - depth) < min(0.008, 0.45 * overhang)) & (z > top - 0.12)]
                thick = top - np.percentile(strip, 3) if len(strip) > 40 else 0.0
                fine = 0.010 < thick < 0.10
                measured["benchtop"] = bool(fine)
                benchtop = {"thickness": float(thick if fine else BENCHTOP), "overhang": float(overhang)}
            else:
                depth = front = max(front, depth)
    else:
        # The top of tall units and wall units is seldom seen, so the ends of the front count.
        near = within & on_front & (np.abs(z - top) < 0.10)
        top = _end(z[near], u[near], 1, top)
        if bottom > 0.3:
            near = within & on_front & (np.abs(z - bottom) < 0.10)
            bottom = _end(z[near], u[near], -1, bottom)
        depth = front

    if unit.kind == "shelves":
        strip = within & (np.abs(out - depth) < 0.012) & (np.abs(z - top) < 0.03)
        if strip.sum() > 40:
            top = _end(z[strip], u[strip], 1)  # seen from below, the top board shows its underside
        inside = (np.abs(out - depth) < 0.06) & (z > bottom + 0.05) & (z < top)
        ends = (np.abs(z - top) < 0.012) & (out > 0.05) & (out < depth)
        on_front = ends if ends.sum() > 40 else inside
    rows = on_front & (z > bottom + 0.05) & (z < top + 0.012)
    if unit.kind in ("base", "island") and benchtop:
        rows &= z < top - benchtop["thickness"] - 0.005
    if unit.kind == "island":
        rows = np.abs(z - top) < 0.012  # its top stands out at the ends too
    new = [_corner(u[rows], z[rows], end, way) for end, way in ((low, -1), (high, 1))]
    measured["ends"] = all(value is not None for value in new)
    low, high = (value if value is not None else end for value, end in zip(new, (low, high)))

    kick = None
    if bottom == 0.0 and unit.kind != "shelves":
        kick = {"height": KICK_HEIGHT, "setback": KICK_SETBACK}
        foot = within & on_front & (z > 0.03) & (z < 0.35)
        if foot.sum() > 30:
            starts = _end(z[foot], u[foot], -1)
            behind = within & (z > 0.02) & (z < starts - 0.01) & (out < front - 0.015) & (out > front - 0.15)
            if starts < 0.045:
                kick, measured["kick"] = None, True
            elif starts < 0.25 and behind.sum() > 20:
                kick, measured["kick"] = {"height": starts, "setback": float(front - _peak(out[behind], 0.005))}, True
    return {
        "kind": unit.kind, "low": float(low), "high": float(high), "width": float(high - low), "back": unit.back,
        "bottom": float(bottom), "top": float(top), "depth": float(depth), "front": float(front),
        "kick": kick, "benchtop": benchtop,
        "shelves": [float(s) for s in unit.shelves if s < top - 0.05],
        "to_ceiling": bool(unit.to_ceiling), "confidence": round(float(min(1.0, unit.confidence)), 2),
        "measured": measured,
    }


def _peak(values, step):
    """The value at which most points lie."""
    k = np.floor((values - values.min()) / step).astype(int)
    count = np.convolve(np.bincount(k), np.ones(3), "same")
    middle = values.min() + (int(np.argmax(count)) + 0.5) * step
    return float(np.median(values[np.abs(values - middle) <= 1.5 * step]))


def _end(values, other, way, usual=None, share=0.5):
    """Where a surface ends, as the middle of the last points of each strip across it. way is 1 or -1."""
    if len(values) < 10:
        return usual
    strip = np.floor((other - other.min()) / 0.05).astype(int)
    last = np.full(strip.max() + 1, -np.inf)
    np.maximum.at(last, strip, way * values)
    return float(way * np.quantile(last[np.isfinite(last)], share))


def _corner(along, up, end, way):
    """The end of a front near where it was expected, or None if the surface runs on there."""
    near = np.abs(along - end) < 0.10
    if near.sum() < 10:
        return None
    found = _end(along[near], up[near], way)
    return None if abs(found - end) > 0.085 else found

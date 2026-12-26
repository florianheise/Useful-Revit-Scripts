"""Finds the plates of switches and power outlets on one face of a wall."""

import numpy as np

from .relief import Relief, pieces

REACH = (-0.03, 0.06)
DEPTH = (0.0015, 0.045)  # how far a plate stands off the wall
LONG, SHORT = (0.065, 0.26), (0.055, 0.135)  # range of the longer and the shorter side
CARD = (0.100, 0.140)  # larger both ways than this is a card or a notice
USUAL = [  # common plates, and how far off a measured size may be
    (0.116, 0.076, 0.010),  # the usual size in Australia, lying or standing
    (0.076, 0.116, 0.010),
    (0.130, 0.086, 0.005),
    (0.086, 0.130, 0.005),
    (0.147, 0.076, 0.007),
    (0.080, 0.080, 0.006),  # the usual sizes in Europe
    (0.086, 0.086, 0.005),
]
STAIN = 14  # least difference in colour, of 255
DENSE = 0.8  # share of the squares on and around a plate that must hold points
EDGE = 0.0012  # least step at the edge of a plate, once the picture has been smoothed
RING = 0.02  # wall that has to show all round a plate
LOW, BENCH, HIGH = 0.75, 0.85, 1.45  # heights above the floor that tell an outlet from a switch
BESIDE_DOOR = 0.50
SURE = 0.6


def find_plates(u, v, height, rgb, size):
    """Plates on a face, as dictionaries, the relief they were found on, and 1 or -1 for its side.

    u runs along the wall and v up it. height is the distance in front of the face. The side is -1 if
    the surface turns out to be seen from the other way, as with a wall of the wrong thickness.
    """
    relief = Relief(u, v, height, rgb, size, REACH)
    way = 1
    if _seen_from_behind(relief):
        way, relief = -1, Relief(u, v, -height, rgb, size, REACH)
    found = []
    if relief.count < 500 or not np.isfinite(relief.noise):
        return found, relief, way
    raised = np.nan_to_num(relief.off, nan=-1.0)
    least = max(DEPTH[0], 3 * relief.noise)
    masks = [("shape", (raised > k * least) & (raised < DEPTH[1])) for k in (1, 2)]
    if relief.contrast is not None:
        least = max(STAIN, 5 * relief.stain)
        masks += [("colour", (relief.contrast > k * least) & relief.valid) for k in (1, 2)]
    for evidence, mask in masks:
        for where, piece in pieces(mask, relief.cell):
            plate = _measure(relief, where, piece, evidence == "colour")
            if plate:
                found.append(dict(plate, evidence={evidence}))
    return _merged(found), relief, way


def _seen_from_behind(relief):
    """True if things stand off the wall the wrong way. Skirtings, frames and posters are on the side of the room."""
    off = relief.off[np.isfinite(relief.off)]
    least = max(0.003, 4 * relief.noise)
    behind, front = (off < -least).sum(), (off > least).sum()
    return behind > 1.3 * front and behind * relief.cell**2 > 0.004


def _measure(relief, where, piece, stained=False):
    """The rectangle of a piece, or None if it is no plate."""
    cell = relief.cell
    if max(piece.shape) * cell > 1.6 * LONG[1]:
        return None
    # Edges where the piece is about as long as elsewhere, so that a plug or cord does not count.
    edges = []
    for axis in (0, 1):
        run = piece.sum(axis=1 - axis)
        full = np.flatnonzero(run > 0.5 * np.percentile(run, 80))
        edges.append((where[axis].start + full[0], where[axis].start + full[-1] + 1))
    (a0, a1), (b0, b1) = edges
    wide, tall = (a1 - a0) * cell, (b1 - b0) * cell
    if not (LONG[0] <= max(wide, tall) <= LONG[1] and SHORT[0] <= min(wide, tall) <= SHORT[1]):
        return None
    if min(wide, tall) > CARD[0] and max(wide, tall) > CARD[1]:
        return None
    inner = piece[a0 - where[0].start : a1 - where[0].start, b0 - where[1].start : b1 - where[1].start]
    fill = float(inner.mean())
    if fill < 0.75 or piece.sum() > 1.5 * inner.size:
        return None
    n = int(round(2 * RING / cell))
    if relief.dense[max(0, a0 - n) : a1 + n, max(0, b0 - n) : b1 + n].mean() < DENSE:
        return None
    clear, worst = _clear_around(relief, a0, a1, b0, b1, stained)
    if clear < 0.6:
        return None
    off = relief.off[a0:a1, b0:b1]
    off = off[np.isfinite(off)]
    if len(off) < 0.6 * inner.size:
        return None
    depth = float(np.percentile(off, 60))
    if stained:
        # Nothing stands out by its thickness here, so the colour has to change at every edge instead.
        steps = _steps(relief.contrast, a0, a1, b0, b1)
        crisp = steps[0] / max(1.0, float(np.median(relief.contrast[a0:a1, b0:b1])))
        if abs(depth) > DEPTH[1] / 3 or crisp < 0.5:
            return None
    else:
        steps = _steps(relief.off, a0, a1, b0, b1)
        crisp = steps[1] / max(0.001, depth)
        if steps[1] < max(EDGE, 2 * relief.noise) or crisp < 0.4:
            return None
    # Smoothing has spread the edges, but where it falls to half has stayed in place.
    raster = relief.contrast if stained else relief.off
    (left, right), (bottom, top) = _half_way(raster, a0, a1, b0, b1)
    colour = None if relief.contrast is None else float(np.median(relief.contrast[a0:a1, b0:b1]))
    return {
        "u": (left + right) / 2 * cell,
        "v": (bottom + top) / 2 * cell,
        "width": (right - left) * cell,
        "height": (top - bottom) * cell,
        "depth": depth,
        "fill": fill,
        "clear": clear,
        "free": min(1.0, 0.6 + 0.5 * worst),
        "crisp": min(1.0, crisp / 0.6),
        "contrast": colour,
    }


def _half_way(raster, a0, a1, b0, b1):
    """The ends of a rectangle in both directions, in parts of a cell, where a raster falls to half."""
    full = np.nanmedian(raster[a0:a1, b0:b1])
    ends = []
    for start, end, lines in (
        (a0, a1, raster[:, b0 + 2 : b1 - 2]),
        (b0, b1, raster[a0 + 2 : a1 - 2].T),
    ):
        profile = np.nan_to_num([np.median(line[np.isfinite(line)]) if np.isfinite(line).any() else 0 for line in lines])
        found = []
        for edge, way in ((start, 1), (end - 1, -1)):
            place = edge + (0 if way > 0 else 1)
            for k in range(edge - way, edge + 5 * way, way):
                if 0 <= k < len(profile) and 0 <= k + way < len(profile) and profile[k] < full / 2 <= profile[k + way]:
                    place = k + 0.5 + way * (full / 2 - profile[k]) / (profile[k + way] - profile[k])
                    break
            found.append(place)
        ends.append(found)
    return ends


def _steps(raster, a0, a1, b0, b1):
    """How much a raster drops at the four edges of a rectangle, smallest first. 0 where nothing was scanned."""
    n = 3
    steps = []
    for axis, start, end in ((0, a0, a1), (1, b0, b1)):
        for edge, way in ((start, 1), (end - 1, -1)):
            parts = []
            for near in (edge + way, edge - way * (n + 1)):
                far = near + way * (n - 1)
                band = slice(max(0, min(near, far)), max(0, max(near, far) + 1))
                part = raster[(band, slice(b0, b1)) if axis == 0 else (slice(a0, a1), band)]
                part = part[np.isfinite(part)]
                parts.append(np.median(part) if len(part) > 5 else np.nan)
            steps.append(np.nan_to_num(parts[0] - parts[1]))
    return sorted(float(step) for step in steps)


def _clear_around(relief, a0, a1, b0, b1, stained):
    """Share of the strip round a rectangle that shows the plain wall, on the worst two of its sides."""
    n = max(2, int(round(RING / relief.cell)))
    gap = 2  # smoothing blurs the edge
    level = max(DEPTH[0], 3 * relief.noise)
    plain = np.abs(np.nan_to_num(relief.off, nan=9.0)) < level
    if stained:
        plain &= relief.contrast < max(STAIN, 5 * relief.stain)
    shares = []
    for part in (
        (slice(a0 - gap - n, a0 - gap), slice(b0, b1)),
        (slice(a1 + gap, a1 + gap + n), slice(b0, b1)),
        (slice(a0, a1), slice(b0 - gap - n, b0 - gap)),
        (slice(a0, a1), slice(b1 + gap, b1 + gap + n)),
    ):
        if min(part[0].start, part[1].start) < 0:
            shares.append(0.0)
            continue
        strip = plain[part]
        shares.append(float(strip.mean()) if strip.size else 0.0)
    return sorted(shares)[1], min(shares)


def _merged(found):
    """One plate for each place. Several masks can show the same one, at slightly different sizes."""
    kept = []
    for plate in sorted(found, key=lambda p: ("shape" not in p["evidence"], -p["fill"] * p["clear"])):
        same = next(
            (
                k
                for k in kept
                if abs(k["u"] - plate["u"]) < (k["width"] + plate["width"]) / 2
                and abs(k["v"] - plate["v"]) < (k["height"] + plate["height"]) / 2
            ),
            None,
        )
        if same is None:
            kept.append(plate)
        else:
            same["evidence"] |= plate["evidence"]
    return kept


def usual_size(width, height):
    """(width, height, True if it is a common plate). Others are rounded to 5 mm."""
    def misfit(size):
        return max(abs(size[0] - width), abs(size[1] - height)) / size[2]

    best = min(USUAL, key=misfit)
    if misfit(best) <= 1:
        return best[0], best[1], True
    return round(width / 0.005) * 0.005, round(height / 0.005) * 0.005, False


def judge(plate, above_floor, to_door):
    """(kind, confidence, note). above_floor is the height of the middle, to_door the distance to the nearest door."""
    width, height, usual = usual_size(plate["width"], plate["height"])
    wide, tall = width > 1.25 * height, height > 1.25 * width
    note = ""
    if above_floor < LOW:
        kind, sense = "outlet", 1.0
    elif above_floor < HIGH:
        if to_door is not None and to_door < BESIDE_DOOR:
            kind, sense = "switch", 1.0
        elif tall:
            kind, sense = "switch", 0.85
        elif wide and above_floor > BENCH:
            kind, sense, note = "outlet", 0.8, "Taken for an outlet above a bench, from its shape."
        else:
            kind, sense, note = "switch", 0.7, "It is not beside a door, so it could be an outlet."
    else:
        kind = "outlet" if wide else "switch"
        sense, note = 0.45, "It is high on the wall. It could be a thermostat, an intercom or an alarm."
    both = len(plate["evidence"]) == 2
    if "shape" not in plate["evidence"]:
        sense *= 0.55
        note = (note + " Only its colour shows, not its thickness.").strip()
    looks = min(1.0, plate["fill"] / 0.9) * min(1.0, plate["clear"] / 0.85) * plate["crisp"] * plate["free"]
    confidence = sense * looks * (1.0 if usual else 0.75) * (1.0 if both else 0.9)
    return kind, round(float(confidence), 2), note

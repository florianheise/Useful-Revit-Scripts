"""Finds lights in, on and below one ceiling."""

import numpy as np
from scipy import ndimage

from .relief import Relief, pieces, square

REACH = (-0.18, 0.30)
LEAST = 0.004  # metres off the ceiling that count as something there
STAIN = 22
HOLE = 0.03  # smallest gap in the scan that can be a light
SMALL, LARGE = 0.05, 2.7
SMALLEST_SQUARE = 0.08
LIKE = 0.80  # least agreement with a circle or a rectangle
DOWNLIGHT, ROUND = 0.30, 0.70  # largest diameters
PANEL = (0.25, 0.75, 1.65)  # shorter side from and to, and the longest long side
LINEAR = (0.03, 0.45, 2.6)
ALARM = ((0.08, 0.17), (0.020, 0.075))  # diameter and height of a smoke alarm
VOXEL = 0.04
HANGS_WITHIN = 1.1  # largest width of a pendant
EDGE = 0.15
TRAIL = 0.025  # half the width of a trail
RING = 0.06  # how far round a light the ceiling has to show
FINEST, BLOCK = 0.006, 0.15  # see relief.py


def find_ceiling_lights(u, v, up, rgb, size):
    """Lights in or on a ceiling, as dictionaries, and the relief they were found on."""
    relief = Relief(u, v, up, rgb, size, REACH, FINEST, BLOCK)
    if relief.count < 1000 or not np.isfinite(relief.noise):
        return [], relief
    cell = relief.cell
    off = np.nan_to_num(relief.off, nan=0.0)
    odd = relief.valid & (np.abs(off) > max(LEAST, 4 * relief.noise))
    if relief.contrast is not None:
        odd |= relief.valid & (relief.contrast > max(STAIN, 6 * relief.stain))
    n = max(3, int(round(HOLE / 2 / cell)) | 1)
    solid = ndimage.binary_closing(np.pad(relief.seen, n), square(n))[n:-n, n:-n]
    empty = ndimage.binary_fill_holes(solid) & ~solid
    empty = ndimage.binary_dilation(ndimage.binary_opening(empty, square(n)), square(3))
    plain = solid & ~odd
    found = []
    # A lamp can throw rays back beside it, so the hole of a recessed one is also looked at by itself.
    for mask in (odd | empty, empty):
        for where, piece in pieces(mask, cell, 0.016, 0.040):
            if max(piece.shape) * cell > 1.5 * LARGE or min(piece.shape) * cell < LINEAR[0]:
                continue
            light = _measure(relief, where, piece, empty)
            if light and _surrounded(light, plain | odd if mask is empty else plain, cell):
                found.append(light)
    kept = []
    # Of two at one place the cleaner shape counts, but a part of a large light can be a clean shape too.
    for light in sorted(found, key=lambda light: -light.pop("like") - 0.3 * light["height"]):
        if all(np.hypot(k["u"] - light["u"], k["v"] - light["v"]) > (k["height"] + light["height"]) / 2 for k in kept):
            kept.append(light)
    return kept, relief


def _surrounded(light, plain, cell):
    """True if plain ceiling shows on all sides. Shadow gaps, cornices and cupboards have a wall on one side."""
    t = np.linspace(-1, 1, 25)
    half = np.array([light["width"], light["height"]]) / 2 + RING
    if light["round"]:
        a = np.pi * np.append(t, t + 0.04)
        ring = np.stack([np.cos(a), np.sin(a)], axis=1) * half
    else:
        one = np.ones(len(t))
        ring = np.vstack([np.stack(side, axis=1) for side in ((t, one), (t, -one), (one, t), (-one, t))]) * half
    c, s = np.cos(light["angle"]), np.sin(light["angle"])
    at = ((ring @ np.array([[c, s], [-s, c]]) + [light["u"], light["v"]]) / cell).astype(int)
    good = (at >= 0).all(axis=1) & (at < plain.shape).all(axis=1)
    good[good] = plain[tuple(at[good].T)]
    return all(part.mean() > 0.4 for part in np.array_split(good, 4)) and good.mean() > 0.65


def _without_tails(piece, cell):
    """The body of a piece. Rays that pass the edge of a lamp leave thin trails beside it."""
    n = min(int(0.15 * min(piece.shape)), int(TRAIL / cell))
    if n < 2:
        return piece
    across = np.arange(-n, n + 1)
    disc = across[:, None] ** 2 + across[None] ** 2 <= (n + 0.5) ** 2
    labels, count = ndimage.label(ndimage.binary_opening(np.pad(piece, n), disc)[n:-n, n:-n])
    if not count:
        return piece
    return labels == 1 + np.argmax(np.bincount(labels.ravel())[1:])


def _measure(relief, where, piece, empty):
    cell = relief.cell
    piece = _without_tails(piece, cell)
    cells = np.argwhere(piece)
    outline = cells[~ndimage.binary_erosion(np.pad(piece, 1))[1:-1, 1:-1][piece]]
    best = None
    for degrees in range(0, 90, 3):
        c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
        turned = outline @ np.array([[c, -s], [s, c]])
        # The ends without the outermost cells, which may be specks.
        low, high = np.percentile(turned, [1, 99], axis=0)
        area = np.prod(high - low + 1)
        if best is None or area < 0.98 * best[0]:
            best = area, degrees, low, high, np.array([[c, -s], [s, c]])
    area, degrees, low, high, turn = best
    wide, deep = (high - low + 1) * cell
    # How much of the piece and of the rectangle, or of a circle just as large, they have in common.
    turned = cells @ turn
    common = ((turned >= low - 0.5) & (turned <= high + 0.5)).all(axis=1).sum()
    as_rectangle = common / (area + len(cells) - common)
    centre = cells.mean(axis=0)
    common = (((cells - centre) ** 2).sum(axis=1) <= len(cells) / np.pi).sum()
    as_circle = common / (2 * len(cells) - common)
    middle = (low + high) / 2 @ turn.T + [where[0].start + 0.5, where[1].start + 0.5]
    angle = np.radians(degrees)
    if deep > wide:
        wide, deep, angle = deep, wide, angle + np.pi / 2
    off = relief.off[where][piece & np.isfinite(relief.off[where])]
    hole = float(empty[where][piece].mean())
    level = float(np.median(off)) if len(off) else 0.0
    low_part = float(-np.percentile(off, 10)) if len(off) else 0.0
    # Taking away the trails rounds the corners of a square a little. A small circle is only a few cells wide.
    is_round = as_circle > as_rectangle + (0.02 if wide > PANEL[0] else -0.03) and wide < 1.25 * deep
    if max(as_circle, as_rectangle) < LIKE:
        return None
    spread = 0 if hole > 0.25 else 2 * cell  # by smoothing
    light = {
        "u": float(middle[0] * cell),
        "v": float(middle[1] * cell),
        "angle": float(angle),
        "round": bool(is_round),
        "width": float(wide - spread),
        "height": float(deep - spread),
        "depth": max(0.0, low_part) if level < -LEAST else 0.0,
        "drop": 0.0,
        "note": "",
        "like": max(as_circle, as_rectangle),
    }
    recessed = hole > 0.25 or level > 0.01
    if is_round:
        wide = deep = 2 * np.sqrt(len(cells) / np.pi) * cell - spread
        light.update(u=float((centre[0] + where[0].start + 0.5) * cell), v=float((centre[1] + where[1].start + 0.5) * cell))
        light.update(width=float(wide), height=float(deep))
        size = light["width"]
        if not SMALL <= size <= ROUND:
            return None
        light["form"] = "downlight" if size <= DOWNLIGHT else "round"
        if ALARM[0][0] < size < ALARM[0][1] and ALARM[1][0] < light["depth"] < ALARM[1][1]:
            return dict(light, confidence=0.4, note="It could be a smoke alarm.")
        return dict(light, confidence=0.85 if recessed or light["depth"] > 0.012 else 0.55,
                    note="" if recessed or light["depth"] > 0.012 else "It lies flat on the ceiling, so it could be a vent or a cover.")
    if SMALLEST_SQUARE <= deep < PANEL[0] and wide < 1.25 * deep and (recessed or light["depth"] > 0.012):
        return dict(light, form="downlight", confidence=0.65)
    if PANEL[0] <= deep <= PANEL[1] and wide <= PANEL[2]:
        light["form"] = "panel"
        if recessed or light["depth"] > 0.03:
            return dict(light, confidence=0.75)
        if relief.contrast is None or np.median(relief.contrast[where][piece]) < 1.5 * STAIN:
            return None
        return dict(light, confidence=0.4, note="It is level with the ceiling, so it could be a hatch or a vent.")
    if LINEAR[0] <= deep < PANEL[0] and LINEAR[1] <= wide <= LINEAR[2] and (recessed or light["depth"] > 0.012):
        note = "" if light["depth"] > 0.03 else "It could be a slot vent."
        return dict(light, form="linear", confidence=0.65 if light["depth"] > 0.03 else 0.45, note=note)
    return None


def find_pendants(u, v, up, inside, lowest):
    """Things that hang free below a ceiling. up counts from the ceiling, so it is negative."""
    if len(u) < 30:
        return []
    keys = np.floor(np.stack([u, v, up - lowest], axis=1) / VOXEL).astype(int)
    keys = np.maximum(keys, 0)
    shape = keys.max(axis=0) + 2
    grid = np.zeros(shape, bool)
    grid[tuple(keys.T)] = True
    # A thin cord or a cage has gaps.
    labels, count = ndimage.label(ndimage.binary_dilation(grid, square(3)[:, :, None] | square(3)[None]))
    of = labels[tuple(keys.T)]
    found = []
    if not count:
        return found
    points = np.stack([u, v, up], axis=1)
    order = np.argsort(of, kind="stable")
    starts = np.searchsorted(of[order], np.arange(1, count + 2))
    for a, b in zip(starts[:-1], starts[1:]):
        if b - a < 30:
            continue
        p = points[order[a:b]]
        low, high = np.percentile(p, [1, 99], axis=0)
        size = high - low
        # What reaches down out of view stands on the floor.
        if size[:2].max() > HANGS_WITHIN or p[:, 2].min() < lowest + 2 * VOXEL or size.max() < 0.06:
            continue
        if high[2] < -0.45 or len(np.unique(np.floor(p / VOXEL), axis=0)) < 5:
            continue  # nothing goes up to the ceiling
        middle = (low + high) / 2
        around = middle[:2] + np.array([[-1, 0], [1, 0], [0, -1], [0, 1]]) * (size[:2] / 2 + EDGE)[[0, 0, 1, 1], None]
        if not inside(np.vstack([middle[:2], around])).all():
            continue  # a cupboard, a curtain or a wall light
        # The shade is where it is widest. A cord above it is left out.
        layers = np.floor((p[:, 2] - low[2]) / VOXEL).astype(int)
        spans = [np.ptp(p[layers == k][:, :2], axis=0).max() if (layers == k).sum() > 3 else 0 for k in range(layers.max() + 1)]
        shade = np.flatnonzero(np.array(spans) > 0.4 * max(spans))
        tall = (shade.max() - shade.min() + 1) * VOXEL
        wide = np.sort(size[:2])[::-1]
        is_round = wide[0] < 1.35 * wide[1]
        found.append(
            {
                "u": float(middle[0]), "v": float(middle[1]),
                "angle": 0.0 if size[0] >= size[1] else np.pi / 2,
                "round": bool(is_round), "form": "pendant",
                "width": float(wide.mean() if is_round else wide[0]),
                "height": float(wide.mean() if is_round else wide[1]),
                "depth": float(tall),
                "drop": float(max(0.0, -low[2] - tall)),
                "confidence": 0.55,
                "note": "It hangs below the ceiling. It could be a fan, a sign or a decoration.",
            }
        )
    return found

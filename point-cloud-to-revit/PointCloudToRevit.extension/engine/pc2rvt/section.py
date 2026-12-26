"""Finds the shape of a cross-section from the points on its surface.

Everything is described by a rounded rectangle: with a radius of half its width it is a
circle or an oval, and with no radius a rectangle. A section that fits none of these is
traced point by point.
"""

import numpy as np
from scipy.optimize import least_squares

from .geometry import simplify_loop

SECTORS = 36  # directions around the centre in which the surface is looked for
ARC = np.pi / 16  # step along rounded corners in the outline for the preview


def _outside(points, centre, width, height, radius):
    """Signed distance of points from a rounded rectangle, positive outside."""
    half = np.array([width, height]) / 2 - radius
    away = np.abs(points - centre) - half
    return np.hypot(*np.maximum(away, 0).T) + np.minimum(away.max(axis=1), 0) - radius


def _sector(points, centre):
    angle = np.arctan2(points[:, 1] - centre[1], points[:, 0] - centre[0])
    return (np.floor(angle / (2 * np.pi) * SECTORS).astype(int)) % SECTORS


def _error(residuals, weights):
    """Typical distance from the shape, without the worst tenth of the points."""
    size = np.abs(residuals)
    keep = size <= np.quantile(size, 0.9)
    return float(np.sqrt(np.average(residuals[keep] ** 2, weights=weights[keep])))


def _misfit(residuals, sector):
    """How far the average surface lies from the shape, whatever the noise of the scan."""
    counts = np.bincount(sector, minlength=SECTORS)
    means = np.bincount(sector, weights=residuals, minlength=SECTORS) / np.maximum(counts, 1)
    seen = counts >= max(3, len(residuals) / SECTORS / 10)
    return float(np.sqrt((means[seen] ** 2).mean())) if seen.any() else np.inf


def _traced(points, centre, sector):
    """(outline, sectors that were seen) going round the centre, up to one point for each sector."""
    reach = np.hypot(*(points - centre).T)
    radii = np.full(SECTORS, np.nan)
    enough = max(3, len(points) / SECTORS / 10)
    for k in range(SECTORS):
        if (sector == k).sum() >= enough:
            radii[k] = np.median(reach[sector == k])
    seen = np.isfinite(radii)
    # Handrails are nearly always the same on both sides, so the seen side serves for the other.
    mirrored = radii[(SECTORS // 2 - 1 - np.arange(SECTORS)) % SECTORS]
    radii = np.where(seen, radii, mirrored)
    # What was seen from neither side, such as the underside, is closed with a straight line.
    known = np.isfinite(radii)
    angles = (np.arange(SECTORS)[known] + 0.5) * 2 * np.pi / SECTORS
    outline = centre + radii[known, None] * np.column_stack([np.cos(angles), np.sin(angles)])
    return outline, seen


def _middle(points):
    low, high = np.quantile(points, 0.02, axis=0), np.quantile(points, 0.98, axis=0)
    return (low + high) / 2, high - low


def fit_section(points):
    """Shape of the section through (n, 2) points: lateral position and height, in metres.

    Returns a dict with "shape" (round, oval, rounded, rectangle or traced), "width",
    "height", "radius", "centre", "outline" (corners of a closed loop around the centre),
    "seen" (part of the surface that was scanned), "sides" that were scanned and "error"
    (typical distance of the points from the shape). None if there is too little to go by.
    """
    points = np.asarray(points, float)
    if len(points) < 30:
        return None
    centre, size = _middle(points)
    if size.max() < 0.005:
        return None
    # The side that faces the scanner has more points, but should not count for more.
    sector = _sector(points, centre)
    weights = 1 / np.sqrt(np.bincount(sector, minlength=SECTORS)[sector])
    start = np.array([centre[0], centre[1], max(size[0], 0.008), max(size[1], 0.008)])

    def solve(residuals, first, low, high):
        found = least_squares(residuals, np.clip(first, low, high), bounds=(low, high),
                              loss="soft_l1", f_scale=0.002)
        return found.x

    def circle_error(p):
        return np.hypot(points[:, 0] - p[0], points[:, 1] - p[1]) - p[2]

    reach = size.max()
    circles = []
    # An arc seen from one side only has its centre away from the middle of its points.
    for du, dv in ((0, 0), (0, -0.25), (0.25, 0), (-0.25, 0), (0, 0.25)):
        first = [centre[0] + du * reach, centre[1] + dv * reach, reach / 2]
        found = solve(lambda p: circle_error(p) * weights * 5, first,
                      [centre[0] - reach, centre[1] - reach, 0.003],
                      [centre[0] + reach, centre[1] + reach, 1.2 * reach])
        circles.append((_error(circle_error(found), weights), found))
    round_error, circle = min(circles, key=lambda item: item[0])

    def box_error(p):
        return _outside(points, p[:2], p[2], p[3], p[4] * min(p[2], p[3]) / 2)

    def pulled(p):
        # A side that was not scanned stays where the points end, instead of anywhere.
        return np.concatenate([box_error(p) * weights * 5, (p[:4] - start) * 0.05])

    boxes = []
    for corner in (0.05, 0.5, 0.95):
        found = solve(pulled, np.append(start, corner),
                      np.append(start - [reach, reach, 0, 0] - np.append([0, 0], start[2:] / 2), 0.0),
                      np.append(start + [reach, reach, 0, 0] + np.append([0, 0], start[2:] / 2), 1.0))
        boxes.append((_error(box_error(found), weights), found))
    square_error, box = min(boxes, key=lambda item: item[0])

    round_misfit = _misfit(circle_error(circle), sector)
    square_misfit = _misfit(box_error(box), sector)
    fits = round_misfit < max(1.25 * square_misfit, square_misfit + 0.0004)
    if len(np.unique(sector)) < 0.7 * SECTORS and round_misfit < 0.001:
        # Seen from one side, a tube can pass for many shapes. The tube is the likely one.
        fits = round_misfit < square_misfit + 0.0008
    # A flat face is also part of a circle, but of a far larger one.
    if fits and circle[2] < 0.9 * reach and round_error < 1.3 * square_error + 0.0004:
        misfit = round_misfit
        kind, middle, error = "round", circle[:2], round_error
        width = height = 2 * circle[2]
        radius = circle[2]
    else:
        misfit = square_misfit
        middle, (width, height), error = box[:2], box[2:4], square_error
        radius = box[4] * min(width, height) / 2
        if radius > 0.4 * min(width, height):
            kind, radius = "oval", min(width, height) / 2
        elif radius >= 0.003:
            kind = "rounded"
        else:
            kind, radius = "rectangle", 0.0

    sector = _sector(points, middle)
    outline, seen = _traced(points, middle, sector)
    if misfit > 0.0012 and seen.mean() > 0.4:
        kind, radius = "traced", 0.0
        reached = np.full(SECTORS, np.nan)
        reached[_sector(outline, middle)] = np.hypot(*(outline - middle).T)
        off = np.hypot(*(points - middle).T) - reached[sector]
        error = _error(off[np.isfinite(off)], weights[np.isfinite(off)])
        outline = simplify_loop(outline, 0.0012)
        low, high = outline.min(axis=0), outline.max(axis=0)
        middle, (width, height) = (low + high) / 2, high - low
        outline = outline - middle
    else:
        outline = box_outline(width, height, radius)
    angles = (np.flatnonzero(seen) + 0.5) * 360 / SECTORS
    sides = [
        name for name, at in (("right", 0), ("top", 90), ("left", 180), ("bottom", 270))
        if (np.abs((angles - at + 180) % 360 - 180) <= 20).any()
    ]
    return {
        "shape": kind,
        "width": float(width),
        "height": float(height),
        "radius": float(radius),
        "centre": [float(middle[0]), float(middle[1])],
        "outline": [[float(x), float(y)] for x, y in outline],
        "seen": float(seen.mean()),
        "sides": sides,
        "error": error,
    }


def box_outline(width, height, radius):
    """Corners round a rounded rectangle about its centre, with points along the arcs."""
    if radius <= 0:
        a, b = width / 2, height / 2
        return np.array([(a, -b), (a, b), (-a, b), (-a, -b)])
    steps = np.arange(0, np.pi / 2 + 1e-9, ARC)
    parts = []
    for k, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        angle = steps + k * np.pi / 2
        middle = np.array([sx * (width / 2 - radius), sy * (height / 2 - radius)])
        parts.append(middle + radius * np.column_stack([np.cos(angle), np.sin(angle)]))
    loop = np.vstack(parts)
    return loop[np.hypot(*(loop - np.roll(loop, 1, axis=0)).T) > 1e-6]

"""Scan points of a room of 5 x 4 m with Australian switches and outlets, and lights, at known places.

The wall along y = 0 is seen from inside, at y > 0. It has a door from x = 0.6 to 1.42.
"""

import numpy as np

HEIGHT = 2.7
# x and height of the middle, width, height, depth
PLATES = {
    "switch": (1.65, 1.10, 0.076, 0.116, 0.009),
    "low outlet": (3.0, 0.30, 0.116, 0.076, 0.009),
    "bench outlet": (4.2, 1.15, 0.116, 0.076, 0.009),
}
DOOR = (0.6, 1.42, 2.04)
WHITE, PLATE = np.array([205, 200, 190]), np.array([240, 240, 240])


def result(ceiling_in_parts=False):
    def wall(start, end, openings=()):
        return {
            "start": list(start), "end": list(end), "middle": None, "thickness": 0.11, "confidence": 0.9,
            "base": 0.0, "height": HEIGHT, "openings": list(openings),
        }

    door = {"kind": "door", "position": (DOOR[0] + DOOR[1]) / 2, "width": DOOR[1] - DOOR[0], "sill": 0.0, "height": DOOR[2]}
    outlines = [[[0, 0], [5, 0], [5, 4], [0, 4]]]
    if ceiling_in_parts:
        outlines = [[[0, 0], [2.0, 0], [2.0, 4], [0, 4]], [[2.0, 0], [5, 0], [5, 4], [2.0, 4]]]
    return {
        "storeys": [
            {
                "elevation": 0.0,
                "walls": [wall((0, -0.055), (5, -0.055), [door]), wall((5.055, 0), (5.055, 4))],
                "ceilings": [{"outline": [outline], "elevation": HEIGHT} for outline in outlines],
            }
        ]
    }


def scan(spacing=0.004, noise=0.0015, seed=3):
    """(points, colours)."""
    rng = np.random.default_rng(seed)
    points, colours = [], []

    def sheet(size):
        return rng.random((int(size[0] * size[1] / spacing**2), 2)) * size

    def add(xyz, colour):
        points.append(xyz)
        colours.append(np.broadcast_to(colour, xyz.shape))

    # The wall, with a slow bend of 6 mm.
    p = sheet((5, HEIGHT))
    p = p[~((p[:, 0] > DOOR[0]) & (p[:, 0] < DOOR[1]) & (p[:, 1] < DOOR[2]))]
    y, colour = 0.006 * np.sin(p[:, 0] * 1.2), np.repeat(WHITE[None], len(p), axis=0)
    for x, z, w, h, d in PLATES.values():
        on = (abs(p[:, 0] - x) < w / 2) & (abs(p[:, 1] - z) < h / 2)
        y[on] += d
        colour[on] = PLATE
    # A picture and a light card, which are neither.
    on = (abs(p[:, 0] - 2.4) < 0.25) & (abs(p[:, 1] - 1.5) < 0.2)
    y[on] += 0.02
    colour[on] = 90
    y[p[:, 1] < 0.09] += 0.012  # the skirting
    add(np.stack([p[:, 0], y, p[:, 1]], axis=1), colour)

    # The ceiling, with a recessed downlight, an oyster light, a batten, a flush panel and a smoke alarm.
    p = sheet((5, 4))
    x, y = p.T
    z, colour, keep = np.full(len(p), HEIGHT), np.repeat(WHITE[None], len(p), axis=0), np.ones(len(p), bool)
    r = np.hypot(x - 1.0, y - 1.0)
    keep &= ~(r < 0.045)
    z[(r >= 0.045) & (r < 0.055)] -= 0.004
    r = np.hypot(x - 2.5, y - 1.0)
    z[r < 0.175] -= 0.09 * np.sqrt(1 - (r[r < 0.175] / 0.19) ** 2)
    z[(abs(x - 1.5) < 0.6) & (abs(y - 3.0) < 0.05)] -= 0.06
    keep &= ~((abs(x - 3.9) < 0.6) & (abs(y - 3.0) < 0.15) & (rng.random(len(p)) > 0.03))
    r = np.hypot(x - 4.0, y - 1.0)
    z[r < 0.06] -= 0.04
    add(np.stack([x, y, z], axis=1)[keep], colour[keep])

    # A pendant with a cord, and a cupboard up to 300 mm below the ceiling.
    n = int(0.3 * 0.25 * np.pi / spacing**2 / 4)
    a, t = rng.random(n) * 2 * np.pi, rng.random(n)
    add(np.stack([2.6 + 0.15 * np.cos(a), 2.2 + 0.15 * np.sin(a), 1.8 + 0.25 * t], axis=1), WHITE)
    add(np.stack([np.full(300, 2.6), np.full(300, 2.2), 2.05 + 0.65 * rng.random(300)], axis=1), WHITE)
    p = sheet((0.6, 2.4))
    add(np.stack([4.2 + p[:, 0], np.full(len(p), 3.4), p[:, 1]], axis=1), WHITE)

    points, colours = np.vstack(points), np.vstack(colours).astype(float)
    points = points + rng.normal(0, noise, points.shape)
    return points, np.clip(colours + rng.normal(0, 6, colours.shape), 0, 255).astype(np.uint8)


def cut(patches, points, colours):
    """What the add-on would read for the patches."""
    for patch in patches:
        d = points - patch["origin"]
        local = np.stack([d[:, :2] @ patch["along"], d[:, :2] @ patch["across"], d[:, 2]], axis=1)
        keep = ((local > patch["low"]) & (local < patch["high"])).all(axis=1)
        yield patch, points[keep], None if colours is None else colours[keep]

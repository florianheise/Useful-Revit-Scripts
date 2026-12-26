"""Makes scan-like points of a small building with known dimensions."""

import numpy as np

SLAB = 0.25
HEIGHT = 2.70
EXTERNAL = 0.29
INTERNAL = 0.11

# Centre lines: x0, y0, x1, y1, thickness, openings as (from, to, sill, head)
WALLS = [
    (0, 0, 12, 0, EXTERNAL, [(2, 3.8, 0.9, 2.1), (8, 10.4, 0.9, 2.1)]),
    (12, 0, 12, 8, EXTERNAL, [(3, 4.5, 0.9, 2.1)]),
    (12, 8, 0, 8, EXTERNAL, [(2, 4, 0.9, 2.1)]),
    (0, 8, 0, 0, EXTERNAL, []),
    (5, 0, 5, 8, INTERNAL, [(1, 1.82, 0, 2.04), (6, 6.82, 0, 2.04)]),
    (5, 4.5, 12, 4.5, INTERNAL, [(2, 2.82, 0, 2.04)]),
]


def rectangle(rng, origin, u, v, density):
    count = rng.poisson(np.linalg.norm(np.cross(u, v)) * density)
    s = rng.random((count, 2))
    return np.asarray(origin) + s[:, :1] * np.asarray(u) + s[:, 1:] * np.asarray(v)


def in_wall(points, grow=-1e-6):
    inside = np.zeros(len(points), bool)
    for x0, y0, x1, y1, thickness, openings in WALLS:
        a, b = np.array([x0, y0], float), np.array([x1, y1], float)
        length = np.hypot(*(b - a))
        d = (b - a) / length
        t = (points[:, :2] - a) @ d
        n = (points[:, :2] - a) @ np.array([-d[1], d[0]])
        solid = (np.abs(n) < thickness / 2 + grow) & (t > -EXTERNAL / 2) & (t < length + EXTERNAL / 2)
        z = points[:, 2] % (HEIGHT + SLAB)
        for start, end, sill, head in openings:
            solid &= ~((t > start) & (t < end) & (z > sill) & (z < head))
        inside |= solid
    return inside


def building(storeys=2, density=4000, noise=0.004, outside=False, furniture=True, seed=1):
    """Points in metres. Interior surfaces, plus the outside faces if asked."""
    rng = np.random.default_rng(seed)
    parts = []
    for level in range(storeys):
        base = level * (HEIGHT + SLAB)
        part = []
        for z in (0, HEIGHT):
            part.append(rectangle(rng, (0, 0, z), (12, 0, 0), (0, 8, 0), density))
        for x0, y0, x1, y1, thickness, _ in WALLS:
            a, b = np.array([x0, y0, 0.0]), np.array([x1, y1, 0.0])
            d = (b - a) / np.linalg.norm(b - a)
            n = np.array([-d[1], d[0], 0])
            for side in (-1, 1):
                external = thickness == EXTERNAL and side == -1
                if external and not outside:
                    continue
                extra = EXTERNAL / 2 if external else 0
                part.append(
                    rectangle(
                        rng,
                        a + side * thickness / 2 * n - extra * d,
                        b - a + 2 * extra * d,
                        (0, 0, HEIGHT),
                        density,
                    )
                )
        if furniture:
            # A table, a tall wardrobe against a wall, and a sofa.
            part += _box(rng, (7, 1.5, 0.70), (1.8, 0.9, 0.04), density)
            part += _box(rng, (0.145, 5, 0), (0.6, 1.8, 2.0), density)
            part += _box(rng, (8, 6.9, 0), (2.0, 0.9, 0.8), density)
        part = np.vstack(part)
        part = part[~in_wall(part)]
        if furniture:
            hidden = (part[:, 0] < 0.74) & (part[:, 1] > 5.005) & (part[:, 1] < 6.795) & (part[:, 2] < 1.995)
            part = part[~hidden]
        part[:, 2] += base
        parts.append(part)
    points = np.vstack(parts)
    return points + rng.normal(0, noise, points.shape)


def _box(rng, origin, size, density):
    o, (x, y, z) = np.array(origin, float), size
    X, Y, Z = np.diag([x, y, z]).astype(float)
    return [
        rectangle(rng, o + shift, u, v, density)
        for u, v, w in ((X, Y, Z), (Y, Z, X), (Z, X, Y))
        for shift in (0 * w, w)
    ]


def rotate(points, degrees, shift=(0, 0, 0)):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return points @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]).T + np.asarray(shift, float)

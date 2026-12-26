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


def in_opening(points):
    """Points on the wall faces where there is a door or window."""
    found = np.zeros(len(points), bool)
    z = points[:, 2] % (HEIGHT + SLAB)
    for x0, y0, x1, y1, thickness, openings in WALLS:
        a, b = np.array([x0, y0], float), np.array([x1, y1], float)
        d = (b - a) / np.hypot(*(b - a))
        t, n = (points[:, :2] - a) @ d, (points[:, :2] - a) @ np.array([-d[1], d[0]])
        for start, end, sill, head in openings:
            found |= (np.abs(n) < thickness / 2 + 0.01) & (t > start) & (t < end) & (z > sill + 0.02) & (z < head)
    return found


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


def polygon(rng, corners, density):
    """Points on a flat convex polygon."""
    corners = np.array(corners, float)
    parts = []
    for b, c in zip(corners[1:-1], corners[2:]):
        a = corners[0]
        area = np.linalg.norm(np.cross(b - a, c - a)) / 2
        s = rng.random((rng.poisson(area * density), 2))
        over = s.sum(axis=1) > 1
        s[over] = 1 - s[over]
        parts.append(a + s[:, :1] * (b - a) + s[:, 1:] * (c - a))
    return np.vstack(parts)


PITCH = 0.5
RIDGE_Y = 4.0
EAVES = 0.5


def gable_roof(rng, eaves_z, density=2500):
    """Two slopes with a ridge along X. eaves_z is the height at the overhang's edge."""
    top = eaves_z + (RIDGE_Y + EAVES) * PITCH
    x0, x1, y0, y1 = -EAVES, 12 + EAVES, -EAVES, 8 + EAVES
    return np.vstack(
        [
            polygon(rng, [(x0, y0, eaves_z), (x1, y0, eaves_z), (x1, 4, top), (x0, 4, top)], density),
            polygon(rng, [(x0, y1, eaves_z), (x1, y1, eaves_z), (x1, 4, top), (x0, 4, top)], density),
        ]
    )


def hip_roof(rng, eaves_z, density=2500):
    top = eaves_z + (RIDGE_Y + EAVES) * PITCH
    a, b, c, d = [(x, y, eaves_z) for x, y in ((-0.5, -0.5), (12.5, -0.5), (12.5, 8.5), (-0.5, 8.5))]
    west, east = (4, 4, top), (8, 4, top)
    return np.vstack(
        [polygon(rng, p, density) for p in ((a, b, east, west), (c, d, west, east), (b, c, east), (d, a, west))]
    )


def level_area(rng, x0, y0, x1, y1, z, density=2500):
    return polygon(rng, [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], density)


def raked_room(rng, knee=2.4, density=4000, noise=0.004):
    """One room 12 x 8 m, seen from inside, whose ceiling follows a gable roof."""
    top = knee + 4 * PITCH
    parts = [
        level_area(rng, 0, 0, 12, 8, 0, density),
        polygon(rng, [(0, 0, knee), (12, 0, knee), (12, 4, top), (0, 4, top)], density),
        polygon(rng, [(0, 8, knee), (12, 8, knee), (12, 4, top), (0, 4, top)], density),
    ]
    for y in (0, 8):
        parts.append(polygon(rng, [(0, y, 0), (12, y, 0), (12, y, knee), (0, y, knee)], density))
    for x in (0, 12):
        parts.append(
            polygon(rng, [(x, 0, 0), (x, 8, 0), (x, 8, knee), (x, 4, top), (x, 0, knee)], density)
        )
    points = np.vstack(parts)
    return points + rng.normal(0, noise, points.shape)


GARAGE_DROP = 0.5


def garage(rng, knee=2.9, density=4000):
    """A 6 x 6 m garage north of the building, under a pitched roof.

    Its floor falls 100 mm towards the door in its north side and carries on
    outside as a drive. Its south side is the building's north wall.
    """
    x0, x1, y0, y1 = 2.0, 8.0, 8 + EXTERNAL / 2, 14.0
    z, mid = -GARAGE_DROP, 5.0
    top = knee + 3 * PITCH
    parts = [
        polygon(rng, [(x0, y0, z), (x1, y0, z), (x1, 24, z - 0.27), (x0, 24, z - 0.27)], density),
        polygon(rng, [(x0, y0, knee), (mid, y0, top), (mid, y1, top), (x0, y1, knee)], density),
        polygon(rng, [(x1, y0, knee), (mid, y0, top), (mid, y1, top), (x1, y1, knee)], density),
        polygon(rng, [(x0, y0, z), (x1, y0, z), (x1, y0, knee), (mid, y0, top), (x0, y0, knee)], density),
    ]
    for inner, outer in ((x0, x0 - INTERNAL), (x1, x1 + INTERNAL)):
        for x in (inner, outer):
            parts.append(
                polygon(rng, [(x, y0, z - 0.1), (x, y1, z - 0.1), (x, y1, knee), (x, y0, knee)], density)
            )
    # The door side: piers and a head around a 4.4 m opening.
    for y in (y1, y1 + INTERNAL):
        for a, b, low in ((x0, 2.8, z - 0.1), (7.2, x1, z - 0.1), (2.8, 7.2, 2.0)):
            parts.append(polygon(rng, [(a, y, low), (b, y, low), (b, y, knee), (a, y, knee)], density))
    points = np.vstack(parts)
    return points[(points[:, 1] < y1 + 0.2) | (points[:, 2] < 0)]


def stepped_house(rng, density=2500, noise=0.004):
    """A 12 x 8 m house whose west room is 130 mm lower and has a higher ceiling.

    A sofa hides the floor along its west wall. A terrace runs along the south side
    under a pergola, with a fence at its far edge. Everything is one storey.
    """
    t, drop = EXTERNAL / 2, 0.13
    parts = [
        level_area(rng, 0.9 + t, t, 5 - INTERNAL / 2, 8 - t, -drop, density),
        level_area(rng, t, t, 5 - INTERNAL / 2, 8 - t, 2.95, density),
        level_area(rng, 5 + INTERNAL / 2, t, 12 - t, 8 - t, 0, density),
        level_area(rng, 5 + INTERNAL / 2, t, 12 - t, 8 - t, 2.50, density),
        level_area(rng, t, t, 0.9 + t, 8 - t, 0.45 - drop, density),
        rectangle(rng, (0.9 + t, t, -drop), (0, 8 - 2 * t, 0), (0, 0, 0.45), density),
        level_area(rng, -t, -4, 12 + t, -t, -0.05, density),
        level_area(rng, -t, -3, 12 + t, -t, 2.3, density),
        rectangle(rng, (-t, -4, -0.05), (12 + 2 * t, 0, 0), (0, 0, 2.6), density),
    ]
    west, east = (-drop, 2.95), (0, 2.50)
    faces = [
        ((t, t), (t, 8 - t), west),
        ((t, t), (5 - INTERNAL / 2, t), west),
        ((t, 8 - t), (5 - INTERNAL / 2, 8 - t), west),
        ((5 - INTERNAL / 2, t), (5 - INTERNAL / 2, 8 - t), west),
        ((5 + INTERNAL / 2, t), (5 + INTERNAL / 2, 8 - t), east),
        ((5 + INTERNAL / 2, t), (12 - t, t), east),
        ((5 + INTERNAL / 2, 8 - t), (12 - t, 8 - t), east),
        ((12 - t, t), (12 - t, 8 - t), east),
        ((-t, -t), (12 + t, -t), (-0.05, 3.1)),
        ((-t, 8 + t), (12 + t, 8 + t), (-0.2, 3.1)),
        ((-t, -t), (-t, 8 + t), (-0.2, 3.1)),
        ((12 + t, -t), (12 + t, 8 + t), (-0.2, 3.1)),
    ]
    for a, b, (low, high) in faces:
        a, b = np.array([*a, low]), np.array([*b, low])
        face = rectangle(rng, a, b - a, (0, 0, high - low), density)
        x, y, z = face.T
        door = (np.abs(x - 5) < 0.2) & (y > 3) & (y < 4) & (z < 2.1)
        glass = (np.abs(y) < 0.2) & (x > 7) & (x < 10) & (z < 2.2)
        parts.append(face[~door & ~glass])
    points = np.vstack(parts)
    return points + rng.normal(0, noise, points.shape)


COLUMNS = [(8.0, 2.3, 0.30, 0.30, False), (10.0, 6.0, 0.40, 0.40, True)]  # x, y, width, depth, round


def furnished_house(storeys=1, density=4000, noise=0.004, seed=1):
    """The building with reveals in its openings, two columns, and things that look like openings.

    A picture and a cupboard hide part of a wall face without an opening behind them.
    """
    rng = np.random.default_rng(seed)
    points = building(storeys, density, 0, outside=True, seed=seed)
    parts = []
    for level in range(storeys):
        part = []
        for x0, y0, x1, y1, t, openings in WALLS:
            a, b = np.array([x0, y0, 0.0]), np.array([x1, y1, 0.0])
            d = (b - a) / np.linalg.norm(b - a)
            n, up = np.array([-d[1], d[0], 0]) * t, np.array([0, 0, 1.0])
            for start, end, sill, head in openings:
                p = a + start * d - n / 2 + sill * up
                wide, tall = (end - start) * d, (head - sill) * up
                part += [rectangle(rng, p + s, n, tall, density) for s in (0 * d, wide)]
                part += [rectangle(rng, p + s, wide, n, density) for s in ((tall,) if sill == 0 else (0 * d, tall))]
        for x, y, w, h, is_round in COLUMNS:
            if is_round:
                angle = rng.random(int(np.pi * w * HEIGHT * density)) * 2 * np.pi
                z = rng.random(len(angle)) * HEIGHT
                part.append(np.stack([x + w / 2 * np.cos(angle), y + w / 2 * np.sin(angle), z], axis=1))
            else:
                part += _box(rng, (x - w / 2, y - h / 2, 0), (w, h, HEIGHT), density)
        part = np.vstack(part)
        # The cupboard and the picture stand 50 mm in front of the partition at x = 5.
        front = 5 + INTERNAL / 2
        things = np.vstack(
            [rectangle(rng, (front + 0.05, y, z), (0, w, 0), (0, 0, h), density) for y, z, w, h in HIDING]
        )
        parts += [p + [0, 0, level * (HEIGHT + SLAB)] for p in (part, things)]
    points = points[~in_opening(points)]
    face = np.abs(points[:, 0] - front) < 0.02
    z = points[:, 2] % (HEIGHT + SLAB)
    for y, low, w, h in HIDING:
        points = points[~(face & (points[:, 1] > y) & (points[:, 1] < y + w) & (z > low) & (z < low + h))]
        face = np.abs(points[:, 0] - front) < 0.02
        z = points[:, 2] % (HEIGHT + SLAB)
    ground = level_area(rng, -3, -3, 15, 11, -0.1, density / 2)
    house = (np.abs(ground[:, 0] - 6) < 6.15) & (np.abs(ground[:, 1] - 4) < 4.15)
    points = np.vstack([points, ground[~house]] + parts)
    return points + rng.normal(0, noise, points.shape)


HIDING = [(2.4, 0.0, 0.9, 2.0), (3.5, 1.2, 0.7, 0.6)]  # y, height above floor, width, height


BOW = 4.0  # radius of the round end of the curved house
BOW_EAVES = 0.6


def curved_house(density=2500, noise=0.004, seed=1):
    """A house of 10 x 8 m with a half round end on the east, scanned inside and out.

    Its flat roof stands out 0.6 m all round, over a soffit at 2.55 m. A curved partition
    of radius 3 m cuts off the southwest corner, with a door in it. The round end has a window.
    """
    rng = np.random.default_rng(seed)
    parts = []

    def bow(radius, low, high, a0=-90, a1=90, centre=(10, 4), holes=()):
        a0, a1 = np.radians([a0, a1])
        n = rng.poisson(radius * (a1 - a0) * (high - low) * density)
        t, z = rng.uniform(a0, a1, n), rng.uniform(low, high, n)
        for h0, h1, sill, head in holes:
            keep = ~((t > h0) & (t < h1) & (z > sill) & (z < head))
            t, z = t[keep], z[keep]
        parts.append(np.column_stack([centre[0] + radius * np.cos(t), centre[1] + radius * np.sin(t), z]))

    def reveal(angle, r0, r1, low, high, centre):
        d = np.array([np.cos(angle), np.sin(angle), 0])
        parts.append(rectangle(rng, np.array([*centre, low]) + r0 * d, (r1 - r0) * d, (0, 0, high - low), density))

    def flat_ring(r0, r1, a0, a1, z, centre):
        n = rng.poisson((a1 - a0) / 2 * (r1**2 - r0**2) * density)
        t, r = rng.uniform(a0, a1, n), np.sqrt(rng.uniform(r0**2, r1**2, n))
        parts.append(np.column_stack([centre[0] + r * np.cos(t), centre[1] + r * np.sin(t), np.full(n, z)]))

    def plate(grow, z, less=None):
        """The plan of the house, grown, without the plan grown by less."""
        xy = rng.uniform((-2, -2), (17, 11), (rng.poisson(19 * 13 * density), 2))

        def within(g):
            box = (xy[:, 0] > -g) & (xy[:, 0] <= 10) & (xy[:, 1] > -g) & (xy[:, 1] < 8 + g)
            return box | ((xy[:, 0] > 10) & (np.hypot(xy[:, 0] - 10, xy[:, 1] - 4) < 4 + g))

        keep = within(grow) & (~within(less) if less is not None else True)
        parts.append(np.column_stack([xy[keep], np.full(keep.sum(), z)]))

    window = (np.radians(-15), np.radians(15), 0.9, 2.1)
    for grow in (0, EXTERNAL):
        bow(BOW + grow, 0 if not grow else -0.3, HEIGHT if not grow else 2.55, holes=[window])
        for origin, along in (((0, -grow, 0), (10, 0, 0)), ((0, 8 + grow, 0), (10, 0, 0)), ((-grow, -grow, 0), (0, 8 + 2 * grow, 0))):
            parts.append(rectangle(rng, origin, along, (0, 0, HEIGHT if not grow else 2.55), density))
    for angle in window[:2]:
        reveal(angle, BOW, BOW + EXTERNAL, 0.9, 2.1, (10, 4))
    for z in (0.9, 2.1):
        flat_ring(BOW, BOW + EXTERNAL, *window[:2], z, (10, 4))
    # The partition, 110 mm thick, with a door.
    door = (np.radians(38), np.radians(38) + 0.82 / 3, 0, 2.04)
    for radius in (3 - INTERNAL / 2, 3 + INTERNAL / 2):
        bow(radius, 0, HEIGHT, 0, 90, (0, 0), [door])
    for angle in door[:2]:
        reveal(angle, 3 - INTERNAL / 2, 3 + INTERNAL / 2, 0, 2.04, (0, 0))
    flat_ring(3 - INTERNAL / 2, 3 + INTERNAL / 2, *door[:2], 2.04, (0, 0))
    plate(0, 0.0)
    plate(0, HEIGHT)
    plate(BOW_EAVES + EXTERNAL, 2.55, EXTERNAL)  # soffit
    plate(BOW_EAVES + EXTERNAL, 3.05)  # roof
    plate(1.9, -0.3, EXTERNAL)  # ground outside
    points = np.vstack(parts)
    return points + rng.normal(0, noise, points.shape)

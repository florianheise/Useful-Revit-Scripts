"""Makes scan-like points of stairs with known steps."""

import numpy as np

from pc2rvt.geometry import inside


def surface(rng, loop, z, density):
    """Points on a level surface with the given outline."""
    loop = np.asarray(loop, float)
    low, high = loop.min(axis=0), loop.max(axis=0)
    xy = rng.uniform(low, high, (rng.poisson(np.prod(high - low) * density), 2))
    xy = xy[inside(loop, xy)]
    return np.column_stack([xy, np.full(len(xy), z)])


def upright(rng, a, b, low, high, density):
    a, b = np.asarray(a, float), np.asarray(b, float)
    count = rng.poisson(np.hypot(*(b - a)) * (high - low) * density)
    t = rng.random((count, 1))
    return np.column_stack([a + t * (b - a), rng.uniform(low, high, count)])


def staircase(treads, base, rise, floors, density=2500, noise=0.003, seed=1, fronts=True, hide=0.0, skip=()):
    """treads: outlines from the bottom up, whose first two corners are the front edge.
    floors: (outline, height) of floors and landings. fronts: whether the risers are closed. skip: numbers of treads that were not scanned,
    from 1. hide: metres at the back of each tread that the step above hides.
    """
    rng = np.random.default_rng(seed)
    parts = [surface(rng, loop, z, density) for loop, z in floors]
    for k, (loop, step) in enumerate(treads, 1):
        z = base + step * rise
        loop = np.asarray(loop, float)
        if k not in skip:
            points = surface(rng, loop, z, density)
            if hide and k < len(treads):
                nxt = np.asarray(treads[k][0], float)
                a, b = nxt[0], nxt[1]
                way = np.array([b[1] - a[1], a[0] - b[0]]) / np.hypot(*(b - a))
                away = np.abs((points[:, :2] - a) @ way)
                points = points[away > hide]
            parts.append(points)
        if fronts:
            parts.append(upright(rng, loop[0], loop[1], z - rise, z, density))
    points = np.vstack(parts)
    return points + rng.normal(0, noise, points.shape)


def box(x0, y0, x1, y1):
    return [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]


def straight(risers=16, rise=0.175, going=0.25, width=1.0, **options):
    """Goes up along x from x = 0, between a floor and an upper floor. The left side is y = width."""
    treads = [(box((k - 1) * going, 0, k * going, width), k) for k in range(1, risers)]
    end = (risers - 1) * going
    floors = [(box(-2.5, -1, 0, width + 1), 0.0), (box(end, -1, end + 2.5, width + 1), risers * rise)]
    return staircase(treads, 0.0, rise, floors, **options)


def with_landing(first=8, second=8, rise=0.17, going=0.26, width=1.0, turn="U", well=0.1, **options):
    """A flight along x, a landing, and a second flight that goes back (U) or to the left (L)."""
    treads = [(box((k - 1) * going, 0, k * going, width), k) for k in range(1, first)]
    end = (first - 1) * going
    top = first + second
    if turn == "U":
        far = 2 * width + well
        landing = box(end, 0, end + width, far)
        for k in range(1, second):
            x = end - (k - 1) * going
            treads.append((box(x, width + well, x - going, far)[::1], first + k))
        last = end - (second - 1) * going
        upper = box(last - 2.0, width + well, last, far + 1)
    else:
        landing = box(end, 0, end + width, width)
        for k in range(1, second):
            y = width + (k - 1) * going
            treads.append(([(end, y), (end + width, y), (end + width, y + going), (end, y + going)], first + k))
        last = width + (second - 1) * going
        upper = box(end - 1, last, end + width + 1, last + 2.0)
    floors = [(box(-2.5, -1, 0, width), 0.0), (landing, first * rise), (upper, top * rise)]
    return staircase(treads, 0.0, rise, floors, **options)


def quarter_winder(before=5, after=5, rise=0.18, going=0.25, width=0.9, winders=3, **options):
    """Goes along x, turns left through a square corner with winders, and on along y."""
    treads = [(box((k - 1) * going, 0, k * going, width), k) for k in range(1, before + 1)]
    corner = np.array([before * going, width])  # the inner corner, where the winders meet
    outer = []
    for angle in np.linspace(-90, 0, winders + 1):
        way = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
        outer.append(corner + way * width / np.abs(way).max())
    for k in range(winders):
        loop = [corner, outer[k], outer[k + 1]]
        if (np.abs(outer[k] - corner)[0] < width - 1e-6) and (np.abs(outer[k + 1] - corner)[1] < width - 1e-6):
            loop.insert(2, corner + (width, -width))
        treads.append((loop, before + k + 1))
    for k in range(after):
        y = width + k * going
        x = corner[0]
        treads.append(([(x, y), (x + width, y), (x + width, y + going), (x, y + going)], before + winders + k + 1))
    risers = len(treads) + 1
    last = width + after * going
    floors = [
        (box(-2.5, -1, 0, width + 0.5), 0.0),
        (box(corner[0] - 1, last, corner[0] + width + 1, last + 2), risers * rise),
    ]
    return staircase(treads, 0.0, rise, floors, **options)


def half_winder(before=5, after=5, rise=0.18, going=0.25, width=0.9, winders=6, well=0.06, **options):
    """Goes along x, turns back to the left with winders all the way, and returns."""
    treads = [(box((k - 1) * going, 0, k * going, width), k) for k in range(1, before + 1)]
    end = before * going
    centre = np.array([end, width + well / 2])
    size = np.array([width, width + well / 2])

    def rim(angle):
        way = np.array([np.cos(angle), np.sin(angle)])
        return centre + way * min(s / abs(w) if abs(w) > 1e-9 else np.inf for s, w in zip(size, way))

    angles = np.radians(np.linspace(-90, 90, winders + 1))
    for k in range(winders):
        loop = [centre, rim(angles[k]), rim(angles[k + 1])]
        for corner in (np.arctan2(-size[1], size[0]), np.arctan2(size[1], size[0])):
            if angles[k] + 1e-6 < corner < angles[k + 1] - 1e-6:
                loop.insert(2, rim(corner))
        treads.append((loop, before + k + 1))
    far = 2 * width + well
    for k in range(after):
        x = end - k * going
        treads.append((box(x, width + well, x - going, far), before + winders + k + 1))
    risers = len(treads) + 1
    last = end - after * going
    floors = [
        (box(-2.5, -1, 0, width), 0.0),
        (box(last - 2, width + well, last, far + 1), risers * rise),
    ]
    return staircase(treads, 0.0, rise, floors, **options)


def curved(risers=15, rise=0.18, inner=0.6, outer=1.6, turn=200, **options):
    """Goes up anticlockwise round the origin, starting on the x axis."""
    step = np.radians(turn) / (risers - 1)

    def at(radius, angle):
        return (radius * np.cos(angle), radius * np.sin(angle))

    treads = []
    for k in range(risers - 1):
        rim = [at(outer, (k + f) * step) for f in np.linspace(0, 1, 5)]
        treads.append(([at(inner, k * step), *rim, at(inner, (k + 1) * step)], k + 1))
    end = np.radians(turn)
    back = np.array([-np.sin(end), np.cos(end)]) * 1.5
    floors = [
        (box(inner - 0.5, -2, outer + 0.5, 0), 0.0),
        ([at(inner, end), at(outer, end), tuple(at(outer, end) + back), tuple(at(inner, end) + back)], risers * rise),
    ]
    return staircase(treads, 0.0, rise, floors, **options)

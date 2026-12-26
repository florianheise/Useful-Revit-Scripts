"""Made-up handrails, scanned from two places with noise and shadows."""

import numpy as np

from pc2rvt.section import box_outline


def _rows(outline, count, rng):
    ends = np.roll(outline, -1, axis=0)
    lengths = np.hypot(*(ends - outline).T)
    pick = rng.choice(len(outline), count, p=lengths / lengths.sum())
    spot = outline[pick] + (ends - outline)[pick] * rng.random((count, 1))
    normal = np.column_stack([(ends - outline)[pick, 1], -(ends - outline)[pick, 0]])
    return spot, normal / np.hypot(*normal.T)[:, None], lengths.sum()


class Scene:
    """Surfaces with their normals. The run goes along x and rises by slope."""

    def __init__(self, length=2.0, slope=0.0, density=60000, seed=1):
        self.length, self.slope, self.density = length, slope, density
        self.rng = np.random.default_rng(seed)
        self.points, self.normals = [], []

    def _add(self, points, normals):
        self.points.append(points)
        self.normals.append(normals)

    def rail(self, outline, y, z, start=0.0, end=None):
        """A bar along the run. outline is square to it, and z its middle at x = 0."""
        end = self.length if end is None else end
        stretch = np.sqrt(1 + self.slope ** 2)
        _, _, around = _rows(np.asarray(outline, float), 1, self.rng)
        count = int(around * (end - start) * stretch * self.density)
        spot, normal, _ = _rows(np.asarray(outline, float), count, self.rng)
        x = start + (end - start) * self.rng.random(count)
        way = np.array([1, 0, self.slope]) / stretch
        up = np.array([-self.slope, 0, 1]) / stretch
        across = np.array([0, 1, 0])
        middle = np.column_stack([x, np.full(count, y), z + self.slope * x])
        self._add(middle + spot[:, :1] * across + spot[:, 1:] * up, normal[:, :1] * across + normal[:, 1:] * up)
        return way

    def upright(self, outline, x, y, low, high):
        """A post or baluster. low and high are at x = 0 and follow the slope."""
        outline = np.asarray(outline, float)
        _, _, around = _rows(outline, 1, self.rng)
        count = int(around * (high - low) * self.density)
        spot, normal, _ = _rows(outline, count, self.rng)
        z = low + (high - low) * self.rng.random(count) + self.slope * x
        zero = np.zeros((count, 1))
        self._add(np.column_stack([spot + [x, y], z]), np.hstack([normal, zero]))

    def plane(self, corner, a, b):
        corner, a, b = (np.array(v, float) for v in (corner, a, b))
        normal = np.cross(a, b)
        count = int(np.linalg.norm(normal) * self.density)
        self._add(corner + self.rng.random((count, 1)) * a + self.rng.random((count, 1)) * b,
                  np.tile(normal / np.linalg.norm(normal), (count, 1)))

    def steps(self, y0, y1, going=0.25):
        """Treads whose nosings lie on the line through the origin."""
        rise = going * self.slope
        for k in range(-1, int(self.length / going) + 1):
            self.plane((k * going, y0, k * rise), (going, 0, 0), (0, y1 - y0, 0))
            self.plane((k * going, y0, (k - 1) * rise), (0, y1 - y0, 0), (0, 0, rise))

    def scan(self, scanners, noise=0.0015, turn=0.0, shift=(0, 0, 0)):
        """What the scanners see of it, turned by some degrees and moved."""
        points, normals = np.vstack(self.points), np.vstack(self.normals)
        seen = np.zeros(len(points), bool)
        for scanner in np.atleast_2d(np.array(scanners, float)):
            ray = points - scanner
            far = np.linalg.norm(ray, axis=1)
            facing = np.abs(normals[:, 2]) > 0.99  # floors have no given side
            facing |= (ray * normals).sum(axis=1) < 0
            azimuth = np.arctan2(ray[:, 1], ray[:, 0])
            cell = 0.006 / 2.0
            rows = np.floor(np.arcsin(ray[:, 2] / far) / cell).astype(np.int64) + 2000
            keys = rows * 10000 + np.floor(azimuth / cell).astype(np.int64)
            _, index = np.unique(keys, return_inverse=True)
            nearest = np.full(index.max() + 1, np.inf)
            np.minimum.at(nearest, index, far)
            seen |= facing & (far < nearest[index] + 0.012)
        points = points[seen] + self.rng.normal(0, noise, (seen.sum(), 3))
        angle = np.radians(turn)
        c, s = np.cos(angle), np.sin(angle)
        return points @ np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]]) + np.asarray(shift, float)


ROUND_42 = box_outline(0.0424, 0.0424, 0.0212)
FRONT = [(0.3, -2.2, 1.5), (1.8, -2.0, 1.6)]
AROUND = [(0.3, -2.2, 1.5), (1.7, 2.0, 1.6)]


def bar(width, height=None):
    return box_outline(width, height or width, 0.0)


def wall_rail(outline=ROUND_42, clearance=0.05, height=0.9, slope=0.0, **options):
    """A handrail on brackets in front of a wall."""
    scene = Scene(slope=slope, **options)
    half = np.ptp(np.asarray(outline)[:, 0]) / 2
    lift = np.asarray(outline)[:, 1].max() * np.sqrt(1 + slope ** 2)
    scene.rail(outline, -clearance - half, height - lift)
    scene.plane((0, 0, -0.1), (scene.length, 0, 0), (0, 0, 1.9 + slope * scene.length))
    if slope:
        scene.steps(-0.9, 0)
    else:
        scene.plane((0, -0.9, 0), (scene.length, 0, 0), (0, 0.9, 0))
    for x in (0.3, 1.0, 1.7):
        low = height - lift - 0.07
        scene.upright(bar(0.012), x, -clearance - half, low, height - lift - 0.02)
        for z in (-0.006, 0.006):  # the arm to the wall
            scene.plane((x - 0.006, -clearance - half, low + slope * x + z), (0.012, 0, 0), (0, clearance + half, 0))
    return scene


def balustrade(top=None, height=1.0, slope=0.0, baluster=bar(0.016), spacing=0.115,
               post=None, bottom_rail=None, **options):
    """A free-standing balustrade in the line y = 0."""
    scene = Scene(slope=slope, **options)
    top = bar(0.065, 0.042) if top is None else np.asarray(top, float)
    lift = top[:, 1].max() * np.sqrt(1 + slope ** 2)
    scene.rail(top, 0, height - lift)
    low = 0.0
    if bottom_rail is not None:
        scene.rail(bottom_rail, 0, 0.1)
        low = 0.1
    if baluster is not None:
        for x in np.arange(0.06, scene.length, spacing):
            scene.upright(baluster, x, 0, low, height - 2 * lift)
    if post is not None:
        for x in (0.03, scene.length / 2, scene.length - 0.03):
            scene.upright(post, x, 0, 0, height - 2 * lift)
    if slope:
        scene.steps(-0.7, 0.3)
    else:
        scene.plane((0, -0.7, 0), (scene.length, 0, 0), (0, 1.0, 0))
    return scene


def balcony(slope=0.0, wall=0.4):
    """Three tubes between posts on a low wall, 1 m above the floor."""
    scene = Scene(slope=slope)
    for z in (0.979, 0.789, 0.599):
        scene.rail(ROUND_42, 0, z)
    for x in (0.03, scene.length - 0.03):
        scene.upright(bar(0.05), x, 0, wall, 0.96)
    for y in (-0.08, 0.08):
        scene.plane((0, y, 0), (scene.length, 0, 0), (0, 0, wall))
    scene.plane((0, -0.08, wall), (scene.length, 0, 0), (0, 0.16, 0))
    scene.plane((0, -0.8, 0), (scene.length, 0, 0), (0, 0.72, 0))
    return scene

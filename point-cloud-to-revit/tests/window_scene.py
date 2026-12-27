"""Makes scans of a window in a wall, as a laser would see it from given places."""

import numpy as np

from door_scene import _slabs

SILL = 0.9


class Window:
    """A window in a wall. x runs along the wall, y from the inside (0) to the outside, z up from the floor.

    panes are (x0, x1, z0, z1, depth): the glass, counted from the lower left corner of the
    opening as seen from inside, and how far the front of its sash is behind the inside face.
    Everything else in the opening is frame, as deep as `bar`.
    """

    def __init__(self, width, height, panes, wall=0.20, bar=0.05, trim=None, glass=0.0, floor=True, ceiling=2.6, sash=0.04):
        self.width, self.height, self.glass = width, height, glass
        self.panes_at = []
        self.boxes = []
        e = 0.8

        def add(x0, x1, y0, y1, z0, z1):
            self.boxes.append((np.array([x0, y0, z0], float), np.array([x1, y1, z1], float)))

        z0, z1 = SILL, SILL + height
        add(-e, 0, 0, wall, 0, 2.7)
        add(width, width + e, 0, wall, 0, 2.7)
        add(0, width, 0, wall, 0, z0)
        add(0, width, 0, wall, z1, 2.7)
        if ceiling:
            add(-e, width + e, -3, 0, ceiling, ceiling + 0.1)
        if trim:
            w, d = trim
            add(-w, 0, -d, 0, z0 - w, z1 + w)
            add(width, width + w, -d, 0, z0 - w, z1 + w)
            add(0, width, -d, 0, z1, z1 + w)
            add(0, width, -d, 0, z0 - w, z0)
        # Sashes, and frame wherever there is none.
        xs = sorted({0.0, width} | {round(v, 4) for p in panes for v in (p[0] - sash, p[1] + sash)})
        zs = sorted({0.0, height} | {round(v, 4) for p in panes for v in (p[2] - sash, p[3] + sash)})
        xs, zs = [v for v in xs if 0 <= v <= width], [v for v in zs if 0 <= v <= height]
        depth = min(p[4] for p in panes)
        for a, b in zip(xs, xs[1:]):
            for c, d in zip(zs, zs[1:]):
                x, z = (a + b) / 2, (c + d) / 2
                if not any(p[0] - sash < x < p[1] + sash and p[2] - sash < z < p[3] + sash for p in panes):
                    add(a, b, depth, depth + bar, z0 + c, z0 + d)
        for a, b, c, d, y in panes:
            add(max(a - sash, 0), a, y, y + bar, z0 + max(c - sash, 0), z0 + min(d + sash, height))
            add(b, min(b + sash, width), y, y + bar, z0 + max(c - sash, 0), z0 + min(d + sash, height))
            add(a, b, y, y + bar, z0 + max(c - sash, 0), z0 + c)
            add(a, b, y, y + bar, z0 + d, z0 + min(d + sash, height))
            self.panes_at.append((np.array([a, y + bar / 2, z0 + c]), np.array([b, y + bar / 2 + 0.005, z0 + d])))
        self.floor = floor

    def scan(self, scanners, step=0.12, noise=0.002, seed=1, margin=0.3, depth=1.0, low=None):
        """Points seen from the scanners, a ray every `step` degrees, cut to a box round the window."""
        rng = np.random.default_rng(seed)
        parts = []
        for scanner in scanners:
            origin = np.array(scanner, float)
            s = np.radians(step)
            middle = np.arctan2(0.1 - origin[1], self.width / 2 - origin[0])
            h, r = np.meshgrid(np.arange(-1.35, 1.35, s) + middle, np.arange(-0.95, 0.95, s))
            h, r = h.ravel(), r.ravel()
            rays = np.stack([np.cos(h) * np.cos(r), np.sin(h) * np.cos(r), np.sin(r)], axis=1)
            hit = np.full(len(rays), np.inf)
            if self.floor and origin[1] < 0:
                with np.errstate(divide="ignore"):
                    down = np.where(rays[:, 2] < 0, -origin[2] / rays[:, 2], np.inf)
                hit = np.where(origin[1] + down * rays[:, 1] < 0, down, np.inf)
            for a, b in self.boxes:
                hit = np.minimum(hit, _slabs(origin, rays, a, b))
            if self.glass:
                # Some of the light comes back from the glass.
                back = rng.random(len(rays)) < self.glass
                for a, b in self.panes_at:
                    hit = np.where(back, np.minimum(hit, _slabs(origin, rays, a, b)), hit)
            good = np.isfinite(hit)
            parts.append(origin + rays[good] * (hit[good] + rng.normal(0, noise, good.sum()))[:, None])
        points = np.vstack(parts)
        a = np.array([-margin, -depth, SILL - margin if low is None else low])
        b = np.array([self.width + margin, depth, SILL + self.height + margin])
        return points[((points > a) & (points < b)).all(axis=1)]


INSIDE = (0.3, -2.4, 1.5)
OUTSIDE = (0.8, 3.0, 1.5)
SLIDING = dict(width=1.81, height=1.03, panes=[(0.06, 0.88, 0.06, 0.97, 0.09), (0.93, 1.75, 0.06, 0.97, 0.12)])
AWNING = dict(width=0.91, height=1.21, panes=[(0.05, 0.86, 0.05, 0.42, 0.08), (0.05, 0.86, 0.50, 1.16, 0.08)])
THREE = dict(
    width=2.41, height=1.20,
    panes=[(0.05, 0.75, 0.05, 1.15, 0.10), (0.83, 1.58, 0.05, 1.15, 0.10), (1.66, 2.36, 0.05, 0.50, 0.10), (1.66, 2.36, 0.58, 1.15, 0.10)],
)
ONE = dict(width=0.61, height=0.61, panes=[(0.05, 0.56, 0.05, 0.56, 0.07)])

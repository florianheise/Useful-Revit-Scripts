"""A made-up room with fixed joinery and loose furniture, as a scanner in the room sees it."""

import numpy as np

SPACE = (5.0, 4.0, 2.5)  # x, y and height of the room


def scatter(rng, origin, u, v, density):
    s = rng.random((rng.poisson(np.linalg.norm(np.cross(u, v)) * density), 2))
    return np.asarray(origin, float) + s[:, :1] * np.asarray(u, float) + s[:, 1:] * np.asarray(v, float)


class Scene:
    """Boxes hide what is inside and behind them. Nothing is seen on level faces above or below eye height."""

    def __init__(self, density=4000, noise=0.002, seed=1):
        self.rng, self.density, self.noise = np.random.default_rng(seed), density, noise
        self.boxes = []

    def box(self, x0, x1, y0, y1, z0, z1):
        self.boxes.append((x0, x1, y0, y1, z0, z1))
        return self

    def bench(self, x0, x1, depth=0.60, top=0.90, kick=(0.12, 0.06), thickness=0.04, overhang=0.02):
        """Along the wall y = 0."""
        front = depth - overhang
        self.box(x0, x1, 0, front - kick[1], 0, kick[0])
        self.box(x0, x1, 0, front, kick[0], top - thickness)
        return self.box(x0, x1, 0, depth, top - thickness, top)

    def shelves(self, x0, x1, depth, levels, top):
        t = 0.018
        self.box(x0, x0 + t, 0, depth, 0, top).box(x1 - t, x1, 0, depth, 0, top)
        for z in list(levels) + [top]:
            self.box(x0, x1, 0, depth, z - t, z)
        return self

    def table(self, x0, x1, y0, y1, top):
        self.box(x0, x1, y0, y1, top - 0.03, top)
        for x in (x0, x1 - 0.05):
            for y in (y0, y1 - 0.05):
                self.box(x, x + 0.05, y, y + 0.05, 0, top - 0.03)
        return self

    def points(self):
        X, Y, Z = SPACE
        d, rng = self.density, self.rng
        parts = [
            scatter(rng, (0, 0, 0), (X, 0, 0), (0, Y, 0), d), scatter(rng, (0, 0, Z), (X, 0, 0), (0, Y, 0), d),
            scatter(rng, (0, 0, 0), (X, 0, 0), (0, 0, Z), d), scatter(rng, (0, Y, 0), (X, 0, 0), (0, 0, Z), d),
            scatter(rng, (0, 0, 0), (0, Y, 0), (0, 0, Z), d), scatter(rng, (X, 0, 0), (0, Y, 0), (0, 0, Z), d),
        ]
        for x0, x1, y0, y1, z0, z1 in self.boxes:
            a, u, v, w = np.array([x0, y0, z0]), (x1 - x0, 0, 0), (0, y1 - y0, 0), (0, 0, z1 - z0)
            faces = [(a, u, w), (a + v, u, w), (a, v, w), (a + u, v, w)]
            faces += [(a + w, u, v)] if z1 < 1.6 else []
            faces += [(a, u, v)] if z0 > 1.6 else []
            parts += [scatter(rng, *face, d) for face in faces]
        p = np.vstack(parts)
        e = 1e-6
        for x0, x1, y0, y1, z0, z1 in self.boxes:
            within = (p > np.array([x0, y0, z0]) + (e if y0 > 0 else -e, e if y0 > 0 else -1, e if z0 > 0 else -1)).all(axis=1)
            within &= (p < np.array([x1, y1, z1]) - e).all(axis=1)
            p = p[~within]
        eye = np.array([[X * 0.55, Y * 0.7, 1.6], [X * 0.3, Y * 0.75, 1.5], [X * 0.8, Y * 0.6, 1.6]])
        p = p[self._visible(p, eye)]
        return p + rng.normal(0, self.noise, p.shape)

    def _visible(self, p, eyes):
        seen = np.zeros(len(p), bool)
        for eye in eyes:
            way = eye - p
            clear = np.ones(len(p), bool)
            for box in self.boxes:
                low, high = np.array(box[::2]), np.array(box[1::2])
                with np.errstate(divide="ignore", invalid="ignore"):
                    t0, t1 = (low - p) / way, (high - p) / way
                enter = np.nanmax(np.minimum(t0, t1), axis=1)
                leave = np.nanmin(np.maximum(t0, t1), axis=1)
                clear &= ~((np.maximum(enter, 1e-4) < np.minimum(leave, 1) - 1e-4))
            seen |= clear
        return seen

"""Makes the points that laser scanners would see of one door with known dimensions.

Rays are traced from each scanner, so that whatever is hidden from all of them is
missing, as in a real scan. x runs along the wall, y across it and z up.
"""

import numpy as np

WALL = 0.11  # from y = 0 to y = WALL. The door opens to the side of y > WALL


def _slabs(origin, rays, low, high):
    """Distance along each ray to a box, inf where it misses."""
    with np.errstate(divide="ignore", invalid="ignore"):
        a, b = (low - origin) / rays, (high - origin) / rays
    near, far = np.minimum(a, b).max(axis=1), np.maximum(a, b).min(axis=1)
    return np.where((near < far) & (near > 0), near, np.inf)


class Door:
    def __init__(self, width=0.82, height=2.04, leaf=0.035, angle=0.0, hinge=-1, leaves=1, trim=(0.066, 0.018),
                 glass=None, has_leaf=True, side_wall=False):
        self.width, self.height, self.wall = width, height, WALL
        self.boxes = []  # (low, high, None or (pivot, turn))
        e, stop, frame = 0.7, 0.012, 0.03
        add = lambda low, high, turn=None: self.boxes.append((np.array(low, float), np.array(high, float), turn))
        outer = frame
        add((-outer - e, 0, 0), (-outer, WALL, 2.7))
        add((width + outer, 0, 0), (width + outer + e, WALL, 2.7))
        add((-outer, 0, height + outer), (width + outer, WALL, 2.7))
        for x0, x1 in ((-outer, 0), (width, width + outer)):
            add((x0, 0, 0), (x1, WALL, height))
        add((-outer, 0, height), (width + outer, WALL, height + outer))
        # The stops, against which the leaf closes.
        inner = WALL - leaf - 0.004
        add((0, 0.0, 0), (stop, inner, height))
        add((width - stop, 0.0, 0), (width, inner, height))
        add((0, 0.0, height - stop), (width, inner, height))
        if trim:
            w, d = trim
            for y0, y1 in ((-d, 0), (WALL, WALL + d)):
                add((-w - 0.005, y0, 0), (-0.005, y1, height + w + 0.005))
                add((width + 0.005, y0, 0), (width + w + 0.005, y1, height + w + 0.005))
                add((-0.005, y0, height + 0.005), (width + 0.005, y1, height + w + 0.005))
        if side_wall:
            add((-outer - e - 0.1, WALL, 0), (-outer - 0.12, 1.5, 2.7))
        if has_leaf:
            size = width / leaves
            for k in range(leaves):
                way = hinge if leaves == 1 else (-1, 1)[k]
                pivot = np.array([0.0 if way < 0 else width, WALL, 0])
                turn = (pivot, way, np.radians(angle))
                # In a leaf, x runs from the hinge and y into the wall when it is closed.
                parts = [((0.003, 0, 0.012), (size - 0.003, leaf, height - 0.003))]
                if glass:
                    left, bottom, top = glass
                    parts = [
                        ((0.003, 0, 0.012), (left, leaf, height - 0.003)),
                        ((size - left, 0, 0.012), (size - 0.003, leaf, height - 0.003)),
                        ((left, 0, 0.012), (size - left, leaf, bottom)),
                        ((left, 0, top), (size - left, leaf, height - 0.003)),
                    ]
                for y0, y1 in ((-0.055, -0.040), (leaf + 0.040, leaf + 0.055)):
                    parts.append(((size - 0.18, y0, 0.99), (size - 0.05, y1, 1.01)))
                    parts.append(((size - 0.07, min(y0, 0 if y0 < 0 else leaf), 0.98), (size - 0.05, max(y1, 0), 1.02)))
                for low, high in parts:
                    add(low, high, turn)

    def scan(self, scanners, step=0.13, noise=0.002, seed=1, depth=1.1):
        """Points seen from the scanners, a ray every `step` degrees."""
        rng = np.random.default_rng(seed)
        parts = []
        for scanner in scanners:
            origin = np.array(scanner, float)
            corners = np.array([[x, y, z] for x in (-0.6, self.width + 0.6) for y in (-depth, depth) for z in (0, 2.6)])
            away = corners - origin
            middle = np.arctan2(*(np.array([self.width / 2, 0]) - origin[:2])[::-1])
            around = (np.arctan2(away[:, 1], away[:, 0]) - middle + np.pi) % (2 * np.pi) - np.pi
            rise = np.arctan2(away[:, 2], np.hypot(away[:, 0], away[:, 1]))
            s = np.radians(step)
            h, r = np.meshgrid(np.arange(max(around.min(), -1.4), min(around.max(), 1.4), s) + middle,
                               np.arange(rise.min(), rise.max(), s))
            h, r = h.ravel(), r.ravel()
            rays = np.stack([np.cos(h) * np.cos(r), np.sin(h) * np.cos(r), np.sin(r)], axis=1)
            with np.errstate(divide="ignore"):
                hit = np.where(rays[:, 2] < 0, -origin[2] / rays[:, 2], np.inf)  # the floor
            for low, high, turn in self.boxes:
                if turn is None:
                    hit = np.minimum(hit, _slabs(origin, rays, low, high))
                    continue
                pivot, way, angle = turn
                # Axes of the leaf: away from the hinge, and into the wall when it is closed.
                a = np.array([-way * np.cos(angle), np.sin(angle), 0])
                b = np.array([-way * np.sin(angle), -np.cos(angle), 0])
                axes = np.array([a, b, [0, 0, 1.0]])
                hit = np.minimum(hit, _slabs(axes @ (origin - pivot), rays @ axes.T, low, high))
            good = np.isfinite(hit)
            away = hit[good] + rng.normal(0, noise, good.sum())
            parts.append(origin + rays[good] * away[:, None])
        points = np.vstack(parts)
        low, high = np.array([-0.35, -depth, -0.1]), np.array([self.width + 0.35, depth, self.height + 0.35])
        return points[((points > low) & (points < high)).all(axis=1)]


FRONT = (0.2, 2.6, 1.5)  # on the side that the door opens to
BACK = (0.6, -2.3, 1.5)

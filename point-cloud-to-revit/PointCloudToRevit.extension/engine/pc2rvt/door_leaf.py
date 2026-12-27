"""Finds the leaf of an isolated door, closed or standing open, and what shows how it opens."""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .door_wall import BAND, CELL, _raster

EDGE = 0.06


@dataclass
class ClosedLeaf:
    near: float  # distance of its surface behind the first face of the wall
    far: float  # distance of its other surface, None if only one was scanned
    glass: dict

    @property
    def thickness(self):
        return None if self.far is None else self.far - self.near


@dataclass
class OpenLeaf:
    side: int  # number of the side of the wall that it stands on
    hinge: int  # -1 at the low end of the opening, 1 at the high end
    angle: float  # degrees from closed
    thickness: float


def closed_leaf(p, side, low, high, head, wall):
    """The leaf in the opening, or None if it does not stand there."""
    u, v, z = p.T
    behind = -side.standing_out(v)
    inside = (u > low + EDGE) & (u < high - EDGE) & (z > 0.10) & (z < head - EDGE)
    inside &= (behind > -0.04) & (behind < wall + 0.04)
    span, tall = (low + EDGE, high - EDGE), (0.10, head - EDGE)
    depth = behind[inside]
    if len(depth) < 200:
        return None
    counts = np.bincount(np.floor((depth + 0.04) / 0.003).astype(int), minlength=20).astype(float)
    counts = np.convolve(counts, np.ones(3), "same")
    surfaces = []
    for k in np.argsort(-counts):
        if len(surfaces) == 2 or counts[k] < 0.15 * counts.max():
            break
        at = -0.04 + (k + 0.5) * 0.003
        if any(abs(at - s) < 0.022 for s in surfaces):
            continue
        on = inside & (np.abs(behind - at) < 0.010)
        cover = _raster(u[on], z[on], span, tall, 0.03, 0.03)
        # A leaf with a large pane still shows its stiles on both sides and its bottom rail.
        rim = np.concatenate([cover[:2].ravel(), cover[-2:].ravel(), cover[:, :3].ravel()])
        if cover.mean() > 0.35 or (cover.mean() > 0.12 and rim.mean() > 0.5):
            surfaces.append(float(np.median(behind[on])))
    if not surfaces:
        return None
    surfaces.sort()
    # Two surfaces that are further apart are not the two sides of one leaf.
    far = surfaces[1] if len(surfaces) == 2 and surfaces[1] - surfaces[0] < 0.075 else None
    near = surfaces[0]
    return ClosedLeaf(near, far, _glass(u, z, behind, near, far, low, high, head))


def _glass(u, z, behind, near, far, low, high, head):
    """The pane of a glazed leaf: one rectangle in which no surface of the leaf was scanned, or None."""
    slab = (behind > near - 0.012) & (behind < (near if far is None else far) + 0.012)
    seen = _raster(u[slab], z[slab], (low, high), (0.0, head), 0.02, 0.02)
    seen = ndimage.binary_closing(np.pad(seen, 2), np.ones((3, 3)))[2:-2, 2:-2] | seen
    holes, count = ndimage.label(~seen[2:-2, 5:-2])
    best = None
    for k, (i, j) in enumerate(ndimage.find_objects(holes), 1):
        size = (i.stop - i.start) * 0.02, (j.stop - j.start) * 0.02
        filled = (holes[i, j] == k).mean()
        stiles = min(i.start + 2, seen.shape[0] - 2 - i.stop) * 0.02
        if min(size) > 0.12 and size[0] * size[1] > 0.06 and filled > 0.85 and stiles >= 0.05:
            if best is None or size[0] * size[1] > best[0]:
                best = (size[0] * size[1], i, j)
    if best is None:
        return None
    _, i, j = best
    return {
        "from_low": (i.start + 2) * 0.02,
        "from_high": (high - low) - (i.stop + 2) * 0.02,
        "sill": (j.start + 5) * 0.02,
        "head": (j.stop + 5) * 0.02,
    }


def handle_side(p, side, leaf, low, high):
    """-1 or 1 for the end of the opening that the handle is near, or None."""
    u, v, z = p.T
    behind = -side.standing_out(v)
    back = leaf.near if leaf.far is None else leaf.far
    level = (z > 0.80) & (z < 1.25) & (u > low + 0.02) & (u < high - 0.02)
    votes = []
    for sticks_out in (leaf.near - behind, behind - back):
        on = level & (sticks_out > 0.030) & (sticks_out < 0.11)
        if on.sum() >= 12:
            votes.append((on.sum(), np.median(u[on])))
    if not votes:
        return None
    where = (max(votes)[1] - low) / (high - low)
    return -1 if where < 0.30 else 1 if where > 0.70 else None


def open_leaf(p, sides, low, high, head, leaves):
    """A leaf that stands out from the wall at one end of the opening, or None."""
    width = (high - low) / leaves
    best = None
    u, v, z = p.T
    # Without a second face the leaf may still stand behind the wall.
    ways = [(k, side.face, side.out) for k, side in enumerate(sides)]
    if len(sides) == 1:
        ways.append((1, sides[0].face - 0.10 * sides[0].out, -sides[0].out))
    for number, face, out in ways:
        for hinge, pivot in ((-1, low), (1, high)):
            x, y = -hinge * (u - pivot), out * (v - face)
            r = np.hypot(x, y)
            angle = np.degrees(np.arctan2(y, x))
            near = (r > 0.12) & (r < width + 0.40) & (z > 0.15) & (y > 0.04)
            rows = np.floor(z / 0.10).astype(int)
            low_part, above = near & (z < 1.75), near & (z > head + 0.08)
            beyond = (0.12, width), (head + 0.08, max(z.max(), head + 0.08))
            for turn in np.arange(14.0, 176.0, 2.0):
                off = np.sin(np.radians(angle - turn)) * r
                # Open, the leaf stands on the side of its hinge that the opening is on.
                line = (off > -0.085) & (off < 0.045) & (np.abs(angle - turn) < 40)
                reach = line & low_part
                if reach.sum() < 150:
                    continue
                seen = np.zeros((int((width + 0.40) / 0.03) + 1, 18), bool)
                seen[(r[reach] / 0.03).astype(int), rows[reach]] = True
                columns = seen[:, 2:17].mean(axis=1)
                first, last = int(0.15 / 0.03), int((width - 0.06) / 0.03)
                cover = columns[first:last].mean()
                if cover <= 0.45:
                    continue
                # A wall goes on past the width of the door and above it. One just behind the leaf does not count.
                lean, foot = np.polyfit(r[reach], off[reach], 1)
                if not -0.08 < foot < 0.03:
                    continue  # it does not start at the edge of the opening
                same = line & (np.abs(off - lean * r - foot) < 0.012)
                seen[:] = False
                seen[(r[same & low_part] / 0.03).astype(int), rows[same & low_part]] = True
                past = seen[int((width + 0.09) / 0.03) : int((width + 0.30) / 0.03), 2:17].mean()
                over = _raster(r[same & above], z[same & above], *beyond, 0.03, 0.05).mean()
                score = cover - past - 0.7 * over
                if score > 0.40 and (best is None or score > best[0]):
                    best = (score, number, hinge, turn, x, y, r, z, low_part)
    if best is None:
        return None
    _, number, hinge, turn, x, y, r, z, low_part = best
    turn, thickness = _across_leaf(x, y, r, low_part, width, turn)
    return OpenLeaf(number, hinge, turn, thickness)


def _across_leaf(x, y, r, low_part, width, turn):
    """The exact angle of an open leaf, and its thickness if both sides of it were scanned."""
    body = low_part & (r > 0.15) & (r < width - 0.05)
    best = None
    for angle in turn + np.arange(-8, 8.01, 0.25):
        a = np.radians(angle)
        off = (y * np.cos(a) - x * np.sin(a))[body]
        off = off[(off > -0.11) & (off < 0.07)]
        counts = np.bincount(np.floor((off + 0.11) / 0.003).astype(int), minlength=61).astype(float)
        strength = (counts**2).sum()
        if best is None or strength > best[0]:
            best = (strength, float(angle), np.convolve(counts, np.ones(3), "same"))
    _, angle, counts = best
    first = int(np.argmax(counts))
    others = counts.copy()
    others[max(0, first - 7) : first + 8] = 0
    second = int(np.argmax(others))
    gap = abs(second - first) * 0.003
    thick = gap if others[second] > 0.2 * counts[first] and 0.024 < gap < 0.075 else None
    return angle, thick

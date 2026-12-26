"""Chooses the layout of a roof with the help of an aerial picture.

The picture only tells what kind of roof it is: whether one roof covers the building or
several stand side by side, about where, and whether their ends are hips or gables. It does
not give a single measure. Every roof that is tried is made from the walls, the usual
overhang and the scanned slopes, and the picture says which of them it looks like. So the
picture may be a little off, or lean, without moving anything.
"""

from dataclasses import dataclass, replace

import numpy as np
from scipy import ndimage

from .framing import _without_steps
from .geometry import inside, is_simple, polygon_area
from .rooflines import USUAL_PITCH, _Old, _network, _on_slope, _spots
from .skeleton import slopes
from .tidy import _outlines, cut_away

ACROSS = np.array([0.15, 0.27, 0.40])  # metres to each side of an edge that are compared
PLACES = 24  # along an edge
PARTS = 3  # An edge has the same two sides all along. This many parts may differ, for shadows.
BESIDE = (0.75, 0.85, 0.95)  # metres to the lines on either side that an edge must stand out from
LOOSE = 0.15  # metres that an edge may be off in the first, quick look
OFF = 0.8  # metres that the picture may be off
PRICE_OFF = 0.1  # per metre
BASE = 0.25  # how well any lines seem to show, whether there is a roof or not
CLEAR = 0.33  # how well the ridges and hips of a separate roof must show
USUAL = 0.40  # the same in the first look
SURE = 0.38  # and the whole of it
SIZES = (3.0, 18.0)  # metres
OVERHANG = 0.5
LONGEST_OVERHANG = 1.3
LOW_PITCH = np.tan(np.radians(3))  # of the parts of the building between the pitched roofs
ABOVE_CEILING = 0.2  # metres from the ceiling up to the lowest edge of such a part
AGREE = 0.85  # share of the scanned slopes that must lie on a roof
GABLE = 0.35  # what a gable roof counts for, which shows only one line, against a hip with several
BETTER = 0.07  # how much better one roof must look than the present one
SMALLEST = 3.0  # square metres
RIBS = (0.08, 0.12, 0.18)  # half the distances over which the ribs of a sheet roof change the colour
KINDS = ("hip", "gable along x", "gable along y")


class Picture:
    """An aerial picture laid out on the plan."""

    def __init__(self, pixels, origin, cell):
        """pixels: rows from north to south, x 3 colours. origin: lower left corner. cell: size of a pixel."""
        self.cell, self.origin = cell, np.asarray(origin, float)
        colour = np.log(np.asarray(pixels, float)[::-1] + 12)  # as bright in the shade as in the sun
        self.colour = np.stack([ndimage.gaussian_filter(colour[..., k], 0.06 / cell) for k in range(3)])
        rng = np.random.default_rng(0)
        size = np.array(self.colour.shape[:0:-1]) * cell
        a = self.origin + 0.1 * size + rng.random((400, 2)) * 0.8 * size
        turn = rng.random(400) * np.pi
        strong = self._contrast(a, a + 4 * np.column_stack([np.cos(turn), np.sin(turn)]))
        self.usual = float(np.percentile(strong, 70)) + 1e-3

    def at(self, xy):
        """Colours at plan positions, colours first."""
        xy = (np.asarray(xy) - self.origin) / self.cell - 0.5
        where = [xy[..., 1], xy[..., 0]]
        return np.stack([ndimage.map_coordinates(c, where, order=1, mode="nearest") for c in self.colour])

    def _contrast(self, a, b):
        """How much the two sides of each part of each line differ, or a ridge cap from both. Lines x PARTS."""
        u = (b - a) / np.maximum(np.hypot(*(b - a).T), 1e-9)[:, None]
        n = np.column_stack([-u[:, 1], u[:, 0]])
        t = (np.arange(PLACES) + 0.5) / PLACES
        spots = a[:, None] + t[:, None] * (b - a)[:, None]
        out = np.concatenate([-ACROSS, [0.0], ACROSS])
        seen = self.at(spots[:, :, None] + out[:, None] * n[:, None, None])
        left, right = seen[..., :3].mean(axis=-1), seen[..., 4:].mean(axis=-1)

        def strength(value):
            # Tiles and ribs differ too, but not in the same way all along the line.
            parts = value.reshape(3, len(a), PARTS, PLACES // PARTS).mean(axis=-1)
            return np.linalg.norm(parts, axis=0)

        return np.maximum(strength(left - right), strength(seen[..., 3] - (left + right) / 2))

    def support(self, a, b, alone=False):
        """0 to 1 for each line from a to b: how well it shows. alone: whatever lies beside it."""
        a, b = np.asarray(a, float), np.asarray(b, float)
        if alone:
            strong = self._contrast(a, b)
            return (strong / (strong + self.usual)).mean(axis=1)
        u = (b - a) / np.maximum(np.hypot(*(b - a).T), 1e-9)[:, None]
        n = np.column_stack([-u[:, 1], u[:, 0]])
        off = [0.0, *BESIDE, *(-d for d in BESIDE)]
        seen = self._contrast(*(np.vstack([p + d * n for d in off]) for p in (a, b))).reshape(len(off), len(a), PARTS)
        strong, left, right = seen[0], seen[1 : 1 + len(BESIDE)].max(axis=0), seen[1 + len(BESIDE) :].max(axis=0)
        # Among the ribs of a sheet roof, a line along them has others like it on both sides.
        return (np.maximum(strong - np.minimum(left, right), 0) / (strong + self.usual)).mean(axis=1)


@dataclass
class Shape:
    """A roof with one pitch. Side k lies where normal[k] . xy = far[k], with the outside beyond it."""

    normal: np.ndarray
    far: np.ndarray
    gable: np.ndarray

    @classmethod
    def of(cls, outline, gable=None):
        outline = _tidy(np.asarray(outline, float))
        along = np.roll(outline, -1, axis=0) - outline
        along /= np.hypot(*along.T)[:, None]
        n = np.column_stack([along[:, 1], -along[:, 0]])
        return cls(n, (n * outline).sum(axis=1), np.zeros(len(n), bool) if gable is None else gable)

    def outline(self):
        """Corner k lies between the sides k - 1 and k. None if the sides do not close."""
        n, d = np.roll(self.normal, 1, axis=0), np.roll(self.far, 1)
        m, e = self.normal, self.far
        turn = n[:, 0] * m[:, 1] - n[:, 1] * m[:, 0]
        if (np.abs(turn) < 0.05).any():
            return None
        corners = np.column_stack([d * m[:, 1] - e * n[:, 1], n[:, 0] * e - m[:, 0] * d]) / turn[:, None]
        along = np.column_stack([-m[:, 1], m[:, 0]])
        if ((np.roll(corners, -1, axis=0) - corners) * along).sum(axis=1).min() < 0.1:
            return None
        return corners if polygon_area(corners) > SMALLEST and is_simple(corners) else None

    def faces(self):
        """[(side, slope over it)] or None."""
        outline = self.outline()
        parts = None if outline is None else slopes(outline, list(~self.gable))
        return None if parts is None else [(k, loop) for k, loop in enumerate(parts) if loop is not None]


def _tidy(loop):
    k = 0
    while k < len(loop) and len(loop) > 3:
        u, v = loop[k] - loop[k - 1], loop[(k + 1) % len(loop)] - loop[k]
        if np.hypot(*u) < 0.05 or abs(u[0] * v[1] - u[1] * v[0]) < 0.03 * np.hypot(*u) * np.hypot(*v):
            loop, k = np.delete(loop, k, axis=0), 0
        else:
            k += 1
    return loop


def _edges(loops):
    """(a, b, lies at the outer edge) of the lines around slopes that fit together."""
    a = np.vstack(loops)
    b = np.vstack([np.roll(loop, -1, axis=0) for loop in loops])
    # Two slopes share an inner edge, in opposite directions.
    gap = np.maximum(np.abs(a[:, None] - b[None]).max(axis=2), np.abs(b[:, None] - a[None]).max(axis=2))
    twin = gap < 0.1
    first = ~np.tril(twin, -1).any(axis=1) & (np.hypot(*(b - a).T) > 0.1)
    return a[first], b[first], ~twin.any(axis=1)[first]


def _looks(picture, loops, covers=(), start=(0.0, 0.0)):
    """(how well the slopes show, how well their ridges, hips and valleys do, where the picture lies)."""
    a, b, edge = _edges(loops)
    middle = (a + b) / 2
    weight = np.hypot(*(b - a).T)
    for loop in covers:
        weight = np.where(inside(loop, middle), 0, weight)
    if weight[edge].sum() == 0 or weight[~edge].sum() == 0:
        return 0.0, 0.0, start
    place = start
    for reach, step, alone in ((OFF, 0.25, True), (0.15, 0.075, False)):
        best, centre = (-np.inf, 0.0, place), place
        moves = np.arange(-reach, reach + step / 2, step)
        for move in np.stack(np.meshgrid(moves, moves), axis=-1).reshape(-1, 2) + centre:
            if np.abs(move).max() > OFF + 0.2:
                continue
            seen = picture.support(a + move, b + move, alone)
            inner = np.average(seen[~edge], weights=weight[~edge])
            # Trees and shadows hide gutters more often than ridges.
            score = (np.average(seen[edge], weights=weight[edge]) + 2 * inner) / 3 - PRICE_OFF * np.hypot(*move)
            if score > best[0]:
                best = (float(score), float(inner), move)
        place = best[2]
    return best


class _Quick:
    """How well lines along the building and at 45 degrees to it show, worked out beforehand."""

    CELL = 0.1

    def __init__(self, picture, turn, low, high):
        self.low = low
        self.size = np.ceil((high - low) / self.CELL).astype(int)
        x, y = (low[k] + (np.arange(self.size[k]) + 0.5) * self.CELL for k in (0, 1))
        at = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1)
        maps = []
        for angle in np.radians([0, 45, 90, 135]):
            u = np.array([np.cos(angle), np.sin(angle)])
            n = np.array([-u[1], u[0]])

            def colour(off):
                return np.mean([picture.at((at + off * n + t * u) @ turn) for t in (-0.45, -0.15, 0.15, 0.45)], axis=0)

            left, right = (np.mean([colour(s * d) for d in ACROSS], axis=0) for s in (-1, 1))
            cap = colour(0) - (left + right) / 2
            maps.append(np.maximum(np.linalg.norm(left - right, axis=0), np.linalg.norm(cap, axis=0)))
        usual = np.percentile(np.stack(maps), 70) + 1e-3
        wide = 2 * int(round(LOOSE / self.CELL)) + 1
        shapes = np.ones((1, wide)), np.eye(wide)[::-1], np.ones((wide, 1)), np.eye(wide)
        self.maps = [ndimage.maximum_filter(m / (m + usual), footprint=f) for m, f in zip(maps, shapes)]

    def along(self, k, a, b):
        t = (np.arange(12) + 0.5) / 12
        at = ((a[:, None] + t[:, None] * (b - a)[:, None] - self.low) / self.CELL).astype(int)
        at = np.clip(at, 0, self.size - 1)
        return self.maps[k][at[..., 0], at[..., 1]].mean(axis=1)

    def roofs(self, boxes):
        """For boxes (x0, y0, x1, y1), how well a roof of each kind shows, boxes x KINDS."""
        best = np.zeros((len(boxes), len(KINDS)))
        moves = np.arange(-OFF, OFF + 0.1, 0.25)
        for dx in moves:
            for dy in moves:
                x0, y0, x1, y1 = (boxes + [dx, dy, dx, dy]).T
                at = lambda x, y: np.column_stack([x, y])
                r, mx, my = np.minimum(x1 - x0, y1 - y0) / 2, (x0 + x1) / 2, (y0 + y1) / 2
                edge = (
                    self.along(0, at(x0, y0), at(x1, y0)) + self.along(0, at(x0, y1), at(x1, y1))
                    + self.along(2, at(x0, y0), at(x0, y1)) + self.along(2, at(x1, y0), at(x1, y1))
                ) / 4
                hips = (
                    self.along(1, at(x0, y0), at(x0 + r, y0 + r)) + self.along(1, at(x1 - r, y1 - r), at(x1, y1))
                    + self.along(3, at(x1, y0), at(x1 - r, y0 + r)) + self.along(3, at(x0, y1), at(x0 + r, y1 - r))
                ) / 4
                lengthways = self.along(0, at(x0, my), at(x1, my)), self.along(2, at(mx, y0), at(mx, y1))
                inner = np.column_stack([hips, *lengthways])
                best = np.maximum(best, (edge[:, None] + 2 * inner) / 3 - PRICE_OFF * np.hypot(dx, dy))
        return best


@dataclass
class _Region:
    """A connected part of the present roofs, with one height of eaves."""

    roofs: list  # their numbers
    outline: np.ndarray
    holes: list
    storey: dict
    pitch: float
    eaves: float
    higher: list  # floors that stand above it

    def covered(self, xy):
        found = np.zeros(len(xy), bool)
        for loop in self.higher:
            found |= inside(loop, xy)
        return found


def _regions(old, storeys):
    groups = []
    for k, roof in enumerate(old):
        if roof.face != "top" or roof.slope < 0.1:
            continue
        for group in groups:
            if abs(old[group[0]].lowest - roof.lowest) < 0.05:
                group.append(k)
                break
        else:
            groups.append([k])
    regions = []
    for group in groups:
        for loops, own in _joined([old[k].outline for k in group]):
            members = [group[k] for k in own]
            eaves = min(old[k].lowest for k in members)
            outline = max(loops, key=polygon_area)
            below = [s for s in storeys if s["elevation"] < eaves - 1.0]
            if not below or polygon_area(outline) < 8:
                continue
            storey = max(below, key=lambda s: s["elevation"])
            higher = [
                np.array(area[0], float)
                for s in storeys
                if s["elevation"] > storey["elevation"] + 1.0
                for area in s["floors"]
            ]
            sizes = [polygon_area(old[k].outline) for k in members]
            pitch = float(np.average([old[k].slope for k in members], weights=sizes))
            holes = [loop[::-1] for loop in loops if polygon_area(loop) < 0]
            regions.append(_Region(members, outline, holes, storey, pitch, eaves, higher))
    return regions


def _joined(outlines):
    """[(loops around it, numbers of the outlines)] of every group of outlines that touch along a side."""
    lines = [(a, b) for loop in outlines for a, b in zip(loop, np.roll(loop, -1, axis=0))]
    nodes, _ = _network(lines)
    cells = []
    for loop in outlines:
        ring = []
        for a, b in zip(loop, np.roll(loop, -1, axis=0)):
            long = max(np.hypot(*(b - a)), 1e-9)
            u = (b - a) / long
            t, off = (nodes - a) @ u, np.abs((nodes - a) @ [-u[1], u[0]])
            on = np.flatnonzero((off < 0.25) & (t > -0.25) & (t < long + 0.25))
            ring += [int(k) for k in on[np.argsort(t[on])]]
        ring = [k for i, k in enumerate(ring) if k != ring[i - 1]]
        cells.append(ring)
    sides = [{(min(a, b), max(a, b)) for a, b in zip(ring, ring[1:] + ring[:1])} for ring in cells]
    group = list(range(len(cells)))
    for i in range(len(cells)):
        for j in range(i):
            if sides[i] & sides[j]:
                group = [group[j] if g == group[i] else g for g in group]
    result = []
    for g in sorted(set(group)):
        own = [k for k in range(len(cells)) if group[k] == g]
        chosen = np.zeros(len(cells), bool)
        chosen[own] = True
        loops = [loop for loop in _outlines(cells, nodes, chosen) if abs(polygon_area(loop)) > 0.3]
        if loops:
            result.append((loops, own))
    return result


def _axis(walls):
    """Direction that most walls have, modulo a right angle."""
    along = np.array([np.subtract(w["end"], w["start"]) for w in walls if not w.get("middle")]).reshape(-1, 2)
    turn = np.angle((((along[:, 0] + 1j * along[:, 1]) ** 4) / np.maximum(np.hypot(*along.T), 1e-9) ** 3).sum()) / 4
    return float(turn)


def _lines(walls, outline, turn, k):
    """Places x (k = 0) or y (k = 1) of the walls, and of those that the present eaves follow."""
    found = []
    for wall in walls:
        a, b = turn @ wall["start"], turn @ wall["end"]
        if wall.get("middle") is None and abs(b - a)[1 - k] > 1.2 and abs(b - a)[k] < 0.1 * abs(b - a)[1 - k]:
            found.append((float(a[k] + b[k]) / 2, float(abs(b - a)[1 - k])))
    loop = outline @ turn.T
    for a, b in zip(loop, np.roll(loop, -1, axis=0)):
        along = b - a
        if abs(along[k]) < 0.1 * abs(along[1 - k]) and abs(along[1 - k]) > 1.2:
            outwards = np.sign(along[1]) if k == 0 else -np.sign(along[0])
            found.append((float(a[k] + b[k]) / 2 - outwards * OVERHANG, 0.0))
    kept = []
    for place, long in sorted(found):
        if kept and place - kept[-1][0] < 0.25:
            if long > kept[-1][1]:
                kept[-1] = (place, long)
        else:
            kept.append((place, long))
    return np.array([place for place, _ in kept])


def _box_corners(x0, y0, x1, y1):
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])


def _separate(picture, region, scanned, turn, covers):
    """[(value, shape, look)] of roofs over a rectangle of walls that show in the picture."""
    x, y = (_lines(region.storey["walls"], region.outline, turn, k) for k in (0, 1))
    pairs = [[(p, q) for p in at for q in at if SIZES[0] < q - p < SIZES[1]] for at in (x, y)]
    if not all(pairs):
        return []
    across, up = (np.array(p) for p in pairs)
    i, j = (k.ravel() for k in np.meshgrid(np.arange(len(across)), np.arange(len(up))))
    boxes = np.column_stack([across[i, 0], up[j, 0], across[i, 1], up[j, 1]])
    # It stands on the building, and nothing stands on it.
    t = (np.arange(6) + 0.5) / 6
    grid = np.stack(np.meshgrid(t, t), axis=-1).reshape(-1, 2)
    spots = boxes[:, None, :2] + grid * (boxes[:, None, 2:] - boxes[:, None, :2])
    flat = spots.reshape(-1, 2) @ turn
    on = inside(region.outline, flat).reshape(len(boxes), -1).mean(axis=1)
    under = region.covered(flat).reshape(len(boxes), -1).mean(axis=1)
    boxes = boxes[(on > 0.9) & (under < 0.1)]
    if not len(boxes):
        return []
    eaves = boxes + OVERHANG * np.array([-1, -1, 1, 1])
    quick = _Quick(picture, turn, eaves[:, :2].min(axis=0) - 1, eaves[:, 2:].max(axis=0) + 1)
    looks = quick.roofs(eaves)
    areas = np.prod(eaves[:, 2:] - eaves[:, :2], axis=1)
    found = []
    for kind in range(len(KINDS)):
        value = areas * (looks[:, kind] - USUAL)
        order, seen = np.argsort(-value), []
        for k in order:
            if len(seen) == 20 or value[k] <= 0:
                break
            # Many boxes are nearly the same.
            if any(np.abs(boxes[k] - boxes[o]).max() < 0.3 for o in seen):
                continue
            seen.append(k)
            shape = _on_walls(boxes[k], kind, region, scanned, turn)
            if shape is None:
                continue
            good, total = _on_scan(shape, region, scanned)
            # The only line of a gable roof may as well be the edge of a shadow, so the scan must bear it out.
            if good < AGREE * total or (kind and good < 200):
                continue
            look, inner, _ = _looks(picture, [loop for _, loop in shape.faces()], covers)
            size = _size(shape)
            # There are many ways to lay a small roof over a picture, so one of them may fit by chance.
            enough = SURE if total or size > 40 else SURE + 0.05
            if inner > CLEAR and look > enough:
                sure = (GABLE if kind else 1.0) * (good / total if total else 1.0) ** 2
                found.append((sure * _worth(size, look), shape, look))
    return sorted(found, key=lambda f: -f[0])


def _worth(size, look):
    """Larger roofs explain more of the picture, but two that show well are better than one that hardly does."""
    return size * max(look - BASE, 0) ** 2


def _size(shape):
    return polygon_area(shape.outline())


def _on_walls(box, kind, region, scanned, turn):
    """The roof over a box of walls, with its eaves where the scan of a slope says they are."""
    shape = Shape.of(_box_corners(*box) @ turn)
    if len(shape.far) != 4:
        return None
    outline = shape.outline()
    out = np.full(4, np.nan)
    for k in range(4):
        for plane in scanned:
            slope = np.hypot(plane.a, plane.b)
            if slope < 0.1 or abs(slope - region.pitch) > 0.3 * region.pitch:
                continue
            if -(np.array([plane.a, plane.b]) @ shape.normal[k]) < 0.985 * slope:
                continue
            if inside(outline, plane.points[:, :2]).mean() < 0.5:
                continue
            # Where it has come down to the height of the eaves.
            at = np.median(plane.points[:, :2] @ shape.normal[k] + (plane.points[:, 2] - region.eaves) / slope)
            if -0.1 < at - shape.far[k] < LONGEST_OVERHANG:
                out[k] = at - shape.far[k]
    usual = np.nanmedian(out) if np.isfinite(out).any() else OVERHANG
    # Side 0 lies along x, side 1 along y.
    gable = {0: [False] * 4, 1: [False, True, False, True], 2: [True, False, True, False]}[kind]
    shape = Shape(shape.normal, shape.far + np.where(np.isfinite(out), out, usual), np.array(gable))
    return shape if shape.faces() else None


def _height(shape, region, k, xy):
    return region.eaves + region.pitch * (shape.far[k] - xy @ shape.normal[k])


def _on_scan(shape, region, scanned):
    """(points of scanned slopes that lie on this roof, all that lie near it)."""
    good = total = 0
    for plane in scanned:
        if np.hypot(plane.a, plane.b) < 0.6 * region.pitch:
            continue
        for k, loop in shape.faces():
            on = inside(loop, plane.points[:, :2])
            off = plane.points[on, 2] - _height(shape, region, k, plane.points[on, :2])
            # Far below are things in the rooms, and far above is a higher roof.
            total += int((np.abs(off) < 1.0).sum())
            good += int((np.abs(off) < 0.2).sum())
    return good, total


def _whole(picture, region, scanned, covers):
    """(value, shape, look) of one roof over all with other steps or gables, or None if none shows clearly better."""

    def value(shape):
        faces = shape.faces()
        if not faces or _on_scan(shape, region, scanned)[0] < bears * AGREE:
            return -np.inf, 0.0, 0.0
        look, inner, _ = _looks(picture, [loop for _, loop in faces], covers)
        return _worth(_size(shape), look) - 0.1 * len(shape.far), look, inner

    shape = Shape.of(region.outline)
    if len(shape.far) > 24 or shape.faces() is None:
        return None
    # What the present roofs explain of the scan must stay explained.
    bears = _on_scan(shape, region, scanned)[0]
    best, look, inner = value(shape)
    present = look
    while True:
        trials = []
        n = len(shape.far)
        long = np.hypot(*(np.roll(shape.outline(), -1, axis=0) - shape.outline()).T)
        for k in range(n):
            # An end between two parallel gutters, but not the long side of a roof.
            if shape.normal[k - 1] @ shape.normal[(k + 1) % n] < -0.9 and long[k] < 2 * max(long[k - 1], long[(k + 1) % n]):
                gable = shape.gable.copy()
                gable[k] = not gable[k]
                if (gable & np.roll(gable, 1)).any():
                    continue  # a slope needs a gutter beside it
                trials.append(replace(shape, gable=gable))
        for simpler in _without_steps(shape.outline()):
            if len(simpler) < n:
                new = Shape.of(simpler)
                for k in np.flatnonzero(shape.gable):
                    new.gable |= (new.normal @ shape.normal[k] > 0.99) & (np.abs(new.far - shape.far[k]) < 0.05)
                trials.append(new)
        scored = [(*value(trial), trial) for trial in trials]
        if not scored or max(s[0] for s in scored) < best + 0.1:
            return (best, shape, look) if look > present + BETTER and inner > CLEAR else None
        best, look, inner, shape = max(scored, key=lambda s: s[0])


def arrange(scanned, storeys, roofs, picture):
    """Roof planes in the layout that the picture shows.

    scanned: what scanned_slopes gives. storeys, roofs: as in result.json.
    Returns {"roofs": [...], "replaced": numbers of present roofs, "parts": what was found}.
    """
    old = [_Old(roof) for roof in roofs]
    regions = _regions(old, storeys)
    if not regions:
        raise ValueError("Detect found no pitched roof here that the picture could improve. Trace the roof lines instead.")
    axis = _axis([w for s in storeys for w in s["walls"]])
    turn = np.array([[np.cos(axis), np.sin(axis)], [-np.sin(axis), np.cos(axis)]])
    made, parts, gone, low_between = [], [], set(), set()
    covers = []
    for region in sorted(regions, key=lambda r: (-round(r.eaves, 1), -polygon_area(r.outline))):
        present = [old[k].outline for k in region.roofs]
        look, _, _ = _looks(picture, present, covers)
        size = polygon_area(region.outline)
        now = _worth(size, look)
        chosen, rest = [], []
        left = _separate(picture, region, scanned, turn, covers)
        while left:
            # Of those that differ by one wall, the one that looks most like it.
            same = [found for found in left if _overlap(found[1], left[0][1]) > 0.85]
            pick = max([left[0]] + [f for f in same if f[0] > 0.6 * left[0][0]], key=lambda f: f[2])
            chosen.append(pick)
            left = [found for found in left if _overlap(found[1], pick[1]) < 0.12]
        level = region.storey["elevation"]
        guessed = max(roofs[k]["seen"] for k in region.roofs) < 0.1
        # If the picture showed low roofs between separate ones on this storey, a guess that
        # it was one pitched roof is no reason for a pitched roof here.
        alone = guessed and level in low_between
        whole = None if alone else _whole(picture, region, scanned, covers)
        separate = sum(value for value, _, _ in chosen)
        if whole and whole[0] > separate:
            chosen = [whole]
        elif separate > now + 0.5 or alone:
            rest = _between(region, chosen, old)
            if rest:
                low_between.add(level)
        else:
            covers.append(region.outline)
            parts.append({"kind": "kept", "area": size, "look": look, "eaves": region.eaves})
            continue
        gone |= set(region.roofs)
        above = region.higher
        for _, shape, how in chosen:
            count = len(made)
            for k, loop in shape.faces():
                normal = -region.pitch * shape.normal[k]
                level = region.eaves + region.pitch * shape.far[k]
                for piece in _clear_of(loop, above):
                    made.append(_roof(piece, normal, level, region.eaves, scanned, old))
            kind = "gable" if shape.gable.any() else "hip"
            parts.append({"kind": kind, "area": _size(shape), "look": how, "eaves": region.eaves, "slopes": len(made) - count})
        for piece in rest:
            normal, level = _low_slope(piece, region, picture, turn)
            made.append(_roof(piece, normal, level, None, scanned, old))
            parts.append({"kind": "low", "area": polygon_area(piece), "look": 0.0, "eaves": made[-1]["eaves"], "slopes": 1})
        covers.append(region.outline)
    return {"roofs": made, "replaced": sorted(gone), "parts": parts}


def _overlap(shape, other):
    a, b = shape.outline(), other.outline()
    spots = _spots(a)
    return float(inside(b, spots).sum()) * 0.01 / min(polygon_area(a), polygon_area(b))


def _clear_of(loop, others):
    others = [o for o in others if inside(o, _spots(loop)).any()]
    if not others:
        return [loop]
    return [piece for piece in cut_away(loop, others, _not_narrow(loop, others)) if polygon_area(piece) > 0.3]


def _not_narrow(loop, others):
    """Tells for positions whether they lie in what is left of an area without its narrow strips."""
    low = np.floor(loop.min(axis=0) / 0.1) - 2
    size = (np.ceil(loop.max(axis=0) / 0.1) - low + 2).astype(int)
    x, y = (low[k] * 0.1 + (np.arange(size[k]) + 0.5) * 0.1 for k in (0, 1))
    xy = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1).reshape(-1, 2)
    left = inside(loop, xy)
    for other in others:
        left &= ~inside(other, xy)
    left = ndimage.binary_opening(left.reshape(size), np.ones((3, 3)), iterations=4)
    left = ndimage.binary_dilation(left)

    def keep(at):
        k = np.clip((at / 0.1 - low).astype(int), 0, size - 1)
        return left[k[:, 0], k[:, 1]]

    return keep


def _between(region, chosen, old):
    """What is left of the building beside the pitched roofs."""
    taken = [shape.outline() for _, shape, _ in chosen] + region.higher + region.holes
    for k, roof in enumerate(old):
        # Low roofs that were scanned from below stay.
        if k not in region.roofs and abs(roof.lowest - region.eaves) < 1.5 and roof.slope < 0.6 * region.pitch:
            taken.append(roof.outline)
    pieces = cut_away(region.outline, taken, _not_narrow(region.outline, taken))
    return [piece for piece in pieces if polygon_area(piece) > SMALLEST]


def _low_slope(piece, region, picture, turn):
    """(gradient, height at the origin) of a low roof over a piece of the building."""
    # Its sheets run down the slope, so their ribs do.
    spots = _spots(piece)
    within = [inside(piece, spots + 0.5 * side) for side in (turn[0], -turn[0], turn[1], -turn[1])]
    spots = spots[np.all(within, axis=0)] if np.all(within, axis=0).any() else spots
    spots = spots[:: len(spots) // 2000 + 1]
    contrast = [
        np.mean([np.median(np.linalg.norm(picture.at(spots + d * turn[k]) - picture.at(spots - d * turn[k]), axis=0)) for d in RIBS])
        for k in (0, 1)
    ]
    beside = np.vstack(region.higher).mean(axis=0) if region.higher else region.outline.mean(axis=0)
    away = np.abs(turn @ (piece.mean(axis=0) - beside))
    if max(contrast) > 1.1 * min(contrast):
        down = turn[int(contrast[0] > contrast[1])]
    else:
        down = turn[int(np.argmax(away))]
    # Away from the higher part of the building.
    if down @ (piece.mean(axis=0) - beside) < 0:
        down = -down
    gradient = -LOW_PITCH * down
    storey = region.storey
    low = storey["elevation"] + storey["height"] + ABOVE_CEILING
    return gradient, float(low - (piece @ gradient).min())


def _roof(outline, gradient, level, eaves, scanned, old):
    """A roof plane as in result.json."""
    z = outline @ gradient + level
    middle = outline.mean(axis=0)
    plane = np.array([*gradient, level + middle @ gradient])
    slope = float(np.hypot(*gradient))
    spots = _on_slope(outline - middle, middle, scanned, plane, 0.2) if eaves is not None else np.zeros((0, 3))
    share = len(np.unique(np.floor(spots[:, :2] / 0.1), axis=0)) * 0.01 / polygon_area(outline)
    thickness = [o.thickness for o in old if o.covers(middle)]
    return {
        "outline": np.column_stack([outline, z]).tolist(),
        "slope": slope,
        "downhill": (-gradient / slope).tolist(),
        "scanned_face": "top",
        "thickness": thickness[0] if thickness else None,
        "eaves": float(z.min() if eaves is None else eaves),
        "seen": round(min(1.0, float(share)), 2),
    }

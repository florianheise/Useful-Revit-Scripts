"""Finds straight walls between a floor and the ceiling above it.

1. Keep plan cells where points are stacked up most of the storey height.
2. Link neighbouring cells into straight wall faces.
3. Pair opposite faces with an unscanned gap between them. That gap is the
   inside of a wall. A face with no partner becomes a one-sided wall.
4. Tidy up: join pieces, align to the building axes and close corners.
"""

from dataclasses import dataclass, replace

import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .geometry import Grid, angle_between


@dataclass
class Wall:
    start: np.ndarray
    end: np.ndarray
    thickness: float
    two_sided: bool  # False when only one face was scanned, so thickness is assumed
    coverage: float = 0.0
    confidence: float = 0.0
    base: float | None = None  # set when it starts below its storey's floor
    top: float | None = None  # set when it stops at the foot of the wall above

    @property
    def length(self):
        return float(np.hypot(*(self.end - self.start)))

    @property
    def direction(self):
        return (self.end - self.start) / max(self.length, 1e-9)

    @property
    def normal(self):
        d = self.direction
        return np.array([-d[1], d[0]])


@dataclass
class Face:
    origin: np.ndarray
    direction: np.ndarray
    low: float
    high: float
    room_side: int = 0  # +1 or -1 along the normal, 0 if unclear

    @property
    def normal(self):
        return np.array([-self.direction[1], self.direction[0]])

    @property
    def angle(self):
        return np.arctan2(self.direction[1], self.direction[0]) % np.pi

    @property
    def length(self):
        return self.high - self.low

    def at(self, t):
        return self.origin + self.direction * t


class Evidence:
    """Plan cells of one storey, with how much of the wall height each covers."""

    def __init__(self, points, storey, floor_grid, settings, roofs=()):
        low, high = storey.floor.z + 0.10, storey.ceiling_z - 0.10
        near = ndimage.binary_dilation(storey.seen, iterations=int(0.8 / floor_grid.cell))
        band = points[(points[:, 2] > low) & (points[:, 2] < high)]
        band = band[floor_grid.sample(near, band[:, :2])]
        # Under a pitched roof the wall height varies from place to place.
        top = np.full(len(band), high)
        for roof in roofs:
            limit = roof.underside(band) - 0.15
            # A roof lower than this belongs to the storey below.
            under = (limit > low + 0.4) & (limit < top)
            under[under] = roof.covers(band[under, :2])
            top[under] = limit[under]
        keep = band[:, 2] < top
        band, top = band[keep], top[keep]
        self.empty = len(band) == 0
        if self.empty:
            return
        cell = settings.spacing
        self.grid = Grid(band[:, :2].min(axis=0), band[:, :2].max(axis=0), cell, 0.2)
        ij = self.grid.index(band[:, :2])
        step = max(0.10, 4 * settings.spacing)
        layers = max(2, int((high - low) / step))
        layer = np.minimum(((band[:, 2] - low) / (top - low) * layers).astype(int), layers - 1)

        flat = ij[:, 0] * self.grid.shape[1] + ij[:, 1]
        cells, inverse, counts = np.unique(flat, return_inverse=True, return_counts=True)
        occupied = np.zeros((len(cells), layers), bool)
        occupied[inverse, layer] = True
        centre = np.stack(
            [np.bincount(inverse, weights=band[:, k]) / counts for k in (0, 1)], axis=1
        )
        self.any_mask = np.zeros(self.grid.shape, bool)
        self.any_mask.ravel()[cells] = True

        # A noisy face spreads over two cells, so judge each cell with its neighbours.
        # The upper half counts on its own because furniture hides the lower half.
        tree = cKDTree(centre)
        pairs = tree.query_pairs(1.3 * cell, output_type="ndarray")
        joined = occupied.copy()
        np.logical_or.at(joined, pairs[:, 0], occupied[pairs[:, 1]])
        np.logical_or.at(joined, pairs[:, 1], occupied[pairs[:, 0]])
        cover = np.maximum(joined.mean(axis=1), joined[:, layers // 2 :].mean(axis=1))
        # Walls reach the ceiling. Wardrobes and shelves usually do not.
        reaches_top = joined[:, -max(1, layers // 5) :].any(axis=1)
        tall = (
            (cover >= settings.min_vertical_coverage)
            & (occupied.sum(axis=1) >= 2)
            & reaches_top
        )
        self.centre = centre[tall]
        self.weight = counts[tall].astype(float)


def find_faces(evidence, storey, floor_grid, settings):
    xy, weight = evidence.centre, evidence.weight
    if len(xy) < 5:
        return []
    cell = settings.spacing

    # Direction of the wall at each cell, from the shape of its neighbourhood.
    n = len(xy)
    _, angle, spread = _local_shape(xy, weight, max(0.10, 4 * cell))
    # Scan noise spreads a face over neighbouring cells. Pull them onto one line,
    # looking only a short way so that the far side of a thin wall has no effect.
    mean, _, _ = _local_shape(xy, weight, 2.2 * cell)
    normal = np.stack([-np.sin(angle), np.cos(angle)], axis=1)
    xy = xy + ((mean - xy) * normal).sum(axis=1)[:, None] * normal

    # Link cells only along the wall, so the two faces of a wall stay separate.
    link = cKDTree(xy).query_pairs(max(0.08, 3 * cell), output_type="ndarray")
    a, b = link[:, 0], link[:, 1]
    step = xy[b] - xy[a]
    across_a = np.abs(-np.sin(angle[a]) * step[:, 0] + np.cos(angle[a]) * step[:, 1])
    across_b = np.abs(-np.sin(angle[b]) * step[:, 0] + np.cos(angle[b]) * step[:, 1])
    good = (
        (angle_between(angle[a], angle[b]) < np.radians(10))
        & (np.maximum(across_a, across_b) < 0.6 * cell)
        & (np.minimum(spread[a], spread[b]) > 0.5)
    )
    graph = coo_matrix((np.ones(good.sum()), (a[good], b[good])), shape=(n, n))
    _, label = connected_components(graph, directed=False)

    faces = []
    order = np.argsort(label, kind="stable")
    for members in np.split(order, np.flatnonzero(np.diff(label[order])) + 1):
        if len(members) >= 4:
            faces += _fit(xy[members], weight[members], cell)
    faces = _merge_faces(faces, evidence, settings)
    faces = [f for f in faces if f.length >= 0.2]
    for face in faces:
        face.room_side = _room_side(face, storey, floor_grid)
    return faces


def _local_shape(xy, weight, radius):
    """Mean, direction and straightness (0 to 1) of the cells around each cell."""
    n = len(xy)
    pairs = cKDTree(xy).query_pairs(radius, output_type="ndarray")
    i = np.concatenate([pairs[:, 0], pairs[:, 1], np.arange(n)])
    j = np.concatenate([pairs[:, 1], pairs[:, 0], np.arange(n)])
    w = weight[j]

    def total(values):
        return np.bincount(i, weights=values, minlength=n)

    mean = np.stack([total(w * xy[j, k]) for k in (0, 1)], axis=1) / total(w)[:, None]
    dx, dy = (xy[j] - mean[i]).T
    sxx, syy, sxy = total(w * dx * dx), total(w * dy * dy), total(w * dx * dy)
    angle = 0.5 * np.arctan2(2 * sxy, sxx - syy)
    straight = np.hypot(sxx - syy, 2 * sxy) / np.maximum(sxx + syy, 1e-12)
    return mean, angle, straight


def _fit(xy, weight, cell):
    """Fit a line, splitting where the cells bend away from it."""
    if len(xy) < 4:
        return []
    middle = np.average(xy, axis=0, weights=weight)
    offset = xy - middle
    _, vectors = np.linalg.eigh((offset * weight[:, None]).T @ offset)
    direction = vectors[:, 1]
    along = offset @ direction
    across = offset @ np.array([-direction[1], direction[0]])
    if along.max() - along.min() < 4 * cell:
        return []
    if np.percentile(np.abs(across), 95) > max(0.015, 0.6 * cell):
        cut = np.median(along)
        return _fit(xy[along <= cut], weight[along <= cut], cell) + _fit(
            xy[along > cut], weight[along > cut], cell
        )
    return [Face(middle, direction, float(along.min()), float(along.max()))]


def _merge_faces(faces, evidence, settings):
    """Join faces on the same line, across openings but not across open space."""
    faces = sorted(faces, key=lambda f: -f.length)
    changed = True
    while changed:
        changed = False
        for i, face in enumerate(faces):
            j = i + 1
            while j < len(faces):
                other = faces[j]
                joined = _join(face, other, evidence, settings)
                if joined is None:
                    j += 1
                    continue
                faces[i] = face = joined
                del faces[j]
                changed = True
                j = i + 1
    return faces


def _join(face, other, evidence, settings):
    ends = np.array([other.at(other.low), other.at(other.high)])
    offset = ends - face.origin
    across = offset @ face.normal
    if np.abs(across).max() > max(0.02, 0.8 * settings.spacing):
        return None
    if angle_between(face.angle, other.angle) > np.radians(3 if other.length > 1 else 8):
        return None
    along = np.sort(offset @ face.direction)
    gap = max(along[0] - face.high, face.low - along[1])
    if gap > settings.max_opening_width:
        return None
    if gap > 0.25:
        # A door or window leaves a lintel or sill. Open space leaves nothing.
        low = face.high if along[0] > face.high else along[1]
        t = np.arange(low, low + gap, settings.spacing)
        near = np.zeros(len(t), bool)
        for shift in (-1, 0, 1):
            line = face.origin + t[:, None] * face.direction + shift * settings.spacing * face.normal
            near |= evidence.grid.sample(evidence.any_mask, line)
        if near.mean() < 0.7:
            return None

    # Refit through both, weighted by length.
    middle = (face.at((face.low + face.high) / 2) * face.length + ends.mean(axis=0) * other.length) / (
        face.length + other.length
    )
    corners = np.array([face.at(face.low), face.at(face.high), *ends])
    centred = corners - middle
    weights = np.array([face.length, face.length, other.length, other.length])
    _, vectors = np.linalg.eigh((centred * weights[:, None]).T @ centred)
    direction = vectors[:, 1]
    t = centred @ direction
    return Face(middle, direction, float(t.min()), float(t.max()))


def _room_side(face, storey, floor_grid):
    t = np.arange(face.low, face.high + 0.05, 0.05)
    line = face.origin + t[:, None] * face.direction
    seen = [
        np.mean(
            [floor_grid.sample(storey.seen, line + side * d * face.normal).mean() for d in (0.10, 0.15, 0.20)]
        )
        for side in (-1, 1)
    ]
    if abs(seen[1] - seen[0]) < 0.25:
        return 0
    return 1 if seen[1] > seen[0] else -1


def _subtract(intervals, low, high):
    out = []
    for a, b in intervals:
        if a < low:
            out.append((a, min(b, low)))
        if b > high:
            out.append((max(a, high), b))
    return [(a, b) for a, b in out if b - a > 1e-6]


def _intersect(intervals, low, high):
    return [(max(a, low), min(b, high)) for a, b in intervals if min(b, high) > max(a, low)]


def pair_faces(faces, storey, floor_grid, settings):
    candidates = []
    for i, a in enumerate(faces):
        for j in range(i + 1, len(faces)):
            b = faces[j]
            if angle_between(a.angle, b.angle) > np.radians(3):
                continue
            ends = np.array([b.at(b.low), b.at(b.high)]) - a.origin
            along = ends @ a.direction
            low, high = max(a.low, along.min()), min(a.high, along.max())
            if high - low < 0.2:
                continue
            across = ends @ a.normal
            slope = (across[1] - across[0]) / (along[1] - along[0])
            gap = across[0] + slope * ((low + high) / 2 - along[0])
            if not settings.min_wall_thickness <= abs(gap) <= settings.max_wall_thickness:
                continue
            candidates.append((abs(gap), gap, i, j, low, high))
    candidates.sort()

    free = [[(f.low, f.high)] for f in faces]
    walls = []
    for thickness, gap, i, j, low, high in candidates:
        a, b = faces[i], faces[j]
        side = np.sign(gap)
        # The room must be outside the pair, not between the two faces.
        flip = np.sign(a.normal @ b.normal)
        inward_a = a.room_side == side
        inward_b = b.room_side * flip == -side
        # Through a thin wall, the far face can seem to have the room behind it.
        # The near face then points the same way, so there is only one room.
        thin_wall = thickness < 0.25 and (
            (inward_a and b.room_side * flip == side) or (inward_b and a.room_side == -side)
        )
        if (inward_a or inward_b) and not thin_wall:
            continue
        shift = float((b.origin - a.origin) @ a.direction)
        sense = float(np.sign(a.direction @ b.direction))

        def to_b(t0, t1):
            return tuple(sorted(((t0 - shift) * sense, (t1 - shift) * sense)))

        for t0, t1 in _intersect(free[i], low, high):
            for u0, u1 in _intersect(free[j], *to_b(t0, t1)):
                s0, s1 = sorted((u0 * sense + shift, u1 * sense + shift))
                if s1 - s0 < 0.2:
                    continue
                t = np.arange(s0, s1, 0.05)
                centre = a.origin + t[:, None] * a.direction + gap / 2 * a.normal
                if thickness > 0.15 and floor_grid.sample(storey.seen, centre).mean() > 0.3:
                    continue
                free[i] = _subtract(free[i], s0, s1)
                free[j] = _subtract(free[j], *to_b(s0, s1))
                walls.append(
                    Wall(
                        a.at(s0) + gap / 2 * a.normal,
                        a.at(s1) + gap / 2 * a.normal,
                        float(thickness),
                        True,
                    )
                )

    # What is left was scanned from one side only.
    for face, intervals in zip(faces, free):
        for low, high in intervals:
            if high - low < settings.min_wall_length or face.room_side == 0:
                continue
            thickness = _neighbour_thickness(face, low, high, walls)
            shift = -face.room_side * (thickness or settings.default_wall_thickness) / 2
            walls.append(
                Wall(
                    face.at(low) + shift * face.normal,
                    face.at(high) + shift * face.normal,
                    thickness or settings.default_wall_thickness,
                    False,
                )
            )
    return walls


def _neighbour_thickness(face, low, high, walls):
    """Thickness of a measured wall that continues this face, if there is one."""
    for wall in walls:
        if not wall.two_sided or angle_between(
            face.angle, np.arctan2(wall.direction[1], wall.direction[0]) % np.pi
        ) > np.radians(3):
            continue
        ends = np.array([wall.start, wall.end]) - face.origin
        if abs(abs((ends @ face.normal).mean()) - wall.thickness / 2) > 0.03:
            continue
        if np.sign((ends @ face.normal).mean()) == face.room_side:
            continue
        along = np.sort(ends @ face.direction)
        if max(along[0] - high, low - along[1]) < 0.7:
            return wall.thickness
    return None


def merge_walls(walls):
    """Join wall pieces of the same thickness that run on in a line."""
    walls = sorted(walls, key=lambda w: -w.length)
    i = 0
    while i < len(walls):
        a, j = walls[i], i + 1
        while j < len(walls):
            b = walls[j]
            offset = np.array([b.start, b.end]) - a.start
            along = np.sort(offset @ a.direction)
            gap = max(along[0] - a.length, -along[1])
            if (
                abs(a.thickness - b.thickness) < 0.03
                and np.abs(offset @ a.normal).max() < 0.04
                and gap < 0.7
            ):
                low, high = min(0.0, along[0]), max(a.length, along[1])
                total = a.length + b.length
                a = walls[i] = Wall(
                    a.start + low * a.direction,
                    a.start + high * a.direction,
                    (a.thickness * a.length + b.thickness * b.length) / total,
                    a.two_sided if a.length >= b.length else b.two_sided,
                )
                del walls[j]
                j = i + 1
            else:
                j += 1
        i += 1
    return walls


def drop_overlaps(walls):
    """Remove short pieces lying inside a longer wall.

    Door leaves, reveals and pinboards sit just off the wall face and would
    otherwise become a second wall on top of the first.
    """
    kept = []
    for wall in sorted(walls, key=lambda w: -w.length * (1.3 if w.two_sided else 1)):
        if not any(
            covers(other, wall, 0.45 * (wall.thickness + other.thickness)) for other in kept
        ):
            kept.append(wall)
    return kept


def covers(other, wall, reach):
    """True if `wall` runs along `other`, within reach, for most of its length."""
    offset = np.array([wall.start, wall.end]) - other.start
    along = np.sort(offset @ other.direction)
    shared = min(along[1], other.length) - max(along[0], 0.0)
    return (
        abs(wall.direction @ other.normal) < np.sin(np.radians(5))
        and shared > 0.7 * wall.length
        and abs((offset @ other.normal).mean()) < reach
    )


def drop_repeats(storeys, walls_of):
    """Remove walls found again in another storey that overlaps it in height.

    Split levels share walls. The longer copy stays, and reaches down to the lower
    floor, or a short wall fills in beneath it. A copy that runs on past the other keeps only the part that is new.
    """
    everything = [(s, w) for s, walls in zip(storeys, walls_of) for w in walls]
    everything.sort(key=lambda item: -item[1].length * (1.3 if item[1].two_sided else 1))
    kept = []
    for storey, wall in everything:
        for other_storey, other in kept:
            if other_storey is storey or not _share_height(storey, other_storey):
                continue
            if covers(other, wall, 0.15):
                if wall.length > 0.6 * other.length:
                    base = min(b for b in (wall.base, storey.elevation) if b is not None)
                    if other.base is None:
                        other.base = other_storey.elevation
                    other.base = min(other.base, base)
                elif other_storey.elevation - storey.elevation > 0.15:
                    # Fill in below the longer wall, down to the lower floor.
                    kept.append((storey, replace(wall, top=other_storey.elevation)))
                wall = None
                break
            wall = _without(wall, other, 0.15)
            if wall is None:
                break
        if wall is not None:
            kept.append((storey, wall))
    return [[w for s, w in kept if s is storey] for storey in storeys]


def _share_height(a, b):
    shared = min(a.ceiling_z, b.ceiling_z) - max(a.floor.z, b.floor.z)
    return shared > 0.5 * min(a.ceiling_z - a.floor.z, b.ceiling_z - b.floor.z)


def _without(wall, other, reach):
    """Cut off the end of `wall` that runs along `other`. None if little is left."""
    offset = np.array([other.start, other.end]) - wall.start
    if (
        abs(wall.direction @ other.normal) > np.sin(np.radians(5))
        or np.abs(offset @ wall.normal).min() > reach
    ):
        return wall
    low, high = np.sort(offset @ wall.direction)
    if high < 0.3 or low > wall.length - 0.3:
        return wall
    before, after = low, wall.length - high
    if max(before, after) < 0.5:
        return None
    if before > after:
        return replace(wall, end=wall.start + low * wall.direction)
    return replace(wall, start=wall.start + high * wall.direction)


def main_axis(walls):
    """Direction shared by most of the wall length, modulo 90 degrees."""
    if not walls:
        return 0.0
    angle = np.array([np.arctan2(*w.direction[::-1]) for w in walls])
    length = np.array([w.length for w in walls])
    trial = np.radians(np.arange(0, 90, 0.5))
    apart = angle_between(2 * angle[None, :], 2 * trial[:, None]) / 2
    best = trial[(length * np.exp(-((apart / np.radians(1)) ** 2))).sum(axis=1).argmax()]
    off = (angle - best + np.pi / 4) % (np.pi / 2) - np.pi / 4
    near = np.abs(off) < np.radians(2)
    if not near.any():
        return float(best)
    return float(best + np.average(off[near], weights=length[near] ** 2))


def align(walls, axis):
    """Turn walls onto the building axes when that moves their ends 20 mm or less."""
    for wall in walls:
        angle = np.arctan2(*wall.direction[::-1])
        turn = -((angle - axis + np.pi / 4) % (np.pi / 2) - np.pi / 4)
        if abs(turn) < np.radians(3) and abs(turn) * wall.length / 2 <= 0.02:
            middle, half = (wall.start + wall.end) / 2, wall.length / 2
            d = np.array([np.cos(angle + turn), np.sin(angle + turn)])
            wall.start, wall.end = middle - half * d, middle + half * d


def close_corners(walls):
    """Move wall ends onto the centre line of the wall they meet."""
    moves = []
    for wall in walls:
        for end in ("start", "end"):
            tip = getattr(wall, end)
            outward = wall.direction if end == "end" else -wall.direction
            best = None
            for other in walls:
                if other is wall:
                    continue
                cross = outward[0] * other.direction[1] - outward[1] * other.direction[0]
                if abs(cross) < np.sin(np.radians(20)):
                    continue
                to = other.start - tip
                t = (to[0] * other.direction[1] - to[1] * other.direction[0]) / cross
                u = (to[0] * outward[1] - to[1] * outward[0]) / cross
                reach = 0.15 + other.thickness / 2 / abs(cross)
                slack = 0.15 + wall.thickness / 2 / abs(cross)
                if abs(t) <= reach and -slack <= u <= other.length + slack:
                    if wall.length + t > 0.2 and (best is None or abs(t) < abs(best)):
                        best = t
            if best is not None:
                moves.append((wall, end, tip + best * outward))
    for wall, end, point in moves:
        setattr(wall, end, point)


def score(walls, evidence):
    """Fill in coverage (share of the length with points) and confidence, 0 to 1."""
    tall = evidence.grid.mask(evidence.centre)
    cell = evidence.grid.cell
    for wall in walls:
        t = np.arange(cell, wall.length, cell)
        best = np.zeros(len(t), bool)
        for side in (-0.5, 0.5):
            for shift in (-1, 0, 1):
                line = (
                    wall.start
                    + t[:, None] * wall.direction
                    + (side * wall.thickness + shift * cell) * wall.normal
                )
                best |= evidence.grid.sample(tall, line)
        wall.coverage = float(best.mean()) if len(t) else 0.0
        certainty = 1.0 if wall.two_sided else 0.7
        size = min(1.0, 0.6 + 0.2 * wall.length)
        wall.confidence = round(certainty * size * min(1.0, 0.3 + 0.9 * wall.coverage), 2)


def find_walls(points, storey, floor_grid, settings, roofs=()):
    evidence = Evidence(points, storey, floor_grid, settings, roofs)
    if evidence.empty:
        return []
    faces = find_faces(evidence, storey, floor_grid, settings)
    walls = merge_walls(pair_faces(faces, storey, floor_grid, settings))
    align(walls, main_axis(walls))
    walls = drop_overlaps(merge_walls(walls))
    close_corners(walls)
    walls = [w for w in walls if w.length >= settings.min_wall_length]
    score(walls, evidence)
    return walls

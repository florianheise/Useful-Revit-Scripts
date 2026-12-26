"""Finds straight and curved walls between a floor and the ceiling above it.

1. Find flat upright patches and join them into straight wall faces.
2. Keep the parts of each face that are as tall as a wall in that place.
3. Pair opposite faces with an unscanned gap between them. That gap is the
   inside of a wall. A face with no partner becomes a one-sided wall.
4. Tidy up: join pieces, align to the building axes and close corners.

A curved wall is found first, by the circle that its patches lie on. The scan is then
unrolled along that circle, which makes the wall straight, and the steps above do the rest.
"""

from dataclasses import dataclass, field, replace

import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .curves import FULLEST, Arc, Straight, arc_through, fit_circle
from .geometry import Grid, angle_between, thin
from .roofs import _normals


PATCH_CELL = 0.05  # spacing of the points used to find flat patches
COLUMN = 0.05  # width of the strips in which the height of a face is measured
SHEET_THICKNESS = 0.10  # assumed where both sides are open but only one face was found
CURVED = 0.8  # least length of a curved face
MIN_SWEEP = np.radians(15)
UNROLLED = 0.8  # width of the strip on each side of an arc in which its wall is looked for
SHEET_LENGTH = 1.5  # shorter ones must meet a longer face, or are doors and cupboards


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
    openings: list = field(default_factory=list)
    surveyed: bool = False  # comes from a survey drawing, not from the scan

    arc: Arc | None = None  # the centre line of a curved wall, from start to end

    @property
    def is_sheet(self):
        return not self.two_sided and self.thickness == SHEET_THICKNESS

    @property
    def line(self):
        return self.arc or Straight(self.start, self.end)

    @property
    def length(self):
        return self.line.length

    @property
    def direction(self):
        """Of the line between its ends."""
        return Straight(self.start, self.end).direction

    @property
    def normal(self):
        return Straight(self.start, self.end).normal

    def at(self, along, across=0.0):
        """Plan positions at distances along the wall from its start, and across it to its left."""
        return self.line.at(along, across)

    def local(self, xy):
        """(along, across) of plan positions."""
        return self.line.local(xy)

    def heading(self, along):
        """Direction of the wall, in radians, at distances along it."""
        return self.line.heading(along)

    def part(self, low, high):
        """The same wall between two distances from its start, which may lie past its ends."""
        if self.arc:
            arc = self.arc.part(low, high)
            return replace(self, start=arc.start, end=arc.end, arc=arc)
        return replace(self, start=self.at(low), end=self.at(high))

    def turned(self, turn):
        return replace(
            self, start=turn @ self.start, end=turn @ self.end, arc=self.arc and self.arc.turned(turn)
        )

    def pieces(self):
        """The wall itself, or short straight walls along a curved one."""
        if not self.arc:
            return [self]
        corners = self.arc.points()
        return [replace(self, start=a, end=b, arc=None) for a, b in zip(corners, corners[1:])]


def wall_arcs(walls, sides=(-0.5, 0.5)):
    """Arcs along the faces of the curved walls, or at other shares of their thickness."""
    arcs = [w.arc.beside(side * w.thickness) for w in walls if w.arc for side in sides]
    return [arc for arc in arcs if arc]


def straight_pieces(walls):
    return [piece for wall in walls for piece in wall.pieces()]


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
    """The points a storey's walls are looked for in, and where faces were confirmed."""

    def __init__(self, points, storey, rooms, settings, roofs=()):
        low, high = storey.floor.z + 0.10, storey.ceiling_z - 0.10
        band = points[(points[:, 2] > low) & (points[:, 2] < high)]
        band = band[rooms.grid.sample(rooms.search, band[:, :2])]
        # The height to reach varies with the ceiling, and under a pitched roof.
        top, lower = [rooms.grid.sample(t, band[:, :2]) - 0.10 for t in rooms.wall_top]
        # Under a flat ceiling, a lower roof is a verandah alongside.
        for roof in () if storey.ceiling_found else roofs:
            limit = roof.underside(band) - 0.15
            # A roof lower than this belongs to the storey below.
            under = (limit > low + 0.4) & (limit < top)
            under[under] = roof.covers(band[under, :2])
            top[under] = limit[under]
        keep = band[:, 2] < top
        self._set(band[keep], low, [top[keep], np.minimum(top, lower)[keep]], settings)

    def taken(self, near, xy, settings):
        """The evidence of some of the points, moved to other places on plan."""
        new = object.__new__(Evidence)
        points = np.column_stack([xy, self.points[near, 2]])
        new._set(points, self.low, [top[near] for top in self.tops], settings)
        return new

    def _set(self, points, low, tops, settings):
        self.points, self.low, self.tops = points, low, tops
        self.empty = len(self.points) == 0
        if self.empty:
            return
        xy = self.points[:, :2]
        self.grid = Grid(xy.min(axis=0), xy.max(axis=0), settings.spacing, 0.2)
        self.any_mask = self.grid.mask(xy)
        self.tall = np.zeros(self.grid.shape, bool)
        self.tree = cKDTree(xy)
        self.reach = max(0.02, 0.6 * settings.spacing)

    def runs(self, face, settings):
        """The parts of a face that are as tall as a wall."""
        half, middle = face.length / 2 + 0.3, (face.low + face.high) / 2
        # Query along the line, so that a long face does not fetch the whole room.
        steps = np.arange(-half, half + 0.1, 0.1)[:, None]
        near = self.tree.query_ball_point(face.at(middle) + steps * face.direction, 0.08)
        near = np.unique(np.concatenate([np.asarray(n, int) for n in near]))
        if len(near) < 10:
            return []
        points = self.points[near]
        offset = points[:, :2] - face.origin
        on = np.abs(offset @ face.normal) < self.reach
        points, along = points[on], (offset @ face.direction)[on]
        if len(points) < 10:
            return []

        first = np.floor(along.min() / COLUMN) * COLUMN
        column = ((along - first) / COLUMN).astype(int)
        good = np.zeros(column.max() + 1, bool)
        for top in self.tops:
            good |= self._tall(points[:, 2], top[near][on], column, len(good), settings)

        t = first + (np.arange(len(good)) + 0.5) * COLUMN
        # Skip noise of one column and bridge it, before measuring the runs.
        good = ndimage.binary_opening(ndimage.binary_closing(np.pad(good, 3), iterations=2), np.ones(3))[3:-3]
        parts, count = ndimage.label(good)
        found = []
        for k in range(1, count + 1):
            inside = t[parts == k]
            low, high = inside[0] - COLUMN / 2, inside[-1] + COLUMN / 2
            here = along[(along >= low) & (along <= high)]
            found.append(Face(face.origin, face.direction, float(here.min()), float(here.max())))
            line = np.arange(low, high, self.grid.cell / 2)[:, None]
            ij = self.grid.index(face.origin + line * face.direction)
            self.tall[ij[:, 0], ij[:, 1]] = True
        return found

    def _tall(self, z, top, column, count, settings):
        """Which columns of a face are filled up to the given ceiling."""
        below = z < top
        if not below.any():
            return np.zeros(count, bool)
        z, top, column = z[below], top[below], column[below]
        share = (z - self.low) / np.maximum(top - self.low, 0.1)
        layers = max(5, int((np.median(top) - self.low) / max(0.10, 2.5 * settings.spacing)))
        occupied = np.zeros((count, layers), bool)
        occupied[column, np.clip((share * layers).astype(int), 0, layers - 1)] = True
        # Judge each column with its neighbours, to even out noise and sparse parts.
        joined = ndimage.binary_dilation(occupied, np.ones((3, 1)))
        # The upper half counts on its own because furniture hides the lower half.
        cover = np.maximum(joined.mean(axis=1), joined[:, layers // 2 :].mean(axis=1))
        # Walls reach the ceiling. Wardrobes and shelves usually do not.
        reaches_top = joined[:, -max(1, layers // 5) :].any(axis=1)
        return (cover >= settings.min_vertical_coverage) & reaches_top & occupied.any(axis=1)


def upright_patches(evidence, settings):
    """(points, their normals, [numbers of the points of each patch]) for smooth upright patches."""
    cell = max(PATCH_CELL, settings.spacing)
    pts = thin(evidence.points, cell)
    n = len(pts)
    pairs = cKDTree(pts).query_pairs(2.6 * cell, output_type="ndarray")
    step = pts[pairs[:, 1]] - pts[pairs[:, 0]]
    # Leave the other face of a thin wall out of the direction.
    normal, rough, count = _normals(pts, pairs[(step**2).sum(axis=1) < (1.6 * cell) ** 2])
    on_plane = np.maximum(
        np.abs((step * normal[pairs[:, 0]]).sum(axis=1)),
        np.abs((step * normal[pairs[:, 1]]).sum(axis=1)),
    ) < 0.5 * cell
    normal, rough, count = _normals(pts, pairs[on_plane])
    upright = (np.abs(normal[:, 2]) < 0.25) & (rough < 0.25 * cell) & (count >= 6)

    a, b = pairs[:, 0], pairs[:, 1]
    good = (
        upright[a]
        & upright[b]
        & (np.abs((normal[a] * normal[b]).sum(axis=1)) > np.cos(np.radians(12)))
        & (np.abs((step * normal[a]).sum(axis=1)) < 0.35 * cell)
        & (np.abs((step * normal[b]).sum(axis=1)) < 0.35 * cell)
    )
    graph = coo_matrix((np.ones(good.sum()), (a[good], b[good])), shape=(n, n))
    _, label = connected_components(graph, directed=False)

    order = np.argsort(label, kind="stable")
    patches = np.split(order, np.flatnonzero(np.diff(label[order])) + 1)
    return pts, normal, [members for members in patches if len(members) >= 12]


def find_faces(evidence, rooms, settings, patches=None):
    """Straight wall faces, from patches of points that lie on vertical planes."""
    cell = max(PATCH_CELL, settings.spacing)
    pts, _, patches = patches or upright_patches(evidence, settings)
    faces = []
    for members in patches:
        faces += _fit(pts[members, :2], np.ones(len(members)), 0.7 * cell)
    faces = [f for f in faces if f.length >= 0.15]
    faces = _merge_faces(faces, evidence, settings, small=0.4)
    # Now test the height, on every point near the line and not only on the patches.
    faces = [part for face in faces for part in evidence.runs(face, settings)]
    faces = _merge_faces(faces, evidence, settings)
    faces = [f for f in faces if f.length >= 0.2]
    for face in faces:
        face.room_side = _room_side(face, rooms)
    return faces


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


def _merge_faces(faces, evidence, settings, small=None):
    """Join faces on the same line, across openings but not across open space."""
    faces = sorted(faces, key=lambda f: -f.length)
    changed = True
    while changed:
        changed = False
        for i, face in enumerate(faces):
            j = i + 1
            while j < len(faces):
                other = faces[j]
                joined = _join(face, other, evidence, settings, small)
                if joined is None:
                    j += 1
                    continue
                faces[i] = face = joined
                del faces[j]
                changed = True
                j = i + 1
    return faces


def _join(face, other, evidence, settings, largest_gap=None):
    ends = np.array([other.at(other.low), other.at(other.high)])
    offset = ends - face.origin
    across = offset @ face.normal
    if np.abs(across).max() > max(0.02, 0.8 * settings.spacing):
        return None
    if angle_between(face.angle, other.angle) > np.radians(3 if other.length > 1 else 8):
        return None
    along = np.sort(offset @ face.direction)
    gap = max(along[0] - face.high, face.low - along[1])
    if gap > (largest_gap or settings.max_opening_width):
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


def _room_side(face, rooms):
    """The side the face was scanned from. Behind it, inside the wall, there are no points."""
    t = np.arange(face.low, face.high + 0.05, 0.05)
    line = face.origin + t[:, None] * face.direction
    seen = [
        np.mean(
            [
                rooms.grid.sample(rooms.filled, line + side * d * face.normal).mean()
                for d in (0.10, 0.15, 0.20)
            ]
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


def pair_faces(faces, rooms, settings):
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
        # What counts then is that there is nothing between the faces.
        if inward_a or inward_b:
            if thickness > 0.35:
                continue
            t = np.arange(low, high, 0.05)[:, None]
            between = a.origin + t * a.direction + gap / 2 * a.normal
            if rooms.grid.sample(rooms.filled, between).mean() > 0.4:
                continue
        shift = float((b.origin - a.origin) @ a.direction)
        sense = float(np.sign(a.direction @ b.direction))

        def to_b(t0, t1):
            return tuple(sorted(((t0 - shift) * sense, (t1 - shift) * sense)))

        for t0, t1 in _intersect(free[i], low, high):
            for u0, u1 in _intersect(free[j], *to_b(t0, t1)):
                s0, s1 = sorted((u0 * sense + shift, u1 * sense + shift))
                # A short thick piece is a pier, not worth breaking up a long face for.
                if s1 - s0 < (0.2 if thickness < 0.25 else settings.min_wall_length):
                    continue
                t = np.arange(s0, s1, 0.05)
                centre = a.origin + t[:, None] * a.direction + gap / 2 * a.normal
                # A roof over the wall is no sign of open space, unless something lies below it.
                open_space = rooms.grid.sample(rooms.open & rooms.filled, centre)
                if thickness > 0.15 and open_space.mean() > 0.3:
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
            if high - low < settings.min_wall_length:
                continue
            if face.room_side == 0:
                # Points close by on both sides: a thin partition or sheet wall.
                if high - low >= SHEET_LENGTH or (
                    high - low >= 0.8 and _touches(face, low, high, faces)
                ):
                    walls.append(Wall(face.at(low), face.at(high), SHEET_THICKNESS, False))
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


def _touches(face, low, high, faces):
    """True if either end of this part of a face meets a face in another direction."""
    for tip in (face.at(low), face.at(high)):
        for other in faces:
            if angle_between(face.angle, other.angle) < np.radians(30):
                continue
            offset = tip - other.origin
            along = offset @ other.direction
            if (
                other.length > high - low
                and abs(offset @ other.normal) < 0.25
                and other.low - 0.25 < along < other.high + 0.25
            ):
                return True
    return False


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


def find_curved(evidence, rooms, settings, patches):
    """Curved walls, and the patches without the points that lie on them."""
    pts, normal, members_of = patches
    cell = max(PATCH_CELL, settings.spacing)
    arcs = []
    for members in members_of:
        arcs += _arcs_of(pts[members, :2], normal[members, :2], cell)
    walls = []
    for arc in sorted(arcs, key=lambda a: -a.length):
        spots = arc.at(np.linspace(0, arc.length, 21))
        if any(_beside(wall, spots, wall.thickness / 2 + 0.06).mean() > 0.6 for wall in walls):
            continue
        walls += _unrolled_walls(arc, evidence, rooms, settings)
    if not walls:
        return [], patches
    free = np.ones(len(pts), bool)
    for wall in walls:
        free &= ~_beside(wall, pts[:, :2], wall.thickness / 2 + 0.05)
    left = [members[free[members]] for members in members_of]
    return walls, (pts, normal, [members for members in left if len(members) >= 12])


def _beside(wall, xy, reach, past=0.0):
    along, across = wall.local(xy)
    return (np.abs(across) < reach) & (along > -past) & (along < wall.length + past)


def _arcs_of(xy, normal, cell):
    """Arcs that much of a smooth patch lies on, where a straight line or two do not do."""
    rng = np.random.default_rng(0)
    close = 0.5 * cell
    normal = normal / np.maximum(np.hypot(*normal.T), 1e-9)[:, None]
    found = []
    for _ in range(4):
        if len(xy) < 40 or np.ptp(xy, axis=0).max() < 0.5 or _on_line(xy, close):
            break
        # Try circles through three points, on a part of the points if there are many.
        few = rng.permutation(len(xy))[:1200]
        p, n = xy[few], normal[few]
        picks = p[rng.integers(0, len(p), (200, 3))]
        u, v = picks[:, 1] - picks[:, 0], picks[:, 2] - picks[:, 0]
        cross = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        fair = np.abs(cross) > 0.02
        if not fair.any():
            break
        u, v, cross, picks = u[fair], v[fair], cross[fair], picks[fair]
        a, b = (u**2).sum(axis=1), (v**2).sum(axis=1)
        off = np.column_stack([v[:, 1] * a - u[:, 1] * b, u[:, 0] * b - v[:, 0] * a]) / (2 * cross[:, None])
        centre, radius = picks[:, 0] + off, np.hypot(*off.T)
        fair = (radius > 0.4) & (radius < 60)
        if not fair.any():
            break
        centre, radius = centre[fair], radius[fair]
        away = p[None] - centre[:, None]
        far = np.hypot(away[..., 0], away[..., 1])
        # The faces of a curved wall point at its centre.
        facing = np.abs((away * n[None]).sum(axis=2)) > np.cos(np.radians(9)) * far
        votes = ((np.abs(far - radius[:, None]) < close) & facing).sum(axis=1)
        k = int(votes.argmax())
        circle, on = (centre[k], radius[k]), None
        for _ in range(3):
            away = xy - circle[0]
            far = np.hypot(*away.T)
            on = np.abs(far - circle[1]) < close
            on &= np.abs((away * normal).sum(axis=1)) > np.cos(np.radians(9)) * far
            on = _longest_run(xy, on, circle, 0.35)
            better = fit_circle(xy[on]) if on.sum() >= 30 else None
            if better is None:
                break
            circle = better
        if on is None or on.sum() < 30 or not 0.4 <= circle[1] <= 60:
            break
        angle = np.arctan2(*(xy[on] - circle[0]).T[::-1])
        middle = np.angle(np.exp(1j * angle).sum())
        order = np.argsort((angle - middle + np.pi) % (2 * np.pi))
        arc = arc_through(xy[on][order], circle)
        if arc is None or arc.length < CURVED or arc.sweep < MIN_SWEEP or _on_line(xy[on], close):
            break
        # A corner that the scan rounds off is two lines rather than an arc.
        cut = np.array_split(xy[on][order], 2)
        rough = np.abs(np.hypot(*(xy[on] - circle[0]).T) - circle[1]).mean()
        if np.mean([_off_line(part) for part in cut]) < 1.3 * rough + 0.002:
            break
        found.append(arc)
        xy, normal = xy[~on], normal[~on]
    return found


def _off_line(xy):
    """Mean distance of points from the line that fits them best."""
    off = xy - xy.mean(axis=0)
    _, vectors = np.linalg.eigh(off.T @ off)
    return float(np.abs(off @ vectors[:, 0]).mean())


def _on_line(xy, close):
    off = xy - xy.mean(axis=0)
    _, vectors = np.linalg.eigh(off.T @ off)
    return np.percentile(np.abs(off @ vectors[:, 0]), 95) < close


def _longest_run(xy, on, circle, gap):
    """Of the points on a circle, those in the longest stretch without a gap."""
    places = np.flatnonzero(on)
    if len(places) < 3:
        return on
    angle = np.arctan2(*(xy[places] - circle[0]).T[::-1])
    order = np.argsort(angle)
    step = np.diff(angle[order], append=angle[order[0]] + 2 * np.pi) * circle[1]
    breaks = np.flatnonzero(step > gap)
    result = np.zeros(len(xy), bool)
    if len(breaks) < 1:
        result[places] = True
        return result
    order = np.roll(order, -(breaks[0] + 1))
    ends = np.concatenate([[0], np.sort((breaks - breaks[0] - 1) % len(order)) + 1])
    best = max(zip(ends, ends[1:]), key=lambda e: e[1] - e[0])
    result[places[order[best[0] : best[1]]]] = True
    return result


class _Unrolled:
    """Stands in for the grid of the rooms, for positions along and across an arc."""

    def __init__(self, arc, rooms):
        self.arc, self.whole = arc, rooms.grid
        self.grid, self.filled, self.open = self, rooms.filled, rooms.open

    def sample(self, raster, xy):
        return self.whole.sample(raster, self.arc.at(xy[:, 0], xy[:, 1]))


def _unrolled_walls(arc, evidence, rooms, settings):
    """The walls along an arc that lies on one of their faces, both faces and past its ends."""
    along, across = arc.local(evidence.points[:, :2])
    if arc.radius < UNROLLED + 0.1:
        near = np.abs(across) < arc.radius - 0.1
    else:
        near = np.abs(across) < UNROLLED
    flat = evidence.taken(near, np.column_stack([along[near], across[near]]), settings)
    if flat.empty:
        return []
    shape = _Unrolled(arc, rooms)
    faces = [f for f in find_faces(flat, shape, settings) if abs(f.direction[1]) < 0.05]
    walls = [
        w
        for w in merge_walls(pair_faces(faces, shape, settings))
        if min(abs(abs(w.start[1] + w.end[1]) / 2 - w.thickness / 2), 9) < 0.06 and w.length >= CURVED
    ]
    kept = []
    # A second skin close behind is no other wall.
    for w in sorted(walls, key=lambda w: (not w.two_sided, -w.length)):
        low, high = sorted((w.start[0], w.end[0]))
        if any(min(high, b) - max(low, a) > 0.3 * (high - low) for a, b, _ in kept):
            continue
        kept.append((low, high, w))
    found = []
    for low, high, w in kept:
        across = (w.start[1] + w.end[1]) / 2
        if arc.radius - arc.left * across < 0.3 or (high - low) / arc.radius < MIN_SWEEP:
            continue
        count = int(np.ceil((high - low) / arc.radius / FULLEST))
        for k in range(count):
            piece = arc.part(low + (high - low) * k / count, low + (high - low) * (k + 1) / count, across)
            found.append(Wall(piece.start, piece.end, w.thickness, w.two_sided, arc=piece))
    return found


def drop_overlaps(walls):
    """Remove short pieces lying inside a longer wall.

    Door leaves, reveals and pinboards sit just off the wall face and would
    otherwise become a second wall on top of the first.
    """
    kept = []

    order = sorted(walls, key=lambda w: (w.is_sheet, -w.length * (1.3 if w.two_sided else 1)))
    for wall in order:
        # A thin sheet just in front of a wall is a curtain, cupboard door or cladding.
        sheet = wall.is_sheet
        if not any(
            covers(other, wall, max(0.45 * (wall.thickness + other.thickness), 0.45 * sheet))
            for other in kept
        ):
            kept.append(wall)
    return kept


def covers(other, wall, reach):
    """True if `wall` runs along `other`, within reach, for most of its length."""
    if wall.arc or other.arc:
        spots = wall.at(np.linspace(0, wall.length, 21))
        return bool(_beside(other, spots, reach, 0.05).mean() > 0.7)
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
    if wall.arc or other.arc:
        return wall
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
    """Direction shared by most of the length of the straight walls, modulo 90 degrees."""
    walls = [w for w in walls if not w.arc]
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


def join_curved(curved, walls):
    """Let curved walls and the straight walls they meet, or run on into, end in one point."""
    for wall in curved:
        for tip in ("start", "end"):
            arc, best = wall.arc, None
            reach = 0.35 + wall.thickness
            for other in walls:
                # Where the circle meets the line of the other wall.
                off = arc.centre - other.start
                foot, gap = off @ other.direction, off @ other.normal
                half = np.sqrt(max(arc.radius**2 - gap**2, 0))
                if abs(gap) > arc.radius + 0.05:
                    continue
                for t in (foot - half, foot + half):
                    point = other.start + t * other.direction
                    along = float(arc.local(point)[0])
                    away = -along if tip == "start" else along - arc.length
                    past = max(-t, t - other.length)
                    # A smooth transition can be found some way along either wall.
                    smooth = half < 0.35 * arc.radius
                    if abs(away) < reach * (2 if smooth else 1) and past < reach * (2 if smooth else 1):
                        if smooth:
                            t = float(np.clip(foot, foot - half, foot + half))
                            point = other.start + t * other.direction
                        if best is None or abs(away) < best[0]:
                            best = abs(away), point, other, t, smooth
            if best is None:
                continue
            _, point, other, t, smooth = best
            along = float(arc.local(point)[0])
            low, high = (along, arc.length) if tip == "start" else (0.0, along)
            if high - low < 0.3:
                continue
            # Through the point itself, which can be a few millimetres off the circle.
            middle = arc.at((low + high) / 2)
            try:
                wall.arc = Arc(point, middle, wall.end) if tip == "start" else Arc(wall.start, middle, point)
            except ValueError:
                continue
            setattr(wall, tip, point)
            # The other wall ends here as well, unless it runs on.
            if smooth or min(abs(t), abs(t - other.length)) < reach:
                if abs(t) < abs(t - other.length):
                    if other.length - t > 0.2:
                        other.start = point
                elif t > 0.2:
                    other.end = point
        for other in curved:
            # Halves of a tower share their ends already. Others that nearly touch are joined.
            if other is wall:
                continue
            for tip in ("start", "end"):
                for tap in ("start", "end"):
                    a, b = getattr(wall, tip), getattr(other, tap)
                    if 1e-6 < np.hypot(*(a - b)) < 0.25:
                        middle = other.arc.middle
                        setattr(other, tap, a.copy())
                        try:
                            other.arc = Arc(other.start, middle, other.end)
                        except ValueError:
                            setattr(other, tap, b)


def score(walls, evidence):
    """Fill in coverage (share of the length with points) and confidence, 0 to 1."""
    cell = evidence.grid.cell
    for wall in walls:
        t = np.arange(cell, wall.length, cell)
        best = np.zeros(len(t), bool)
        for side in (-0.5, 0.5):
            for shift in (-1, 0, 1):
                line = wall.at(t, side * wall.thickness + shift * cell)
                # The height of a curved wall was tested before it was unrolled.
                raster = evidence.any_mask if wall.arc else evidence.tall
                best |= evidence.grid.sample(raster, line)
        wall.coverage = float(best.mean()) if len(t) else 0.0
        certainty = 1.0 if wall.two_sided else 0.7
        size = min(1.0, 0.6 + 0.2 * wall.length)
        wall.confidence = round(certainty * size * min(1.0, 0.3 + 0.9 * wall.coverage), 2)


def find_walls(points, storey, rooms, settings, roofs=()):
    evidence = Evidence(points, storey, rooms, settings, roofs)
    if evidence.empty:
        return []
    curved, patches = find_curved(evidence, rooms, settings, upright_patches(evidence, settings))
    faces = find_faces(evidence, rooms, settings, patches)
    walls = merge_walls(pair_faces(faces, rooms, settings))
    align(walls, main_axis(walls))
    walls = merge_walls(walls)
    # Pieces of a straight wall that touch a curved one stay.
    walls = [w for w in walls if not any(covers(c, w, c.thickness / 2 + 0.08) for c in curved)]
    walls = drop_overlaps(walls)
    close_corners(walls)
    join_curved(curved, walls)
    walls += curved
    walls = [w for w in walls if w.length >= settings.min_wall_length]
    if rooms.fenced:
        # A wall of the building has something overhead on one side. A fence does not.
        walls = [w for w in walls if max(rooms.beside(w, rooms.covered)) > 0.4]
    score(walls, evidence)
    return walls

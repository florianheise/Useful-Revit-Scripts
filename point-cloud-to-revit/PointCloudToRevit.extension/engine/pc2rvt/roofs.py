"""Finds roof planes, flat or pitched.

A roof is a large plane with open space above it that is not a floor or a flat
ceiling. It may have been scanned from outside, from below, or both.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import ConvexHull, cKDTree

from .curves import traced_arcs
from .geometry import Grid, inside, polygon_area, thin, trace_loops
from .tidy import choose_lines, rough_sides, tidy, without_arcs


@dataclass
class Plane:
    """z = a x + b y + c, with the points that lie on it."""

    a: float
    b: float
    c: float
    points: np.ndarray = field(repr=False)
    gutter: float | None = None  # height of a gutter seen further down the slope, see framing.py

    @property
    def slope(self):
        """Rise over run."""
        return float(np.hypot(self.a, self.b))

    def z(self, xy):
        xy = np.asarray(xy)
        return self.a * xy[..., 0] + self.b * xy[..., 1] + self.c

    def distance(self, points):
        return (points[:, 2] - self.z(points)) / np.sqrt(1 + self.slope**2)


@dataclass
class Roof:
    plane: Plane
    outline: np.ndarray
    scanned_face: str  # "top" or "underside"
    thickness: float | None  # square to the slope; None unless both faces were scanned
    seen: float = 1.0  # share of it that was scanned; the rest follows from how roofs are built
    eaves: float | None = None  # height of the eaves of the whole roof that it is part of

    def covers(self, xy):
        """Which plan positions are under this roof, including the walls it sits on."""
        xy = np.asarray(xy, float)
        result = inside(self.outline, xy)
        if self.scanned_face == "underside":
            # Seen from the room, the roof stops at the inner face of the walls.
            for step in ((0.35, 0), (-0.35, 0), (0, 0.35), (0, -0.35)):
                result |= inside(self.outline, xy + step)
        return result

    def underside(self, xy, assumed=0.25):
        """Height of the lower face at each position."""
        z = self.plane.z(xy)
        if self.scanned_face == "underside":
            return z
        return z - (self.thickness or assumed) * np.sqrt(1 + self.plane.slope**2)


def _fit(points):
    """Least-squares plane, ignoring points far from it."""
    keep = points
    for _ in range(3):
        middle = keep.mean(axis=0)
        _, vectors = np.linalg.eigh((keep - middle).T @ (keep - middle))
        normal = vectors[:, 0] if vectors[2, 0] >= 0 else -vectors[:, 0]
        if normal[2] < 0.2:
            return None
        off = np.abs((points - middle) @ normal)
        keep = points[off < max(0.03, 2.5 * np.median(off))]
        if len(keep) < 10:
            return None
    a, b = -normal[0] / normal[2], -normal[1] / normal[2]
    return Plane(a, b, middle[2] - a * middle[0] - b * middle[1], points)


def _normals(pts, pairs):
    """Upward normal, roughness and neighbour count at each point."""
    n = len(pts)
    i = np.concatenate([pairs[:, 0], pairs[:, 1], np.arange(n)])
    j = np.concatenate([pairs[:, 1], pairs[:, 0], np.arange(n)])
    count = np.bincount(i, minlength=n)
    mean = np.stack([np.bincount(i, pts[j, k], n) for k in range(3)], axis=1) / count[:, None]
    d = pts[j] - mean[i]
    spread = np.empty((n, 3, 3))
    for p in range(3):
        for q in range(p, 3):
            spread[:, p, q] = spread[:, q, p] = np.bincount(i, d[:, p] * d[:, q], n) / count
    values, vectors = np.linalg.eigh(spread)
    normal = vectors[:, :, 0]
    normal = normal * np.where(normal[:, 2:] < 0, -1, 1)
    return normal, np.sqrt(np.maximum(values[:, 0], 0)), count


def find_planes(points, settings):
    """Large planes up to the steepest roof slope."""
    # A coarse copy is enough here, and evens out tiles and corrugations.
    cell = settings.roof_cell
    pts = thin(points, cell)
    n = len(pts)
    pairs = cKDTree(pts).query_pairs(4 * cell, output_type="ndarray")
    step = pts[pairs[:, 1]] - pts[pairs[:, 0]]
    # Start very close by, so that the other face of the roof is not mixed in.
    # Then look further along that plane, which evens out tiles and noise.
    normal, _, _ = _normals(pts, pairs[(step**2).sum(axis=1) < (1.8 * cell) ** 2])
    on_plane = np.maximum(
        np.abs((step * normal[pairs[:, 0]]).sum(axis=1)),
        np.abs((step * normal[pairs[:, 1]]).sum(axis=1)),
    ) < 0.6 * cell
    pairs, step = pairs[on_plane], step[on_plane]
    normal, rough, count = _normals(pts, pairs)
    flat = (
        (count >= 8)
        & (rough < 0.3 * cell)
        & (normal[:, 2] > np.cos(np.radians(settings.max_roof_angle)))
    )

    a, b = pairs[:, 0], pairs[:, 1]
    good = (
        flat[a]
        & flat[b]
        & ((normal[a] * normal[b]).sum(axis=1) > np.cos(np.radians(6)))
        & (np.abs((step * normal[a]).sum(axis=1)) < 0.45 * cell)
        & (np.abs((step * normal[b]).sum(axis=1)) < 0.45 * cell)
    )
    graph = coo_matrix((np.ones(good.sum()), (a[good], b[good])), shape=(n, n))
    _, label = connected_components(graph, directed=False)

    planes = []
    order = np.argsort(label, kind="stable")
    smallest = 0.5 * settings.min_roof_area / cell**2
    for members in np.split(order, np.flatnonzero(np.diff(label[order])) + 1):
        if len(members) < smallest:
            continue
        planes += _split(pts[members], normal[members], smallest)
    return _merge(planes)


def _split(points, normals, smallest):
    """Separate the planes in a linked group, largest first.

    Planes can link up around a hip, where the slope changes gradually.
    """
    rng = np.random.default_rng(0)
    planes = []
    while len(points) >= smallest:
        best = None
        for k in rng.choice(len(points), min(60, len(points)), replace=False):
            near = (np.abs((points - points[k]) @ normals[k]) < 0.06) & (
                normals @ normals[k] > np.cos(np.radians(10))
            )
            if best is None or near.sum() > best.sum():
                best = near
        plane = _fit(points[best]) if best.sum() >= smallest else None
        if plane is None:
            break
        own = np.abs(plane.distance(points)) < 0.06
        upward = np.array([-plane.a, -plane.b, 1]) / np.sqrt(1 + plane.slope**2)
        own &= normals @ upward > np.cos(np.radians(12))
        if own.sum() < smallest:
            break
        plane.points = points[own]
        planes.append(plane)
        points, normals = points[~own], normals[~own]
    return planes


def _merge(planes):
    """Join parts of one plane that a dormer, chimney or beam has split."""
    planes = sorted(planes, key=lambda p: -len(p.points))
    i = 0
    while i < len(planes):
        j = i + 1
        while j < len(planes):
            a, b = planes[i], planes[j]
            if (
                np.hypot(a.a - b.a, a.b - b.b) < 0.05
                and np.abs(a.distance(b.points)).mean() < 0.06
                and _gap(a, b) < 1.5
            ):
                joined = _fit(np.vstack([a.points, b.points]))
                if joined:
                    planes[i] = joined
                    del planes[j]
                    j = i + 1
                    continue
            j += 1
        i += 1
    return planes


def _gap(a, b):
    return cKDTree(a.points[:, :2]).query(b.points[:, :2])[0].min()


def _is_level(plane):
    return plane.slope < np.tan(np.radians(1.5))


class _Surroundings:
    """Highest and lowest scanned point over each plan cell."""

    def __init__(self, points, cell):
        self.grid = Grid(points[:, :2].min(axis=0), points[:, :2].max(axis=0), cell, 2.0)
        ij = self.grid.index(points[:, :2])
        flat = ij[:, 0] * self.grid.shape[1] + ij[:, 1]
        self.high = np.full(self.grid.shape, -np.inf)
        self.low = np.full(self.grid.shape, np.inf)
        np.maximum.at(self.high.ravel(), flat, points[:, 2])
        np.minimum.at(self.low.ravel(), flat, points[:, 2])
        x, y = np.meshgrid(
            *(self.grid.origin[k] + (np.arange(self.grid.shape[k]) + 0.5) * cell for k in (0, 1)),
            indexing="ij",
        )
        self.centres = np.stack([x, y], axis=-1)

    def cells(self, plane):
        return ndimage.binary_closing(self.grid.mask(plane.points[:, :2]), iterations=2)

    def open_above(self, plane, cells):
        return (self.high[cells] < plane.z(self.centres[cells]) + 0.35).mean() > 0.65

    def stands_clear(self, plane, cells):
        """True if something well below is seen under or beside it, unlike ground."""
        around = ndimage.binary_dilation(cells, iterations=int(1.2 / self.grid.cell))
        lower = self.low[around] < plane.z(self.centres[around]) - 1.5
        beside = around & ~cells
        lower_beside = self.low[beside] < plane.z(self.centres[beside]) - 1.5
        return lower.mean() > 0.25 or lower_beside.mean() > 0.25


def find_roofs(points, storeys, floor_grid, settings, planes=None, axis=None):
    """axis is the direction of the walls, once it is known."""
    planes = find_planes(points, settings) if planes is None else planes
    around = _Surroundings(points, settings.roof_cell)

    # Two parallel planes a slab apart are the two faces of one roof.
    thickness = {}
    underside_of = set()
    for i, top in enumerate(planes):
        for j, under in enumerate(planes):
            if i == j or np.hypot(top.a - under.a, top.b - under.b) > 0.07:
                continue
            gap = float(np.median(top.distance(under.points)))
            if -settings.max_slab_thickness <= gap <= -settings.min_wall_thickness:
                shared = around.cells(top) & around.cells(under)
                if shared.sum() > 0.4 * around.cells(under).sum():
                    if i not in thickness or -gap < thickness[i]:
                        thickness[i] = -gap
                    underside_of.add(j)

    found = []
    for i, plane in enumerate(planes):
        cells = around.cells(plane)
        if i in underside_of and i not in thickness:
            continue
        if not around.open_above(plane, cells) or not around.stands_clear(plane, cells):
            continue
        if _is_level(plane) and _is_floor(plane, storeys):
            continue
        room = _room_beneath(plane, cells, around, storeys, floor_grid)
        if i in thickness or _ceiling_beneath(plane, cells, around, storeys, points):
            face = "top"
        elif room:
            # A flat ceiling with nothing scanned above it says nothing about the roof.
            if plane.slope < np.tan(np.radians(3)):
                continue
            face = "underside"
        elif _open_beneath(plane, cells, around, storeys, floor_grid):
            face = "underside"  # such as a carport or verandah
        else:
            face = "top"
        found.append((plane, face, thickness.get(i)))

    roofs = []
    for plane, face, measured in found:
        meets = [o for o, _, _ in found if o is not plane and _gap(plane, o) < 4 * settings.roof_cell]
        for outline in _outlines(points, plane, meets, settings, axis):
            roofs.append(Roof(plane, outline, face, measured))
    return roofs


def _is_floor(plane, storeys):
    z = plane.points[:, 2].mean()
    return any(abs(storey.floor.z - z) < 0.06 for storey in storeys)


def _room_beneath(plane, cells, around, storeys, floor_grid):
    """True if the plane is the first thing above a floor, so it was seen from below."""
    xy = around.centres[cells]
    z = plane.z(xy)
    seen = np.zeros(len(xy), bool)
    for storey in storeys:
        over_floor = floor_grid.sample(storey.seen, xy)
        # A flat ceiling in between hides the roof from the room.
        hidden = storey.ceiling_found & (storey.ceiling_z < z - 0.06)
        seen |= over_floor & (z > storey.floor.z + 0.5) & ~hidden
    return seen.mean() > 0.4


def _ceiling_beneath(plane, cells, around, storeys, points):
    """True if something level hides most of the plane from the floor, such as the ceiling of a garage."""
    if _is_level(plane):
        return False
    floors = [s.floor.z for s in storeys if s.floor.z < plane.points[:, 2].min() - 1.5]
    if not floors:
        return False
    here = around.grid.sample(cells, points[:, :2])
    spots = points[here]
    spots = spots[(spots[:, 2] > max(floors) + 1.9) & (spots[:, 2] < plane.z(spots) - 0.25)]
    if not len(spots):
        return False
    # Walls and shelves are at every height, a ceiling is at one.
    count, edges = np.histogram(spots[:, 2], np.arange(spots[:, 2].min(), spots[:, 2].max() + 0.1, 0.05))
    peak = edges[count.argmax()]
    level = np.abs(spots[:, 2] - peak - 0.025) < 0.06
    return around.grid.mask(spots[level, :2]).sum() > 0.4 * cells.sum()


def _open_beneath(plane, cells, around, storeys, floor_grid):
    """True if the ground was scanned below it, with no ceiling in between."""
    xy = around.centres[cells]
    clear = around.low[cells] < plane.z(xy) - 1.5
    for storey in storeys:
        if storey.ceiling_found:
            clear &= ~floor_grid.sample(storey.seen, xy)
    return clear.mean() > 0.5


def _outlines(points, plane, meets, settings, axis=None):
    """Outer edges of the plane. Rooflights and other holes are filled."""
    # Work square to the slope so that eaves come out level.
    angle = np.arctan2(plane.b, plane.a) if not _is_level(plane) else _main_direction(plane)
    if axis is not None:
        # A nearly flat roof is as square to the house as a floor, whichever way it drains.
        off = (angle - axis + np.pi / 4) % (np.pi / 2) - np.pi / 4
        if abs(off) < np.radians(4) or plane.slope < np.tan(np.radians(8)):
            angle = axis
    c, s = np.cos(angle), np.sin(angle)
    turn = np.array([[c, s], [-s, c]])

    low, high = plane.points.min(axis=0) - 0.3, plane.points.max(axis=0) + 0.3
    near = points[((points >= low) & (points <= high)).all(axis=1)]
    near = near[np.abs(plane.distance(near)) < 0.06, :2] @ turn.T
    grid = Grid(near.min(axis=0), near.max(axis=0), settings.floor_cell)
    close = max(3, int(np.ceil(settings.roof_cell / settings.floor_cell)))
    mask = ndimage.binary_closing(grid.mask(near), np.ones((3, 3)), iterations=close)
    mask = ndimage.binary_fill_holes(mask)
    mask = ndimage.binary_opening(mask, np.ones((3, 3)), iterations=close)
    # Eaves over a wall are left out of the plane's own points, but join up here.
    # Anything else that happens to cross the plane does not.
    parts, _ = ndimage.label(mask)
    own = np.bincount(grid.sample(parts, plane.points[:, :2] @ turn.T), minlength=parts.max() + 1)
    mask = np.isin(parts, np.flatnonzero(own[1:] > 20) + 1)

    # Ridges, hips and valleys are where neighbouring planes cross.
    lines = []
    for other in meets:
        da, db, dc = plane.a - other.a, plane.b - other.b, plane.c - other.c
        size = np.hypot(da, db)
        if size < 0.05:
            continue
        normal = turn @ np.array([da, db]) / size
        lines.append((np.arctan2(-normal[0], normal[1]) % np.pi, normal, -dc / size))

    regions, count = ndimage.label(mask)
    result = []
    for region in range(1, count + 1):
        part = regions == region
        if part.sum() * grid.cell**2 < settings.min_roof_area:
            continue
        loop = max(trace_loops(part), key=polygon_area) * grid.cell + grid.origin
        arcs = traced_arcs(loop, noise=0.03, shortest=1.8)
        lined = choose_lines(without_arcs(rough_sides(loop, 0.25), arcs, 0.3), 0.5, lines)
        # Gaps in the scan are likelier than a roof with a ragged edge.
        (areas,) = tidy(part.astype(int), grid, lined, 0.6, 0.6, settings.min_roof_area, arcs)
        result += [area[0] @ turn for area in areas]
    return result


def _main_direction(plane):
    """Direction of the longest straight side, for a flat roof."""
    xy = plane.points[:, :2]
    corners = xy[ConvexHull(xy).vertices]
    best, best_area = 0.0, np.inf
    for a, b in zip(corners, np.roll(corners, -1, axis=0)):
        angle = np.arctan2(*(b - a)[::-1])
        c, s = np.cos(angle), np.sin(angle)
        area = np.prod(np.ptp(corners @ np.array([[c, -s], [s, c]]), axis=0))
        if area < best_area:
            best, best_area = angle, area
    return best

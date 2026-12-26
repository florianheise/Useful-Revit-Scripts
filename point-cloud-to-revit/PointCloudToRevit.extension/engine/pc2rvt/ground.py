"""Finds the ground around a building and describes it as outlines with heights for toposolids.

Usage: python -m pc2rvt.ground <job folder>

job.json may hold "floors", the floors of the latest detection, see detect_ground.

ground.json  {"areas": [{"outline": [[x, y, z]...], "points": [[x, y, z]...], "area": m2,
             "scanned": share, "error": metres}], "notes": [text]}. The outline runs
             anticlockwise. The points lie inside it. All in model metres.
ground.html  a plan to check before creating anything

The scan is laid out in squares, with the lowest surface in each. Rooms are left out: they
have something flat overhead and walls around them. What is left falls apart at every step
into patches. Patches join the ground from the bottom up, unless they are small and stand on
it, such as a car or a bush, or are as high as a roof. Gaps are filled from their edges.
"""

import json
import os
import sys

import numpy as np
from scipy import ndimage, sparse
from scipy.interpolate import LinearNDInterpolator
from scipy.sparse.linalg import spsolve
from scipy.spatial import Delaunay, cKDTree

from .geometry import inside, is_simple, polygon_area, simplify_loop, trace_loops

CELL = 0.25
MOST_CELLS = 600000  # larger sites get larger squares
OVERHEAD = 1.9  # what is this far above the floor can be a ceiling
RAYS = 16
ENCLOSED = 0.6  # share of directions in which a room has a wall
FARTHEST_WALL = 15.0
SLOPE = 0.8  # steeper than this between neighbouring squares is a step
LARGE = 10.0  # m2 from which a raised patch is a terrace and not a thing standing on the ground
STANDS_ON = 0.15
HIGHEST_STEP = 2.0  # a higher patch is a roof
DEEPEST_STEP = 4.0
SMALLEST_AREA = 10.0  # m2 of ground worth a toposolid
BRIDGE = 1.5  # gaps up to twice this wide are closed at the outline
CLEARANCE = 0.3  # the ground stays this far below the floors of rooms
TOLERANCE = 0.03  # how far the surface may be from the measured heights
MOST_POINTS = 5000  # Revit slows down with more, and thins out toposolids above 10,000 to 50,000
AROUND = np.ones((3, 3), bool)


def _disk(radius):
    r = int(radius)
    x, y = np.mgrid[-r : r + 1, -r : r + 1]
    return x**2 + y**2 <= radius**2 + 0.5


def _closing(mask, radius):
    """Closes gaps. Padded, so that the edge of the raster does not eat into the mask."""
    r = int(radius) + 1
    return ndimage.binary_closing(np.pad(mask, r), _disk(radius))[r:-r, r:-r]


def _without_spurs(mask, radius):
    """Drops what is narrower than twice the radius, but keeps corners."""
    return mask & ndimage.binary_dilation(ndimage.binary_opening(mask, _disk(radius)), _disk(radius * 0.7))


def _large(mask, fewest):
    labels, count = ndimage.label(mask)
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    sizes[0] = 0
    return (sizes >= fewest)[labels]


class Columns:
    """The points sorted into squares on plan, from the bottom up in each."""

    def __init__(self, points):
        low, high = points[:, :2].min(axis=0), points[:, :2].max(axis=0)
        margin = 2 * CELL
        self.cell = max(CELL, float(np.sqrt(np.prod(high - low + 2 * margin) / MOST_CELLS)))
        self.origin = low - 2 * self.cell
        self.shape = tuple(np.ceil((high - self.origin) / self.cell).astype(int) + 2)
        ij = ((points[:, :2] - self.origin) / self.cell).astype(int)
        flat = ij[:, 0] * self.shape[1] + ij[:, 1]
        order = np.lexsort((points[:, 2], flat))
        self.flat, self.points = flat[order], points[order]
        self.z = self.points[:, 2]

    def raster(self, chosen, values=None):
        """The lowest value of the chosen points in each square, nan where there are none."""
        out = np.full(self.shape[0] * self.shape[1], np.nan)
        where = np.flatnonzero(chosen)
        cells, first = np.unique(self.flat[where], return_index=True)
        out[cells] = (self.z if values is None else values)[where[first]]
        return out.reshape(self.shape)

    def mean(self, chosen, values):
        size = self.shape[0] * self.shape[1]
        count = np.bincount(self.flat[chosen], minlength=size)
        total = np.bincount(self.flat[chosen], weights=values[chosen], minlength=size)
        with np.errstate(invalid="ignore", divide="ignore"):
            return (total / count).reshape(self.shape)

    def has(self, chosen):
        out = np.zeros(self.shape[0] * self.shape[1], bool)
        out[self.flat[chosen]] = True
        return out.reshape(self.shape)

    def at(self, raster):
        """The value of a raster in the square of each point."""
        return raster.ravel()[self.flat]

    def centres(self, mask):
        return (np.argwhere(mask) + 0.5) * self.cell + self.origin


def _low_side(z, size, share):
    """A low quantile of the squares around each one, leaving out empty ones."""
    known = np.isfinite(z)
    filled = np.where(known, z, np.inf)
    layers = []
    half = size // 2
    padded = np.pad(filled, half, constant_values=np.inf)
    for i in range(size):
        for j in range(size):
            layers.append(padded[i : i + z.shape[0], j : j + z.shape[1]])
    layers = np.sort(np.stack(layers), axis=0)
    count = np.isfinite(layers).sum(axis=0)
    pick = np.minimum((count * share).astype(int), np.maximum(count - 1, 0))
    return np.where(count >= 5, np.take_along_axis(layers, pick[None], axis=0)[0], -np.inf)


def lowest_surface(columns):
    """Height of the lowest surface in each square, without stray points below it."""
    z = columns.raster(np.ones(len(columns.z), bool))
    # Reflections off glass and water give points well below the surface.
    limit = _low_side(z, 5, 0.25) - 0.5
    z = columns.raster(columns.z >= columns.at(limit))
    near = (columns.z >= columns.at(z)) & (columns.z < columns.at(z) + 0.06)
    return columns.mean(near, columns.z)


def _smooth_overhead(ceiling, walls):
    """Squares under something flat or evenly sloping, which leaves out the crowns of trees."""
    ceiling = np.where(walls, np.nan, ceiling)
    bend = np.full((2,) + ceiling.shape, np.nan)
    bend[0, 1:-1] = ceiling[2:] + ceiling[:-2] - 2 * ceiling[1:-1]
    bend[1, :, 1:-1] = ceiling[:, 2:] + ceiling[:, :-2] - 2 * ceiling[:, 1:-1]
    with np.errstate(invalid="ignore"):
        even = (np.abs(bend) < 0.06).any(axis=0) & ~(np.abs(bend) > 0.12).any(axis=0)
    share, open_space = (ndimage.uniform_filter(m.astype(float), 5) for m in (even, ~walls))
    # In a small room most squares touch a wall, where the bend cannot be measured.
    return ~walls & np.isfinite(ceiling) & (share > 0.4 * open_space)


def _find_walls(columns, above):
    """Squares with a wall in them. It has points at sitting height and overhead, also beside windows.

    A car or a hedge lacks the second, and a beam or an eave the first.
    """

    def filled(low, high, step):
        return sum(
            columns.has((above > a) & (above <= a + step)).astype(int) for a in np.arange(low, high - 0.01, step)
        )

    overhead = (filled(OVERHEAD, OVERHEAD + 0.6, 0.1) >= 3) | (filled(1.7, OVERHEAD, 0.1) >= 2)
    return (filled(0.5, 1.75, 0.25) >= 2) & overhead


def find_rooms(columns, floor):
    """Squares inside buildings: under a roof or ceiling, with walls on most sides."""
    cell, above = columns.cell, columns.z - columns.at(floor)
    walls = _find_walls(columns, above)
    covered = _large(_smooth_overhead(columns.raster(above > OVERHEAD), walls), 1 / cell**2)
    covered = ndimage.binary_fill_holes(_closing(covered, 0.75 / cell))
    covered = _large(covered, 4 / cell**2)
    if not covered.any():
        return covered

    # Look around from every covered square until there is a wall or the cover ends.
    hits = np.zeros(columns.shape)
    places = np.argwhere(covered)
    for angle in np.arange(RAYS) * 2 * np.pi / RAYS:
        step = np.array([np.cos(angle), np.sin(angle)])
        active, seen = places, np.arange(len(places))
        found = np.zeros(len(places), bool)
        for k in range(1, int(FARTHEST_WALL / cell)):
            at = np.round(active + k * step).astype(int)
            within = ((at >= 0) & (at < columns.shape)).all(axis=1)
            active, seen, at = active[within], seen[within], at[within]
            wall = walls[at[:, 0], at[:, 1]]
            found[seen[wall]] = True
            going = ~wall & covered[at[:, 0], at[:, 1]]
            active, seen = active[going], seen[going]
            if not len(active):
                break
        hits[places[:, 0], places[:, 1]] += found
    rooms = covered & (ndimage.uniform_filter(hits, 3) >= ENCLOSED * RAYS)
    rooms = _without_spurs(_up_to_the_walls(rooms, walls, cell), 0.5 / cell)
    rooms = _large(rooms, 4 / cell**2)
    # Tall furniture stands in the way of the floor, and walls are part of the building as well.
    rooms |= _closing(rooms, 1.25 / cell) & (covered | walls)
    rooms |= walls & ndimage.binary_dilation(rooms, _disk(0.5 / cell))
    return ndimage.binary_fill_holes(_closing(rooms, 0.75 / cell))


def _up_to_the_walls(rooms, walls, cell):
    """Decides for whole rooms, as far as walls and doorways bound them."""
    space = ~walls
    cores = ndimage.label(space & (ndimage.distance_transform_edt(space) > 0.5 / cell))[0]
    for _ in range(int(np.ceil(1.0 / cell))):
        cores = np.where(space & (cores == 0), ndimage.maximum_filter(cores, footprint=_disk(1)), cores)
    inside_part = np.bincount(cores.ravel(), weights=rooms.ravel()) / np.maximum(np.bincount(cores.ravel()), 1)
    inside_part[0] = 0.5  # not next to a room
    share = inside_part[cores]
    return np.where(share > 0.6, space, rooms & (share > 0.2))


def rooms_of(floors, columns, lowest):
    """Squares under the floors that Detect found and Mark up corrected, without upper storeys."""
    rooms = np.zeros(columns.shape, bool)
    centres = columns.centres(np.ones(columns.shape, bool))
    for floor in floors:
        within = np.zeros(len(centres), bool)
        for loop in floor["outline"][:1]:
            within |= inside(np.array(loop, float)[:, :2], centres)
        within = within.reshape(columns.shape)
        seen = lowest[within & np.isfinite(lowest)]
        # Below an upper storey there is something lower than its floor.
        if len(seen) and np.median(seen) > floor["elevation"] - 0.6:
            rooms |= within
    return rooms


def _patches(z, limit):
    """Numbers the patches of squares that join without a step. 0 is empty."""
    index = np.arange(z.size).reshape(z.shape)
    pairs = []
    for a, b in ((np.s_[1:], np.s_[:-1]), (np.s_[:, 1:], np.s_[:, :-1])):
        with np.errstate(invalid="ignore"):
            joined = np.abs(z[a] - z[b]) < limit
        pairs.append((index[a][joined], index[b][joined]))
    i, j = (np.concatenate(side) for side in zip(*pairs))
    graph = sparse.coo_matrix((np.ones(len(i), bool), (i, j)), (z.size, z.size))
    labels = sparse.csgraph.connected_components(graph, directed=False)[1].reshape(z.shape)
    known = np.isfinite(z)
    out = np.zeros(z.shape, int)
    out[known] = np.unique(labels[known], return_inverse=True)[1].ravel() + 1
    return out


def _room_floors(z, rooms, cell):
    """Height of the floor in each room. Furniture, small pits and stray points take that beside them."""
    z = np.where(rooms, z, np.nan)
    patches = _patches(z, 0.1)
    sizes = np.bincount(patches.ravel())
    sizes[0] = 0
    floor = sizes[patches] >= min(4 / cell**2, sizes.max())
    # A table or a wide shelf can be as large, but it stands above what is around it.
    floor &= ~(z > ndimage.percentile_filter(np.where(floor, z, np.nanmax(z)), 10, int(4 / cell)) + 0.4)
    if not floor.any():
        return np.full(z.shape, np.nanmin(z))
    nearest = ndimage.distance_transform_edt(~floor, return_distances=False, return_indices=True)
    return z[tuple(nearest)]


def find_ground(columns, z, rooms):
    """(squares that are ground, squares of large patches that are as high as a roof)."""
    cell = columns.cell
    z = np.where(rooms, np.nan, z)
    patches = _patches(z, SLOPE * cell)
    sizes = np.bincount(patches.ravel()) * cell**2
    sizes[0] = 0
    nothing = np.zeros(z.shape, bool)
    if len(sizes) < 2 or sizes.max() < SMALLEST_AREA / 2:
        return nothing, nothing
    big = [k for k in np.flatnonzero(sizes >= LARGE / 2) if sizes[k] >= 0.2 * sizes.max()]
    start = min(big, key=lambda k: np.median(z[patches == k]))

    ground = patches == start
    waiting = {int(k) for k in np.flatnonzero(sizes >= 0.5 * CELL) if k != start}
    # The squares of each patch, without searching the whole raster for every one.
    order = np.argsort(patches.ravel(), kind="stable")
    ends = np.cumsum(np.bincount(patches.ravel()))
    centres = np.stack(np.unravel_index(np.arange(z.size), z.shape), axis=1) * cell
    heights = z.ravel()
    tall = nothing.copy()
    while waiting:
        # Only the rim matters, which keeps the search quick.
        rim = np.flatnonzero((ground & ~ndimage.binary_erosion(ground, AROUND)).ravel())
        tree = cKDTree(centres[rim])
        joined = set()
        for k in waiting:
            own = order[ends[k - 1] : ends[k]]
            away, which = tree.query(centres[own], distance_upper_bound=3.0 if sizes[k] < LARGE else np.inf)
            closest = away.min()
            if not np.isfinite(closest):
                continue
            beside = away <= closest + cell
            step = float(np.median(heights[own[beside]] - heights[rim[which[beside]]]))
            slack = 0.3 * max(0.0, closest - 2 * cell)
            large = sizes[k] >= LARGE
            top = HIGHEST_STEP if large else STANDS_ON
            deepest = DEEPEST_STEP if sizes[k] >= 1 else STANDS_ON
            if -deepest - slack <= step <= top + slack:
                joined.add(k)
        if not joined:
            break
        ground |= np.isin(patches, list(joined))
        waiting -= joined
    roofs = [k for k in waiting if sizes[k] >= LARGE]
    if roofs:
        tall = np.isin(patches, roofs)
    return ground & ~_ridges(np.where(ground, z, np.nan)), tall


def _ridges(z):
    """Squares in strips up to a metre wide that stand up from the ground, such as the foot of a wall."""
    known = np.isfinite(z)
    low = ndimage.minimum_filter(np.where(known, z, np.inf), 5, mode="constant", cval=np.inf)
    # A window that sees little but the strip cannot tell.
    enough = ndimage.uniform_filter(known.astype(float), 5, mode="constant") > 0.35
    level = ndimage.maximum_filter(np.where(enough, low, -np.inf), 5, mode="constant", cval=-np.inf)
    return known & np.isfinite(level) & (np.where(known, z, 0) > level + 0.1)


def _fill(z, wanted):
    """Heights for all wanted squares: gaps are spanned smoothly from the known ones."""
    known = np.isfinite(z)
    unknown = wanted & ~known
    out = z.copy()
    if not unknown.any():
        return out
    number = np.full(z.shape, -1)
    number[unknown] = np.arange(unknown.sum())
    count = int(unknown.sum())
    diagonal, right = np.zeros(count), np.zeros(count)
    rows, cols = [], []
    for a, b in ((np.s_[1:], np.s_[:-1]), (np.s_[:, 1:], np.s_[:, :-1])):
        for here, there in ((a, b), (b, a)):
            mine, other, height = number[here], number[there], z[there]
            to_known = (mine >= 0) & known[there]
            np.add.at(diagonal, mine[to_known], 1)
            np.add.at(right, mine[to_known], height[to_known])
            both = (mine >= 0) & (other >= 0)
            np.add.at(diagonal, mine[both], 1)
            rows.append(mine[both])
            cols.append(other[both])
    rows, cols = np.concatenate(rows), np.concatenate(cols)
    # A trace of the nearest known height keeps parts that touch nothing solvable.
    nearest = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
    pull = 1e-6
    right += pull * z[tuple(nearest)][unknown]
    matrix = sparse.coo_matrix((-np.ones(len(rows)), (rows, cols)), (count, count)).tocsc()
    out[unknown] = spsolve(matrix + sparse.diags(diagonal + pull, format="csc"), right)
    return out


def _even_out(z):
    """Average with the neighbours that are on the same surface."""
    total, count = np.where(np.isfinite(z), z, 0.0), np.isfinite(z).astype(float)
    padded = np.pad(z, 1, constant_values=np.nan)
    for i in range(3):
        for j in range(3):
            other = padded[i : i + z.shape[0], j : j + z.shape[1]]
            with np.errstate(invalid="ignore"):
                close = np.abs(other - z) < 0.08
            if (i, j) != (1, 1):
                total += np.where(close, other, 0)
                count += close
    with np.errstate(invalid="ignore", divide="ignore"):
        return total / count


class _Surface:
    """Heights between the centres of the squares."""

    def __init__(self, z, columns):
        nearest = ndimage.distance_transform_edt(~np.isfinite(z), return_distances=False, return_indices=True)
        self.z, self.columns = z[tuple(nearest)], columns

    def __call__(self, xy):
        at = (np.asarray(xy, float) - self.columns.origin) / self.columns.cell - 0.5
        return ndimage.map_coordinates(self.z, at.T, order=1, mode="nearest")


def _outline(mask, columns):
    """One clean outline round an area without holes."""
    loop = max(trace_loops(mask), key=polygon_area) * columns.cell + columns.origin
    for tolerance in (2.0, 1.2, 0.6, 0.0):
        simple = simplify_loop(loop, tolerance * columns.cell)
        if len(simple) >= 3 and is_simple(simple):
            return simple
    return loop


def _with_heights(loop, surface):
    """The corners with their heights, and more of them on sides where the ground bends."""
    out = []
    for a, b in zip(loop, np.roll(loop, -1, axis=0)):
        count = max(1, int(np.hypot(*(b - a)) / 0.5))
        line = a + np.linspace(0, 1, count + 1)[:, None] * (b - a)
        z = surface(line)
        keep, stack = {0}, [(0, count)]
        while stack:
            i, j = stack.pop()
            if j - i < 2:
                continue
            off = np.abs(z[i : j + 1] - np.linspace(z[i], z[j], j - i + 1))
            k = int(off.argmax())
            if off[k] > TOLERANCE:
                keep.add(i + k)
                stack += [(i, i + k), (i + k, j)]
        out += [(*line[k], z[k]) for k in sorted(keep)]
    return np.array(out)


def _choose_points(outline, xy, z):
    """The fewest points that draw the surface, adding the worst of each triangle until it fits.

    Returns (points, largest remaining error).
    """
    chosen = np.zeros(len(xy), bool)
    worst = np.inf
    while len(xy):
        corners = np.vstack([outline, np.column_stack([xy[chosen], z[chosen]])])
        mesh = Delaunay(corners[:, :2])
        triangle = mesh.find_simplex(xy)
        error = np.abs(LinearNDInterpolator(mesh, corners[:, 2])(xy) - z)
        error[chosen | ~np.isfinite(error)] = 0
        worst = float(error.max())
        order = np.argsort(-error)
        first = order[np.unique(triangle[order], return_index=True)[1]]
        # Large errors first, so that they are gone if the points run out.
        first = first[error[first] > max(TOLERANCE, worst / 4)]
        room = MOST_POINTS - len(corners)
        if not len(first) or room <= 0:
            break
        chosen[first[np.argsort(-error[first])][:room]] = True
    return np.column_stack([xy[chosen], z[chosen]]), worst if len(xy) else 0.0


def _away_from(loop, xy, distance):
    """Which points are inside a loop and not close to its sides."""
    keep = inside(loop, xy)
    for a, b in zip(loop, np.roll(loop, -1, axis=0)):
        along = b - a
        t = np.clip((xy - a) @ along / (along @ along), 0, 1)
        keep &= np.hypot(*(xy - a - t[:, None] * along).T) > distance
    return keep


def detect_ground(points, log=print, floors=()):
    """(ground.json as a dictionary, rasters for the preview).

    floors are those of an earlier detection, as [{"elevation": z, "outline": loops}].
    They tell where the building is, unless they cover only a part of it.
    """
    columns = Columns(points)
    cell = columns.cell
    lowest = lowest_surface(columns)
    rooms, known = find_rooms(columns, lowest), rooms_of(floors, columns, lowest)
    from_floors = known.any() and (rooms & known).sum() > 0.6 * rooms.sum()
    if from_floors:
        rooms = known
    ground, roofs = find_ground(columns, lowest, rooms)
    ground = _large(ground, 3)
    building = rooms | roofs
    whole = _closing(ground | building, BRIDGE / cell)
    whole = ndimage.binary_fill_holes(whole)
    whole = _without_spurs(whole, 0.75 / cell)
    labels, count = ndimage.label(whole)
    parts = []
    for k in range(1, count + 1):
        part = labels == k
        if (part & ground).sum() * cell**2 >= SMALLEST_AREA:
            parts.append(part)
    # Strips along the walls of rooms are not ground.
    if not parts or (ground & ~ndimage.binary_dilation(rooms, AROUND, iterations=2)).sum() * cell**2 < SMALLEST_AREA:
        raise ValueError(
            "No ground was found outside the building. Make the section box larger, so that it "
            "takes in the ground around the building as well as the ceilings of its lowest rooms."
        )
    parts.sort(key=lambda part: -part.sum())
    parts = [part for part in parts if part.sum() >= 0.02 * parts[0].sum()]
    whole = np.any(parts, axis=0)

    z = _even_out(np.where(ground, lowest, np.nan))
    z = _fill(z, ndimage.binary_dilation(whole, AROUND, iterations=3))
    if rooms.any():
        # The step down is hidden in the walls. Ground above a floor has to be down before the room starts.
        floor = _room_floors(lowest, rooms, cell)
        within = ndimage.binary_erosion(rooms, AROUND) | (rooms & (z > floor - 0.05))
        z = np.where(within, np.minimum(z, floor - CLEARANCE), z)

    surface, areas = _Surface(z, columns), []
    for part in parts:
        loop = _outline(part, columns)
        outline = _with_heights(loop, surface)
        xy = columns.centres(ndimage.binary_dilation(part, AROUND))
        xy = xy[_away_from(loop, xy, 0.6 * cell)]
        inner, error = _choose_points(outline, xy, surface(xy))
        area = float(polygon_area(loop))
        areas.append(
            {
                "outline": outline.round(4).tolist(),
                "points": inner.round(4).tolist(),
                "area": round(area, 1),
                "scanned": round(float((part & ground).sum() / part.sum()), 3),
                "error": round(error, 3),
            }
        )
        log("%.0f m2 of ground, %d points" % (area, len(outline) + len(inner)))

    notes = []
    if rooms.any():
        notes.append(
            "The ground runs on under the building. There it is assumed from the ground around it, "
            "and kept at least %.0f mm below the scanned floors. Its outline comes from %s."
            % (CLEARANCE * 1000, "the latest Detect" if from_floors else "the walls and ceilings in the scan")
        )
    if roofs.any():
        notes.append(
            "Raised areas of 10 m² or more, over %.0f m above the ground beside them, were taken for "
            "roofs and left out." % HIGHEST_STEP
        )
    if any(a["error"] > 2 * TOLERANCE for a in areas):
        notes.append(
            "The ground is too uneven to follow everywhere with %d points. In places the surface is up "
            "to %.0f mm off." % (MOST_POINTS, 1000 * max(a["error"] for a in areas))
        )
    pictures = {"columns": columns, "z": z, "ground": ground, "building": building, "whole": whole}
    return {"areas": areas, "notes": notes}, pictures


def run_ground(folder, log=print):
    from .ground_preview import write_ground_preview
    from .job import load_points

    with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
        floors = json.load(f).get("floors", [])
    points = load_points(folder)
    log("%d points read" % len(points))
    result, pictures = detect_ground(points, log, floors)
    write_ground_preview(os.path.join(folder, "ground.html"), result, pictures)
    # Written last and moved into place, so a result file is always complete.
    target = os.path.join(folder, "ground.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f)
    os.replace(target + ".tmp", target)
    return result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run_ground(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))

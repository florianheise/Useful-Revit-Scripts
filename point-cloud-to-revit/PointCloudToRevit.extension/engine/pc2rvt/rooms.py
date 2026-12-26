"""Maps the floor and ceiling heights of a storey from place to place.

A real storey is rarely one flat floor under one flat ceiling. Bathrooms step
down, garages sit lower and bulkheads hang below the ceiling. The wall search
uses these maps, so that it is not tied to a single pair of heights.
"""

import numpy as np
from scipy import ndimage

from .geometry import angle_between
from .levels import _solid_mask

SLICE = 0.04
STEP_DOWN = 0.60  # how far below the storey's floor the map looks
HEADROOM = 2.05  # anything lower overhead is a tree, a car port edge or furniture
FLOOR_STEP = 0.08  # smaller differences in height count as one floor


def _large(mask, cells):
    """Remove separate areas of fewer than the given number of cells."""
    parts, count = ndimage.label(mask)
    if not count:
        return mask
    size = np.bincount(parts.ravel())
    size[0] = 0
    return (size >= cells)[parts]


def _slices(points, grid, settings, low, high):
    """Horizontal surfaces between two heights, as (height, plan mask), lowest first."""
    band = points[(points[:, 2] > low - 0.03) & (points[:, 2] < high + 0.03)]
    band = band[np.argsort(band[:, 2])]
    smallest = 0.5 / grid.cell**2
    for z in np.arange(low, high, SLICE):
        a, b = np.searchsorted(band[:, 2], (z - 0.03, z + 0.03))
        if (b - a) * settings.point_area < 0.25:
            continue
        mask = _large(_solid_mask(band[a:b, :2], grid, settings), smallest)
        if mask.any():
            yield z, mask


def _building(covered, cell):
    """The covered area without small separate parts, such as a gate or the neighbours' eaves."""
    parts, count = ndimage.label(ndimage.binary_dilation(covered, iterations=int(0.4 / cell)))
    if not count:
        return covered
    size = np.bincount(parts[covered], minlength=count + 1) * cell**2
    return covered & ((size >= 10.0) | (size == size.max()))[parts]


class Rooms:
    """Plan rasters of one storey, on the shared floor grid."""

    def __init__(self, points, storey, grid, settings, roofs=(), above=()):
        self.grid = grid
        self.level = storey.floor.z
        floor_z, top = storey.floor.z, storey.ceiling_z
        self.floor = np.full(grid.shape, np.nan)
        # Do not look through the slab into the storey below.
        depth = STEP_DOWN if storey.slab_thickness is None else storey.slab_thickness / 2
        for z, mask in _slices(points, grid, settings, floor_z - depth, floor_z + 0.2):
            # The lowest is the floor. Beds and benches are above it.
            self.floor[mask & np.isnan(self.floor)] = z
        # The slices are coarse, so take the height from the points themselves.
        ij = grid.index(points[:, :2])
        cells = ij[:, 0] * grid.shape[1] + ij[:, 1]
        on = np.abs(points[:, 2] - self.floor.ravel()[cells]) < 0.05
        count = np.bincount(cells[on], minlength=self.floor.size)
        total = np.bincount(cells[on], weights=points[on, 2], minlength=self.floor.size)
        mean = np.divide(total, count, out=self.floor.ravel().copy(), where=count > 0)
        self.floor = mean.reshape(grid.shape)

        lowest = floor_z + max(HEADROOM, settings.min_storey_height)
        self.ceiling = self._ceiling(
            _slices(points, grid, settings, lowest, top + 0.6), top + 0.08
        )

        # Where something is overhead, which tells the building from its garden.
        covered = ~np.isnan(self.ceiling)
        if roofs:
            centres = np.stack(np.indices(grid.shape), axis=-1).reshape(-1, 2)
            centres = grid.origin + (centres + 0.5) * grid.cell
            for roof in roofs:
                under = roof.covers(centres)
                under[under] = roof.underside(centres[under]) > lowest
                covered |= under.reshape(grid.shape)
        covered = _building(covered, grid.cell)
        size = int(0.5 / grid.cell)
        covered = ndimage.binary_closing(np.pad(covered, size), iterations=size)
        self.covered = ndimage.binary_fill_holes(covered[size:-size, size:-size])
        for other in above:
            # A stairwell has its ceiling a storey higher.
            self.covered = self.covered | other.covered
        inside = self.covered
        self.fenced = storey.ceiling_found or storey.room is not None
        if storey.room is not None:
            inside = storey.room
        elif not storey.ceiling_found:
            inside = inside | storey.seen
        self.search = ndimage.binary_dilation(inside, iterations=int(0.8 / grid.cell))

        # The inside of a wall holds no points at all. Every room does.
        column = (points[:, 2] > floor_z - depth) & (points[:, 2] < top)
        self.filled = grid.mask(points[column, :2])
        self.open = ~np.isnan(self.ceiling) | ~np.isnan(self.floor) | storey.seen

        # The ceilings that a wall beside them can reach: the highest close by, or the lowest.
        known = np.where(np.isnan(self.ceiling), np.inf, self.ceiling)
        reach = 2 * int(0.4 / grid.cell) + 1
        lowest = ndimage.minimum_filter(known, reach)
        highest = ndimage.maximum_filter(np.where(np.isinf(known), -np.inf, known), reach)
        self.wall_top = [
            np.where(np.isfinite(height), np.minimum(height, top), top) for height in (highest, lowest)
        ]

    def _ceiling(self, slices, usual):
        """Height of the ceiling at each place, NaN where none was seen."""
        ceiling = np.full(self.grid.shape, np.nan)
        patches = []
        for z, mask in slices:
            if z >= usual:
                # The next floor or a roof is higher still, so the lowest counts.
                ceiling[mask & np.isnan(ceiling)] = z
                continue
            if z < usual - 0.3:
                mask = _large(mask, 1.5 / self.grid.cell**2)
            # The top of a wardrobe is no ceiling, as the ceiling shows above it.
            for height, patch in patches:
                if z - height > 0.2 and (mask & patch).sum() > 0.5 * patch.sum():
                    ceiling[patch & (ceiling == height)] = np.nan
            ceiling[mask] = z
            parts, count = ndimage.label(mask)
            patches += [(z, parts == k) for k in range(1, count + 1)]
        return ceiling

    def ceiling_beside(self, wall, room, usual):
        """Height of the ceiling in the given room next to a wall."""
        t = np.arange(0.05, wall.length, 0.05)[:, None]
        found = []
        for side in (-1, 1):
            for d in np.arange(0.15, 1.0, 0.1):
                xy = wall.start + t * wall.direction + side * (wall.thickness / 2 + d) * wall.normal
                height = self.grid.sample(self.ceiling, xy)
                found.append(height[self.grid.sample(room, xy) & ~np.isnan(height)])
        found = np.concatenate(found)
        return float(np.median(found)) if len(found) > 20 else usual

    def beside(self, wall, raster, near=0.10, far=0.40):
        """Share of the length of a wall with the raster set, on each of its two sides."""
        t = np.arange(0.05, wall.length, 0.05)[:, None]
        out = []
        for side in (-1, 1):
            shares = [
                self.grid.sample(
                    raster, wall.start + t * wall.direction + side * (wall.thickness / 2 + d) * wall.normal
                ).mean()
                for d in (near, (near + far) / 2, far)
            ]
            out.append(float(np.mean(shares)))
        return out


def enclosure(room, walls, grid):
    """Share of the edge of a room that has a wall along it."""
    size = int(0.2 / grid.cell)
    edge = np.argwhere(room & ~ndimage.binary_erosion(room, np.ones((3, 3))))
    if not len(edge):
        return 0.0
    # Do not count the wall ends that only touch the room.
    angle = _edge_direction(room, edge, size)
    xy = grid.origin + (edge + 0.5) * grid.cell
    lined = np.zeros(len(xy), bool)
    for wall in walls:
        along = (xy - wall.start) @ wall.direction
        across = np.abs((xy - wall.start) @ wall.normal)
        heading = np.arctan2(wall.direction[1], wall.direction[0]) % np.pi
        lined |= (
            (along > -0.2)
            & (along < wall.length + 0.2)
            & (across < wall.thickness / 2 + 0.6)
            & (angle_between(angle, heading) < np.radians(35))
        )
    return float(lined.mean())


def _edge_direction(room, edge, size):
    """Direction of the room's edge at each of its edge cells."""
    smooth = ndimage.gaussian_filter(np.pad(room.astype(float), 1), size)
    gx, gy = np.gradient(smooth)
    i, j = (edge + 1).T
    return (np.arctan2(gy[i, j], gx[i, j]) + np.pi / 2) % np.pi


def wall_cells(walls, grid):
    """Plan cells that the walls take up."""
    solid = np.zeros(grid.shape, bool)
    for wall in walls:
        t = np.arange(-0.15, wall.length + 0.15, grid.cell / 2)
        half = max(wall.thickness / 2, grid.cell)
        for d in np.arange(-half, half + grid.cell / 2, grid.cell / 2):
            ij = grid.index(wall.start + t[:, None] * wall.direction + d * wall.normal)
            solid[ij[:, 0], ij[:, 1]] = True
    return solid


def closed_rooms(rooms, walls):
    """Plan cells with walls all round, as (labels, count).

    Doorways are closed first. What still leaks out is tried again with wider
    openings, such as a garage door.
    """
    grid = rooms.grid
    solid = wall_cells(walls, grid)
    result, number, closed_once = np.zeros(grid.shape, int), 0, None
    for opening, smallest in ((0.9, 1.0), (2.0, 8.0), (3.2, 8.0), (5.0, 8.0)):
        size = int(opening / 2 / grid.cell)
        padded = np.pad(solid, size + 1)
        # Closing with a disc, through distances, as wide openings make it slow otherwise.
        grown = ndimage.distance_transform_edt(~padded) <= size
        closed = (ndimage.distance_transform_edt(grown) > size)[size + 1 : -size - 1, size + 1 : -size - 1]
        closed |= solid
        if closed_once is None:
            closed_once = closed
        labels, count = ndimage.label(~closed)
        border = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
        for k in range(1, count + 1):
            core = labels == k
            # A yard can have walls all round too, but no ceiling.
            if (
                k in border
                or core.sum() * grid.cell**2 < min(smallest, 2.0)
                or rooms.covered[core].mean() < 0.6
                or (result[core] > 0).any()
            ):
                continue
            # Closing also narrows a room at its corners, so give those cells back.
            room = ndimage.binary_dilation(
                core, np.ones((3, 3)), size, mask=core | (closed & ~solid & (result == 0))
            )
            if room.sum() * grid.cell**2 >= smallest:
                number += 1
                result[room] = number
    # Narrow passages are lost in the closing. They have a floor and a ceiling as well.
    rest, count = ndimage.label(~solid & rooms.covered & (result == 0) & closed_once)
    for k, box in enumerate(ndimage.find_objects(rest), 1):
        part = rest[box] == k
        off = np.abs(rooms.floor[box][part] - rooms.level)
        if part.sum() * grid.cell**2 >= 0.3 and (off < 0.05).mean() > 0.4:
            number += 1
            result[box][part] = number
    return result, number


def nearest_floor(rooms, labels):
    """The floor height at every cell of each room, taken from the closest place it was seen."""
    height = np.full(labels.shape, np.nan)
    for k, box in enumerate(ndimage.find_objects(labels), 1):
        room = labels[box] == k
        floor = rooms.floor[box]
        known = room & ~np.isnan(floor)
        if known.any():
            _, (i, j) = ndimage.distance_transform_edt(~known, return_indices=True)
            height[box] = np.where(room, floor[i, j], height[box])
    return height

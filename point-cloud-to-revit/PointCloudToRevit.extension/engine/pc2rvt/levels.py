"""Finds floors and ceilings, and traces floor outlines."""

from dataclasses import dataclass, field, replace

import numpy as np
from scipy import ndimage

from .curves import distinct, traced_arcs
from .geometry import Grid, polygon_area, simplify_loop, square_up, trace_loops

SPLIT_LEVEL = 1.0  # floors closer than this belong to one storey


@dataclass
class Surface:
    z: float
    area: float
    mask: np.ndarray = field(repr=False)


@dataclass
class Storey:
    floor: Surface
    ceiling_z: float
    ceiling_found: bool
    slab_thickness: float | None  # None when the underside was not scanned
    seen: np.ndarray = field(repr=False)  # cells where floor or ceiling was scanned
    elevation: float | None = None  # where to build it, if not at the scanned floor
    covered: float = 1.0  # share of the floor with a ceiling above it
    room: np.ndarray | None = field(default=None, repr=False)  # set for an annex: its extent
    floor_plane: object = field(default=None, repr=False)  # set for an annex

    def __post_init__(self):
        if self.elevation is None:
            self.elevation = self.floor.z


def _solid_mask(xy, grid, settings):
    """Plan cells covered by a horizontal surface, without thin lines such as walls."""
    grow = max(1, int(np.ceil(settings.spacing / grid.cell)))
    if settings.density:
        # Bridge the cells that a sparse scan leaves empty by chance.
        empty = np.exp(-settings.density * grid.cell**2)
        grow = max(grow, 1 + (empty > 0.2) + (empty > 0.45))
    mask = ndimage.binary_closing(np.pad(grid.mask(xy), grow), iterations=grow)
    return ndimage.binary_opening(mask, np.ones((5, 5)))[grow:-grow, grow:-grow]


def find_surfaces(points, grid, settings):
    """Large horizontal surfaces, lowest first."""
    z = points[:, 2]
    low = z.min() - 0.1
    bins = np.floor((z - low) / settings.level_bin).astype(int)
    counts = np.bincount(bins, minlength=bins.max() + 12).astype(float)
    smooth = np.convolve(counts, np.ones(3), "same")
    # Walls put a steady number of points at every height. Remove that background.
    background = ndimage.median_filter(smooth, size=int(0.4 / settings.level_bin) | 1)
    strength = (smooth - background) * settings.point_area

    surfaces = []
    half_window = int(round(0.06 / settings.level_bin))
    is_peak = (strength == ndimage.maximum_filter1d(strength, 2 * half_window + 1)) & (
        strength > settings.min_level_area * 0.25
    )
    for k in np.flatnonzero(is_peak):
        centre = low + (k + 0.5) * settings.level_bin
        near = np.abs(z - centre) < 0.03
        # Area is measured on the plan, so walls crossing this height add little.
        mask = _solid_mask(points[near, :2], grid, settings)
        area = mask.sum() * grid.cell**2
        if area < settings.min_level_area:
            continue
        height = float(np.median(z[near]))
        if surfaces and height - surfaces[-1].z < 0.05:
            if area > surfaces[-1].area:
                surfaces[-1] = Surface(height, area, mask)
            continue
        surfaces.append(Surface(height, area, mask))
    return surfaces


def find_storeys(points, surfaces, grid, settings):
    """Decide which surfaces are floors by looking at what is above and below."""
    storeys = []
    for i, surface in enumerate(surfaces):
        cells = surface.mask
        above = np.full(cells.shape, np.inf)
        below = np.full(cells.shape, np.inf)
        for other in surfaces[i + 1 :]:
            above[other.mask & np.isinf(above)] = other.z - surface.z
        for other in reversed(surfaces[:i]):
            below[other.mask & np.isinf(below)] = surface.z - other.z

        room_above = (above[cells] >= settings.min_storey_height) & (
            above[cells] <= settings.max_storey_height
        )
        room_below = (below[cells] >= settings.min_storey_height) & (
            below[cells] <= settings.max_storey_height
        )
        # Well below half, because a floor can run on level with the ground outside.
        ceiling_found = room_above.mean() > 0.15
        if ceiling_found:
            ceiling_z = surface.z + float(np.median(above[cells][room_above]))
        else:
            # No ceiling in the scan. It is still a floor if it is not itself a
            # ceiling and something stands on it.
            if room_below.mean() > 0.3:
                continue
            over = points[
                (points[:, 2] > surface.z + 0.3)
                & (points[:, 2] < surface.z + settings.max_storey_height)
            ]
            if len(over):
                near_floor = ndimage.binary_dilation(cells, iterations=int(0.5 / grid.cell))
                over = over[grid.sample(near_floor, over[:, :2])]
            if len(over) * settings.point_area < 2.0:
                continue
            ceiling_z = float(np.percentile(over[:, 2], 99))
            if ceiling_z - surface.z < settings.min_storey_height:
                continue

        gap = below[cells]
        slab = gap[(gap >= settings.min_slab_thickness) & (gap <= settings.max_slab_thickness)]
        thickness = float(np.median(slab)) if len(slab) > 0.2 * cells.sum() else None

        seen = cells.copy()
        for other in surfaces:
            if abs(other.z - ceiling_z) < 0.05:
                seen |= other.mask
        storeys.append(
            Storey(
                surface,
                ceiling_z,
                bool(ceiling_found),
                thickness,
                seen,
                covered=float(room_above.mean()),
            )
        )
    return storeys


def keep_real_storeys(storeys, settings):
    """Drop ground, decks and low roofs that were taken for a storey.

    Little or nothing is overhead, and they lie within a storey height of a floor
    that is mostly covered. Left in, they repeat the walls of the real storey. Any
    rooms among them, such as a garage, are found again as annexes.
    """
    indoors = [s for s in storeys if s.ceiling_found and s.covered >= 0.5]
    roofed = indoors or [s for s in storeys if s.ceiling_found]
    return [
        s
        for s in storeys
        if any(s is r for r in roofed)
        or all(abs(s.floor.z - r.floor.z) >= settings.min_storey_height for r in roofed)
    ]


def storeys_at_levels(levels, storeys, points, grid, settings):
    """A storey for each given elevation, whatever else was found.

    Each scanned floor is used once. A level left without one is still returned,
    with no floor, so that the caller can look for a room at that height.
    """
    levels = sorted(levels)
    pairs = sorted(
        (not s.ceiling_found, abs(s.floor.z - level), k, i)
        for k, level in enumerate(levels)
        for i, s in enumerate(storeys)
        if abs(s.floor.z - level) <= settings.level_tolerance
    )
    chosen, used = {}, set()
    for _, _, k, i in pairs:
        if k not in chosen and i not in used:
            chosen[k] = replace(storeys[i], elevation=levels[k])
            used.add(i)

    result = []
    for k, level in enumerate(levels):
        if k in chosen:
            result.append(chosen[k])
            continue
        # The scan shows no floor here. Walls can still be found above the level.
        higher = [other for other in levels[k + 1 :] if other - level >= settings.min_storey_height]
        above = higher[0] - 0.2 if higher else level + 2.7
        band = points[(points[:, 2] > level + 0.1) & (points[:, 2] < above)]
        if not len(band):
            continue
        top = min(above, float(np.percentile(band[:, 2], 99)) + 0.1)
        if top - level < settings.min_storey_height:
            continue
        nothing = np.zeros(grid.shape, bool)
        result.append(
            Storey(Surface(level, 0.0, nothing), top, False, None, grid.mask(band[:, :2]))
        )
    return result


def split_levels(storeys):
    """Separate the main storeys from those less than SPLIT_LEVEL above or below one.

    Only the main ones search the whole building for walls. The rest are parts of
    it with their own floor height. Returns (main storeys, [(part, its main storey)]).
    """
    main, parts = [], []
    for storey in sorted(storeys, key=lambda s: -s.covered * s.floor.area):
        near = [m for m in main if abs(m.floor.z - storey.floor.z) < SPLIT_LEVEL]
        if near:
            parts.append((storey, near[0]))
        else:
            main.append(storey)
    return sorted(main, key=lambda s: s.floor.z), parts


def trace_floor(
    points, storey, walls, axis, settings, floor_grid,
    indoors=None, whole=False, edges=(), slab=None, others=None, arcs=(), traced=None,
):
    """Floor boundaries: a list of [outer, hole, hole, ...] per separate area.

    indoors: plan cells of the rooms that this floor belongs to, or None if unknown.
    whole: the floor fills those rooms, even where furniture hides it. It does not where
    there can be stair voids.
    edges: other lines to put the boundary on, as (start, end), such as walls of the
    rooms next to it.
    others: plan cells of rooms next to it with a floor at another height.
    slab: plan cells known to have a floor for another reason.
    arcs: curved lines to put the boundary on. Others that the trace shows are added to traced.
    """
    # Work square to the building, so that straight edges stay straight in the raster.
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])
    walls = [w.turned(turn) for w in walls]
    arcs = distinct([arc.turned(turn) for arc in arcs])
    if storey.room is None:
        on_floor = np.abs(points[:, 2] - storey.floor.z) < 0.06
    else:
        # The floor may slope, and may run on outside through an open door.
        on_floor = np.abs(points[:, 2] - storey.floor.z) < 0.5
        on_floor[on_floor] = np.abs(storey.floor_plane.distance(points[on_floor])) < 0.03
        on_floor[on_floor] = floor_grid.sample(storey.room, points[on_floor, :2])
    xy = points[on_floor, :2] @ turn.T
    if storey.floor.area == 0 or not len(xy):
        return []
    extent = xy
    if indoors is not None and indoors.any():
        cells = floor_grid.origin + (np.argwhere(indoors) + 0.5) * floor_grid.cell
        extent = np.vstack([xy, cells @ turn.T])
    grid = Grid(extent.min(axis=0), extent.max(axis=0), settings.floor_cell)

    # Join rooms under the walls, then close door-sized and furniture gaps.
    # Under furniture the floor is hidden, but something stands there and there
    # is a ceiling overhead. A stair void has nothing standing in it.
    mask = _solid_mask(xy, grid, settings)
    if storey.ceiling_found or storey.room is not None:
        standing = points[
            (points[:, 2] > storey.floor.z + 0.1) & (points[:, 2] < storey.ceiling_z - 0.5), :2
        ] @ turn.T
        inside = ((standing >= xy.min(axis=0)) & (standing <= xy.max(axis=0))).all(axis=1)
        covered = ndimage.binary_closing(grid.mask(standing[inside]), iterations=2)
        overhead = points[np.abs(points[:, 2] - storey.ceiling_z) < 0.15, :2] @ turn.T
        mask |= covered & _solid_mask(overhead, grid, settings)
    if indoors is not None:
        places = np.stack(np.indices(grid.shape), axis=-1).reshape(-1, 2)
        places = (grid.origin + (places + 0.5) * grid.cell) @ turn
        rooms = floor_grid.sample(indoors, places).reshape(grid.shape)
        if slab is not None:
            mask |= floor_grid.sample(slab, places).reshape(grid.shape)
        mask = rooms if whole else mask & rooms
        from_room = ndimage.distance_transform_edt(~mask) * grid.cell
        from_others = np.full(grid.shape, np.inf)
        if others is not None:
            beyond = floor_grid.sample(others, places).reshape(grid.shape)
            if beyond.any():
                from_others = ndimage.distance_transform_edt(~beyond) * grid.cell
    x, y = np.meshgrid(
        *(grid.origin[k] + (np.arange(grid.shape[k]) + 0.5) * grid.cell for k in range(2)),
        indexing="ij",
    )
    for wall in walls:
        along, across = wall.local(np.stack([x, y], axis=-1))
        under = (
            (along > -wall.thickness / 2)
            & (along < wall.length + wall.thickness / 2)
            & (np.abs(across) <= wall.thickness / 2)
        )
        if indoors is not None:
            # Not under the part of a wall that runs on past the rooms.
            # Two floors meet in the middle of the wall between them.
            under &= (from_room < 1.42 * wall.thickness + 0.1) & (from_room <= from_others)
        mask |= under
    pad = int(np.ceil(0.15 / grid.cell))
    mask = ndimage.binary_closing(np.pad(mask, pad), np.ones((3, 3)), iterations=pad)[
        pad:-pad, pad:-pad
    ]
    holes, count = ndimage.label(~mask)
    if count:
        sizes = np.bincount(holes.ravel()) * grid.cell**2
        small = np.flatnonzero(sizes < settings.min_floor_opening)
        mask |= np.isin(holes, small[small > 0])
    mask = ndimage.binary_opening(mask, np.ones((3, 3)), iterations=2)

    faces = []
    for wall in (w for w in walls if not w.arc):
        angle = np.arctan2(wall.direction[1], wall.direction[0]) % np.pi
        for side in (-0.5, 0.5):
            offset = wall.normal @ wall.start + side * wall.thickness
            faces.append((angle, wall.normal, offset))
    for start, end in edges:
        start, end = turn @ start, turn @ end
        along = (end - start) / max(np.hypot(*(end - start)), 1e-9)
        normal = np.array([-along[1], along[0]])
        faces.append((np.arctan2(along[1], along[0]) % np.pi, normal, normal @ start))

    regions, count = ndimage.label(mask)
    result = []
    for region in range(1, count + 1):
        part = regions == region
        if part.sum() * grid.cell**2 < settings.min_level_area:
            continue
        loops = []
        for loop in trace_loops(part):
            loop = loop * grid.cell + grid.origin
            bent = distinct(arcs + traced_arcs(loop))
            if traced is not None:
                traced += [arc.turned(turn.T) for arc in bent[len(arcs) :]]
            loop = simplify_loop(loop, 0.09, bent)
            if len(loop) < 3:
                continue
            loop = square_up(loop, 0.0, faces, arcs=bent)
            area = polygon_area(loop)
            if abs(area) >= settings.min_floor_opening:
                loops.append((area, loop @ turn))
        if not loops:
            continue
        loops.sort(key=lambda item: -item[0])
        if loops[0][0] > 0:
            result.append([loops[0][1]] + [loop for area, loop in loops[1:] if area < 0])
    return result


def make_grid(points, settings):
    return Grid(points[:, :2].min(axis=0), points[:, :2].max(axis=0), settings.floor_cell)

"""The whole detection: points in, a plain dictionary of building elements out."""

from dataclasses import replace

import numpy as np
from scipy import ndimage

from . import __version__
from .ceilings import ceilings_of_all, tidy_ceilings
from .columns import find_columns
from .framing import PITCHED, complete
from .geometry import surface_density, thin
from .annexes import find_annexes, fit_to_rooms, keep_enclosed, other_floors, room_at
from .levels import (
    SPLIT_LEVEL,
    find_storeys,
    find_surfaces,
    keep_real_storeys,
    make_grid,
    split_levels,
    storeys_at_levels,
    trace_floor,
)
from .openings import add_openings
from .curves import neat
from .roofs import find_planes, find_roofs
from .rooms import FLOOR_STEP, Rooms, closed_rooms
from .settings import Settings
from .survey import Survey
from .soffits import roof_there, soffits_of_all, without_soffits
from .tidy import tidy_floors
from .walls import drop_repeats, find_walls, main_axis, straight_pieces, wall_arcs


MIN_ENCLOSURE = 0.55  # share of a room's edge that must have a wall

SMALL_STEP = 0.15  # walls simply reach down to a floor that is less than this lower


def detect(points, settings=None, log=lambda message: None, levels=None, survey=None):
    """Find storeys, floors, walls, openings, columns, ceilings and roofs in an N x 3 array of points, in metres.

    levels: elevations to use for the storeys. By default they are found.
    survey: lines of a survey drawing, see job.py and survey.py.
    """
    settings = settings or Settings()
    points = np.asarray(points, float)
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 1000:
        raise ValueError("Only %d points were supplied. Pick a larger region." % len(points))

    # Work near zero so that large site coordinates do not cost precision.
    shift = np.floor(points.min(axis=0))
    points = points - shift
    points = thin(points, settings.spacing)
    if survey:
        survey = Survey.read(survey, shift, points.min(axis=0), points.max(axis=0))
    log("%d points after thinning to %d mm" % (len(points), settings.spacing * 1000))
    if not settings.density:
        settings = replace(settings, density=surface_density(points))
        log("About %.0f points per m2 of surface" % settings.density)

    grid = make_grid(points, settings)
    surfaces = find_surfaces(points, grid, settings)
    candidates = find_storeys(points, surfaces, grid, settings)
    storeys = keep_real_storeys(candidates, settings)
    planes = find_planes(points, settings)
    roofs = find_roofs(points, storeys, grid, settings, planes)
    if levels:
        chosen = [level - shift[2] for level in levels]
        storeys = storeys_at_levels(chosen, candidates, points, grid, settings)
    storeys, parts = split_levels(storeys)

    maps = []
    for storey in reversed(storeys):
        maps.insert(0, Rooms(points, storey, grid, settings, roofs, above=maps))
    walls_of = [
        find_walls(points, storey, rooms, settings, roofs) for storey, rooms in zip(storeys, maps)
    ]
    if survey and storeys:
        # A survey shows where the walls stand on the ground, so not those of the storeys above.
        survey.place(walls_of[0], maps[0])
        survey.missing_walls(walls_of[0], maps[0], settings.default_wall_thickness)
    labels = [closed_rooms(rooms, walls)[0] for rooms, walls in zip(maps, walls_of)]
    closed = [label > 0 for label in labels]
    mains = list(storeys)
    if not levels:
        for main, rooms, label in zip(mains, maps, labels):
            parts += [(part, main) for part in other_floors(main, rooms, label, settings)]
    missing = []
    annexes = []
    for part, main in parts:
        k = next(k for k in range(len(mains)) if storeys[k] is main)
        room = room_at(part, main, maps[k], labels[k], points, grid, settings)
        if room is not None:
            annexes.append((room, main))
        elif levels:
            missing.append((part.elevation, main.elevation))
    annexes += [
        (annex, None)
        for annex in find_annexes(points, storeys + [a for a, _ in annexes], grid, settings, planes)
    ]
    for annex, main in annexes:
        if main is None:
            k = min(range(len(mains)), key=lambda k: abs(mains[k].floor.z - annex.floor.z))
            fit_to_rooms(annex, labels[k])
            if levels:
                near = min(chosen, key=lambda level: abs(level - annex.floor.z))
                if abs(near - annex.floor.z) < FLOOR_STEP:
                    annex.elevation = near
    if not levels:
        annexes.sort(key=lambda item: -item[0].room.sum())
    for annex, main in annexes:
        # A sloping floor can be found at several heights.
        taken = sum(s.room[annex.room].mean() for s in storeys if s.room is not None)
        if taken > 0.3:
            continue
        found = []
        if main is None or abs(main.elevation - annex.elevation) > SMALL_STEP:
            # The search from the main floor covers parts of that storey already.
            rooms = Rooms(points, annex, grid, settings, roofs)
            found = find_walls(points, annex, rooms, settings, roofs)
            if survey and annex.floor.z < mains[0].floor.z + SPLIT_LEVEL:
                survey.missing_walls(found, rooms, settings.default_wall_thickness)
        # Ground under a deck or carport looks like a room too, but walls do not
        # surround it. It only has those of the house beside it.
        around = [w for s, ws in zip(storeys, walls_of) if s is not annex for w in ws] + found
        inside = None if main is None else next(c for s, c in zip(mains, closed) if s is main)
        if keep_enclosed(annex, inside, around, grid, MIN_ENCLOSURE):
            found = [w for w in found if max(maps[0].beside(w, annex.room)) > 0.4]
            storeys, walls_of = storeys + [annex], walls_of + [found]
            log("Found a room with its floor at %.2f m" % (annex.floor.z + shift[2]))
        elif main is not None and levels:
            missing.append((annex.elevation, main.elevation))
    if len(storeys) > len(mains):
        # The flat ceiling of a new room is not a roof after all.
        roofs = find_roofs(points, storeys, grid, settings, planes)
    walls_of = drop_repeats(storeys, walls_of)
    hand_over(storeys, walls_of, maps)
    for storey, rooms, inside, walls in zip(mains, maps, closed, walls_of):
        for wall in walls:
            # Fences and garden walls do not border a closed room.
            if tells_indoors(storey, rooms, inside) and max(rooms.beside(wall, inside)) < 0.3:
                wall.confidence = round(0.6 * wall.confidence, 2)
    columns_of = [[] for _ in storeys]
    axis = main_axis([wall for walls in walls_of for wall in walls])
    for main, rooms in zip(mains, maps):
        for column in find_columns(points, main, rooms, axis):
            # It stands on the floor of the lower room, if it is in one.
            rooms_there = [
                k
                for k, s in enumerate(storeys)
                if s.room is not None and abs(s.floor.z - main.floor.z) < SPLIT_LEVEL
                and grid.sample(s.room, column.centre[None])[0]
            ]
            k = rooms_there[0] if rooms_there else next(k for k, s in enumerate(storeys) if s is main)
            column.height += main.floor.z - storeys[k].floor.z
            columns_of[k].append(column)
            for walls in walls_of:
                walls[:] = [w for w in walls if not is_column(w, column)]
    for storey, walls in zip(storeys, walls_of):
        add_openings(
            points,
            walls,
            lambda w: (foot(w, storey), wall_height(w, storey, roofs, maps)),
        )
    enclosed = [tells_indoors(*parts) for parts in zip(mains, maps, closed)]
    ceilings_of = ceilings_of_all(
        points, storeys, walls_of, mains, maps, labels, enclosed, roofs, axis
    )
    order = sorted(range(len(storeys)), key=lambda k: storeys[k].elevation)
    storeys, walls_of, columns_of, ceilings_of = [
        [of[k] for k in order] for of in (storeys, walls_of, columns_of, ceilings_of)
    ]
    floors_of, arcs_of = trace_floors(points, storeys, walls_of, mains, maps, closed, grid, settings)
    beside = []  # storeys whose floors lie side by side
    for k, storey in enumerate(storeys):
        group = next((g for g in beside if abs(storeys[g[0]].floor.z - storey.floor.z) < SPLIT_LEVEL), None)
        if group is None:
            beside.append([k])
        else:
            group.append(k)
    floors_of = tidy_floors(floors_of, beside, axis, settings.min_floor_opening, arcs_of)
    ceilings_of = tidy_ceilings(ceilings_of, walls_of, floors_of, storeys, beside, axis, grid)
    roofs = find_roofs(points, storeys, grid, settings, planes, axis)
    soffits_of = soffits_of_all(points, storeys, walls_of, floors_of, ceilings_of, beside, axis, grid)
    scanned = list({id(r.plane): r.plane for r in roofs if r.scanned_face == "top" and r.plane.slope > PITCHED}.values())
    roofs = complete(roofs, points, storeys, beside, floors_of, ceilings_of, axis, soffits_of)
    if survey:
        roofs = survey.shape_roofs(roofs, scanned, points, axis)
    roofs = without_soffits(roofs, soffits_of)
    for ceilings, soffits in zip(ceilings_of, soffits_of):
        ceilings += [s for s in soffits if not roof_there(s, roofs)]
    for areas in floors_of + [[c.loops for c in ceilings] for ceilings in ceilings_of]:
        for loops in areas:
            loops[:] = [neat(loop) for loop in loops]
    for roof in roofs:
        roof.outline = neat(roof.outline)
    log("%d floor level(s) and %d roof plane(s) found" % (len(storeys), len(roofs)))

    result = {
        "engine": __version__,
        "units": "metres",
        "levels_given": bool(levels),
        "storeys": [],
        "roofs": [describe(roof, shift) for roof in roofs],
        "warnings": [],
    }
    if survey:
        added = sum(w.surveyed for walls in walls_of for w in walls)
        if added:
            survey.notes.append(
                "%d wall(s) were not scanned and come from %s. Their thickness is assumed." % (added, survey.name)
            )
        result["survey"] = survey.describe(shift)
        result["warnings"] += survey.notes
        for note in survey.notes:
            log(note)
    for level, main in missing:
        result["warnings"].append(
            "No separate floor was found at the chosen level %.2f m, so its walls are on "
            "level %.2f m." % (level + shift[2], main + shift[2])
        )
    if levels:
        few = len(levels) - len(mains) - len(parts)
        if few > 0:
            result["warnings"].append("%d of the chosen levels had too few points above them." % few)
    if not storeys and not roofs:
        result["warnings"].append(
            "No floor was found. Check that the region includes a floor of at least "
            "%.0f m2 and the space above it." % settings.min_level_area
        )
    for number, (storey, walls, floors, columns, ceilings) in enumerate(
        zip(storeys, walls_of, floors_of, columns_of, ceilings_of), 1
    ):
        kinds = [opening.kind for wall in walls for opening in wall.openings]
        log(
            "Level %d: %d walls, %d doors, %d windows, %d columns, %d floor area(s), %d ceiling(s)"
            % (
                number,
                len(walls),
                kinds.count("door"),
                kinds.count("window"),
                len(columns),
                len(floors),
                len(ceilings),
            )
        )
        if levels and not storey.floor.area:
            result["warnings"].append(
                "Level %d: no floor was found within %.0f mm of the chosen level, so only walls "
                "are shown." % (number, settings.level_tolerance * 1000)
            )
        elif abs(storey.elevation - storey.floor.z) > 0.05:
            result["warnings"].append(
                "Level %d: the scanned floor is %.0f mm %s the chosen level."
                % (
                    number,
                    abs(storey.floor.z - storey.elevation) * 1000,
                    "above" if storey.floor.z > storey.elevation else "below",
                )
            )
        if not storey.ceiling_found:
            result["warnings"].append(
                "Level %d: no ceiling was found, so wall height comes from the highest "
                "points above the floor." % number
            )
        one_sided = sum(not w.two_sided and not w.surveyed for w in walls)
        if one_sided:
            result["warnings"].append(
                "Level %d: %d wall(s) were scanned from one side only, so their thickness "
                "is assumed." % (number, one_sided)
            )
        result["storeys"].append(
            {
                "elevation": float(storey.elevation + shift[2]),
                "height": float(storey.ceiling_z - storey.elevation),
                "ceiling_found": storey.ceiling_found,
                "annex": storey.room is not None,
                "slab_thickness": storey.slab_thickness,
                "floors": [[(loop + shift[:2]).tolist() for loop in loops] for loops in floors],
                "ceilings": [
                    {
                        "outline": [(loop + shift[:2]).tolist() for loop in ceiling.loops],
                        "elevation": round(float(ceiling.z + shift[2]), 3),
                        "seen": ceiling.seen,  # share of it that the scan shows
                        "soffit": ceiling.soffit,  # outside, under eaves or an overhang
                    }
                    for ceiling in ceilings
                ],
                "walls": [
                    {
                        "start": (w.start + shift[:2]).tolist(),
                        "end": (w.end + shift[:2]).tolist(),
                        # A point halfway along a curved wall, on its centre line like the ends.
                        "middle": (w.arc.at(w.length / 2) + shift[:2]).tolist() if w.arc else None,
                        "thickness": round(w.thickness, 4),
                        "thickness_measured": w.two_sided,
                        "coverage": round(w.coverage, 2),
                        "confidence": w.confidence,
                        "surveyed": w.surveyed,
                        "base": float(foot(w, storey) + shift[2]),
                        "height": round(wall_height(w, storey, roofs, maps), 3),
                        "under_roof": under_roof(w, storey, roofs),
                        "openings": [
                            {
                                "kind": o.kind,
                                "position": round((o.low + o.high) / 2, 3),  # centre, from the start
                                "width": round(o.width, 3),
                                "sill": round(o.sill, 3),  # above the wall's base
                                "height": round(o.head - o.sill, 3),
                                "confidence": o.confidence,
                            }
                            for o in w.openings
                        ],
                    }
                    for w in walls
                ],
                "columns": [
                    {
                        "centre": (c.centre + shift[:2]).tolist(),
                        "width": round(c.width, 3),
                        "depth": round(c.depth, 3),
                        "angle": float(c.angle),
                        "round": c.round,
                        "height": round(c.height, 3),
                        "confidence": c.confidence,
                    }
                    for c in columns
                ],
            }
        )
    return result


def foot(wall, storey):
    """Height at which a wall starts."""
    return storey.elevation if wall.base is None else wall.base


def is_column(wall, column):
    """True if a short wall is really the given column."""
    ends = np.array([wall.start, wall.end, wall.at(wall.length / 2)]) - column.centre
    return np.hypot(*ends.T).max() < np.hypot(column.width, column.depth) / 2 + 0.15


def tells_indoors(storey, rooms, closed):
    """True if walls closed off enough rooms to tell the house from its terraces."""
    seen = storey.floor.mask & rooms.covered
    return storey.ceiling_found and (closed & seen).sum() > 0.4 * seen.sum()


def trace_floors(points, storeys, walls_of, mains, maps, closed, grid, settings):
    """(floor outlines, the arcs in them) of every storey, fitted to the walls and to each other."""
    floors, arcs_of = [None] * len(storeys), [[] for _ in storeys]
    # Annexes first, so that the main floor can end where they begin.
    for k in sorted(range(len(storeys)), key=lambda k: storeys[k].room is None):
        storey, walls = storeys[k], walls_of[k]
        near = [
            j
            for j in range(len(storeys))
            if j != k and abs(storeys[j].floor.z - storey.floor.z) < SPLIT_LEVEL
        ]
        edges = []
        for wall in straight_pieces(w for j in near for w in walls_of[j]):
            for side in (-0.5, 0.5):
                shift = side * wall.thickness * wall.normal
                edges.append((wall.start + shift, wall.end + shift))
        for loop in (loop for j in near for loops in floors[j] or () for loop in loops):
            edges += list(zip(loop, np.roll(loop, -1, axis=0)))

        indoors, whole, slab = storey.room, storey.room is not None, None
        if storey.room is None:
            i = next(i for i, main in enumerate(mains) if main is storey)
            if i:
                # The ceiling of the rooms below shows that there is a floor above it.
                slab = maps[i - 1].ceiling < storey.floor.z - 0.05
                slab = ndimage.binary_closing(slab, iterations=int(0.3 / grid.cell))
            if storey.ceiling_found:
                indoors = maps[i].covered
                if tells_indoors(storey, maps[i], closed[i]):
                    indoors, whole = closed[i], i == 0
                for j in near:
                    if storeys[j].room is not None:
                        indoors = indoors & ~storeys[j].room
        others = np.zeros(grid.shape, bool)
        for j in near:
            if storeys[j].room is not None:
                others |= storeys[j].room
            else:
                others |= next(c for main, c in zip(mains, closed) if main is storeys[j])
        if indoors is not None:
            others &= ~indoors
        axis = main_axis(walls)
        shared = walls + [w for j in near for w in walls_of[j]] if indoors is not None else walls
        arcs_of[k] = wall_arcs(shared)
        floors[k] = trace_floor(
            points, storey, shared, axis, settings, grid, indoors, whole, edges, slab, others,
            list(arcs_of[k]), arcs_of[k],
        )
    return floors, arcs_of


def hand_over(storeys, walls_of, maps):
    """Move walls that stand around an annex, and not the main floor, to the annex."""
    for annex, own in zip(storeys, walls_of):
        if annex.room is None:
            continue
        for main, rooms, walls in zip(storeys, maps, walls_of):
            if abs(main.floor.z - annex.floor.z) >= SPLIT_LEVEL:
                continue
            level = rooms.covered & (np.abs(rooms.floor - main.floor.z) < FLOOR_STEP / 2)
            for wall in list(walls):
                inside = rooms.beside(wall, annex.room)
                side = int(np.argmax(inside))
                if (
                    wall.top is None
                    and inside[side] > 0.5
                    and rooms.beside(wall, level & ~annex.room)[1 - side] < 0.4
                ):
                    walls[:] = [w for w in walls if w is not wall]
                    wall.base = None
                    own.append(wall)
                elif wall.top is None and inside[side] > (
                    0.2 if main.elevation - annex.elevation < SMALL_STEP else 0.5
                ):
                    base = main.elevation if wall.base is None else wall.base
                    wall.base = min(base, annex.elevation)


def describe(roof, shift):
    plane = roof.plane
    down = (-plane.a / plane.slope, -plane.b / plane.slope) if plane.slope > 0.026 else None
    corners = roof.outline
    return {
        "outline": [
            [float(x + shift[0]), float(y + shift[1]), float(z + shift[2])]
            for (x, y), z in zip(corners, plane.z(corners))
        ],
        "slope": plane.slope if down else 0.0,  # rise over run
        "downhill": down,  # direction on plan, None for a flat roof
        "scanned_face": roof.scanned_face,
        "thickness": roof.thickness,
        "eaves": None if roof.eaves is None else float(roof.eaves + shift[2]),  # of the whole roof
        "seen": round(roof.seen, 2),  # share of it that the scan shows
    }


def _roof_heights(wall, roof):
    """Heights of the roof's lower face along the part of the wall beneath it."""
    line = wall.at(np.linspace(0.02, 0.98, 25) * wall.length)
    return roof.underside(line[roof.covers(line)])


def under_roof(wall, storey, roofs):
    """Indexes of the roofs that the wall should be attached to."""
    # Under a flat ceiling, a lower roof alongside is a verandah or deck.
    if storey.ceiling_found or wall.top is not None:
        return []
    found = []
    for index, roof in enumerate(roofs):
        z = _roof_heights(wall, roof)
        if len(z) >= 5 and z.min() > storey.floor.z + 0.3:
            found.append(index)
    return found


def wall_height(wall, storey, roofs, maps=()):
    """Up to the ceiling, or to the highest point where it meets a lower roof."""
    base = foot(wall, storey)
    if wall.top is not None:
        return float(wall.top - base)
    tops = [_roof_heights(wall, roofs[k]).max() for k in under_roof(wall, storey, roofs)]
    ceiling = storey.ceiling_z
    if storey.room is not None and storey.ceiling_found:
        # The rooms of an annex can have quite different ceilings.
        near = min(maps, key=lambda m: abs(m.level - storey.floor.z))
        ceiling = near.ceiling_beside(wall, storey.room, ceiling)
    top = min(ceiling, max(tops)) if tops else ceiling
    return float(top - base)

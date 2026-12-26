"""Works out which parts of a scan to read closely for lights, switches and power outlets.

They stand only millimetres off a wall, so the scan is read again there, much finer than for the
building itself. A patch is a box along one face of a wall, or under one ceiling, in metres:

kind     "wall", "ceiling", or "below" for the space under a ceiling
origin   a corner on the face of the wall or on the ceiling
along    direction of its long side on plan. across is the other one, for a wall out into the room
low      its corner nearest the origin, and high the opposite one, as (along, across, up)
spacing  between the points to read
storey   index of the storey in the result
item     index of the wall, or a list of indexes of ceilings
side     which face of the wall, 1 for the left one

Nothing here depends on Revit.
"""
from __future__ import division

import math

FINE, COARSE = 0.004, 0.015
WALL_BAND = (-0.03, 0.06)  # behind and in front of a wall face
WALL_HEIGHTS = (0.03, 1.90)  # above the foot of the wall
CEILING_BAND = (-0.18, 0.30)
BELOW_BAND = (-1.50, -0.10)
SHORTEST = 0.15
STEP = 0.10
SAME_HEIGHT = 0.03
BEYOND = 0.30  # the edge of a ceiling can be this far off


def _patch(kind, storey, item, side, origin, along, across, low, high, spacing):
    return {
        "kind": kind,
        "storey": storey,
        "item": item,
        "side": side,
        "origin": list(origin),
        "along": list(along),
        "across": list(across),
        "low": list(low),
        "high": list(high),
        "spacing": spacing,
    }


def wall_patches(result, minimum=0.0):
    """Two for each straight wall, one on either face."""
    patches = []
    for s, storey in enumerate(result["storeys"]):
        for w, wall in enumerate(storey["walls"]):
            (x0, y0), (x1, y1) = wall["start"], wall["end"]
            length = math.hypot(x1 - x0, y1 - y0)
            if wall.get("middle") or wall["confidence"] < minimum or length < SHORTEST:
                continue
            along = (x1 - x0) / length, (y1 - y0) / length
            for side in (1, -1):
                across = -side * along[1], side * along[0]
                half = wall["thickness"] / 2
                origin = x0 + half * across[0], y0 + half * across[1], wall["base"]
                top = min(WALL_HEIGHTS[1], wall["height"])
                patches.append(
                    _patch(
                        "wall", s, w, side, origin, along, across,
                        (0.0, WALL_BAND[0], WALL_HEIGHTS[0]), (length, WALL_BAND[1], top), FINE,
                    )
                )
    return patches


def _side_by_side(ceilings):
    """Groups of ceilings, as lists of indexes, that lie at one height. A room can have come out in several parts."""
    groups = []
    for c in sorted(range(len(ceilings)), key=lambda c: ceilings[c]["elevation"]):
        if groups and ceilings[c]["elevation"] - ceilings[groups[-1][0]]["elevation"] < SAME_HEIGHT:
            groups[-1].append(c)
        else:
            groups.append([c])
    return groups


def ceiling_patches(result):
    """Two for the ceilings at each height of a storey: the ceilings, and the space below where lights hang."""
    patches = []
    for s, storey in enumerate(result["storeys"]):
        ceilings = storey["ceilings"]
        for group in _side_by_side(ceilings):
            outlines = [ceilings[c]["outline"][0] for c in group]
            sides = [
                (math.hypot(q[0] - p[0], q[1] - p[1]), p, q)
                for outline in outlines
                for p, q in zip(outline, outline[1:] + outline[:1])
            ]
            length, p, q = max(sides)
            along = (q[0] - p[0]) / length, (q[1] - p[1]) / length
            across = -along[1], along[0]
            us = [x * along[0] + y * along[1] for outline in outlines for x, y in outline]
            vs = [x * across[0] + y * across[1] for outline in outlines for x, y in outline]
            u, v = min(us) - BEYOND, min(vs) - BEYOND
            heights = [ceilings[c]["elevation"] for c in group]
            origin = u * along[0] + v * across[0], u * along[1] + v * across[1], sum(heights) / len(heights)
            size = max(us) + BEYOND - u, max(vs) + BEYOND - v
            for kind, band, spacing in (("ceiling", CEILING_BAND, FINE), ("below", BELOW_BAND, COARSE)):
                patches.append(
                    _patch(
                        kind, s, group, 0, origin, along, across,
                        (0.0, 0.0, band[0]), (size[0], size[1], band[1]), spacing,
                    )
                )
    return patches


def _steps(low, high):
    count = max(1, int(math.ceil((high - low) / STEP)))
    return [low + (high - low) * k / count for k in range(count + 1)]


def clip(patches, contains):
    """The parts of the patches that lie in a region, such as a section box.

    contains(x, y, z) tells if a point in metres is in it. A patch stays a box, so it can reach out a little.
    """
    kept = []
    for patch in patches:
        axes = [0, 2] if patch["kind"] == "wall" else [0, 1]
        # The region may end right at the face, so a little in front of it counts too.
        front = (1, (0.0, 0.05)) if patch["kind"] == "wall" else (2, (0.0, -0.10, -0.30))
        found = []
        for a in _steps(patch["low"][axes[0]], patch["high"][axes[0]]):
            for b in _steps(patch["low"][axes[1]], patch["high"][axes[1]]):
                for away in front[1]:
                    local = [0.0, 0.0, 0.0]
                    local[axes[0]], local[axes[1]], local[front[0]] = a, b, away
                    if contains(*to_model(patch, local)):
                        found.append((a, b))
                        break
        if not found:
            continue
        low, high = list(patch["low"]), list(patch["high"])
        for k, axis in enumerate(axes):
            low[axis], high[axis] = min(f[k] for f in found), max(f[k] for f in found)
        if all(high[axis] - low[axis] >= SHORTEST for axis in axes):
            kept.append(dict(patch, low=low, high=high))
    return kept


def to_model(patch, local):
    """A point given along, across and up from the origin of a patch, as x, y, z."""
    (x, y, z), a, b = patch["origin"], patch["along"], patch["across"]
    u, v, w = local
    return x + u * a[0] + v * b[0], y + u * a[1] + v * b[1], z + w


WORDS = {"light": ("light", "lights"), "switch": ("switch", "switches"), "outlet": ("power outlet", "power outlets")}


def family_name(item):
    """Name for the family of an item. Items of one name are one family."""
    if item["kind"] != "light":
        size = "{:.0f} x {:.0f} mm".format(item["width"] * 1000, item["height"] * 1000)
        return "Existing {} {}".format({"switch": "Switch", "outlet": "Power Outlet"}[item["kind"]], size)
    name = {
        "downlight": "Downlight",
        "round": "Ceiling Light Round",
        "panel": "Ceiling Light Panel",
        "linear": "Ceiling Light Linear",
        "pendant": "Pendant Light",
    }[item["form"]]
    if item["round"]:
        size = "{:.0f} mm".format(item["width"] * 1000)
    else:
        size = "{:.0f} x {:.0f} mm".format(item["width"] * 1000, item["height"] * 1000)
    if item["depth"] > 0.012:
        size += " D{:.0f}".format(item["depth"] * 1000)
    if item["drop"]:
        size += " drop {:.0f}".format(item["drop"] * 1000)
    return "Existing {} {}".format(name, size)


def label(item):
    """One line for the list to choose from."""
    text = "{:03d}  {}".format(item["number"], item["name"])
    if item["above_floor"] is not None:
        text += ", {:.0f} mm above the floor".format(item["above_floor"] * 1000)
    return "{}, level {}{}".format(text, item["storey"] + 1, "" if item["sure"] else "  (doubtful)")


def fitting_parts(item):
    """The solids of a family, outwards from the face it sits on: "start", "end", "round", "width", "height"."""

    def part(start, end, width, height, is_round):
        return {"start": start, "end": end, "width": width, "height": height, "round": is_round}

    body = item["width"], item["height"], item["round"]
    if not item["drop"]:
        return [part(0.0, item["depth"], *body)]
    top = item["drop"]
    rose, cord = 0.02, 0.01
    parts = [part(top, top + item["depth"], *body)]
    if top > rose + 0.01:
        parts += [part(0.0, rose, 0.10, 0.10, True), part(rose, top, cord, cord, True)]
    return parts


def swapped(item):
    """A switch as an outlet, or the other way round."""
    kind = "outlet" if item["kind"] == "switch" else "switch"
    return dict(item, kind=kind, name={"switch": "Switch", "outlet": "Power outlet"}[kind])

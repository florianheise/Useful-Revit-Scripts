"""Works out where to read a scan for the finishes of a model, and how Revit has to draw them.

A surface is one face of a wall, floor, ceiling, roof or column, in metres:

id       names it for good: the element and the number of the face
role     "wall", "floor", "ceiling", "roof" or "column"
origin   where u and v are zero
axes     three unit vectors: u, level along the face, v, up it where it is not level, and n, out of the element
bend     None, or for a curved wall {"centre": [x, y], "radius", "out": 1 if the face looks away from the
         centre, else -1}. u then runs along the curve, from the origin.
loops    its outlines as (u, v), the openings among them
low, high  the corners round them, as (u, v)

Nothing here depends on Revit.
"""
from __future__ import division

import math

BAND = 0.05  # metres in front of and behind a face that are read
COARSE, FINE = 0.02, 0.004  # metres between points, for colours and for patterns
SHORTEST = 0.15  # faces narrower than this are edges and reveals
SMALLEST = 0.30  # square metres
STEP = 0.10
CHORD = 1.0  # longest straight piece that a curved face is read in


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def dot(a, b):
    return sum([p * q for p, q in zip(a, b)])


def unit(a):
    size = math.sqrt(dot(a, a))
    return [p / size for p in a]


def axes_of(normal, loops):
    """Directions of a flat face. loops are its outlines as x, y, z, for the direction of a level face."""
    n = unit(normal)
    if abs(n[2]) < 0.999:
        v = unit([-n[2] * n[0], -n[2] * n[1], 1 - n[2] * n[2]])
        return [cross(v, n), v, n]
    sides = [
        (math.hypot(q[0] - p[0], q[1] - p[1]), q[0] - p[0], q[1] - p[1])
        for loop in loops
        for p, q in zip(loop, loop[1:] + loop[:1])
    ]
    _, x, y = max(sides)
    u = unit([x, y, 0.0])
    return [u, cross(n, u), n]


def to_local(surface, p):
    """A point x, y, z as (u, v, height in front of the face)."""
    d = [a - b for a, b in zip(p, surface["origin"])]
    u, v, n = surface["axes"]
    bend = surface["bend"]
    if not bend:
        return [dot(d, u), dot(d, v), dot(d, n)]
    cx, cy = bend["centre"]
    x, y = p[0] - cx, p[1] - cy
    ox, oy = surface["origin"][0] - cx, surface["origin"][1] - cy
    angle = math.atan2(ox * y - oy * x, ox * x + oy * y)
    return [bend["out"] * angle * bend["radius"], d[2], bend["out"] * (math.hypot(x, y) - bend["radius"])]


def make_surface(name, role, normal, loops, bend=None):
    """A surface from the outlines of a face, or None if it is too small to matter.

    For a curved face normal is its direction halfway along.
    """
    loops = [loop for loop in loops if len(loop) >= 3]
    if not loops:
        return None
    surface = {"id": name, "role": role, "bend": bend, "axes": axes_of(normal, loops)}
    if bend:
        cx, cy = bend["centre"]
        reach = bend["radius"] * bend["out"]
        z = min([p[2] for loop in loops for p in loop])
        surface["origin"] = [cx + reach * normal[0], cy + reach * normal[1], z]
    else:
        surface["origin"] = list(loops[0][0])
    surface["loops"] = [[to_local(surface, p)[:2] for p in loop] for loop in loops]
    points = [p for loop in surface["loops"] for p in loop]
    surface["low"] = [min([p[k] for p in points]) for k in (0, 1)]
    surface["high"] = [max([p[k] for p in points]) for k in (0, 1)]
    surface["area"] = area_of(surface["loops"])
    if min([b - a for a, b in zip(surface["low"], surface["high"])]) < SHORTEST or surface["area"] < SMALLEST:
        return None
    return surface


def area_of(loops):
    """Area inside the largest loop, without the others."""
    areas = []
    for loop in loops:
        areas.append(abs(sum([p[0] * q[1] - q[0] * p[1] for p, q in zip(loop, loop[1:] + loop[:1])])) / 2)
    return 2 * max(areas) - sum(areas)


def same_place(a, b):
    """True if two surfaces of one name are still the same face."""
    near = max([abs(p - q) for p, q in zip(a["origin"], b["origin"])]) < 0.01
    return near and dot(a["axes"][2], b["axes"][2]) > 0.999 and abs(a["area"] - b["area"]) < 0.02 * b["area"] + 0.01


def _at(surface, u, v):
    """The point x, y, z on the face, and the three directions there."""
    bend, axes = surface["bend"], surface["axes"]
    if not bend:
        return [o + u * a + v * b for o, a, b in zip(surface["origin"], axes[0], axes[1])], axes
    angle = bend["out"] * u / bend["radius"]
    c, s = math.cos(angle), math.sin(angle)

    def turn(p):
        return [c * p[0] - s * p[1], s * p[0] + c * p[1], p[2]]

    n = turn(axes[2])
    reach = bend["radius"] * bend["out"]
    cx, cy = bend["centre"]
    return [cx + reach * n[0], cy + reach * n[1], surface["origin"][2] + v], [turn(axes[0]), axes[1], n]


def _span(low, high):
    count = max(1, int(math.ceil((high - low) / STEP)))
    return [low + (high - low) * k / count for k in range(count + 1)]


def _clip(surface, low, high, contains):
    """The part of a rectangle on a face that a region holds, or None."""
    found = []
    for u in _span(low[0], high[0]):
        for v in _span(low[1], high[1]):
            (x, y, z), (_, _, n) = _at(surface, u, v)
            # The region may end right at the face, so a little in front of it counts too.
            if contains(x, y, z) or contains(x + 0.03 * n[0], y + 0.03 * n[1], z + 0.03 * n[2]):
                found.append((u, v))
    if not found:
        return None
    low, high = [[pick([p[k] for p in found]) for k in (0, 1)] for pick in (min, max)]
    return (low, high) if min(high[0] - low[0], high[1] - low[1]) >= SHORTEST else None


def make_patches(surfaces, spacing, windows=None, contains=None):
    """The boxes to read for the surfaces, see patches.py. "surface" is the index of the surface.

    windows gives a rectangle (low, high) for each surface, or None to leave it out.
    contains(x, y, z) tells if a point is in the region to read, such as a section box.
    """
    patches = []
    for k, surface in enumerate(surfaces):
        part = windows[k] if windows else (surface["low"], surface["high"])
        if part and contains:
            part = _clip(surface, part[0], part[1], contains)
        if not part:
            continue
        low, high = part
        bend = surface["bend"]
        count = int(math.ceil((high[0] - low[0]) / CHORD)) if bend else 1
        width = (high[0] - low[0]) / count
        # A straight box has to be deeper by the rise of the curve.
        rise = bend["radius"] * (1 - math.cos(min(math.pi / 2, width / 2 / bend["radius"]))) if bend else 0.0
        for i in range(count):
            u = low[0] + width * (i + 0.5)
            origin, axes = _at(surface, u, low[1])
            behind = rise if bend and bend["out"] > 0 else 0.0
            patches.append(
                {
                    "surface": k,
                    "origin": origin,
                    "axes": axes,
                    "low": [-width / 2, 0.0, -BAND - behind],
                    "high": [width / 2, high[1] - low[1], BAND + rise - behind],
                    "spacing": spacing,
                }
            )
    return patches


# Revit's materials

FORBIDDEN = "\\:{}[]|;<>?`~"


def clean_name(name):
    """The name without what Revit does not allow in one."""
    return " ".join("".join([" " if c in FORBIDDEN else c for c in name]).split())


def pattern_name(pattern):
    sizes = ["{:.0f}".format(pattern[key] * 1000) for key in ("columns", "rows") if pattern[key]]
    form = "Brick" if pattern["stagger"] else "Tile" if len(sizes) == 2 else "Row" if pattern["rows"] else "Column"
    return "Existing {} {} mm".format(form, " x ".join(sizes))


def pattern_lines(pattern):
    """The lines of a pattern as (angle, distance between lines, shift, dashes), in radians and metres.

    Lines at angle 0 are level. dashes is None, or how long the line and the gap are.
    """
    rows, columns = pattern["rows"], pattern["columns"]
    lines = []
    if rows:
        lines.append((0.0, rows, 0.0, None))
    if columns and pattern["stagger"] and rows:
        lines.append((math.pi / 2, columns / 2, rows, (rows, rows)))
    elif columns:
        lines.append((math.pi / 2, columns, 0.0, None))
    return lines

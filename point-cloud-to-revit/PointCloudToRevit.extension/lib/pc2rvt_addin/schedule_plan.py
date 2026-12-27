"""The doors and windows of a whole building: which there are, and which of them match.

Nothing here depends on Revit. Lengths are in metres. Each item has its own axes, see
closeup.py of the engine: u along the wall from its middle, v to the left of that.
"""
from __future__ import division

import math

from pc2rvt_addin.plan import (
    CLEARANCE, STANDARD_HEIGHTS, STANDARD_LEAVES, along_wall, circle_through, nearest, round_size, standard_door,
    turned_window, unused_name,
)

BESIDE = 0.60  # metres of wall read beside an opening
ABOVE, BELOW = 0.40, 0.12
FLOOR_REACH = 1.0  # floors this close in height count for telling inside from outside
ALIKE = 0.020  # sizes that differ by less are the same type
ALIKE_PANES = 0.040
ROUGH = 0.050  # the same, for sizes that only Detect gave
WIDE = 1.25  # an opening wider than this has two leaves, or none
FIT = 0.150  # a type can be made this much larger or smaller than what was measured
SAME_PLACE = 0.35
PLAIN_DOOR = {
    "leaves": 1, "leaf_thickness": 0.035, "inset": 0.0, "hinge": "left", "trim_pull": None, "trim_push": None, "glass": None,
}
FRAME = 0.05


def _direction(wall, at):
    a, b = along_wall(wall, at - 0.05), along_wall(wall, at + 0.05)
    size = math.hypot(b[0] - a[0], b[1] - a[1])
    return [(b[0] - a[0]) / size, (b[1] - a[1]) / size]


def _inside(loops, x, y):
    """True if a point is in an area, which the first loop bounds and the others cut holes in."""
    odd = False
    for loop in loops:
        for k in range(len(loop)):
            (x0, y0), (x1, y1) = loop[k - 1][:2], loop[k][:2]
            if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
                odd = not odd
    return odd


def _outside(item, floors):
    """The side of the wall, 1 or -1 along v, that has no floor while the other has one. 0 if that does not tell."""
    (x, y), (dx, dy) = item["at"], item["along"]
    away = item["thickness"] / 2 + 0.35
    indoors = [any([_inside(loops, x - way * away * dy, y + way * away * dx) for loops in floors]) for way in (1, -1)]
    if indoors[0] == indoors[1]:
        return 0
    return -1 if indoors[0] else 1


def items_of(result):
    """The openings of a detection as items to look at closely, doors first on each level."""
    items = []
    for number, storey in enumerate(result["storeys"], 1):
        floors = [
            loops for other in result["storeys"] if abs(other["elevation"] - storey["elevation"]) < FLOOR_REACH
            for loops in other["floors"]
        ]
        for wall in storey["walls"]:
            row = sorted(wall["openings"], key=lambda o: o["position"])
            for k, o in enumerate(row):
                # The stretch of wall up to halfway to the next opening.
                left = right = None
                if k:
                    left = (row[k - 1]["position"] + row[k - 1]["width"] / 2 + o["position"] - o["width"] / 2) / 2
                if k + 1 < len(row):
                    right = (row[k + 1]["position"] - row[k + 1]["width"] / 2 + o["position"] + o["width"] / 2) / 2
                half = o["width"] / 2
                item = {
                    "kind": o["kind"], "storey": number, "elevation": storey["elevation"],
                    "at": list(along_wall(wall, o["position"])), "along": _direction(wall, o["position"]),
                    "width": o["width"], "height": o["height"], "sill": o["sill"], "base": wall["base"],
                    "thickness": wall["thickness"], "confidence": min(o["confidence"], wall["confidence"]),
                    "limits": [
                        -half - BESIDE if left is None else min(left - o["position"], -half),
                        half + BESIDE if right is None else max(right - o["position"], half),
                    ],
                }
                item["outside"] = _outside(item, floors)
                items.append(item)
    items.sort(key=lambda i: (i["storey"], i["kind"]))
    counts = {"door": 0, "window": 0}
    for k, item in enumerate(items, 1):
        counts[item["kind"]] += 1
        item["id"] = str(k)
        item["name"] = "{} {}".format("Door" if item["kind"] == "door" else "Window", counts[item["kind"]])
        item["twin"] = next((other["name"] for other in items[: k - 1] if _same_place(item, other)), None)
    return items


def _same_place(a, b):
    """True if two items are one opening, that was found in two walls."""
    apart = math.hypot(a["at"][0] - b["at"][0], a["at"][1] - b["at"][1])
    parallel = abs(a["along"][0] * b["along"][0] + a["along"][1] * b["along"][1]) > 0.9
    low = max(i["base"] + i["sill"] for i in (a, b))
    high = min(i["base"] + i["sill"] + i["height"] for i in (a, b))
    return a["kind"] == b["kind"] and apart < SAME_PLACE and parallel and high > low


def reading_box(item):
    """(low, high) corners, in the axes of the item, of the part of the scan to read finely."""
    half = item["width"] / 2 + BESIDE
    # An open leaf reaches as far into the room as the door is wide.
    deep = item["thickness"] / 2 + (min(item["width"], 1.1) + 0.15 if item["kind"] == "door" else 0.5)
    return (-half, -deep, -BELOW), (half, deep, item["sill"] + item["height"] + ABOVE)


# Types


def _looks(design, kind):
    """What two designs must have in common to be one type, as (exact, [measures that may differ a little])."""
    if kind == "door":
        glass = design["glass"]
        sides = sorted((glass["left"], glass["right"])) + [glass["sill"], glass["head"]] if glass else []
        return (design["leaves"], bool(glass)), sides
    panes = design["panes"]
    exact = [design["kind"], len(panes)]
    if design["kind"] == "sliding":
        nearest_sash = min(pane["front"] for pane in panes)
        exact += [pane["front"] - nearest_sash > 0.015 for pane in panes]
    return tuple(exact), [v for pane in panes for v in list(pane["low"]) + list(pane["high"])]


def _alike(a, b, kind):
    (exact_a, sizes_a), (exact_b, sizes_b) = _looks(a, kind), _looks(b, kind)
    if exact_a != exact_b or len(sizes_a) != len(sizes_b):
        return False
    return all([abs(p - q) < ALIKE_PANES for p, q in zip(sizes_a, sizes_b)])


def _middle(values):
    values = sorted(values)
    half = len(values) // 2
    return values[half] if len(values) % 2 else (values[half - 1] + values[half]) / 2


def _detail(design):
    """How much of a door or window was seen, to pick the best one as the pattern of its type."""
    return sum([1 for seen in design["measured"].values() if seen]) + 0.1 * design.get("fit", 0)


def _groups(items, found):
    """Items that match, as [[item, ...]], from what was measured. The largest group comes first."""
    groups = []
    for item in items:
        design, size = found[item["id"]]["design"], item["size"]
        for group in groups:
            first = group[0]
            if first["kind"] != item["kind"] or not _alike(design, found[first["id"]]["design"], item["kind"]):
                continue
            middle = [_middle([i["size"][k] for i in group]) for k in (0, 1)]
            if all([abs(a - b) < ALIKE for a, b in zip(size, middle)]):
                group.append(item)
                break
        else:
            groups.append([item])
    return sorted(groups, key=lambda g: (g[0]["kind"], -len(g)))


def _likely_size(item):
    """The size to make something that only Detect measured: for a door the standard leaf, if one is close."""
    width, height = item["size"]
    if item["kind"] == "door":
        leaf = nearest(width - CLEARANCE, STANDARD_LEAVES, lambda v: v)
        tall = nearest(height, STANDARD_HEIGHTS, lambda v: v)
        if abs(leaf + CLEARANCE - width) < ROUGH and abs(tall - height) < ROUGH:
            return [leaf, tall]
    return [round_size(width), round_size(height)]


def _millimetres(size):
    return "{:.0f} x {:.0f} mm".format(size[0] * 1000, size[1] * 1000)


def _facts(item, look):
    """What to tell about an item, and what to check."""
    facts, check = [], []
    found = _millimetres((item["width"], item["height"]))
    if not look["measured"]:
        facts.append("Detect found {}".format(found))
        check.append(look["reason"] or "It could not be measured closely.")
    else:
        design = look["design"]
        seen = design["measured"]
        facts.append("Measured {}".format(_millimetres(item["size"])))
        if item["kind"] == "door":
            if design["leaf"] == "missing":
                check.append("No leaf was found in the scan.")
            else:
                state = "closed" if design["leaf"] == "closed" else "open, {:.0f} degrees".format(design["open_angle"])
                facts.append("Leaf {}".format(state))
            if design["leaf"] != "missing" and not seen["swing"]:
                check.append("Which side it opens to was not seen.")
            if design["leaf"] != "missing" and not seen["hinge"]:
                check.append("The hinge side was not seen.")
        else:
            facts.append("Sill {:.0f} mm".format(item["low"] * 1000))
            if not (seen["width"] and seen["height"]):
                check.append("The edge of the frame was not seen on every side.")
            if not seen["inside"] and not item["outside"]:
                check.append("Which side is outside could not be told.")
    if item["twin"]:
        check.append("This looks like {} found a second time.".format(item["twin"]))
    return facts, check


def make_checklist(result, items, looks):
    """The list for the page, see checklist.py of the engine. looks holds the close look at each item, by id."""
    entries, types = [], []
    known = dict((item["id"], item) for item in items)
    for item in items:
        look = looks[item["id"]]
        design = look.get("design")
        item["size"] = [design["width"], design["height"]] if design else [item["width"], item["height"]]
        item["low"] = look["sill"] if design and item["kind"] == "window" else item["sill"]

    def add_type(kind, size, pattern, words):
        name = unused_name("Existing {} {}".format(words, _millimetres(size)), [t["name"] for t in types])
        types.append({
            "id": "t{}".format(len(types) + 1), "kind": kind, "name": name, "pattern": pattern,
            "sizes": [{"key": "width", "label": "Width", "value": size[0]}, {"key": "height", "label": "Height", "value": size[1]}],
        })
        return types[-1]

    type_of = {}
    measured = [i for i in items if looks[i["id"]]["measured"]]
    # A wide opening in which no leaf was seen is a passage or a sliding door.
    passages = [
        i["id"] for i in items
        if i["kind"] == "door" and i["size"][0] > WIDE
        and (i not in measured or looks[i["id"]]["design"]["leaf"] == "missing")
    ]
    for group in _groups([i for i in measured if i["id"] not in passages], looks):
        kind = group[0]["kind"]
        size = [_middle([i["size"][k] for i in group]) for k in (0, 1)]
        pattern = max(group, key=lambda i: _detail(looks[i["id"]]["design"]))
        design = looks[pattern["id"]]["design"]
        if kind == "door":
            size = standard_door(size[0], size[1], design["leaves"]) or [round_size(v, 0.005) for v in size]
            words = "Door" + (" Double" if design["leaves"] == 2 else "") + (" Glazed" if design["glass"] else "")
        else:
            size = [round_size(v, 0.005) for v in size]
            words = "Window" + (" Sliding" if design["kind"] == "sliding" else "")
        # Doors of slightly different widths can come from the same standard leaf.
        same = [
            t for t in types
            if t["kind"] == kind and _alike(looks[t["pattern"]]["design"], design, kind)
            and all([abs(s["value"] - v) < 0.001 for s, v in zip(t["sizes"], size)])
        ]
        made = same[0] if same else add_type(kind, size, pattern["id"], words)
        for item in group:
            type_of[item["id"]] = made["id"]
    for item in items:
        if item["id"] in type_of or item["id"] in passages:
            continue
        # Only Detect gave a size, so it joins the type of about that size.
        likely = _likely_size(item)

        def off(t):
            return max([abs(s["value"] - v) for s, v in zip(t["sizes"], likely)])

        near = nearest(0, [t for t in types if t["kind"] == item["kind"]], off)
        if near is None or off(near) > (ROUGH if near["pattern"] or item["kind"] == "window" else 0.005):
            near = add_type(
                item["kind"], likely, None, "Door" if item["kind"] == "door" else "Window"
            )
        type_of[item["id"]] = near["id"]

    for item in items:
        look = looks[item["id"]]
        facts, check = _facts(item, look)
        entry = {
            "id": item["id"], "kind": item["kind"], "name": item["name"], "storey": item["storey"], "at": item["at"], "along": item["along"],
            "ends": look["ends"], "faces": look["faces"], "size": item["size"], "low": item["low"], "base": item["base"],
            "type": type_of.get(item["id"]), "use": look["measured"] and not item["twin"],
            "measured": look["measured"], "facts": facts, "check": check,
        }
        if item["kind"] == "door":
            entry["leaves"] = look["design"]["leaves"] if look["measured"] else 1
            entry["hinge"], entry["opens"] = look.get("hinge", -1), look.get("opens", 1)
        else:
            entry["outside"] = _outside_of(item, look)
        entries.append(entry)
    return {
        "title": "Check the doors and windows", "plain": "Plain opening",
        "storeys": [
            {
                "name": "Level {}".format(number), "elevation": storey["elevation"],
                "walls": [dict((k, wall.get(k)) for k in ("start", "end", "middle", "thickness")) for wall in storey["walls"]],
            }
            for number, storey in enumerate(result["storeys"], 1)
        ],
        "types": types, "items": entries,
    }


def _outside_of(item, look):
    """The side of the wall that is outside. What the scan shows for certain comes first, then the floors."""
    if look["measured"] and look["design"]["measured"]["inside"]:
        return look["outside"]
    return item["outside"] or look.get("outside", 1)


# Building


def _plain_window(width, height):
    pane = {"low": [FRAME, FRAME], "high": [width - FRAME, height - FRAME], "front": 0.05, "back": 0.11, "glass": 0.08}
    return {
        "width": width, "height": height, "panes": [pane], "wall_thickness": 0.2, "seen_from": "inside",
        "trim_inside": None, "trim_outside": None, "kind": "fixed",
    }


def design_of(kind, checklist, looks):
    """(measurements to make a family from, note or None) for a type of the checked list.

    A door is given with its hinges on the left, so that one family serves both hands.
    """
    width, height = [size["value"] for size in kind["sizes"]]
    look = looks.get(kind.get("pattern") or "")
    design = look and look.get("design")
    note = None
    if design:
        off = max(abs(design["width"] - width), abs(design["height"] - height))
        if off > FIT:
            design = None
            note = "{} is much larger or smaller than what was measured, so it has a plain design.".format(kind["name"])
    if kind["kind"] == "door":
        design = dict(design or dict(PLAIN_DOOR, width=width, height=height))
        if design["hinge"] == "right":
            design["hinge"] = "left"
            if design["glass"]:
                design["glass"] = dict(design["glass"], left=design["glass"]["right"], right=design["glass"]["left"])
        return design, note
    if not design:
        return _plain_window(width, height), note
    item = next(i for i in checklist["items"] if i["id"] == kind["pattern"])
    if item["outside"] != look["outside"]:
        design = turned_window(design)
    return design, note


def _on_wall(wall, x, y):
    """(distance along, distance across, direction there, length) of a point beside a straight or curved wall."""
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    if not wall.get("middle"):
        length = math.hypot(x1 - x0, y1 - y0)
        dx, dy = (x1 - x0) / length, (y1 - y0) / length
        return (x - x0) * dx + (y - y0) * dy, (y - y0) * dx - (x - x0) * dy, (dx, dy), length
    xm, ym = wall["middle"]
    cx, cy, radius = circle_through((x0, y0), (xm, ym), (x1, y1))
    left = 1 if (xm - x0) * (y1 - y0) - (ym - y0) * (x1 - x0) > 0 else -1

    def turn(px, py):
        return (left * (math.atan2(py - cy, px - cx) - math.atan2(y0 - cy, x0 - cx))) % (2 * math.pi)

    angle, whole = turn(x, y), turn(x1, y1)
    if angle > math.pi + whole / 2:
        angle -= 2 * math.pi  # just before the start
    away = math.hypot(x - cx, y - cy)
    return angle * radius, left * (radius - away), (-left * (y - cy) / away, left * (x - cx) / away), whole * radius


def centre_of(item):
    """The middle of the opening on plan, between the faces of the wall."""
    u, v = sum(item["ends"]) / 2, sum(item["faces"]) / 2
    (x, y), (dx, dy) = item["at"], item["along"]
    return x + u * dx - v * dy, y + u * dy + v * dx


def wall_for(item, height, walls):
    """The wall that an item goes into, or None. walls have start, end, middle, thickness, base and top."""
    x, y = centre_of(item)
    z = item["base"] + item["low"] + height / 2
    best = None
    for wall in walls:
        if not wall["base"] - 0.05 < z < wall["top"] + 0.05:
            continue
        along, across, direction, length = _on_wall(wall, x, y)
        parallel = abs(direction[0] * item["along"][0] + direction[1] * item["along"][1])
        if parallel < 0.95 or not 0 < along < length or abs(across) > wall["thickness"] / 2 + 0.12:
            continue
        if best is None or abs(across) < best[0]:
            best = (abs(across), wall)
    return best and best[1]


def overlaps(wall, item, size, opening):
    """True if an opening that a wall already has takes up some of the place of an item."""
    x, y = centre_of(item)
    middle = _on_wall(wall, x, y)[0]
    low = item["base"] + item["low"] - wall["base"]
    wide = min(middle + size[0] / 2, opening["position"] + opening["width"] / 2) - max(
        middle - size[0] / 2, opening["position"] - opening["width"] / 2
    )
    tall = min(low + size[1], opening["sill"] + opening["height"]) - max(low, opening["sill"])
    return wide > 0.05 and tall > 0.05

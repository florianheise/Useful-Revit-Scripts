"""Works out names, profile lines and spacings for a handrail found in the scan. Nothing here needs Revit.

Lengths are in metres. A profile has its middle at x = 0 and its top at y = 0, because Revit
measures the height of a rail to its top.
"""
from __future__ import division

import math

KINDS = {
    "wall": "Handrail on wall",
    "balusters": "Balustrade with balusters",
    "panel": "Balustrade with panel",
    "posts": "Balustrade with posts",
    "rail": "Rail",
}
USUAL_SPACING = 1.0  # metres between brackets, where the scan does not show it
FULL_PATTERN = 40  # balusters between two posts that are still set out one by one


def _mm(metres):
    return "{:.0f}".format(round(metres * 1000))


def _whole(metres):
    """To the nearest millimetre. A scan is no better than that."""
    return round(metres * 1000) / 1000


def size_text(part, second="height"):
    if part["shape"] == "round":
        return "round {} mm".format(_mm(part["width"]))
    return "{} x {} mm".format(_mm(part["width"]), _mm(part[second]))


def profile_name(rail):
    """Name of the profile family. The same size always gives the same name, except for a traced shape."""
    shape = {"round": "", "oval": "oval ", "rounded": "", "rectangle": "", "traced": "traced "}[rail["shape"]]
    edge = " R{}".format(_mm(rail["radius"])) if rail["shape"] == "rounded" else ""
    source = "assumed" if rail.get("assumed") else "scan"
    return "Handrail {}{}{} ({})".format(shape, size_text(rail), edge, source)


def type_name(result):
    first = result["rails"][0]
    return "{}, {}, {} mm high ({})".format(
        KINDS[result["kind"]], size_text(first), _mm(first["top"]), "size assumed" if first.get("assumed") else "scan"
    )


def profile_parts(rail, lift=0.0, shortest=0.0008):
    """The closed outline as (start, middle, end). middle is None for a straight line, else a point on the arc.

    Runs counter-clockwise. lift moves it up.
    """
    if rail["shape"] == "traced":
        points = []
        for u, v in rail["outline"]:
            point = (-_mm_tenth(u), _mm_tenth(v))  # u is positive to the left
            if not points or math.hypot(point[0] - points[-1][0], point[1] - points[-1][1]) > shortest:
                points.append(point)
        while len(points) > 3 and math.hypot(points[0][0] - points[-1][0], points[0][1] - points[-1][1]) <= shortest:
            points.pop()
        points.reverse()  # turning left to right also turned the direction
        top = max(y for _, y in points)
        points = [(x, y - top + lift) for x, y in points]
        return [(a, None, b) for a, b in zip(points, points[1:] + points[:1])]
    width, height = _whole(rail["width"]), _whole(rail["height"])
    if rail["shape"] == "round":
        height = width
    a, b, middle = width / 2, height / 2, lift - height / 2
    if rail["shape"] == "round":
        ends = [(a, middle), (-a, middle)]
        return [(ends[0], (0.0, middle + a), ends[1]), (ends[1], (0.0, middle - a), ends[0])]
    radius = {"rounded": _whole(rail["radius"]), "oval": min(a, b)}.get(rail["shape"], 0.0)
    radius = min(radius, a, b)
    if radius < 0.002:
        corners = [(a, middle - b), (a, middle + b), (-a, middle + b), (-a, middle - b)]
        return [(p, None, q) for p, q in zip(corners, corners[1:] + corners[:1])]
    parts = []
    for k, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        x, y = sx * (a - radius), middle + sy * (b - radius)
        arc = [
            (x + radius * math.cos(angle), y + radius * math.sin(angle))
            for angle in (k * math.pi / 2, (k + 0.5) * math.pi / 2, (k + 1) * math.pi / 2)
        ]
        parts.append(tuple(arc))
    result = []
    for k, arc in enumerate(parts):
        result.append(arc)
        following = parts[(k + 1) % 4][0]
        if math.hypot(following[0] - arc[2][0], following[1] - arc[2][1]) > shortest:
            result.append((arc[2], None, following))
        else:
            # Without a straight piece between them, the arcs share an end.
            parts[(k + 1) % 4] = (arc[2],) + parts[(k + 1) % 4][1:]
    first = result[0]
    last = result[-1]
    result[-1] = (last[0], last[1], first[0])
    return result


def _mm_tenth(metres):
    return round(metres * 10000) / 10000


def with_height(result, top):
    """The result with the top rail at another height. The other parts move with it."""
    move = top - result["rails"][0]["top"]
    result = dict(result, rails=[dict(rail, top=rail["top"] + move) for rail in result["rails"]])
    if result["low_wall"]:
        result["low_wall"] += move
    return result


def tidy(result):
    """A copy in whole millimetres. Parts that are a hair off the centre line are put on it."""
    result = dict(result)

    def neat(part):
        part = dict(part)
        for key in ("top", "offset", "clearance", "spacing"):
            if part.get(key) is not None:
                part[key] = _whole(part[key])
        if abs(part["offset"]) < 0.005:
            part["offset"] = 0.0
        if part.get("supports") and part["supports"]["spacing"]:
            part["supports"] = dict(part["supports"], spacing=_whole(part["supports"]["spacing"]))
        return part

    result["rails"] = [neat(rail) for rail in result["rails"]]
    for key in ("posts", "balusters"):
        result[key] = result[key] and neat(result[key])
    return result


def rail_roles(result):
    """(top rail or None, handrails, other rails). Revit has room for two handrails."""
    rails = result["rails"]
    top = [rail for rail in rails if rail["role"] == "top"]
    hands = [rail for rail in rails if rail["role"] == "handrail"]
    others = [rail for rail in rails if rail["role"] == "rail"] + hands[2:]
    return (top[0] if top else None), hands[:2], others


def support_layout(rail, has_posts):
    """How the supports of a handrail repeat: ("posts", None) or ("distance", metres), and if that was seen."""
    supports = rail["supports"]
    if supports and supports["spacing"]:
        return "distance", supports["spacing"], True
    if has_posts:
        return "posts", None, True
    return "distance", USUAL_SPACING, False


def bottom_rail(others):
    """The rail that balusters stand on, or None if they stand on the floor."""
    low = [rail for rail in others if rail["top"] < 0.25]
    return min(low, key=lambda rail: rail["top"]) if low else None


def set_out(result):
    """How posts and balusters repeat: (pattern, posts at the ends).

    pattern is a list of ("post" or "baluster", distance from the one before).
    """
    posts, balusters = result["posts"], result["balusters"]
    spacing = balusters and balusters["spacing"]
    between = posts and posts["count"] > 1 and posts["spacing"]
    if posts and balusters and between:
        places = posts["places"]
        only_ends = posts["count"] == 2 and places[0] < 0.15 and result["length"] - places[-1] < 0.15
        # Two posts near both ends of the box say nothing about posts in between.
        if not only_ends:
            count = int(round(between / spacing)) if spacing else 0
            if 2 <= count <= FULL_PATTERN:
                step = between / count
                return [("baluster", step)] * (count - 1) + [("post", step)], True
    if spacing:
        return [("baluster", spacing)], bool(posts)
    if between:
        return [("post", between)], True
    return [], bool(posts)


def describe(result):
    """What was found, line by line, for the question before creating."""
    names = {"top": "Top rail", "handrail": "Handrail", "rail": "Intermediate rail"}
    lines = [KINDS[result["kind"]]]
    for rail in result["rails"]:
        size = profile_name(rail)[9:].replace(" (scan)", "").replace("(assumed)", "(size assumed)")
        lines.append("{}: {}, top at {} mm".format(names[rail["role"]], size, _mm(rail["top"])))
        if rail["supports"]:
            spacing = " at {} mm".format(_mm(rail["supports"]["spacing"])) if rail["supports"]["spacing"] else ""
            lines.append("Brackets: {}{}".format(rail["supports"]["count"], spacing))
    for key, title in (("posts", "Posts"), ("balusters", "Balusters")):
        part = result[key]
        if part:
            spacing = " at {} mm".format(_mm(part["spacing"])) if part["spacing"] else ""
            size = size_text(part, "depth") + (" (size assumed)" if part.get("assumed") else "")
            lines.append("{}: {}{}".format(title, size, spacing))
    if result["low_wall"]:
        lines.append("Stands on a low wall, {} mm high".format(_mm(result["low_wall"])))
    if result["kind"] == "wall":
        lines.append("Clear gap to the wall: {} mm".format(_mm(result["rails"][0]["clearance"])))
    return lines

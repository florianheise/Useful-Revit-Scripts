"""Measures one door that was isolated in the scan, to make a door family of it.

Usage: python -m pc2rvt.door <job folder>

Reads points.f32 and job.json, see job.py, and writes door.json and door.html.

A door is described as it is seen by someone on the side that it opens to, the
"pull" side. Lengths are metres. Heights count from the floor.
"""

import json
import os
import sys

import numpy as np

from .door_leaf import closed_leaf, handle_side, open_leaf
from .door_preview import write_door_preview
from .door_wall import faces_of, find_heads, find_sides, floor_of, in_wall_frames, trim_of
from .geometry import thin
from .job import load_points

SPACING = 0.004
WIDEST_LEAF = 1.25  # a wider opening is taken to have two leaves
ASSUMED_LEAF = 0.035
ASSUMED_WALL = 0.11
CLEAR = 1.6  # least fit, without a leaf, for an opening to be a door
STOP = 0.012  # usual size of a door stop
SAME = 0.008  # smaller differences in width say nothing about the rebate
MIN_WIDTH, MIN_HEIGHT = 0.50, 1.75
TOO_FEW = (
    "No door could be made out. Set the section box around one door, with at least 100 mm of wall "
    "showing on both sides of it and above it, and with the floor."
)


def measure_door(points, frames=None):
    """The measurements of the door in these points, see the module. Raises ValueError without a door.

    frames gives the directions that the wall can have, if they are known. Otherwise they are found.
    """
    if len(points) < 2000:
        raise ValueError(TOO_FEW)
    points = thin(points, SPACING)
    floor, floor_seen = floor_of(points)
    best, reason = None, None
    for frame in frames or in_wall_frames(points, floor):
        try:
            door = _measure(frame.local(points, floor), frame)
        except ValueError as error:
            reason = reason or error
            continue
        if best is None or door["fit"] > best["fit"]:
            best = door
    if best is None:
        raise reason or ValueError(TOO_FEW)
    if best["leaf"] == "missing" and best["fit"] < CLEAR:
        raise ValueError(TOO_FEW)  # a cupboard, or an open leaf without its wall
    if not floor_seen:
        best["notes"].append("The floor was not seen, so the height counts from the lowest point.")
    best["floor"] = float(floor)
    return best


def _measure(p, frame):
    """Measure a door from points along the wall, across it and above the floor."""
    faces = faces_of(p)
    if faces is None:
        raise ValueError(TOO_FEW)
    sides = find_sides(p, faces)
    seen = [side for side in sides if side.opening]
    if not seen:
        raise ValueError(TOO_FEW)
    # The rebate for the leaf makes the opening wider on the side that the door opens to.
    widest = max(seen, key=lambda side: side.opening[1] - side.opening[0])
    low, high = widest.opening
    if high - low < MIN_WIDTH:
        raise ValueError(TOO_FEW)
    heads = find_heads(p, sides, low, high)
    head = max((h for h in heads if h is not None), default=0)
    if head < MIN_HEIGHT:
        raise ValueError(
            "The top of the door could not be found. Let the section box show at least 100 mm of wall above it."
        )
    notes, measured = [], {"width": True, "height": True}
    wall = abs(sides[0].face - sides[1].face) if len(sides) == 2 else None
    behind = wall or 0.6

    pull, state, thickness, inset, hinge, angle = None, "missing", None, None, None, 90.0
    leaves = 2 if high - low > WIDEST_LEAF else 1
    glass = None
    swung = open_leaf(p, sides, low, high, head, leaves)
    if swung:
        state, pull, hinge, angle, thickness = "open", swung.side, swung.hinge, swung.angle, swung.thickness
    else:
        leaf = closed_leaf(p, sides[0], low, high, head, behind)
        if leaf:
            state, thickness, glass = "closed", leaf.thickness, leaf.glass
            pull, inset = _pull_of_closed(sides, leaf, wall, thickness or ASSUMED_LEAF)
            hinge = handle_side(p, sides[0], leaf, low, high)
            if hinge is not None:
                hinge = -hinge
    at_stops = 0
    if pull is not None:
        low, high, head, at_stops = _in_rebate(sides, heads, pull)
    if pull is None and len(seen) == 2 and all(side.reveal for side in seen):
        gain = [side.opening[1] - side.opening[0] for side in sides]
        if abs(gain[0] - gain[1]) > SAME:
            pull = int(gain[1] > gain[0])

    measured.update(
        wall_thickness=wall is not None,
        leaf_thickness=thickness is not None,
        swing=pull is not None,
        hinge=hinge is not None or leaves == 2,
        inset=inset is not None,
    )
    if state == "missing":
        notes.append("No door leaf was found in the scan. The family gets a plain one.")
    if pull is None:
        notes.append("Which side the door opens to could not be seen. Flip it in Revit if it is wrong.")
        pull = 0
    if hinge is None:
        if leaves == 1:
            notes.append("Which side the hinges are on could not be seen. Flip it in Revit if it is wrong.")
        hinge = -1
    if wall is None:
        notes.append("Only one side of the wall was scanned, so what the other side looks like is not known.")
    if leaves == 2:
        if glass:
            glass = None
            notes.append("Glass in double doors is not made.")
        notes.append("The opening is {:.2f} m wide, so it is taken as a double door.".format(high - low))
    if at_stops:
        notes.append(
            "Part of the frame was only seen from the other side, where the door stops narrow it. "
            "12 mm was added there for each stop, {:.0f} mm to the width.".format(12 * at_stops)
        )
    if any(side.hidden for side in sides):
        notes.append("The open leaf hides one side of the frame, so the width can be 10 mm or more off.")
    if not measured["leaf_thickness"]:
        notes.append("The thickness of the leaf could not be measured and is taken as 35 mm.")

    trims = [trim_of(p, side, low, high, head) for side in sides] + [None]
    if wall is None and trims[0]:
        trims[1] = trims[0]
        notes.append("The other side gets the same architrave.")
    # Someone in front of the wall sees its axis run to the left, and from behind it to the right.
    outward = sides[pull].out if pull < len(sides) else -sides[0].out
    seen_from_front = outward > 0
    hinge_left = (hinge > 0) == seen_from_front
    fit = sum(side.score for side in sides) + (0.5 if wall else 0) + (0.5 if state != "missing" else 0)
    return {
        "width": float(high - low),
        "height": float(head),
        "wall_thickness": float(wall) if wall else ASSUMED_WALL,
        "leaves": leaves,
        "leaf": state,
        "leaf_thickness": float(thickness or ASSUMED_LEAF),
        "inset": float(max(inset or 0.0, 0.0)),
        "open_angle": float(angle),
        "hinge": "left" if hinge_left else "right",
        "trim_pull": trims[pull],
        "trim_push": trims[1 - pull],
        "glass": glass and _seen_from(glass, seen_from_front),
        "measured": measured,
        "notes": notes,
        "fit": float(fit),
        "place": {
            "start": frame.at(low, sides[0].face).tolist(),
            "end": frame.at(high, sides[0].face).tolist(),
            "low": float(low),
            "high": float(high),
            "faces": [float(side.face) for side in sides],
            "out": [int(side.out) for side in sides],
            "pull": pull,
            "hinge": int(hinge),
        },
        "frame": frame,
    }


def _in_rebate(sides, heads, pull):
    """(low, high, head, number of upright stops allowed for) of the frame on the side that the leaf closes into.

    What was not seen there is taken from the other side, where a stop stands in front of it.
    """
    here = sides[pull] if pull < len(sides) and sides[pull].opening else None
    push = 1 - pull if len(sides) == 2 else 0
    edges, stops = [], 0
    for k, way in ((0, -1), (1, 1)):
        # Narrower than behind the stops, this is not the frame but an open leaf in front of it.
        leaf = (
            here and push != pull and sides[push].opening and not here.exact[k]
            and way * (sides[push].opening[k] - here.opening[k]) > SAME
        )
        if here and not here.borrowed[k] and not leaf:
            edges.append(here.opening[k])
        elif sides[push].opening:
            edges.append(sides[push].opening[k] + way * STOP)
            stops += 1
        else:
            edges.append(here.opening[k])
    head = heads[pull] if here else None
    if head is None:
        head = heads[push] + (0 if push == pull else STOP)
    return edges[0], edges[1], head, stops


def _pull_of_closed(sides, leaf, wall, thickness):
    """(side that a closed door opens to, distance of the leaf behind that face), None where not known."""
    if leaf.near < 0.03:
        return 0, leaf.near
    if wall is None:
        # Seen from the side it opens away from. The other face is hidden.
        return 1, None
    from_back = wall - (leaf.far if leaf.far is not None else leaf.near + thickness)
    return (0, leaf.near) if leaf.near <= from_back else (1, from_back)


def _seen_from(glass, front):
    """Edges of the glass from the left and right edge of the opening, for someone on the pull side."""
    first, last = glass["from_low"], glass["from_high"]
    return {
        "left": last if front else first,
        "right": first if front else last,
        "sill": glass["sill"],
        "head": glass["head"],
    }


def run(folder, log=print):
    points = load_points(folder)
    log("%d points read" % len(points))
    door = measure_door(points)
    frame = door.pop("frame")
    write_door_preview(os.path.join(folder, "door.html"), frame.local(points, door["floor"]), door)
    target = os.path.join(folder, "door.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(door, f, indent=1)
    os.replace(target + ".tmp", target)
    return door


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))

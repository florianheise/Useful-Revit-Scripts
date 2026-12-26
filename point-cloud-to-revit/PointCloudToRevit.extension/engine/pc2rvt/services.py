"""Finds lights, switches and power outlets where the add-on read the scan closely.

Usage: python -m pc2rvt.services <job folder>

services.json  written by the add-on: {"transform": 3 rows of 4, "colours": true or false,
               "swapped": true if blue comes before red, "result": the detection of the building,
               "patches": see services_plan.py of the add-on, each with "start" and "count" of its points}
patches.bin    their points: X, Y, Z as float32 in cloud coordinates, then four bytes of colour
found.json     written here: {"items": [...], "notes": [...]}, see _item
services.html  a plan and a picture of every item, to check them
"""

import json
import os
import sys

import numpy as np

from .ceiling_lights import find_ceiling_lights, find_pendants
from .geometry import inside
from .plates import SURE, find_plates, judge, usual_size
from .services_page import crop, write_page

RECORD = np.dtype([("xyz", "<f4", 3), ("colour", "u1", 4)])
TOO_COARSE = 0.012  # metres between points, beyond which a plate cannot be told from noise
TOO_ROUGH = 0.004
SAME_PLACE = 0.10
BEYOND = 0.30  # metres that the outline of a ceiling can be short
LEAST_CONFIDENCE = 0.35
ORDER = {"light": 0, "switch": 1, "outlet": 2}
NAMES = {
    "switch": "Switch",
    "outlet": "Power outlet",
    "downlight": "Downlight",
    "round": "Round ceiling light",
    "panel": "Panel light",
    "linear": "Linear light",
    "pendant": "Pendant light",
}


def local_points(patch, points):
    """Points in model metres as (along, across, up) from the origin of a patch."""
    d = points - np.array(patch["origin"])
    along, across = np.array(patch["along"]), np.array(patch["across"])
    return np.stack([d[:, :2] @ along, d[:, :2] @ across, d[:, 2]], axis=1)


def _item(patch, kind, form, name, place, facing, along, sizes, confidence, note, picture):
    width, height, depth, drop, is_round = sizes
    return {
        "kind": kind,  # "light", "switch" or "outlet"
        "form": form,  # of a light: "downlight", "round", "panel", "linear" or "pendant"
        "name": name,
        "place": [round(float(x), 4) for x in place],  # its middle, on the face of the wall or ceiling
        "facing": [float(x) for x in facing],  # away from the wall or ceiling
        "along": [float(x) for x in along],  # direction of its width
        "width": round(float(width), 3),
        "height": round(float(height), 3),  # up the wall, or the shorter side on a ceiling
        "depth": round(float(depth), 3),
        "drop": round(float(drop), 2),  # from the ceiling to the top of a pendant's shade
        "round": is_round,
        "storey": patch["storey"],
        "item": patch["item"],
        "confidence": confidence,
        "sure": confidence >= SURE,
        "note": note,
        "picture": picture,
    }


def _on_wall(patch, p, rgb, result):
    storey = result["storeys"][patch["storey"]]
    wall = storey["walls"][patch["item"]]
    low, high = patch["low"], patch["high"]
    plates, relief, way = find_plates(p[:, 0] - low[0], p[:, 2] - low[2], p[:, 1], rgb, (high[0] - low[0], high[2] - low[2]))
    items = []
    doors = [o for o in wall["openings"] if o["kind"] == "door"]
    length = np.hypot(*np.subtract(wall["end"], wall["start"]))
    for plate in plates:
        u, z = plate["u"] + low[0], plate["v"] + low[2]
        # Doors are measured along the wall as this patch is.
        gaps = [abs(u - d["position"]) - d["width"] / 2 for d in doors]
        # A door in the wall round the corner has its switch here too.
        gaps += _corner_gaps(storey, wall, u, length)
        above = z + patch["origin"][2] - storey["elevation"]
        if any(-0.03 > g for g in gaps[: len(doors)]) and above < 2.0:
            continue  # on the door itself, such as a lock
        kind, confidence, note = judge(plate, above, min(gaps) if gaps else None)
        width, height, _ = usual_size(plate["width"], plate["height"])
        half = np.array([plate["width"], plate["height"]]) / 2
        turn = patch["side"] * way > 0  # seen from the room, the wall then runs from right to left
        picture = crop(relief, (plate["u"], plate["v"]), half, turn)
        place = np.append(np.array(patch["origin"][:2]) + u * np.array(patch["along"]), z + patch["origin"][2])
        across, along = way * np.append(patch["across"], 0), np.append(patch["along"], 0)
        depth = min(0.03, max(0.005, plate["depth"]))
        items.append(
            _item(patch, kind, None, NAMES[kind], place, across, along, (width, height, depth, 0, False), confidence, note, picture)
        )
        items[-1]["above_floor"] = round(float(above), 3)
    return items, relief


def _corner_gaps(storey, wall, u, length):
    """Distance round a corner to doors in the walls that end at this one."""
    gaps = []
    ends = np.array([wall["start"], wall["end"]], float)
    way = (ends[1] - ends[0]) / length
    here = ends[0] + u * way
    for other in storey["walls"]:
        if other is wall or other.get("middle"):
            continue
        a, b = np.array(other["start"], float), np.array(other["end"], float)
        size = np.hypot(*(b - a))
        for door in other["openings"]:
            if door["kind"] == "door" and size:
                middle = a + (b - a) / size * door["position"]
                gaps.append(np.hypot(*(middle - here)) - door["width"] / 2)
    return gaps


def _within(patch, result):
    """Tells which points on plan, along and across a patch, lie under its ceilings, or up to `beyond` outside."""
    ceilings = result["storeys"][patch["storey"]]["ceilings"]
    axes = np.array([patch["along"], patch["across"]])
    outlines = [
        [(np.array(loop, float) - patch["origin"][:2]) @ axes.T for loop in ceilings[c]["outline"]] for c in patch["item"]
    ]

    def check(uv, beyond=0.0):
        good = np.zeros(len(uv), bool)
        for loops in outlines:
            here = inside(loops[0], uv)
            for hole in loops[1:]:
                here &= ~inside(hole, uv)
            good |= here
            if beyond:
                for a, b in zip(loops[0], np.roll(loops[0], -1, axis=0)):
                    side = b - a
                    t = np.clip((uv - a) @ side / max(side @ side, 1e-9), 0, 1)
                    good |= ((uv - a - t[:, None] * side) ** 2).sum(axis=1) < beyond**2
        return good

    return check


def _on_ceiling(patch, p, rgb, result):
    low, high = np.array(patch["low"]), np.array(patch["high"])
    within = _within(patch, result)
    size = high[:2] - low[:2]

    def check(uv, beyond=0.0):
        return within(uv + low[:2], beyond)

    relief = None
    if patch["kind"] == "ceiling":
        keep = check(p[:, :2] - low[:2], BEYOND)
        p, rgb = p[keep], None if rgb is None else rgb[keep]
        lights, relief = find_ceiling_lights(p[:, 0] - low[0], p[:, 1] - low[1], p[:, 2], rgb, size)
    else:
        lights = find_pendants(p[:, 0] - low[0], p[:, 1] - low[1], p[:, 2], check, low[2])
    along, across = np.array(patch["along"]), np.array(patch["across"])
    floor = result["storeys"][patch["storey"]]["elevation"]
    items = []
    for light in lights:
        u, v = light["u"] + low[0], light["v"] + low[1]
        place = np.append(np.array(patch["origin"][:2]) + u * along + v * across, patch["origin"][2])
        way = np.append(np.cos(light["angle"]) * along + np.sin(light["angle"]) * across, 0)
        reach = np.array([max(light["width"], light["height"])] * 2) / 2
        picture = crop(relief, (light["u"], light["v"]), reach, False) if relief else None
        step = 0.005 if light["form"] in ("downlight", "round") else 0.01
        sizes = [round(light[k] / step) * step for k in ("width", "height", "depth")]
        if light["form"] != "pendant" and light["depth"] < 0.012:
            sizes[2] = 0.005  # a trim or a cover, level with the ceiling
        item = _item(
            patch, "light", light["form"], NAMES[light["form"]], place, (0, 0, -1), way,
            (*sizes, light["drop"], light["round"]), light["confidence"], light["note"], picture,
        )
        item["above_floor"] = round(float(place[2] - floor - light["drop"] - light["depth"]), 3)
        items.append(item)
    return items, relief


def find_services(patches, result):
    """(items, notes). patches gives (patch, points in model metres, their colours or None)."""
    items, coarse, rough, read = [], 0, 0, 0
    for patch, points, rgb in patches:
        p = local_points(patch, points)
        find = _on_wall if patch["kind"] == "wall" else _on_ceiling
        found, relief = find(patch, p, rgb, result)
        items += found
        if patch["kind"] == "wall" and relief.count >= 500:
            read += 1
            coarse += relief.spacing > TOO_COARSE
            rough += relief.noise > TOO_ROUGH
    items = [item for item in items if item["confidence"] >= LEAST_CONFIDENCE]
    kept = []
    # The cord of a pendant can look like a small light on the ceiling, so pendants go first.
    for item in sorted(items, key=lambda item: (item["form"] != "pendant", -item["confidence"])):
        if all(np.linalg.norm(np.subtract(item["place"], k["place"])) > max(SAME_PLACE, k["width"] / 2) for k in kept):
            kept.append(item)
    kept.sort(key=lambda item: (item["storey"], ORDER[item["kind"]], not item["sure"], item["place"][0], item["place"][1]))
    for number, item in enumerate(kept, 1):
        item["number"] = number
    notes = []
    if read and coarse:
        notes.append(
            "%d of %d wall faces have a point only every %.0f mm or more. Switches and outlets there are likely to be missed."
            % (coarse, read, TOO_COARSE * 1000)
        )
    if read and rough:
        notes.append(
            "On %d of %d wall faces the scan is too uneven to show a plate by its thickness." % (rough, read)
        )
    return kept, notes


def read_patches(folder, job):
    data = np.memmap(os.path.join(folder, "patches.bin"), RECORD, "r")
    matrix = np.array(job["transform"], float)
    for patch in job["patches"]:
        if not patch["count"]:
            continue
        part = np.array(data[patch["start"] : patch["start"] + patch["count"]])
        rgb = None
        if job["colours"]:
            rgb = part["colour"][:, 2::-1] if job["swapped"] else part["colour"][:, :3]
        yield patch, part["xyz"].astype(float) @ matrix[:, :3].T + matrix[:, 3], rgb


def run(folder):
    with open(os.path.join(folder, "services.json"), encoding="utf-8") as f:
        job = json.load(f)
    items, notes = find_services(read_patches(folder, job), job["result"])
    if not job["colours"]:
        notes.append("The scan has no colour, so only the shape was used.")
    write_page(os.path.join(folder, "services.html"), items, notes, job["result"])
    for item in items:
        del item["picture"]
    target = os.path.join(folder, "found.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"items": items, "notes": notes}, f, indent=1)
    os.replace(target + ".tmp", target)
    return items


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit("The search failed: %s" % error)

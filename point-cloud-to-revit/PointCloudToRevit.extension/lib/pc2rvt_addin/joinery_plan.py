# -*- coding: utf-8 -*-
"""Which families and types a list of joinery units needs. Nothing here depends on Revit.

A unit is a dictionary from joinery.json, see joinery.py of the engine. Lengths are in metres.
"""
from __future__ import division

import math

from pc2rvt_addin.plan import round_size

NAMES = {
    "base": "Base Unit",
    "tall": "Tall Unit",
    "overhead": "Wall Unit",
    "shelves": "Shelves",
    "island": "Island",
}
SAME = 0.015  # units whose sizes differ by less share a type
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
BOARD = 0.018
LEAST_BOARD = 0.05  # least height between two shelves


def shelves_of(unit):
    """Heights of the tops of the shelves above the foot of the unit, without its top board."""
    height, kept = unit["top"] - unit["bottom"], []
    for z in sorted(unit["shelves"]):
        z = max(z - unit["bottom"], BOARD)
        if z < height - LEAST_BOARD and (not kept or z > kept[-1] + LEAST_BOARD):
            kept.append(z)
    return kept[: len(LETTERS)]


def family_name(unit):
    """Units with the same parts share a family, whatever their sizes."""
    name = "Existing " + NAMES[unit["kind"]]
    if unit["kind"] == "shelves":
        count = len(shelves_of(unit)) + 1
        return "{} {} {}".format(name, count, "Board" if count == 1 else "Boards")
    if unit["kind"] in ("base", "island") and not unit["benchtop"]:
        name += " No Benchtop"
    if unit["bottom"] < 0.001 and not unit["kick"]:
        name += " No Kickboard"
    return name


def lengths_of(unit, step=0.005):
    """[(parameter, metres)] that a type of the family has, besides Width, Depth and Height."""
    lengths = []
    if unit["kind"] == "shelves":
        lengths.append(("Board Thickness", BOARD))
        lengths += [("Shelf {} Height".format(LETTERS[k]), z) for k, z in enumerate(shelves_of(unit))]
        return [(name, max(round_size(value, step), 0.005) if name != "Board Thickness" else value) for name, value in lengths]
    if unit["benchtop"]:
        lengths.append(("Benchtop Thickness", unit["benchtop"]["thickness"]))
        lengths.append(("Benchtop Overhang", unit["benchtop"]["overhang"]))
    if unit["kick"]:
        lengths.append(("Kickboard Height", unit["kick"]["height"]))
        lengths.append(("Kickboard Setback", unit["kick"]["setback"]))
    if unit["kind"] == "island":
        lengths.append(("Back Overhang", unit.get("back_overhang") or 0.0))
    return [
        (name, round_size(value, step) if name == "Back Overhang" else max(round_size(value, step), 0.005))
        for name, value in lengths
    ]


def group_types(units, step=0.005):
    """Units as types: [{"family", "type", "size": (width, depth, height), "lengths", "units"}].

    Nearly equal units share a type, which has their average size.
    """
    groups = []
    for unit in sorted(units, key=lambda u: (family_name(u), -u["width"])):
        name = family_name(unit)
        size = unit["width"], unit["depth"], unit["top"] - unit["bottom"]
        extra = [value for _, value in lengths_of(unit)]
        for group in groups:
            alike = all(abs(a - b) < SAME for a, b in zip(size + tuple(extra), group["first"]))
            if group["family"] == name and alike:
                group["units"].append(unit)
                break
        else:
            groups.append({"family": name, "first": size + tuple(extra), "units": [unit]})
    names = set()
    for group in groups:
        count = len(group["units"])
        sizes = [(u["width"], u["depth"], u["top"] - u["bottom"]) for u in group["units"]]
        group["size"] = tuple(round_size(sum(s[k] for s in sizes) / count, step) for k in range(3))
        group["lengths"] = lengths_of(group["units"][0], step)
        del group["first"]
        base = type_label(group["size"])
        name, number = base, 1
        while (group["family"], name) in names:  # the same size, but another kickboard or benchtop
            number += 1
            name = "{} ({})".format(base, number)
        names.add((group["family"], name))
        group["type"] = name
    return groups


def type_label(size):
    """Width x depth x height in mm."""
    return " x ".join("{:.0f}".format(value * 1000) for value in size) + " mm"


def label(unit):
    """How a unit is called in the list to choose from."""
    text = "{:.0f}. {}, {}".format(
        unit["number"], NAMES[unit["kind"]].lower(), type_label((unit["width"], unit["depth"], unit["top"] - unit["bottom"]))
    )
    if unit["bottom"] > 0.05:
        text += ", {:.0f} mm above the floor".format(unit["bottom"] * 1000)
    return text + ", confidence {:.2f}".format(unit["confidence"])


def place_of(unit):
    """((x, y, z) of the middle of its back at the foot, angle to turn a family whose front faces -Y)."""
    x, y = [(unit["start"][k] + unit["end"][k]) / 2 for k in (0, 1)]
    return (x, y, unit["elevation"] + unit["bottom"]), math.atan2(unit["out"][1], unit["out"][0]) + math.pi / 2

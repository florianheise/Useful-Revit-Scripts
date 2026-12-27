# -*- coding: utf-8 -*-
"""Makes a loadable door family from the measurements of an isolated door, see door.py of the engine."""
from __future__ import division

from Autodesk.Revit import DB

from pc2rvt_addin.families import WallFamily

TEMPLATES = ("Metric Door.rft", "Door.rft")
STOP = 0.012
PANE = 0.006
PANEL = DB.BuiltInCategory.OST_DoorsPanelProjection
FRAME = DB.BuiltInCategory.OST_DoorsFrameMullionProjection
GLASS = DB.BuiltInCategory.OST_DoorsGlassProjection


def create_door(app, project, template, door, width, height, name, type_name, folder):
    """Make the family, save it in folder and load it into the project. Returns report lines. See make_door."""
    return make_door(app, project, template, door, width, height, name, type_name, folder)[2]


def make_door(app, project, template, door, width, height, name, type_name, folder):
    """Make the family, save it in folder and load it into the project.

    Returns (family, 1 or -1 for its exterior side towards +y or -y, report lines). width and height
    are the size of the leaf opening in metres. The side that the door opens to is the exterior side
    of the family.
    """
    family = WallFamily(app, template)
    try:
        report = _build(family, door, width, height, type_name)
        stiff = family.check_flex()
    except Exception:
        family.close()
        raise
    if stiff:
        report.append(
            "These parts did not follow when another size was tried: {}. The family is right at {}, "
            "but do not change its width or height without checking them.".format(", ".join(stiff), type_name)
        )
    try:
        loaded, path = family.save_and_load(project, folder, name)
    except Exception:
        family.close()
        raise
    report = ["Loaded the door family {}, type {}.".format(loaded.Name, type_name), "Saved as {}".format(path)] + report
    return loaded, -family.inward, report


def _build(family, door, width, height, type_name):
    report = []
    family.set_size(type_name, width, height, DB.BuiltInParameter.DOOR_WIDTH, DB.BuiltInParameter.DOOR_HEIGHT)
    thickness = family.length("Leaf Thickness", door["leaf_thickness"])
    leaf_size = family.formula("Leaf Width", "{0} / 2" if door["leaves"] == 2 else "{0}", family.width)
    stop = family.length("Stop Size", STOP)
    leaf_material, frame_material = family.material("Leaf Material"), family.material("Frame Material")

    face = family.front
    if door["inset"] >= 0.001:
        face = family.offset(face, door["inset"], family.length("Leaf Inset", door["inset"]))
    back = family.offset(face, door["leaf_thickness"], thickness)

    # Someone in front of the family looks along the wall's depth, so their left is at +x if that is towards -y.
    left, right = (family.right, family.left) if family.inward < 0 else (family.left, family.right)
    if door["leaves"] == 2:
        leaves = [(left, family.centre), (right, family.centre)]
    else:
        leaves = [(left, right) if door["hinge"] == "left" else (right, left)]

    if door["glass"] and door["leaves"] == 1:
        solids = _glazed_leaf(family, door["glass"], height, left, right, face, back, door["leaf_thickness"], leaf_material)
    else:
        solids = [
            family.box("Leaf", hinge, latch, face, back, 0.0, family.height, PANEL, leaf_material)
            for hinge, latch in leaves
        ]
    _stops(family, back, stop, frame_material)
    for side, edge, trim in (("Front", family.front, door["trim_pull"]), ("Back", family.back, door["trim_push"])):
        if trim:
            _architrave(family, side, edge, trim, frame_material)

    try:
        for hinge, latch in leaves:
            family.leaf_on_plan(hinge, latch, leaf_size, door["leaf_thickness"], thickness)
    except Exception as error:
        report.append("The swing could not be drawn on plan, so the plan shows the closed leaf. {}".format(error))
    else:
        family.hide_on_plan(solids)
    family.comment("From the point cloud, {:.0f} x {:.0f} mm measured".format(door["width"] * 1000, door["height"] * 1000))
    return report


def _inside(family, edge, metres, label=None):
    """An edge at a distance from a side of the opening, towards its middle."""
    return family.offset(edge, metres if edge is family.left else -metres, label)


def _glazed_leaf(family, glass, height, left, right, face, back, thickness, material):
    """A leaf of two stiles and two rails round one pane."""
    a = _inside(family, left, glass["left"], family.length("Left Stile Width", glass["left"]))
    b = _inside(family, right, glass["right"], family.length("Right Stile Width", glass["right"]))
    bottom = family.length("Bottom Rail Height", glass["sill"])
    rail = family.length("Top Rail Height", height - glass["head"])
    top = family.formula("Glass Top", "{0} - {1}", family.height, rail)
    solids = [
        family.box("Leaf", left, a, face, back, 0.0, family.height, PANEL, material),
        family.box("Leaf", b, right, face, back, 0.0, family.height, PANEL, material),
        family.box("Leaf", a, b, face, back, 0.0, bottom, PANEL, material),
        family.box("Leaf", a, b, face, back, top, family.height, PANEL, material),
    ]
    front = family.offset(face, (thickness - PANE) / 2)
    pane = family.box("Glass", a, b, front, family.offset(front, PANE), bottom, top, GLASS)
    return solids + [pane]


def _stops(family, leaf_back, size, material):
    """The part of the frame that the leaf closes against."""
    a, b = _inside(family, family.left, STOP, size), _inside(family, family.right, STOP, size)
    under = family.formula("Head Stop Bottom", "{0} - {1}", family.height, size)
    family.box("Door stop", family.left, a, leaf_back, family.back, 0.0, family.height, FRAME, material)
    family.box("Door stop", b, family.right, leaf_back, family.back, 0.0, family.height, FRAME, material)
    family.box("Door stop", a, b, leaf_back, family.back, under, family.height, FRAME, material)


def _architrave(family, side, edge, trim, material):
    width = family.length("{} Architrave Width".format(side), trim["width"])
    depth = family.length("{} Architrave Projection".format(side), trim["projection"])
    out = -1 if edge is family.front else 1
    face = family.offset(edge, out * trim["projection"], depth)
    a = _inside(family, family.left, -trim["width"], width)
    b = _inside(family, family.right, -trim["width"], width)
    top = family.formula("{} Architrave Top".format(side), "{0} + {1}", family.height, width)
    name = "{} architrave".format(side)
    family.box(name, a, family.left, edge, face, 0.0, top, FRAME, material)
    family.box(name, family.right, b, edge, face, 0.0, top, FRAME, material)
    family.box(name, family.left, family.right, edge, face, family.height, top, FRAME, material)

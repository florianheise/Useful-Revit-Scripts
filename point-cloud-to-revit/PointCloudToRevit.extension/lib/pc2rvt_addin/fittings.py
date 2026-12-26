# -*- coding: utf-8 -*-
"""Makes face-based families for lights, switches and outlets, and places them on walls and ceilings."""
from __future__ import division

import math
import os

from Autodesk.Revit import DB

from pc2rvt_addin import FEET
from pc2rvt_addin.build import _comment, type_name
from pc2rvt_addin.roofs import in_transaction
from pc2rvt_addin.services_plan import WORDS, family_name, fitting_parts

TEMPLATES = ("Metric Generic Model face based.rft", "Generic Model face based.rft")
CATEGORIES = {
    "light": DB.BuiltInCategory.OST_LightingFixtures,
    "switch": DB.BuiltInCategory.OST_LightingDevices,
    "outlet": DB.BuiltInCategory.OST_ElectricalFixtures,
}
REACH = 0.10  # metres from the scanned place to the face that an item is put on
SAME_PLACE = 0.08


def loaded_types(doc, kind):
    """Types in the model that can be placed on a face, by a readable name."""
    found = {}
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(CATEGORIES[kind]):
        if symbol.Family.FamilyPlacementType == DB.FamilyPlacementType.WorkPlaneBased:
            found["{}: {}".format(symbol.FamilyName, type_name(symbol))] = symbol
    return found


# Families


def _outline(part, z):
    """The outline of a part at a height, as Revit's curves."""
    curves = DB.CurveArray()
    x, y = part["width"] / 2 / FEET, part["height"] / 2 / FEET
    if part["round"]:
        points = [DB.XYZ(x * math.cos(a), x * math.sin(a), z) for a in (0, math.pi / 2, math.pi, 1.5 * math.pi)]
        curves.Append(DB.Arc.Create(points[0], points[2], points[1]))
        curves.Append(DB.Arc.Create(points[2], points[0], points[3]))
    else:
        points = [DB.XYZ(-x, -y, z), DB.XYZ(x, -y, z), DB.XYZ(x, y, z), DB.XYZ(-x, y, z)]
        for k in range(4):
            curves.Append(DB.Line.CreateBound(points[k], points[(k + 1) % 4]))
    loops = DB.CurveArrArray()
    loops.Append(curves)
    return loops


def _draw(doc, item):
    doc.OwnerFamily.FamilyCategory = DB.Category.GetCategory(doc, CATEGORIES[item["kind"]])
    # The template holds a block that stands for the wall or ceiling. The family goes on top of it.
    tops = [
        form.get_BoundingBox(None).Max.Z
        for form in DB.FilteredElementCollector(doc).OfClass(DB.GenericForm)
        if form.get_BoundingBox(None) is not None
    ]
    face = max(tops) if tops else 0.0
    for part in fitting_parts(item):
        z = face + part["start"] / FEET
        plane = DB.SketchPlane.Create(doc, DB.Plane.CreateByNormalAndOrigin(DB.XYZ.BasisZ, DB.XYZ(0, 0, z)))
        doc.FamilyCreate.NewExtrusion(True, _outline(part, z), plane, (part["end"] - part["start"]) / FEET)


def _symbol(doc, family):
    return doc.GetElement(list(family.GetFamilySymbolIds())[0])


def make_family(app, project, template, item, folder):
    """The type for an item. A family of that name is used if it is in the model already."""
    name = family_name(item)
    for family in DB.FilteredElementCollector(project).OfClass(DB.Family):
        if family.Name == name:
            return _symbol(project, family)
    doc = app.NewFamilyDocument(template)
    try:
        in_transaction(doc, "Draw", lambda: _draw(doc, item))
        if not os.path.isdir(folder):
            os.makedirs(folder)
        options = DB.SaveAsOptions()
        # The name says what is in it, so an older file of that name is the same family.
        options.OverwriteExistingFile = True
        doc.SaveAs(os.path.join(folder, name + ".rfa"), options)
        family = doc.LoadFamily(project)
    finally:
        doc.Close(False)
    return _symbol(project, family)


# Faces


def _faces(doc):
    """(reference, face) of every flat wall face and every flat underside in the model."""
    found = []

    def add(element, references):
        for reference in references:
            face = element.GetGeometryObjectFromReference(reference)
            if isinstance(face, DB.PlanarFace):
                found.append((reference, face))

    for wall in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
        for side in (DB.ShellLayerType.Exterior, DB.ShellLayerType.Interior):
            try:
                add(wall, DB.HostObjectUtils.GetSideFaces(wall, side))
            except Exception:  # curtain walls and stacked walls have none
                pass
    for kind in (DB.Ceiling, DB.Floor, DB.RoofBase):
        for element in DB.FilteredElementCollector(doc).OfClass(kind):
            try:
                add(element, DB.HostObjectUtils.GetBottomFaces(element))
            except Exception:
                pass
    return found


def _nearest_face(faces, place, facing):
    """(reference, point on the face) for a place, or None if no face is near and faces the same way."""
    best = None
    for reference, face in faces:
        if face.FaceNormal.DotProduct(facing) < 0.98:
            continue
        away = abs(face.FaceNormal.DotProduct(place.Subtract(face.Origin)))
        if away > REACH / FEET or (best is not None and away >= best[0]):
            continue
        hit = face.Project(place)
        if hit is not None:
            best = away, reference, hit.XYZPoint
    return best and best[1:]


def _taken(doc):
    """Where fittings are already, by kind."""
    places = {}
    for kind, category in CATEGORIES.items():
        places[kind] = [
            element.Location.Point
            for element in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance).OfCategory(category)
            if isinstance(element.Location, DB.LocationPoint)
        ]
    return places


def place_all(app, doc, items, chosen, template, folder):
    """Make the families that are needed and place every item, as one step to undo. Returns report lines.

    chosen gives a type for a kind. Without one, families are made at the scanned size from the template.
    """
    report, symbols = [], {}
    group = DB.TransactionGroup(doc, "Lights and power from point cloud")
    group.Start()
    try:
        for item in items:
            name = family_name(item)
            if chosen.get(item["kind"]) is None and name not in symbols:
                try:
                    symbols[name] = make_family(app, doc, template, item, folder)
                except Exception as error:
                    symbols[name] = None
                    report.append("The family {} could not be made. {}".format(name, error))
        counts = in_transaction(doc, "Place", lambda: _place(doc, items, chosen, symbols, report))
    except Exception:
        group.RollBack()
        raise
    group.Assimilate()
    placed = [
        "{} {}".format(counts[kind], WORDS[kind][counts[kind] != 1]) for kind in ("light", "switch", "outlet")
    ]
    return ["Placed {}.".format(", ".join(placed))] + report


def _place(doc, items, chosen, symbols, report):
    faces, taken = _faces(doc), _taken(doc)
    counts = {"light": 0, "switch": 0, "outlet": 0}
    for item in items:
        kind = item["kind"]
        symbol = chosen.get(kind) or symbols.get(family_name(item))
        if symbol is None:
            continue
        what = "Number {} ({})".format(item["number"], item["name"])
        place = DB.XYZ(*[v / FEET for v in item["place"]])
        if any(other.DistanceTo(place) < SAME_PLACE / FEET for other in taken[kind]):
            report.append("{} was left out, because there is one at that place already.".format(what))
            continue
        found = _nearest_face(faces, place, DB.XYZ(*item["facing"]))
        if found is None:
            report.append(
                "{} was not placed, because there is no {} there. Run Create first.".format(
                    what, "ceiling" if kind == "light" else "wall"
                )
            )
            continue
        step = DB.SubTransaction(doc)
        step.Start()
        try:
            if not symbol.IsActive:
                symbol.Activate()
                doc.Regenerate()
            element = doc.Create.NewFamilyInstance(found[0], found[1], DB.XYZ(*item["along"]), symbol)
            _comment(
                element,
                "Point cloud: {:.0f} x {:.0f} mm, {:.0f} mm above the floor, confidence {:.2f}".format(
                    item["width"] * 1000, item["height"] * 1000, item["above_floor"] * 1000, item["confidence"]
                ),
            )
            step.Commit()
        except Exception as error:
            step.RollBack()
            report.append("{} could not be placed. {}".format(what, error))
            continue
        counts[kind] += 1
    return counts

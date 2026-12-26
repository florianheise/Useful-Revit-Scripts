# -*- coding: utf-8 -*-
"""Makes loadable families of fixed joinery, and places them where they were scanned."""
from __future__ import division

from Autodesk.Revit import DB

from pc2rvt_addin import FEET
from pc2rvt_addin.families import TOUCH, Edge, WallFamily
from pc2rvt_addin.joinery_plan import LETTERS, group_types, place_of
from pc2rvt_addin.plan import nearest
from pc2rvt_addin.roofs import in_transaction

# Casework templates bring the category. The generic one is given it.
TEMPLATES = ("Metric Casework.rft", "Casework.rft", "Metric Generic Model.rft", "Generic Model.rft")
CATEGORY = DB.BuiltInCategory.OST_Casework
DOOR = 0.018  # thickness of doors and drawer fronts
TAKEN = 0.10 / FEET  # a unit this close to one of the same family is there already
SIZES = (
    ("Width", (DB.BuiltInParameter.CASEWORK_WIDTH, DB.BuiltInParameter.FAMILY_WIDTH_PARAM)),
    ("Depth", (DB.BuiltInParameter.CASEWORK_DEPTH,)),
    ("Height", (DB.BuiltInParameter.CASEWORK_HEIGHT, DB.BuiltInParameter.FAMILY_HEIGHT_PARAM)),
)


class JoineryFamily(WallFamily):
    """A family that stands on the floor by itself. Its back is at the insertion point and its front faces -Y.

    The edges are left, right and back. Distances across count from the back towards the front.
    """

    def __init__(self, app, template):
        self.doc = app.NewFamilyDocument(template)
        self.fm = self.doc.FamilyManager
        self.make = self.doc.FamilyCreate
        self._offsets, self._boxes, self._arcs, self._dimensions = {}, [], [], 0
        plans = [
            v
            for v in DB.FilteredElementCollector(self.doc).OfClass(DB.ViewPlan)
            if not v.IsTemplate and v.ViewType == DB.ViewType.FloorPlan
        ]
        if not plans:
            self.close()
            raise ValueError("This family template has no floor plan and cannot be used.")
        self.plan = plans[0]
        self.inward = -1

    def set_size(self, type_name, width, depth, height):
        in_transaction(self.doc, "Size", lambda: self._start(type_name, width, depth, height))
        half = self.formula("Half Width", "{0} / 2", self.width)
        self.left = self.offset(self.centre, -width / 2, half)
        self.right = self.offset(self.centre, width / 2, half)
        # check_flex tries another value for this one as well as for width and height.
        self.sill = self.depth

    def _start(self, type_name, width, depth, height):
        category = DB.Category.GetCategory(self.doc, CATEGORY)
        if self.doc.OwnerFamily.FamilyCategory.Id != category.Id:
            self.doc.OwnerFamily.FamilyCategory = category
        for form in list(DB.FilteredElementCollector(self.doc).OfClass(DB.GenericForm)):
            self.doc.Delete(form.Id)
        if self.fm.CurrentType is None:
            self.fm.NewType(type_name)
        else:
            self.fm.RenameCurrentType(type_name)
        self.width, self.depth, self.height = [self._size(name, keys) for name, keys in SIZES]
        for parameter, value in ((self.width, width), (self.depth, depth), (self.height, height)):
            self.fm.Set(parameter, value / FEET)
        self.doc.Regenerate()
        self.centre, self.back = self._origin("x"), self._origin("y")

    def _size(self, name, keys):
        """The template's own parameter for a size, or a new one."""
        found = [self.fm.get_Parameter(key) for key in keys]
        found += [parameter for parameter in self.fm.Parameters if parameter.Definition.Name == name]
        for parameter in found:
            if parameter is None or parameter.IsReadOnly or parameter.IsDeterminedByFormula:
                continue
            if parameter.IsInstance:
                self.fm.MakeType(parameter)
            return parameter
        return self.fm.AddParameter(name, DB.GroupTypeId.Geometry, DB.SpecTypeId.Length, False)

    def _origin(self, axis):
        """The reference plane through the insertion point, square to an axis."""
        planes = []
        for plane in DB.FilteredElementCollector(self.doc).OfClass(DB.ReferencePlane):
            geometry = plane.GetPlane()
            normal, at = (geometry.Normal.X, geometry.Origin.X) if axis == "x" else (geometry.Normal.Y, geometry.Origin.Y)
            if abs(normal) > 0.999:
                origin = plane.get_Parameter(DB.BuiltInParameter.DATUM_PLANE_DEFINES_ORIGIN)
                planes.append((not (origin is not None and origin.AsInteger() == 1), abs(at), plane))
        if not planes:
            raise ValueError("This family template has no reference planes through its middle. Choose another one.")
        plane = min(planes, key=lambda item: item[:2])[2]
        return Edge(axis, plane.GetReference(), plane)


def _build(family, unit, group):
    """Draw the parts of a unit. The family has the size of the group."""
    width, depth, height = group["size"]
    family.set_size(group["type"], width, depth, height)
    lengths = dict(group["lengths"])
    made = dict((name, family.length(name, value)) for name, value in group["lengths"] if value > 0)
    left, right, back = family.left, family.right, family.back
    tip = family.offset(back, depth, family.depth)
    if unit["kind"] == "shelves":
        _shelves(family, tip, made, lengths)
    else:
        carcass, doors = family.material("Carcass Material"), family.material("Front Material")
        front, top, foot, rear = tip, family.height, 0.0, back
        if "Benchtop Overhang" in made:
            front = family.offset(tip, -lengths["Benchtop Overhang"], made["Benchtop Overhang"])
            top = family.formula("Carcass Top", "{0} - {1}", family.height, made["Benchtop Thickness"])
            family.box("Benchtop", left, right, back, tip, top, family.height, None, family.material("Benchtop Material"))
        if "Back Overhang" in made:
            rear = family.offset(back, lengths["Back Overhang"], made["Back Overhang"])
        if "Kickboard Height" in made:
            foot = made["Kickboard Height"]
            face = family.offset(front, -lengths["Kickboard Setback"], made["Kickboard Setback"])
            family.box("Kickboard", left, right, rear, face, 0.0, foot, None, family.material("Kickboard Material"))
        behind = family.offset(front, -DOOR)
        family.box("Carcass", left, right, rear, behind, foot, top, None, carcass)
        family.box("Front", left, right, behind, front, foot, top, None, doors)
    family.comment("From the point cloud")


def _shelves(family, tip, made, lengths):
    board, thickness = made["Board Thickness"], lengths["Board Thickness"]
    material = family.material("Carcass Material")
    a = family.offset(family.left, thickness, board)
    b = family.offset(family.right, -thickness, board)
    family.box("Side", family.left, a, family.back, tip, 0.0, family.height, None, material)
    family.box("Side", b, family.right, family.back, tip, 0.0, family.height, None, material)
    tops = [("Top", family.height)]
    tops += [("Shelf " + letter, made.get("Shelf {} Height".format(letter))) for letter in LETTERS]
    for name, top in tops:
        if top is not None:
            under = family.formula(name + " Underside", "{0} - {1}", top, board)
            family.box(name, a, b, family.back, tip, under, top, None, material)


def _type_name(symbol):
    return symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def _values(group):
    """[(built-in parameters to try, name, feet)] of a type."""
    sizes = [(keys, name, value / FEET) for (name, keys), value in zip(SIZES, group["size"])]
    return sizes + [((), name, value / FEET) for name, value in group["lengths"] if value > 0]


def _parameter(symbol, keys, name):
    for key in keys:
        parameter = symbol.get_Parameter(key)
        if parameter is not None and not parameter.IsReadOnly:
            return parameter
    return symbol.LookupParameter(name)


def _fits(symbol, group):
    """True if a type has these sizes."""
    for keys, name, value in _values(group):
        parameter = _parameter(symbol, keys, name)
        if parameter is None or abs(parameter.AsDouble() - value) > TOUCH / FEET:
            return False
    return True


def _symbols(doc, name):
    """Types of the families of this name in the model."""
    return [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.FamilyName == name]


def _symbol(doc, group, symbols):
    """The type for a group: one that is there already, or a new one next to it."""
    for symbol in symbols:
        if _fits(symbol, group):
            return symbol
    names = [_type_name(s) for s in symbols]
    name, number = group["type"], 1
    while name in names:
        number += 1
        name = "{} ({})".format(group["type"], number)
    symbol = symbols[0].Duplicate(name)
    for keys, label, value in _values(group):
        parameter = _parameter(symbol, keys, label)
        if parameter is None or not parameter.Set(value):
            raise ValueError("The family {} has no {} to set.".format(group["family"], label))
    return symbol


def _place(doc, symbol, unit, levels):
    """Put one unit into the model. Returns None if one of its family stands there already."""
    (x, y, z), angle = place_of(unit)
    point = DB.XYZ(x / FEET, y / FEET, z / FEET)
    for other in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
        if other.Symbol.FamilyName == symbol.FamilyName and isinstance(other.Location, DB.LocationPoint):
            if other.Location.Point.DistanceTo(point) < TAKEN:
                return None
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    level = nearest(unit["elevation"] / FEET, levels, lambda item: item.ProjectElevation)
    element = doc.Create.NewFamilyInstance(point, symbol, level, DB.Structure.StructuralType.NonStructural)
    doc.Regenerate()
    up = point.Z - element.Location.Point.Z
    if abs(up) > TOUCH / FEET:
        DB.ElementTransformUtils.MoveElement(doc, element.Id, DB.XYZ(0, 0, up))
    axis = DB.Line.CreateBound(point, DB.XYZ(point.X, point.Y, point.Z + 1))
    DB.ElementTransformUtils.RotateElement(doc, element.Id, axis, angle)
    comment = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if comment is not None and not comment.IsReadOnly:
        comment.Set(
            "Point cloud: {:.0f} x {:.0f} x {:.0f} mm, confidence {:.2f}".format(
                unit["width"] * 1000, unit["depth"] * 1000, (unit["top"] - unit["bottom"]) * 1000, unit["confidence"]
            )
        )
    return element


def _make_family(app, doc, template, group, folder):
    """A new family with one type, loaded into the model. Returns (its name there, report lines)."""
    family = JoineryFamily(app, template)
    try:
        _build(family, group["units"][0], group)
        stiff = family.check_flex()
        loaded, path = family.save_and_load(doc, folder, group["family"])
    except Exception:
        family.close()
        raise
    report = ["Made the family {}. Saved as {}".format(loaded.Name, path)]
    if stiff:
        report.append(
            "In {}, these parts did not follow when another size was tried: {}. Check its types before you use them.".format(
                loaded.Name, ", ".join(stiff)
            )
        )
    return loaded.Name, report


def create_joinery(app, doc, template, units, folder, place, step=0.005):
    """Make the families and types for these units, and place the units if asked to. Returns report lines.

    Placing them and adding types is one step to undo.
    """
    report, ready = [], {}
    groups = group_types(units, step)
    for group in groups:
        name = group["family"]
        if name in ready:
            continue
        usable = [
            s for s in _symbols(doc, name) if all(_parameter(s, keys, label) is not None for keys, label, _ in _values(group))
        ]
        if usable:
            ready[name] = name
            continue
        try:
            ready[name], lines = _make_family(app, doc, template, group, folder)
            report += lines
        except Exception as error:
            ready[name] = None
            report.append("The family {} could not be made. {}".format(name, error))

    counts = {"types": 0, "placed": 0, "there": 0}
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))

    def add():
        for group in groups:
            loaded = ready[group["family"]]
            if loaded is None:
                continue
            step_in = DB.SubTransaction(doc)
            step_in.Start()
            try:
                symbol = _symbol(doc, group, _symbols(doc, loaded))
                step_in.Commit()
            except Exception as error:
                step_in.RollBack()
                report.append("The type {} of {} could not be made. {}".format(group["type"], loaded, error))
                continue
            counts["types"] += 1
            for unit in group["units"] if place else ():
                step_in = DB.SubTransaction(doc)
                step_in.Start()
                try:
                    element = _place(doc, symbol, unit, levels)
                    step_in.Commit()
                    counts["there" if element is None else "placed"] += 1
                except Exception as error:
                    step_in.RollBack()
                    report.append("Unit {:.0f} could not be placed. {}".format(unit["number"], error))

    in_transaction(doc, "Joinery from point cloud", add)
    first = "{} joinery type(s) are ready in the model.".format(counts["types"])
    if place:
        first += " Placed {} unit(s).".format(counts["placed"])
    if counts["there"]:
        first += " Already there and left alone: {}.".format(counts["there"])
    return [first] + report

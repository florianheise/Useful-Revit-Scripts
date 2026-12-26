"""Puts doors, windows, plain openings and columns into the model."""
from __future__ import division

import math

from Autodesk.Revit import DB
from System.Collections.Generic import List

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import column_outline, size_name

PLAIN = "plain"  # cut a rectangular hole instead of placing a family
WIDTHS = {
    "door": (DB.BuiltInParameter.DOOR_WIDTH, DB.BuiltInParameter.FAMILY_WIDTH_PARAM),
    "window": (DB.BuiltInParameter.WINDOW_WIDTH, DB.BuiltInParameter.FAMILY_WIDTH_PARAM),
}
HEIGHTS = {
    "door": (DB.BuiltInParameter.DOOR_HEIGHT, DB.BuiltInParameter.FAMILY_HEIGHT_PARAM),
    "window": (DB.BuiltInParameter.WINDOW_HEIGHT, DB.BuiltInParameter.FAMILY_HEIGHT_PARAM),
}


def _wall_inserts(doc, category):
    """Loaded types that go into an ordinary wall, by a readable name."""
    found = {}
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(category):
        # Curtain wall doors are doors too, but need a curtain wall.
        if symbol.Family.FamilyPlacementType == DB.FamilyPlacementType.OneLevelBasedHosted:
            found["{}: {}".format(symbol.FamilyName, _name(symbol))] = symbol
    return found


def door_types(doc):
    return _wall_inserts(doc, DB.BuiltInCategory.OST_Doors)


def window_types(doc):
    return _wall_inserts(doc, DB.BuiltInCategory.OST_Windows)


def _name(symbol):
    return symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def _set_size(element, keys, metres):
    """Set the first of these parameters that exists. True if it now has that value."""
    for key in keys:
        parameter = element.get_Parameter(key)
        if parameter is not None and not parameter.IsReadOnly:
            if parameter.StorageType == DB.StorageType.Double:
                return bool(parameter.Set(metres / FEET))
    return False


def _sized(doc, symbol, sizes):
    """A type of the same family with the given sizes, made if there is none yet.

    sizes is [(parameters to try, metres)]. Returns (type, True if every size was set).
    """
    name = size_name(_name(symbol), [metres for _, metres in sizes])
    for other in symbol.Family.GetFamilySymbolIds():
        other = doc.GetElement(other)
        if _name(other) == name:
            return other, True
    trial = DB.SubTransaction(doc)
    trial.Start()
    try:
        made = symbol.Duplicate(name)
        fits = all([_set_size(made, keys, metres) for keys, metres in sizes])
    except Exception:
        fits = False
    if fits:
        trial.Commit()
        return made, True
    trial.RollBack()
    return symbol, False


def _activate(doc, symbol):
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()


def add_opening(doc, wall, level, ends, base, opening, symbol):
    """Cut an opening into a wall, or place a door or window in it.

    ends are the wall's two ends in metres, and base its foot. Returns (element, sized).
    """
    (x0, y0), (x1, y1) = ends
    length = math.hypot(x1 - x0, y1 - y0)
    dx, dy = (x1 - x0) / length, (y1 - y0) / length
    width, height, sill = opening["width"], opening["height"], base + opening["sill"]

    def point(along, z):
        return DB.XYZ((x0 + along * dx) / FEET, (y0 + along * dy) / FEET, z / FEET)

    if symbol == PLAIN:
        low, high = opening["position"] - width / 2, opening["position"] + width / 2
        return doc.Create.NewOpening(wall, point(low, sill), point(high, sill + height)), True

    kind = opening["kind"]
    symbol, sized = _sized(doc, symbol, [(WIDTHS[kind], width), (HEIGHTS[kind], height)])
    _activate(doc, symbol)
    element = doc.Create.NewFamilyInstance(
        point(opening["position"], sill), symbol, wall, level, DB.Structure.StructuralType.NonStructural
    )
    parameter = element.get_Parameter(DB.BuiltInParameter.INSTANCE_SILL_HEIGHT_PARAM)
    if parameter is not None and not parameter.IsReadOnly:
        parameter.Set(sill / FEET - level.ProjectElevation)
    return element, sized


def add_column(doc, column, base):
    """Model one column as a solid in the Columns category. base is its foot in metres.

    Revit has no call that makes an in-place family. A DirectShape is the nearest thing
    to one: it belongs to this model only and needs no family.
    """
    points = [DB.XYZ(x / FEET, y / FEET, base / FEET) for x, y in column_outline(column)]
    loop = DB.CurveLoop()
    if column["round"]:
        # Two halves, because Revit does not extrude a loop of one closed curve.
        for i in (0, 2):
            loop.Append(DB.Arc.Create(points[i], points[(i + 2) % 4], points[i + 1]))
    else:
        for i, point in enumerate(points):
            loop.Append(DB.Line.CreateBound(point, points[(i + 1) % 4]))
    loops = List[DB.CurveLoop]()
    loops.Add(loop)
    solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(
        loops, DB.XYZ(0, 0, 1), column["height"] / FEET
    )
    shapes = List[DB.GeometryObject]()
    shapes.Add(solid)
    element = DB.DirectShape.CreateElement(doc, DB.ElementId(DB.BuiltInCategory.OST_Columns))
    element.SetShape(shapes)
    element.SetName("Column from point cloud")
    return element

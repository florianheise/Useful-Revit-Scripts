"""Reads lines out of a DWG that is linked into the model."""
from Autodesk.Revit import DB

from pc2rvt_addin import FEET

NO_LAYER = "(no layer)"


def drawings(doc):
    """{name: import instance} of the CAD drawings in the model, linked ones first in the name."""
    found = {}
    for item in DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance):
        name = item.Category.Name if item.Category is not None else "Drawing"
        if not item.IsLinked:
            name += " (imported)"
        if name in found:
            name = "{} [{}]".format(name, item.Id)
        found[name] = item
    return found


def _geometry(doc, item):
    options = DB.Options()
    if item.ViewSpecific:
        # Linked for one view only, which other views do not show.
        options.View = doc.GetElement(item.OwnerViewId)
    return item.get_Geometry(options) or ()


def _layer(doc, thing, known):
    style = thing.GraphicsStyleId
    key = str(style)
    if key not in known:
        element = doc.GetElement(style)
        category = element.GraphicsStyleCategory if element is not None else None
        known[key] = category.Name if category is not None else NO_LAYER
    return known[key]


def _corners(thing):
    if isinstance(thing, DB.PolyLine):
        return thing.GetCoordinates()
    if isinstance(thing, DB.Curve) and thing.IsBound:
        return thing.Tessellate()
    return ()


def read_layers(doc, item):
    """{layer: lines} of a drawing. A line is a list of [x, y, z] in metres, in the model's internal coordinates."""
    layers, known = {}, {}

    def read(things):
        for thing in things:
            if isinstance(thing, DB.GeometryInstance):
                read(thing.GetInstanceGeometry())  # already placed in the model
                continue
            line = [[p.X * FEET, p.Y * FEET, p.Z * FEET] for p in _corners(thing)]
            if len(line) > 1:
                layers.setdefault(_layer(doc, thing, known), []).append(line)

    read(_geometry(doc, item))
    return layers

"""Describes the finished model in the form that detections have, for training examples.

Lengths are in metres. The engine sorts out what lies inside the scan, see example.py.
"""
from __future__ import division

import math

from Autodesk.Revit import DB

from pc2rvt_addin import FEET
from pc2rvt_addin.inserts import HEIGHTS, WIDTHS

DOOR_SILL = 0.25  # a plain opening that starts lower is a door, as in the engine


def _all(doc, category):
    return DB.FilteredElementCollector(doc).OfCategory(category).WhereElementIsNotElementType()


def _point(p):
    return [p.X * FEET, p.Y * FEET, p.Z * FEET]


def _value(element, keys):
    """The first of these lengths that the element or its type has, in metres, or None."""
    for owner in (element, element.Document.GetElement(element.GetTypeId())):
        for key in keys:
            parameter = owner.get_Parameter(key) if owner else None
            if parameter is not None and parameter.StorageType == DB.StorageType.Double:
                if parameter.AsDouble() > 0:
                    return parameter.AsDouble() * FEET
    return None


def _along(line, p):
    """Distance of a point from the start of a line or arc, measured along it."""
    start = line.GetEndPoint(0)
    if isinstance(line, DB.Arc):
        near = line.Project(DB.XYZ(p.X, p.Y, start.Z))
        return line.ComputeNormalizedParameter(near.Parameter) * line.Length
    direction = (line.GetEndPoint(1) - start).Normalize()
    return (p.X - start.X) * direction.X + (p.Y - start.Y) * direction.Y


def _corners_along(curve):
    """Points from the start of a curve to just before its end. An arc gets the short
    sides that the engine draws arcs with."""
    if isinstance(curve, DB.Arc):
        count = max(4, int(math.ceil(math.degrees(curve.Length / curve.Radius) / 7.5 - 1e-6)))
        return [curve.Evaluate(float(k) / count, True) for k in range(count)]
    return list(curve.Tessellate())[:-1]


def _opening(doc, insert, line, base):
    """An insert as an opening of its wall, or None if it is something else."""
    if isinstance(insert, DB.Opening):
        if not insert.IsRectBoundary:
            return None
        a, b = insert.BoundaryRect
        ends = sorted(_along(line, p) * FEET for p in (a, b))
        sill = min(a.Z, b.Z) * FEET - base
        return {
            "kind": "door" if sill < DOOR_SILL else "window",
            "position": sum(ends) / 2,
            "width": ends[1] - ends[0],
            "sill": sill,
            "height": abs(a.Z - b.Z) * FEET,
        }
    kinds = {
        int(DB.BuiltInCategory.OST_Doors): "door",
        int(DB.BuiltInCategory.OST_Windows): "window",
    }
    kind = kinds.get(int(insert.Category.BuiltInCategory)) if insert.Category else None
    if kind is None or not isinstance(insert.Location, DB.LocationPoint):
        return None
    width, height = _value(insert, WIDTHS[kind]), _value(insert, HEIGHTS[kind])
    if not width or not height:
        return None
    place = insert.Location.Point
    level = doc.GetElement(insert.LevelId)
    sill = insert.get_Parameter(DB.BuiltInParameter.INSTANCE_SILL_HEIGHT_PARAM)
    if sill is not None and level is not None:
        z = level.ProjectElevation + sill.AsDouble()
    else:
        z = place.Z
    return {
        "kind": kind,
        "position": _along(line, place) * FEET,
        "width": width,
        "sill": z * FEET - base,
        "height": height,
    }


def _wall(doc, wall):
    line = wall.Location.Curve
    box = wall.get_BoundingBox(None)
    start, end = line.GetEndPoint(0), line.GetEndPoint(1)
    base = box.Min.Z * FEET
    openings = [
        _opening(doc, doc.GetElement(i), line, base)
        for i in wall.FindInserts(True, False, False, False)
    ]
    return {
        "start": _point(start)[:2],
        "end": _point(end)[:2],
        "middle": _point(line.Evaluate(0.5, True))[:2] if isinstance(line, DB.Arc) else None,
        "thickness": wall.Width * FEET,
        "base": base,
        "height": (box.Max.Z - box.Min.Z) * FEET,
        "openings": [o for o in openings if o],
    }


def _sketch(doc, element):
    """Outlines of a floor or ceiling on plan."""
    loops = []
    for curves in doc.GetElement(element.SketchId).Profile:
        loop = []
        for curve in curves:
            loop += [_point(p)[:2] for p in _corners_along(curve)]
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def _faces(geometry):
    for item in geometry:
        if isinstance(item, DB.GeometryInstance):
            for face in _faces(item.GetInstanceGeometry()):
                yield face
        elif isinstance(item, DB.Solid):
            for face in item.Faces:
                if isinstance(face, DB.PlanarFace):
                    yield face


def _corners(face):
    """Outlines of a flat face, as lists of points."""
    loops = []
    for curves in face.GetEdgesAsCurveLoops():
        loop = []
        for curve in curves:
            loop += [_point(p) for p in _corners_along(curve)]
        loops.append(loop)
    return loops


def _level(doc, element):
    level = doc.GetElement(element.LevelId)
    return None if level is None else level.ProjectElevation * FEET


def describe(doc):
    """(model, notes): the model's elements, and what had to be left out."""
    model = {"walls": [], "floors": [], "ceilings": [], "roofs": [], "columns": []}
    skipped = {}

    def collect(kind, elements, read):
        for element in elements:
            try:
                found = read(element)
            except Exception:
                found = None
            if not found:
                skipped[kind] = skipped.get(kind, 0) + 1
                continue
            for item in found if isinstance(found, list) else [found]:
                item["level"] = _level(doc, element)
                model[kind].append(item)

    def read_wall(wall):
        known = isinstance(wall.Location, DB.LocationCurve) and isinstance(wall.Location.Curve, (DB.Line, DB.Arc))
        if known and wall.WallType.Kind == DB.WallKind.Basic:
            return _wall(doc, wall)

    def read_floor(floor):
        return {"outline": _sketch(doc, floor), "top": floor.get_BoundingBox(None).Max.Z * FEET}

    def read_ceiling(ceiling):
        comment = ceiling.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        return {
            "outline": _sketch(doc, ceiling),
            "elevation": ceiling.get_BoundingBox(None).Min.Z * FEET,
            "soffit": "soffit" in ((comment and comment.AsString()) or "").lower(),
        }

    def read_roof(roof):
        return [
            {"loops": _corners(face), "normal": [face.FaceNormal.X, face.FaceNormal.Y, face.FaceNormal.Z]}
            for face in _faces(roof.get_Geometry(DB.Options()))
            if face.FaceNormal.Z > 0.1
        ]

    def read_column(column):
        box = column.get_BoundingBox(None)
        for face in _faces(column.get_Geometry(DB.Options())):
            if face.FaceNormal.Z < -0.99:
                return {
                    "footprint": [p[:2] for loop in _corners(face) for p in loop],
                    "base": box.Min.Z * FEET,
                    "height": (box.Max.Z - box.Min.Z) * FEET,
                }

    collect("walls", DB.FilteredElementCollector(doc).OfClass(DB.Wall), read_wall)
    collect("floors", DB.FilteredElementCollector(doc).OfClass(DB.Floor), read_floor)
    collect("ceilings", DB.FilteredElementCollector(doc).OfClass(DB.Ceiling), read_ceiling)
    collect("roofs", _all(doc, DB.BuiltInCategory.OST_Roofs), read_roof)
    columns = list(_all(doc, DB.BuiltInCategory.OST_Columns))
    columns += list(_all(doc, DB.BuiltInCategory.OST_StructuralColumns))
    collect("columns", columns, read_column)
    return model, ["{} {} left out".format(count, kind) for kind, count in sorted(skipped.items())]

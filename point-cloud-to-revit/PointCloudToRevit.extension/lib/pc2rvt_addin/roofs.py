"""Creates roof planes, and the levels at their heights.

Revit refuses some roofs only when a transaction ends, and then asks the user to
delete them. So every roof gets its own transaction, whose errors are caught here,
and what Revit refuses in one form is tried in the next.
"""
from __future__ import division

import math

import clr
from Autodesk.Revit import DB
from System.Collections.Generic import List

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import clean_loop, height_groups, nearest, outline_parts, slope_edge, unused_name

LEVEL_REACH = 0.30 / FEET  # a level this close to the foot of a roof is used as it is
CLOSE = 0.005 / FEET
LOOSE = 0.10 / FEET


class _CatchFailures(DB.IFailuresPreprocessor):
    """Drops warnings, and takes everything back on an error instead of asking the user."""

    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, accessor):
        found = [
            message.GetDescriptionText()
            for message in accessor.GetFailureMessages()
            if message.GetSeverity() != DB.FailureSeverity.Warning
        ]
        accessor.DeleteAllWarnings()
        if not found:
            return DB.FailureProcessingResult.Continue
        self.errors += found
        return DB.FailureProcessingResult.ProceedWithRollBack


def in_transaction(doc, name, action):
    """Run action in a transaction of its own. Raises an error if Revit does not accept it."""
    transaction = DB.Transaction(doc, name)
    transaction.Start()
    caught = _CatchFailures()
    options = transaction.GetFailureHandlingOptions()
    options.SetFailuresPreprocessor(caught)
    options.SetClearAfterRollback(True)
    transaction.SetFailureHandlingOptions(options)
    try:
        made = action()
    except Exception:
        transaction.RollBack()
        raise
    if transaction.Commit() != DB.TransactionStatus.Committed:
        raise ValueError(" ".join(caught.errors) or "Revit did not accept it.")
    return made


class _Shape(object):
    """One roof plane in Revit's units, with the thickness of the chosen type."""

    def __init__(self, roof, roof_type, shortest):
        self.slope = roof["slope"]
        self.downhill = roof["downhill"]
        self.outline = clean_loop(roof["outline"], shortest * FEET)
        if self.outline is None:
            raise ValueError("Its outline is too small.")
        self.from_above = roof["scanned_face"] == "top"
        width = roof_type.GetCompoundStructure().GetWidth()
        self.upright = width * math.sqrt(1 + self.slope**2)  # thickness measured straight down
        self.drop = self.upright if self.from_above else 0.0

    def underside(self, z):
        """Height of the lower face where the scanned face is z metres high."""
        return z / FEET - self.drop

    def fit(self, doc, element, offset, base):
        """Move the roof so that its scanned face has the right height, and check its shape."""
        heights = [self.underside(p[2]) for p in self.outline]
        lowest, highest = min(heights), max(heights) + self.upright
        offset.Set(base)
        for final in (False, True):
            doc.Regenerate()
            box = element.get_BoundingBox(None)
            if box is None:
                raise ValueError("Revit gave it no shape.")
            low, high = box.Min.Z - lowest, box.Max.Z - highest
            error = high if self.from_above else low
            if abs(error) <= CLOSE:
                break
            if not final:
                offset.Set(offset.AsDouble() - error)
        if abs(error) > CLOSE or max(abs(low), abs(high)) > LOOSE:
            raise ValueError("Revit gave it another height than the scan.")


def _curves(points, corners, curved=True):
    """Lines and arcs of an outline, through the corners that belong to its points."""
    count = len(points)
    if not curved:
        return [DB.Line.CreateBound(corners[i], corners[(i + 1) % count]) for i in range(count)]
    # Carry the corners along, so that each part finds its own.
    tagged = [(p[0], p[1], corner) for p, corner in zip(points, corners)]
    return [
        DB.Line.CreateBound(a[2], b[2]) if middle is None else DB.Arc.Create(a[2], b[2], middle[2])
        for _, a, middle, b in outline_parts(tagged)
    ]


def _footprint(doc, points, level, roof_type, curved=True):
    """A flat roof over the points. Returns (roof, corners, model lines)."""
    corners = [DB.XYZ(p[0] / FEET, p[1] / FEET, level.ProjectElevation) for p in points]
    footprint = DB.CurveArray()
    for curve in _curves(points, corners, curved):
        footprint.Append(curve)
    # Documented as an output only, but Revit refuses it when it comes in empty.
    sides = clr.Reference[DB.ModelCurveArray](DB.ModelCurveArray())
    element = doc.Create.NewFootPrintRoof(footprint, level, roof_type, sides)
    return element, corners, list(sides.Value)


def _by_footprint(doc, shape, level, roof_type):
    """The usual roof by footprint, with one side that defines the slope."""
    if shape.slope:
        points, side, z = slope_edge(shape.outline, shape.downhill)
    else:
        points, side, z = shape.outline, None, shape.outline[0][2]
    element, corners, lines = _footprint(doc, points, level, roof_type)
    if side is not None:
        # Match by position, because the order of the returned sides is not documented.
        middle = (corners[side] + corners[(side + 1) % len(corners)]) * 0.5
        line = min(lines, key=lambda c: c.GeometryCurve.Evaluate(0.5, True).DistanceTo(middle))
        element.set_DefinesSlope(line, True)
        element.set_SlopeAngle(line, shape.slope)
    offset = element.get_Parameter(DB.BuiltInParameter.ROOF_LEVEL_OFFSET_PARAM)
    shape.fit(doc, element, offset, shape.underside(z) - level.ProjectElevation)
    return element


def _by_corners(doc, shape, level, roof_type):
    """A flat roof whose corners are then lifted to their heights."""
    if not shape.slope:
        raise ValueError("It is flat already.")
    element, corners, _ = _footprint(doc, shape.outline, level, roof_type, False)
    doc.Regenerate()
    lowest = min(p[2] for p in shape.outline)
    editor = element.GetSlabShapeEditor()
    editor.Enable()
    doc.Regenerate()
    # Lifting one corner may renew the others, so take the vertex afresh each time.
    for corner, point in zip(corners, shape.outline):
        vertex = min(
            list(editor.SlabShapeVertices),
            key=lambda v: math.hypot(v.Position.X - corner.X, v.Position.Y - corner.Y),
        )
        editor.ModifySubElement(vertex, (point[2] - lowest) / FEET)
    offset = element.get_Parameter(DB.BuiltInParameter.ROOF_LEVEL_OFFSET_PARAM)
    shape.fit(doc, element, offset, shape.underside(lowest) - level.ProjectElevation)
    return element


def _as_solid(doc, shape, level, roof_type):
    """A plain solid in the Roofs category, which needs no rules of Revit's roofs."""
    corners = [DB.XYZ(p[0] / FEET, p[1] / FEET, shape.underside(p[2])) for p in shape.outline]
    loop = DB.CurveLoop()
    # An arc on a slope is part of an ellipse, so only a level roof gets true arcs.
    for curve in _curves(shape.outline, corners, not shape.slope):
        loop.Append(curve)
    loops, shapes = List[DB.CurveLoop](), List[DB.GeometryObject]()
    loops.Add(loop)
    shapes.Add(
        DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ(0, 0, 1), shape.upright)
    )
    element = DB.DirectShape.CreateElement(doc, DB.ElementId(DB.BuiltInCategory.OST_Roofs))
    element.SetShape(shapes)
    element.SetName("Roof from point cloud")
    return element


WAYS = (
    (_by_footprint, None),
    (_by_corners, "is a flat roof with lifted corners"),
    (_as_solid, "is a plain solid without a roof type"),
)


def create_roof(doc, number, roof, roof_type, level, comment, report):
    """Create one roof in the first way that Revit accepts. Returns (element, is a real roof)."""
    try:
        shape = _Shape(roof, roof_type, doc.Application.ShortCurveTolerance)
    except ValueError as error:
        report.append("Roof {} could not be created. {}".format(number, error))
        return None, False
    refused = []
    for way, note in WAYS:

        def action():
            element = way(doc, shape, level, roof_type)
            comment(element)
            return element

        try:
            element = in_transaction(doc, "Create roof", action)
        except Exception as error:
            refused.append("{}".format(error))
            continue
        if note:
            report.append(
                "Roof {} {}, because Revit refused the usual one: {}".format(
                    number, note, " / ".join(refused)
                )
            )
        return element, way is not _as_solid
    report.append("Roof {} could not be created. {}".format(number, " / ".join(refused)))
    return None, False


def roof_levels(doc, roofs, levels, create, report):
    """A level for each roof, at the height of its lowest edge.

    With create, roofs of about the same height share a new level, unless there is one
    already. Otherwise each roof gets the closest existing level below it.
    """
    # The slopes of one roof belong to the level of its eaves, also those that start higher up.
    feet = [
        (min(p[2] for p in roof["outline"]) if roof.get("eaves") is None else roof["eaves"]) / FEET
        for roof in roofs
    ]
    if not create:
        chosen = []
        for z in feet:
            below = [level for level in levels if level.ProjectElevation <= z]
            chosen.append(nearest(z, below or levels, lambda item: item.ProjectElevation))
        return chosen
    chosen = [None] * len(roofs)
    for z, members in height_groups(feet, 0.6 / FEET):
        level = nearest(z, levels, lambda item: item.ProjectElevation)
        if level is None or abs(level.ProjectElevation - z) > LEVEL_REACH:
            level = DB.Level.Create(doc, z)
            # Level.Create measures from the elevation base, which can differ.
            level.Elevation += z - level.ProjectElevation
            level.Name = unused_name("Roof", [other.Name for other in levels])
            levels.append(level)
            report.append("Created level {} at {:.3f} m.".format(level.Name, z * FEET))
        for k in members:
            chosen[k] = level
    return chosen

"""Creates Revit levels, floors, walls, openings, columns and roofs from a detection result."""
from __future__ import division

import math

import clr
from Autodesk.Revit import DB
from System.Collections.Generic import List

from pc2rvt_addin import FEET, inserts
from pc2rvt_addin.plan import clean_loop, nearest, round_size, slope_edge

LEVEL_MATCH = 0.05 / FEET  # a level this close to the scanned floor is used as it is
TYPE_MISMATCH = 0.010 / FEET
CLOSE = 0.005 / FEET


def type_name(element_type):
    return element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def basic_wall_types(doc):
    types = DB.FilteredElementCollector(doc).OfClass(DB.WallType)
    return [t for t in types if t.Kind == DB.WallKind.Basic]


def floor_types(doc):
    types = DB.FilteredElementCollector(doc).OfClass(DB.FloorType)
    return [t for t in types if not t.IsFoundationSlab]


def roof_types(doc):
    types = DB.FilteredElementCollector(doc).OfClass(DB.RoofType)
    # Sloped glazing has no layers, so its thickness is unknown.
    return [t for t in types if t.GetCompoundStructure() is not None]


def _comment(element, text):
    parameter = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if parameter and not parameter.IsReadOnly:
        parameter.Set(text)


def _loop(points, z, shortest):
    points = clean_loop([(p[0] / FEET, p[1] / FEET) for p in points], shortest)
    if points is None:
        return None
    corners = [DB.XYZ(x, y, z) for x, y in points]
    loop = DB.CurveLoop()
    for i, corner in enumerate(corners):
        loop.Append(DB.Line.CreateBound(corner, corners[(i + 1) % len(corners)]))
    return loop


def _create_roof(doc, roof, roof_type, levels):
    """Create one roof plane and return (element, warning or None)."""
    width = roof_type.GetCompoundStructure().GetWidth()
    slope = roof["slope"]
    upright = width * math.sqrt(1 + slope**2)  # thickness measured straight down
    if slope:
        points, side, z = slope_edge(roof["outline"], roof["downhill"])
    else:
        points, side, z = roof["outline"], None, roof["outline"][0][2]
    drop = upright if roof["scanned_face"] == "top" else 0.0
    base = z / FEET - drop
    lowest = min(p[2] for p in points) / FEET - drop
    highest = max(p[2] for p in points) / FEET - drop + upright

    below = [level for level in levels if level.ProjectElevation <= base + LEVEL_MATCH]
    level = nearest(base, below or levels, lambda item: item.ProjectElevation)
    height = level.ProjectElevation
    corners = [DB.XYZ(p[0] / FEET, p[1] / FEET, height) for p in points]
    footprint = DB.CurveArray()
    for i, corner in enumerate(corners):
        footprint.Append(DB.Line.CreateBound(corner, corners[(i + 1) % len(corners)]))
    sides = clr.Reference[DB.ModelCurveArray]()
    element = doc.Create.NewFootPrintRoof(footprint, level, roof_type, sides)
    if side is not None:
        # Match by position, because the order of the returned sides is not documented.
        middle = (corners[side] + corners[(side + 1) % len(corners)]) * 0.5
        curve = min(
            list(sides.Value),
            key=lambda c: c.GeometryCurve.Evaluate(0.5, True).DistanceTo(middle),
        )
        element.set_DefinesSlope(curve, True)
        element.set_SlopeAngle(curve, slope)
    offset = element.get_Parameter(DB.BuiltInParameter.ROOF_LEVEL_OFFSET_PARAM)
    offset.Set(base - height)
    doc.Regenerate()

    # Revit can measure the offset differently, so check against the real shape.
    box = element.get_BoundingBox(None)
    if box is None:
        raise ValueError("Revit gave it no shape.")
    error = box.Min.Z - lowest
    if abs(error) > CLOSE:
        offset.Set(base - height - error)
        doc.Regenerate()
        box = element.get_BoundingBox(None)
    if abs(box.Min.Z - lowest) > 5 * CLOSE or abs(box.Max.Z - highest) > 10 * CLOSE:
        return element, "does not match the scanned height. Check it against the point cloud"
    return element, None


def _build_roofs(doc, roofs, roof_type, levels, report):
    """Create the roofs. Returns their elements, with None for any that failed."""
    created = []
    for number, roof in enumerate(roofs, 1):
        step = DB.SubTransaction(doc)
        step.Start()
        try:
            element, warning = _create_roof(doc, roof, roof_type, levels)
            measured = roof["thickness"]
            _comment(
                element,
                "Point cloud: roof scanned from {}, {}, slope {:.1f} degrees".format(
                    "above" if roof["scanned_face"] == "top" else "below",
                    "{:.0f} mm thick".format(measured * 1000) if measured else "thickness not measured",
                    math.degrees(math.atan(roof["slope"])),
                ),
            )
            step.Commit()
        except Exception as error:
            step.RollBack()
            report.append("Roof {} could not be created. {}".format(number, error))
            element = None
        else:
            if warning:
                report.append("Roof {} {}.".format(number, warning))
        created.append(element)
    return created


def _build_openings(doc, made, chosen, report):
    """Doors, windows or plain openings in the walls just created. Returns their numbers."""
    counts, unsized = {"door": 0, "window": 0}, set()
    for number, index, element, level, wall in made:
        for opening in wall["openings"]:
            kind = opening["kind"]
            if chosen.get(kind) is None:
                continue
            opening = dict(
                opening, width=round_size(opening["width"]), height=round_size(opening["height"])
            )
            step = DB.SubTransaction(doc)
            step.Start()
            try:
                added, sized = inserts.add_opening(
                    doc, element, level, (wall["start"], wall["end"]), wall["base"], opening, chosen[kind]
                )
                _comment(
                    added,
                    "Point cloud: {:.0f} x {:.0f} mm, confidence {:.2f}".format(
                        opening["width"] * 1000, opening["height"] * 1000, opening["confidence"]
                    ),
                )
                step.Commit()
                counts[kind] += 1
                if not sized:
                    unsized.add(kind)
            except Exception as error:
                step.RollBack()
                report.append(
                    "Level {} wall {}: a {} could not be created. {}".format(number, index, kind, error)
                )
    for kind in sorted(unsized):
        report.append(
            "The chosen {} family has no width and height that can be set, so its own size was used. "
            "The scanned size is in Comments.".format(kind)
        )
    return counts


def _build_columns(doc, storey, number, level, symbol, minimum_confidence, report):
    count = 0
    for column in storey["columns"]:
        if column["confidence"] < minimum_confidence:
            continue
        column = dict(column, width=round_size(column["width"]), depth=round_size(column["depth"]))
        size = "{:.0f} x {:.0f} mm".format(column["width"] * 1000, column["depth"] * 1000)
        step = DB.SubTransaction(doc)
        step.Start()
        try:
            element, sized = inserts.add_column(doc, column, level, storey["elevation"], symbol)
            _comment(element, "Point cloud: {}, confidence {:.2f}".format(size, column["confidence"]))
            step.Commit()
        except Exception as error:
            step.RollBack()
            report.append("Level {}: a column could not be created. {}".format(number, error))
            continue
        count += 1
        if not sized:
            report.append(
                "Level {}: a column is {} in the scan, but the chosen family could not be set "
                "to that size.".format(number, size)
            )
    return count


def build(
    doc,
    result,
    wall_types,
    floor_type,
    roof_type,
    minimum_confidence,
    new_levels,
    openings=None,
    column_type=None,
):
    """Create everything in one transaction. Returns a list of report lines.

    roof_type and column_type are None to leave those out. openings gives a family type,
    or inserts.PLAIN, for "door" and "window". One that is missing or None is left out.
    """
    report = []
    shortest = doc.Application.ShortCurveTolerance
    counts = {"walls": 0, "floors": 0, "roofs": 0, "columns": 0, "skipped": 0}
    attach, made = [], []
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    transaction = DB.Transaction(doc, "Create from point cloud")
    transaction.Start()
    try:
        for number, storey in enumerate(result["storeys"], 1):
            z = storey["elevation"] / FEET
            level = nearest(z, levels, lambda item: item.ProjectElevation)
            if level is None or (
                new_levels
                and not storey["annex"]
                and abs(level.ProjectElevation - z) > LEVEL_MATCH
            ):
                level = DB.Level.Create(doc, z)
                levels.append(level)
                # Level.Create measures from the elevation base, which can differ.
                level.Elevation += z - level.ProjectElevation
                report.append("Created level {}.".format(level.Name))
            offset = z - level.ProjectElevation

            for area in storey["floors"]:
                loops = List[DB.CurveLoop]()
                for points in area:
                    loop = _loop(points, z, shortest)
                    if loop is not None:
                        loops.Add(loop)
                if loops.Count == 0:
                    continue
                try:
                    floor = DB.Floor.Create(doc, loops, floor_type.Id, level.Id)
                except Exception as error:
                    report.append("Level {}: a floor could not be created. {}".format(number, error))
                    continue
                floor.get_Parameter(DB.BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM).Set(offset)
                slab = storey["slab_thickness"]
                _comment(
                    floor,
                    "Point cloud: slab {}".format(
                        "{:.0f} mm".format(slab * 1000) if slab else "thickness not measured"
                    ),
                )
                counts["floors"] += 1

            for index, wall in enumerate(storey["walls"], 1):
                if wall["confidence"] < minimum_confidence:
                    counts["skipped"] += 1
                    continue
                width = wall["thickness"] / FEET
                wall_type = nearest(width, wall_types, lambda item: item.Width)
                base = wall["base"] / FEET
                a, b = [DB.XYZ(p[0] / FEET, p[1] / FEET, base) for p in (wall["start"], wall["end"])]
                try:
                    created = DB.Wall.Create(
                        doc,
                        DB.Line.CreateBound(a, b),
                        wall_type.Id,
                        level.Id,
                        wall["height"] / FEET,
                        base - level.ProjectElevation,
                        False,
                        False,
                    )
                except Exception as error:
                    report.append("Level {} wall {} could not be created. {}".format(number, index, error))
                    continue
                _comment(
                    created,
                    "Point cloud: {:.0f} mm {}, confidence {:.2f}".format(
                        wall["thickness"] * 1000,
                        "measured" if wall["thickness_measured"] else "assumed",
                        wall["confidence"],
                    ),
                )
                counts["walls"] += 1
                made.append((number, index, created, level, wall))
                if wall["under_roof"]:
                    attach.append((number, index, created, wall["under_roof"]))
                if abs(wall_type.Width - width) > TYPE_MISMATCH:
                    report.append(
                        "Level {} wall {} is {:.0f} mm in the scan. The closest type is {} "
                        "({:.0f} mm).".format(
                            number,
                            index,
                            wall["thickness"] * 1000,
                            type_name(wall_type),
                            wall_type.Width * FEET * 1000,
                        )
                    )
            if column_type is not None:
                counts["columns"] += _build_columns(
                    doc, storey, number, level, column_type, minimum_confidence, report
                )
        doc.Regenerate()
        cut = _build_openings(doc, made, openings or {}, report)
        if roof_type is not None and result["roofs"]:
            if not levels:
                levels.append(DB.Level.Create(doc, 0.0))
            roofs = _build_roofs(doc, result["roofs"], roof_type, levels, report)
            counts["roofs"] = sum(roof is not None for roof in roofs)
            for number, index, wall, under in attach:
                for roof in under:
                    if roofs[roof] is None:
                        continue
                    try:
                        wall.AddAttachment(roofs[roof].Id, DB.AttachmentLocation.Top)
                    except Exception:
                        report.append(
                            "Level {} wall {} could not be attached to roof {}. Attach its top "
                            "by hand.".format(number, index, roof + 1)
                        )
        status = transaction.Commit()
    except Exception:
        transaction.RollBack()
        raise
    if status != DB.TransactionStatus.Committed:
        return ["Revit did not accept the changes, so nothing was created."]
    report.insert(
        0,
        "Created {walls} walls, {doors} doors, {windows} windows, {columns} columns, {floors} floors and "
        "{roofs} roofs. Skipped {skipped} walls below the chosen confidence.".format(
            doors=cut["door"], windows=cut["window"], **counts
        ),
    )
    return report

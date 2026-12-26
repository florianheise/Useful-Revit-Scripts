"""Creates Revit levels, floors and walls from a detection result."""
from __future__ import division

from Autodesk.Revit import DB
from System.Collections.Generic import List

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import clean_loop, nearest

LEVEL_MATCH = 0.05 / FEET  # a level this close to the scanned floor is used as it is
TYPE_MISMATCH = 0.010 / FEET


def type_name(element_type):
    return element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def basic_wall_types(doc):
    types = DB.FilteredElementCollector(doc).OfClass(DB.WallType)
    return [t for t in types if t.Kind == DB.WallKind.Basic]


def floor_types(doc):
    types = DB.FilteredElementCollector(doc).OfClass(DB.FloorType)
    return [t for t in types if not t.IsFoundationSlab]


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


def build(doc, result, wall_types, floor_type, minimum_confidence, new_levels):
    """Create everything in one transaction. Returns a list of report lines."""
    report = []
    shortest = doc.Application.ShortCurveTolerance
    counts = {"walls": 0, "floors": 0, "skipped": 0}
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    transaction = DB.Transaction(doc, "Create from point cloud")
    transaction.Start()
    try:
        for number, storey in enumerate(result["storeys"], 1):
            z = storey["elevation"] / FEET
            level = nearest(z, levels, lambda item: item.ProjectElevation)
            if level is None or (new_levels and abs(level.ProjectElevation - z) > LEVEL_MATCH):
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
                a, b = [DB.XYZ(p[0] / FEET, p[1] / FEET, z) for p in (wall["start"], wall["end"])]
                try:
                    created = DB.Wall.Create(
                        doc,
                        DB.Line.CreateBound(a, b),
                        wall_type.Id,
                        level.Id,
                        storey["height"] / FEET,
                        offset,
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
        status = transaction.Commit()
    except Exception:
        transaction.RollBack()
        raise
    if status != DB.TransactionStatus.Committed:
        return ["Revit did not accept the changes, so nothing was created."]
    report.insert(
        0,
        "Created {walls} walls and {floors} floors. Skipped {skipped} walls below the chosen "
        "confidence.".format(**counts),
    )
    return report

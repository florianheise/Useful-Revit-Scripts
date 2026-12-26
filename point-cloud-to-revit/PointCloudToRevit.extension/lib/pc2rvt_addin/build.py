"""Creates Revit levels, floors, walls, openings, columns, ceilings and roofs from a detection result."""
from __future__ import division

import math

from Autodesk.Revit import DB
from System.Collections.Generic import List

from pc2rvt_addin import FEET, inserts
from pc2rvt_addin.plan import clean_loop, nearest, round_size
from pc2rvt_addin.roofs import create_roof, in_transaction, roof_levels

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


def roof_types(doc):
    types = DB.FilteredElementCollector(doc).OfClass(DB.RoofType)
    # Sloped glazing has no layers, so its thickness is unknown.
    return [t for t in types if t.GetCompoundStructure() is not None]


def ceiling_types(doc):
    return list(DB.FilteredElementCollector(doc).OfClass(DB.CeilingType))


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


def _build_roofs(doc, roofs, roof_type, levels, report):
    """Create the roofs, each on its level. Returns their elements, None where it failed
    or where walls cannot be attached to it, and the number created."""
    created, count = [], 0
    for number, (roof, level) in enumerate(zip(roofs, levels), 1):
        measured = roof["thickness"]
        text = "Point cloud: roof scanned from {}, {}, slope {:.1f} degrees".format(
            "above" if roof["scanned_face"] == "top" else "below",
            "{:.0f} mm thick".format(measured * 1000) if measured else "thickness not measured",
            math.degrees(math.atan(roof["slope"])),
        )
        element, real = create_roof(
            doc, number, roof, roof_type, level, lambda made: _comment(made, text), report
        )
        count += element is not None
        created.append(element if real else None)
    return created, count


def _attach_walls(doc, attach, roofs, report):
    for number, index, wall, under in attach:
        for k in under:
            roof = roofs[k]
            if roof is None:
                continue
            try:
                in_transaction(
                    doc,
                    "Attach wall to roof",
                    lambda: wall.AddAttachment(roof.Id, DB.AttachmentLocation.Top),
                )
            except Exception:
                report.append(
                    "Level {} wall {} could not be attached to roof {}. Attach its top "
                    "by hand.".format(number, index, k + 1)
                )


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


def _build_columns(doc, storey, number, minimum_confidence, report):
    count = 0
    for column in storey["columns"]:
        if column["confidence"] < minimum_confidence:
            continue
        column = dict(column, width=round_size(column["width"]), depth=round_size(column["depth"]))
        size = "{:.0f} x {:.0f} mm".format(column["width"] * 1000, column["depth"] * 1000)
        step = DB.SubTransaction(doc)
        step.Start()
        try:
            element = inserts.add_column(doc, column, storey["elevation"])
            _comment(element, "Point cloud: {}, confidence {:.2f}".format(size, column["confidence"]))
            step.Commit()
        except Exception as error:
            step.RollBack()
            report.append("Level {}: a column could not be created. {}".format(number, error))
            continue
        count += 1
    return count


def _build_ceilings(doc, storey, ceiling_type, level, number, report):
    count = 0
    for ceiling in storey["ceilings"]:
        z = ceiling["elevation"] / FEET
        loops = List[DB.CurveLoop]()
        for points in ceiling["outline"]:
            loop = _loop(points, z, doc.Application.ShortCurveTolerance)
            if loop is not None:
                loops.Add(loop)
        if loops.Count == 0:
            continue
        step = DB.SubTransaction(doc)
        step.Start()
        try:
            element = DB.Ceiling.Create(doc, loops, ceiling_type.Id, level.Id)
            element.get_Parameter(DB.BuiltInParameter.CEILING_HEIGHTABOVELEVEL_PARAM).Set(
                z - level.ProjectElevation
            )
            _comment(
                element,
                "Point cloud: {:.0f} mm above the floor, {:.0f}% seen".format(
                    (ceiling["elevation"] - storey["elevation"]) * 1000, ceiling["seen"] * 100
                ),
            )
            step.Commit()
        except Exception as error:
            step.RollBack()
            report.append("Level {}: a ceiling could not be created. {}".format(number, error))
            continue
        count += 1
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
    columns=False,
    ceiling_type=None,
    new_roof_levels=False,
):
    """Create everything as one step to undo. Returns a list of report lines.

    roof_type and ceiling_type are None to leave the roofs and ceilings out. openings gives a family type,
    or inserts.PLAIN, for "door" and "window". One that is missing or None is left out.
    """
    report = []
    shortest = doc.Application.ShortCurveTolerance
    counts = {"walls": 0, "floors": 0, "roofs": 0, "ceilings": 0, "columns": 0, "skipped": 0}
    attach, made = [], []
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    group = DB.TransactionGroup(doc, "Create from point cloud")
    group.Start()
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
            if ceiling_type is not None:
                counts["ceilings"] += _build_ceilings(doc, storey, ceiling_type, level, number, report)
            if columns:
                counts["columns"] += _build_columns(doc, storey, number, minimum_confidence, report)
        doc.Regenerate()
        cut = _build_openings(doc, made, openings or {}, report)
        roofs = result["roofs"]
        if roofs and (roof_type is not None or new_roof_levels):
            if not levels and not new_roof_levels:
                levels.append(DB.Level.Create(doc, 0.0))
            roofs_on = roof_levels(doc, roofs, levels, new_roof_levels, report)
        status = transaction.Commit()
    except Exception:
        transaction.RollBack()
        group.RollBack()
        raise
    if status != DB.TransactionStatus.Committed:
        group.RollBack()
        return ["Revit did not accept the changes, so nothing was created."]
    if roofs and roof_type is not None:
        try:
            made_roofs, counts["roofs"] = _build_roofs(doc, roofs, roof_type, roofs_on, report)
            _attach_walls(doc, attach, made_roofs, report)
        except Exception as error:  # keep the rest of the model
            report.append("The roofs could not be finished. {}".format(error))
    elif roofs:
        report.append("{} roof planes were found and left out, as chosen.".format(len(roofs)))
    group.Assimilate()
    report.insert(
        0,
        "Created {walls} walls, {doors} doors, {windows} windows, {columns} columns, {floors} floors, "
        "{ceilings} ceilings and {roofs} roofs. Skipped {skipped} walls below the chosen confidence.".format(
            doors=cut["door"], windows=cut["window"], **counts
        ),
    )
    return report

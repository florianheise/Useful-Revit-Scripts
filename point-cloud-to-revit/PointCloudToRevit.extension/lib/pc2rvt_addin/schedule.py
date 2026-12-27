# -*- coding: utf-8 -*-
"""Makes the families of a checked list of doors and windows, and puts them into the walls of the model."""
from __future__ import division

import os

from Autodesk.Revit import DB

from pc2rvt_addin import FEET, doors, export, jobs, windows
from pc2rvt_addin.plan import nearest
from pc2rvt_addin.roofs import in_transaction
from pc2rvt_addin.schedule_plan import centre_of, design_of, overlaps, wall_for

COMMENT = "Point cloud"  # how the comments of everything that this add-on makes start
MADE = "families.json"  # in the job folder: the families made from its list


def _host_walls(doc):
    """The walls that can hold a door, as dictionaries in metres with the wall itself under "wall"."""
    found = []
    for wall in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
        line = wall.Location.Curve if isinstance(wall.Location, DB.LocationCurve) else None
        if wall.WallType.Kind == DB.WallKind.Curtain or not isinstance(line, (DB.Line, DB.Arc)):
            continue
        box = wall.get_BoundingBox(None)
        if box is None:
            continue

        def point(p):
            return [p.X * FEET, p.Y * FEET]

        found.append({
            "wall": wall, "line": line, "thickness": wall.Width * FEET,
            "start": point(line.GetEndPoint(0)), "end": point(line.GetEndPoint(1)),
            "middle": point(line.Evaluate(0.5, True)) if isinstance(line, DB.Arc) else None,
            "base": box.Min.Z * FEET, "top": box.Max.Z * FEET,
        })
    return found


def _comment_of(element):
    parameter = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    return (parameter.AsString() if parameter is not None else None) or ""


def _size_of(item, types):
    if item["type"] is None:
        return item["size"]
    return [size["value"] for size in types[item["type"]]["sizes"]]


def find_places(doc, checklist):
    """Where each item that is to be built goes, as [(item, wall or None, [what this add-on put there], other things there)].

    wall is one of _host_walls.
    """
    types = dict((kind["id"], kind) for kind in checklist["types"])
    walls, inserts, places = _host_walls(doc), {}, []
    for item in checklist["items"]:
        if not item["use"]:
            continue
        size = _size_of(item, types)
        wall = wall_for(item, size[1], walls)
        ours, others = [], 0
        if wall is not None:
            key = str(wall["wall"].Id)
            if key not in inserts:
                inserts[key] = [doc.GetElement(i) for i in wall["wall"].FindInserts(True, False, False, False)]
            for insert in inserts[key]:
                opening = export._opening(doc, insert, wall["line"], wall["base"])
                if opening is None or not overlaps(wall, item, size, opening):
                    continue
                if _comment_of(insert).startswith(COMMENT):
                    ours.append(insert.Id)
                else:
                    others += 1
        places.append((item, wall, ours, others))
    return places


# Families


def make_families(app, doc, folder, checklist, looks, template_of, save_in, progress, report):
    """A family for every type in use. Returns {id of the type: (family symbol, side of its exterior)}.

    Types that were made from this list before, and did not change, are used again. template_of(kind)
    gives the path of the family template for "door" or "window".
    """
    path = os.path.join(folder, MADE)
    known = jobs.read_json(path) if os.path.isfile(path) else {}
    used = set(item["type"] for item in checklist["items"] if item["use"] and item["type"])
    kinds = [kind for kind in checklist["types"] if kind["id"] in used]
    loaded = dict((f.Name, f) for f in DB.FilteredElementCollector(doc).OfClass(DB.Family))
    made = {}
    for done, kind in enumerate(kinds):
        if not progress(done, len(kinds)):
            break
        design, note = design_of(kind, checklist, looks)
        width, height = [size["value"] for size in kind["sizes"]]
        # Everything that the family depends on.
        recipe = "{:.4f} {:.4f} {} {} {}".format(width, height, kind["name"], kind["pattern"], design.get("seen_from"))
        before = known.get(kind["id"])
        if before and before["recipe"] == recipe and before["family"] in loaded:
            made[kind["id"]] = _symbol(doc, loaded[before["family"]]), before["front"]
            continue
        type_name = "{:.0f} x {:.0f} mm".format(width * 1000, height * 1000)
        name = "".join(c for c in kind["name"] if c not in '\\/:{}[]|;<>?`~*"').strip() or type_name
        try:
            if kind["kind"] == "door":
                family, front, lines = doors.make_door(
                    app, doc, template_of("door"), design, width, height, name, type_name, save_in
                )
            else:
                sills = [i["low"] for i in checklist["items"] if i["use"] and i["type"] == kind["id"]]
                family, front, lines = windows.make_window(
                    app, doc, template_of("window"), design, width, height, sorted(sills)[len(sills) // 2], name, type_name, save_in
                )
        except Exception as error:
            report.append("The family {} could not be made, so its {}s are left out. {}".format(kind["name"], kind["kind"], error))
            continue
        report += ["{}: {}".format(name, line) for line in lines[2:]]  # not where it was loaded and saved
        if note:
            report.append(note)
        made[kind["id"]] = _symbol(doc, family), front
        known[kind["id"]] = {"recipe": recipe, "family": family.Name, "front": front}
        jobs.write_json(path, known)
    return made


def _symbol(doc, family):
    return doc.GetElement(list(family.GetFamilySymbolIds())[0])


# Placing


def _axes(instance):
    """Where the x and y axis of its family point in the model, for a door or window as it stands now."""
    for part in instance.get_Geometry(DB.Options()) or ():
        if isinstance(part, DB.GeometryInstance):
            return part.Transform.BasisX, part.Transform.BasisY
    return instance.HandOrientation, instance.FacingOrientation


def _turn(doc, instance, front, facing, hinge):
    """Flip a door or window until it faces and hangs the right way. Returns what could not be done.

    front is the side of the family that is its exterior, facing the direction that should look in
    the model, and hinge the direction from the middle to the hinges, or None.
    """

    def wrong():
        x, y = _axes(instance)
        around = front * (y.X * facing[0] + y.Y * facing[1]) < 0
        # Seen from the exterior the hinges of the family are on the left, which is +x if that is towards +y.
        other = hinge is not None and front * (x.X * hinge[0] + x.Y * hinge[1]) < 0
        return around, other

    if wrong()[0] and instance.CanFlipFacing:
        instance.flipFacing()
        doc.Regenerate()
    if wrong()[1] and instance.CanFlipHand:
        instance.flipHand()
        doc.Regenerate()
    around, other = wrong()
    return ["it faces the wrong way"] * around + ["its hinges are on the wrong side"] * other


def _place(doc, item, wall, size, symbol, front, level):
    """Put one item into its wall. Returns (element, what is not right about it)."""
    x, y = centre_of(item)
    z = item["base"] + item["low"]
    (dx, dy), host = item["along"], wall["wall"]
    if symbol is None:
        half = size[0] / 2
        ends = [DB.XYZ((x + s * half * dx) / FEET, (y + s * half * dy) / FEET, h / FEET) for s, h in ((-1, z), (1, z + size[1]))]
        return doc.Create.NewOpening(host, *ends), []
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    element = doc.Create.NewFamilyInstance(
        DB.XYZ(x / FEET, y / FEET, z / FEET), symbol, host, level, DB.Structure.StructuralType.NonStructural
    )
    parameter = element.get_Parameter(DB.BuiltInParameter.INSTANCE_SILL_HEIGHT_PARAM)
    if parameter is not None and not parameter.IsReadOnly:
        parameter.Set(z / FEET - level.ProjectElevation)
    doc.Regenerate()
    side = item["opens"] if item["kind"] == "door" else item["outside"]
    hinge = None
    if item["kind"] == "door" and item["leaves"] != 2:
        hinge = item["hinge"] * dx, item["hinge"] * dy
    return element, _turn(doc, element, front, (-side * dy, side * dx), hinge)


def _describe(item):
    how = "measured closely" if item["measured"] else "size from Detect, not measured closely"
    return "{}: {}, {:.0f} x {:.0f} mm, {}".format(COMMENT, item["name"], item["size"][0] * 1000, item["size"][1] * 1000, how)


def place_all(doc, checklist, places, families, replace, report):
    """Put every item into its wall, as one step to undo. Returns the numbers {kind: count}.

    With replace, what this add-on put in the same place before is deleted first.
    """
    types = dict((kind["id"], kind) for kind in checklist["types"])
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    counts, gone = {"door": 0, "window": 0, "opening": 0}, set()
    group = DB.TransactionGroup(doc, "Doors and windows from the point cloud")
    group.Start()
    try:
        for item, wall, ours, others in places:
            name = item["name"]
            if wall is None:
                report.append("{} was left out: there is no wall in the model at its place.".format(name))
                continue
            if others:
                report.append("{} was left out: the wall already has a door, window or opening there.".format(name))
                continue
            if ours and not replace:
                report.append("{} was left out: what Create or this button made there before was kept.".format(name))
                continue
            if item["type"] is not None and item["type"] not in families:
                continue  # its family could not be made, which was reported there
            symbol, front = families[item["type"]] if item["type"] is not None else (None, 1)
            size, level = _size_of(item, types), nearest(item["base"], levels, lambda l: l.ProjectElevation * FEET)

            def put():
                for old in ours:
                    if str(old) not in gone:
                        doc.Delete(old)
                doc.Regenerate()
                element, faults = _place(doc, item, wall, size, symbol, front, level)
                parameter = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                if parameter is not None and not parameter.IsReadOnly:
                    parameter.Set(_describe(item))
                return faults

            try:
                faults = in_transaction(doc, name, put)
            except Exception as error:
                report.append("{} could not be placed. {}".format(name, error))
                continue
            gone.update([str(old) for old in ours])
            counts["opening" if symbol is None else item["kind"]] += 1
            for fault in faults:
                report.append("{} is in place, but {}. Flip it by hand.".format(name, fault))
    except Exception:
        group.RollBack()
        raise
    group.Assimilate()
    return counts

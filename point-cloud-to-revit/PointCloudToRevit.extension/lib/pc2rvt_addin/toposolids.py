"""Creates toposolids from the ground that the engine found."""
from __future__ import division

from Autodesk.Revit import DB
from System.Collections.Generic import List

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import nearest
from pc2rvt_addin.roofs import in_transaction

CLOSE = 0.005 / FEET


def toposolid_types(doc):
    """The toposolid types of the model by name."""
    types = DB.FilteredElementCollector(doc).OfClass(DB.ToposolidType)
    return dict((t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString(), t) for t in types)


def _points(rows):
    return [DB.XYZ(x / FEET, y / FEET, z / FEET) for x, y, z in rows]


def _create(doc, area, topo_type, level):
    """One toposolid. Returns (element, number of corners that are not at the scanned height)."""
    corners, inner = _points(area["outline"]), _points(area["points"])
    flat = [DB.XYZ(p.X, p.Y, level.ProjectElevation) for p in corners]
    loop = DB.CurveLoop()
    for k in range(len(flat)):
        loop.Append(DB.Line.CreateBound(flat[k], flat[(k + 1) % len(flat)]))
    loops, points = List[DB.CurveLoop](), List[DB.XYZ]()
    loops.Add(loop)
    # Every corner is a point as well. One without a height would be drawn down to the level.
    for point in corners + inner:
        points.Add(point)
    element = DB.Toposolid.Create(doc, loops, points, topo_type.Id, level.Id)
    doc.Regenerate()

    def error():
        box = element.get_BoundingBox(None)
        if box is None:
            raise ValueError("Revit gave it no shape.")
        return box.Max.Z - max(p.Z for p in corners + inner)

    if abs(error()) > CLOSE:
        offset = element.get_Parameter(DB.BuiltInParameter.TOPOSOLID_HEIGHTABOVELEVEL_PARAM)
        offset.Set(offset.AsDouble() - error())
        doc.Regenerate()
        if abs(error()) > CLOSE:
            raise ValueError("Revit gave it another height than the scan.")
    return element, _corners_off(element, corners)


def _corners_off(element, corners):
    editor = element.GetSlabShapeEditor()
    if editor is None or not editor.IsEnabled:
        return 0
    made = [vertex.Position for vertex in editor.SlabShapeVertices]
    off = 0
    for corner in corners:
        beside = [p.Z for p in made if abs(p.X - corner.X) < CLOSE and abs(p.Y - corner.Y) < CLOSE]
        off += bool(beside) and min(abs(z - corner.Z) for z in beside) > 2 * CLOSE
    return off


def create_toposolids(doc, ground, topo_type):
    """Create all areas as one step to undo. Returns a list of report lines."""
    report, count = [], 0
    group = DB.TransactionGroup(doc, "Create ground from point cloud")
    group.Start()
    try:
        levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
        for number, area in enumerate(ground["areas"], 1):
            heights = sorted(p[2] for p in area["outline"])
            level = nearest(heights[len(heights) // 2] / FEET, levels, lambda item: item.ProjectElevation)
            if level is None:
                raise ValueError("This model has no level to put the ground on.")

            def action():
                element, off = _create(doc, area, topo_type, level)
                comments = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                if comments and not comments.IsReadOnly:
                    comments.Set(
                        "Point cloud: ground, {:.0f}% scanned, the rest assumed".format(area["scanned"] * 100)
                    )
                return off

            try:
                off = in_transaction(doc, "Create toposolid", action)
            except Exception as error:
                report.append("Toposolid {} could not be created. {}".format(number, error))
                continue
            count += 1
            report.append(
                "Toposolid {}: {:.0f} m2 on {}, {} points.".format(
                    number, area["area"], level.Name, len(area["outline"]) + len(area["points"])
                )
            )
            if off:
                report.append("{} corners of its edge are not at the scanned height. Check the edge.".format(off))
    except Exception:
        group.RollBack()
        raise
    if count:
        group.Assimilate()
    else:
        group.RollBack()
    report.insert(0, "Created {} toposolid{}.".format(count, "" if count == 1 else "s"))
    return report

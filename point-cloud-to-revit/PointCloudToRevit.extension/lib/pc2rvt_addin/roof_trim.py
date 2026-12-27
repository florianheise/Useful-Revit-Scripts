"""Reads the edges of the roofs in the model and the scan beside them, and adds gutters, barges and flashings.

They are Revit's own gutters and fascias, each with a profile family drawn for it. Revit has no tool for barges and
flashings, and its fascia is the one that follows any edge of a roof.
"""
from __future__ import division

import os

import clr
from Autodesk.Revit import DB
from Autodesk.Revit.DB import Architecture as arch
from System.IO import Directory, File, SearchOption

from pc2rvt_addin import FEET, jobs
from pc2rvt_addin.cloud import LIMIT, SMALLEST_TILE, TILE, _cloud_transform, _filter, _write
from pc2rvt_addin.plan import outline_parts, unused_name
from pc2rvt_addin.railings import _copy, _draw, _families, _load, _name, _symbol, _types
from pc2rvt_addin.roof_edges import (
    beside_wall,
    chains,
    drawn_as,
    fit_moves,
    frame_of,
    in_section,
    misplaced,
    sort_edges,
)
from pc2rvt_addin.roofs import in_transaction
from pc2rvt_addin.tiles import make_tiles, read_tile

SPACING = 0.006  # metres between the points read from Revit
AROUND = ((-0.5, -0.5), (0.45, 0.5))  # metres out and up from an edge that are read
CLOSE = 0.003  # metres that a sweep may lie off its place
CLOSE_ON_ARCS = 0.020
MOST_DRAWINGS = 4  # a profile is drawn again at most this often
MARK = "Point cloud trim"  # start of the comment on everything made here
IDENTITY = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]


# Reading the model

def _metres(point):
    return point.X * FEET, point.Y * FEET, point.Z * FEET


def _xyz(point):
    return DB.XYZ(*[c / FEET for c in point])


def _solids(geometry):
    for item in geometry or []:
        if isinstance(item, DB.Solid):
            if item.Faces.Size:
                yield item
        elif isinstance(item, DB.GeometryInstance):
            for solid in _solids(item.GetInstanceGeometry()):
                yield solid


def _corners(curve):
    if isinstance(curve, DB.Line):
        return [_metres(curve.GetEndPoint(0)), _metres(curve.GetEndPoint(1))]
    return [_metres(p) for p in curve.Tessellate()]


def _top_faces(roof):
    """(faces that carry references, True if some are curved) of the upper side of a roof."""
    options = DB.Options()
    options.ComputeReferences = True
    options.IncludeNonVisibleObjects = False
    tops, curved = [], False
    for reference in DB.HostObjectUtils.GetTopFaces(roof):
        face = roof.GetGeometryObjectFromReference(reference)
        if isinstance(face, DB.PlanarFace):
            tops.append(face)
        else:
            curved = True
    found = []
    for solid in _solids(roof.get_Geometry(options)):
        for face in solid.Faces:
            if isinstance(face, DB.PlanarFace) and any([
                face.FaceNormal.DotProduct(top.FaceNormal) > 0.99999
                and abs((face.Origin - top.Origin).DotProduct(top.FaceNormal)) < 0.001
                for top in tops
            ]):
                found.append(face)
    return found, curved


def _walls(doc):
    """Walls as roof_edges.beside_wall takes them. Those that end at a roof do not rise above it."""
    found = []
    for wall in DB.FilteredElementCollector(doc).OfClass(clr.GetClrType(DB.Wall)):
        attached = wall.get_Parameter(DB.BuiltInParameter.WALL_TOP_IS_ATTACHED)
        if attached is not None and attached.AsInteger():
            continue
        location, box = wall.Location, wall.get_BoundingBox(None)
        if box is None or not isinstance(location, DB.LocationCurve):
            continue
        points = _corners(location.Curve)
        for a, b in zip(points, points[1:]):
            found.append((a[:2], b[:2], wall.Width * FEET, box.Min.Z * FEET, box.Max.Z * FEET))
    return found


def read_edges(doc, roofs):
    """(edges, references, notes). An edge is what roof_edges.sort_edges gives, and its key is a place in references."""
    faces, references, notes = [], [], []
    for roof in roofs:
        try:
            tops, curved = _top_faces(roof)
        except Exception as error:
            notes.append("Roof {} could not be read. {}".format(roof.Id, error))
            continue
        if curved:
            notes.append("Roof {} has curved surfaces. Their edges are left out.".format(roof.Id))
        for face in tops:
            loops = []
            for loop in face.EdgeLoops:
                edges = []
                for edge in loop:
                    edges.append({"key": len(references), "points": _corners(edge.AsCurveFollowingFace(face))})
                    references.append(edge.Reference)
                loops.append(edges)
            normal = face.FaceNormal
            faces.append({"normal": (normal.X, normal.Y, normal.Z), "loops": loops})
    edges = sort_edges(faces)
    walls = _walls(doc)
    for edge in edges:
        edge["wall"] = edge["below"] or beside_wall(edge, walls)
    return edges, references, notes


# Reading the scan

def _box_along(a, b):
    """Region along a straight piece, as cloud.region_of gives it."""
    along, out, up = frame_of(a, b)
    frame = DB.Transform.Identity
    frame.BasisX, frame.BasisY, frame.BasisZ = DB.XYZ(*out), DB.XYZ(*along), DB.XYZ(*up)
    frame.Origin = _xyz(a)
    length = sum([(p - q) ** 2 for p, q in zip(a, b)]) ** 0.5
    (left, under), (right, over) = AROUND
    return [
        tuple([c / FEET for c in corner]) for corner in ((left, 0.0, under), (right, length, over))
    ] + [frame]


def read_points(cloud, edges, folder, progress):
    """Write the points along every edge and the job file. Returns their number, or None if cancelled.

    progress(done, total) returns False to cancel.
    """
    transform, total, counts = None, 0, []
    stream = File.Create(os.path.join(folder, "points.f32"))
    try:
        for done, edge in enumerate(edges):
            if not progress(done, len(edges)):
                return None
            count = 0
            for a, b in zip(edge["points"], edge["points"][1:]):
                low, high, frame = _box_along(a, b)

                def read(tile_low, tile_high):
                    points = cloud.GetPoints(_filter(tile_low, tile_high, frame), SPACING / FEET, LIMIT)
                    return points.Count, points

                for tile_low, tile_high in make_tiles(low, high, TILE):
                    for part_low, part_high, number, points in read_tile(
                        tile_low, tile_high, read, LIMIT, SMALLEST_TILE
                    ):
                        if transform is None:
                            transform = _cloud_transform(cloud, points, part_low, part_high, frame)
                        count += _write(stream, points, number)
            counts.append(count)
            total += count
    finally:
        stream.Close()
    rows = IDENTITY
    if transform is not None:
        columns = (transform.BasisX, transform.BasisY, transform.BasisZ, transform.Origin)
        rows = [[getattr(v, axis) * FEET for v in columns] for axis in ("X", "Y", "Z")]
    # Without "document", so that Create never takes this for the detection of a building.
    jobs.write_json(os.path.join(folder, "job.json"), {
        "kind": "gutters and flashings", "transform": rows,
        "edges": [dict(edge, count=count) for edge, count in zip(edges, counts)],
    })
    return total


# Creating

def find_template(app):
    """The family template for hosted profiles that came with Revit, or None."""
    home = app.FamilyTemplatePath
    if not home or not Directory.Exists(home):
        return None
    for path in sorted(Directory.GetFiles(home, "*.rft", SearchOption.AllDirectories)):
        stem = os.path.splitext(os.path.basename(path))[0].lower().replace(" ", "")
        if stem.endswith("profile-hosted"):
            return path
    return None


def write_profile(app, template, made, outline, name, folder):
    """Draw a profile in a new family and save it. Returns the path."""
    family = app.NewFamilyDocument(template)
    try:
        transaction = DB.Transaction(family, "Draw profile")
        transaction.Start()
        try:
            _draw(family, [part[1:] for part in outline_parts(outline)])
            usage = family.OwnerFamily.get_Parameter(DB.BuiltInParameter.FAM_PROFILE_USAGE)
            if usage is not None and not usage.IsReadOnly:
                kinds = DB.ProfileFamilyUsage
                usage.Set(int(kinds.Gutter if made["tool"] == "gutter" else kinds.Fascia))
        except Exception:
            transaction.RollBack()
            raise
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError("Revit did not accept the outline of the profile.")
        path = os.path.join(folder, name + ".rfa")
        options = DB.SaveAsOptions()
        options.OverwriteExistingFile = True
        family.SaveAs(path, options)
    finally:
        family.Close(False)
    return path


def _comment(element, text=None):
    """Set the comment, or return it."""
    parameter = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if parameter is None:
        return ""
    if text is None:
        return parameter.AsString() or ""
    if not parameter.IsReadOnly:
        parameter.Set(text)


def earlier(doc):
    """Ids of what an earlier run has made, with any lines that it stands on."""
    found = []
    # Revit's collector knows no gutters and fascias, only what they have in common.
    for kind in (DB.HostedSweep, DB.CurveElement):
        for element in DB.FilteredElementCollector(doc).OfClass(clr.GetClrType(kind)):
            if _comment(element).startswith(MARK):
                found.append(element.Id)
    return found


def _sweep_type(doc, made, profile):
    """The gutter or fascia type for a profile. A type of that name from an earlier run gets the profile too."""
    gutter = made["tool"] == "gutter"
    kind = arch.GutterType if gutter else arch.FasciaType
    present = [t for t in _types(doc, kind) if _name(t) == made["name"]]
    sweep_type = present[0] if present else _copy(doc, kind, made["name"])
    if sweep_type is None:
        raise ValueError("This model has no {} type to copy. Add one from a Revit template first.".format(made["tool"]))
    which = DB.BuiltInParameter.GUTTER_PROFILE_PARAM if gutter else DB.BuiltInParameter.FASCIA_PROFILE_PARAM
    if not sweep_type.get_Parameter(which).Set(profile):
        raise ValueError("Revit did not accept the profile {}.".format(made["name"]))
    return sweep_type


def _vertices(element):
    found = []
    for solid in _solids(element.get_Geometry(DB.Options())):
        for edge in solid.Edges:
            curve = edge.AsCurve()
            found += [_metres(curve.GetEndPoint(0)), _metres(curve.GetEndPoint(1))]
    return found


def _pieces(edges):
    return [piece for edge in edges for piece in zip(edge["points"], edge["points"][1:])]


def _sweep(doc, made, sweep_type, references, edges):
    """Create one gutter or fascia and flip it until it lies right. Returns (element, how far it is off)."""
    array = DB.ReferenceArray()
    for reference in references:
        array.Append(reference)
    create = doc.Create.NewGutter if made["tool"] == "gutter" else doc.Create.NewFascia
    element = create(sweep_type, array)
    if element is None:
        raise ValueError("Revit did not make it.")
    outline = [tuple(p) for p in made["outline"]]
    corners = [part[1] for part in outline_parts(outline)]
    limit = _limit(edges)
    tried = []
    # These go through all four ways round.
    for flip in (None, element.HorizontalFlip, element.VerticalFlip, element.HorizontalFlip):
        if flip is not None:
            flip()
        doc.Regenerate()
        off = misplaced(_vertices(element), _pieces(edges), outline, corners)
        tried.append(off)
        if off <= limit:
            return element, off
    # Back to the best one. By now it is only flipped vertically.
    across, over = element.HorizontalFlip, element.VerticalFlip
    for flip in ((over,), (across, over), (across,), ())[tried.index(min(tried))]:
        flip()
    doc.Regenerate()
    return element, misplaced(_vertices(element), _pieces(edges), outline, corners)


def _limit(edges):
    return CLOSE_ON_ARCS if any([len(edge["points"]) > 2 for edge in edges]) else CLOSE


def _line_on(doc, edge):
    """A model line along a straight edge, for Revit to follow where it refuses the edge itself."""
    a, b = edge["points"]
    up = frame_of(a, b)[2]
    third = [p + q for p, q in zip(a, up)]
    plane = DB.SketchPlane.Create(doc, DB.Plane.CreateByThreePoints(_xyz(a), _xyz(b), _xyz(third)))
    line = doc.Create.NewModelCurve(DB.Line.CreateBound(_xyz(a), _xyz(b)), plane)
    _comment(line, MARK + ", carries a flashing")
    return line.GeometryCurve.Reference


class _Run(object):
    """One attempt to create everything. moves holds how Revit may have moved the profiles that did not fit."""

    def __init__(self, doc, result, edges, references):
        self.doc, self.result, self.edges, self.references = doc, result, edges, references
        self.moves, self.report, self.counts, self.on_lines = {}, [], {}, 0

    def text(self, number, group):
        made = self.result["types"][number]
        seen = sum([self.result["edges"][k]["source"] == "scan" for k in group])
        partly = sum([self.result["edges"][k]["source"] == "partly assumed" for k in group])
        text = "{}: {}, ".format(MARK, made["trim"])
        if len(group) > 1:
            return text + "measured on {} of {} edges".format(seen, len(group))
        return text + ("measured" if seen else "partly assumed" if partly else "assumed")

    def make(self, number, sweep_type, group, on_line=False):
        """One sweep over a group of edges. Raises an error if Revit refuses it."""
        made = self.result["types"][number]
        edges = [self.edges[k] for k in group]

        def action():
            if on_line:
                references = [_line_on(self.doc, edges[0])]
            else:
                references = [self.references[edge["key"]] for edge in edges]
            element, off = _sweep(self.doc, made, sweep_type, references, edges)
            limit = _limit(edges)
            if off > limit and len(group) > 1:
                raise ValueError("It does not follow its corners.")
            if off > limit and len(edges[0]["points"]) == 2 and number not in self.moves:
                outline = [tuple(p) for p in made["outline"]]
                piece = edges[0]["points"]
                moves = fit_moves(
                    [part[1] for part in outline_parts(outline)], [in_section(v, piece) for v in _vertices(element)]
                )
                if moves:
                    self.moves[number] = moves
            _comment(element, self.text(number, group))
            return off

        off = in_transaction(self.doc, "Create {}".format(made["trim"]), action)
        if off > _limit(edges):
            self.report.append(
                "Edge {}: the {} lies {:.0f} mm off its place. Check it.".format(group[0] + 1, made["trim"], off * 1000)
                if off < 10 else "Edge {}: check the {}, because its shape could not be read.".format(
                    group[0] + 1, made["trim"])
            )
        self.counts[made["trim"]] = self.counts.get(made["trim"], 0) + len(group)

    def make_single(self, number, sweep_type, k):
        try:
            self.make(number, sweep_type, [k])
            return
        except Exception as error:
            refused = "{}".format(error)
        if len(self.edges[k]["points"]) == 2:
            try:
                self.make(number, sweep_type, [k], on_line=True)
                self.on_lines += 1
                return
            except Exception as error:
                refused += " / {}".format(error)
        self.report.append("Edge {}: the {} could not be created. {}".format(
            k + 1, self.result["types"][number]["trim"], refused))

    def make_all(self, sweep_types, chosen):
        for number in sorted(sweep_types):
            members = [k for k in chosen if self.result["edges"][k]["type"] == number]
            mitred = self.result["types"][number]["trim"] in ("gutter", "barge")
            groups = [[members[i] for i in chain] for chain in chains([self.edges[k] for k in members])] if mitred else []
            for group in groups or [[k] for k in members]:
                if len(group) > 1:
                    try:
                        self.make(number, sweep_types[number], group)
                        continue
                    except Exception:
                        pass  # one by one, then
                for k in group:
                    self.make_single(number, sweep_types[number], k)


def _attempt(doc, template, result, edges, references, chosen, folder, outlines, replace, redraw=()):
    """Create everything in a transaction group, which is left open. Returns (group, run).

    A profile that is loaded already is used as it is, unless its number is in redraw.
    """
    present = _families(doc)
    needed = sorted(set(result["edges"][k]["type"] for k in chosen))
    paths, taken = {}, set(present)
    for number in needed:
        name = result["types"][number]["name"]
        if name in present and number not in redraw:
            continue
        # Families have to be saved before anything is opened in the model.
        name = unused_name(name, taken)
        taken.add(name)
        paths[number] = write_profile(
            doc.Application, template, result["types"][number], outlines[number], name, folder)
    run = _Run(doc, result, edges, references)
    group = DB.TransactionGroup(doc, "Create gutters and flashings")
    group.Start()
    try:
        def prepare():
            if replace:
                for element in replace:
                    if doc.GetElement(element) is not None:
                        doc.Delete(element)
            types = {}
            for number in needed:
                made = result["types"][number]
                profile = _load(doc, paths[number]) if number in paths else _symbol(doc, present[made["name"]])
                types[number] = _sweep_type(doc, made, profile)
            return types

        run.make_all(in_transaction(doc, "Load profiles", prepare), chosen)
    except Exception:
        group.RollBack()
        raise
    return group, run


def create(doc, template, result, edges, references, chosen, folder, replace=()):
    """Create the gutters, barges and flashings on the chosen edges, as one step to undo. Returns lines for a report.

    chosen holds places in edges. replace holds ids of elements to delete first.
    """
    wanted = dict((k, [tuple(p) for p in made["outline"]]) for k, made in enumerate(result["types"]))
    outlines, untried = dict(wanted), {}
    group, run = _attempt(doc, template, result, edges, references, chosen, folder, outlines, replace)
    for _ in range(MOST_DRAWINGS):
        # Revit puts these profiles elsewhere than expected. Draw them again, moved the opposite way.
        again = [number for number in run.moves if untried.setdefault(number, run.moves[number])]
        if not again:
            break
        group.RollBack()
        for number in again:
            outlines[number] = drawn_as(wanted[number], untried[number][0])
            untried[number] = untried[number][1:]
        group, run = _attempt(doc, template, result, edges, references, chosen, folder, outlines, replace, untried)
    if not run.counts:
        group.RollBack()
        return ["Revit accepted none of them, so nothing was created."] + run.report
    group.Assimilate()
    lines = ["Created on {} edge{}: {}.".format(count, "" if count == 1 else "s", trim)
             for trim, count in sorted(run.counts.items())]
    if run.on_lines:
        lines.append(
            "{} of them follow a model line instead of the roof, because Revit refused the edge. Keep these lines.".format(
                run.on_lines))
    return lines + run.report


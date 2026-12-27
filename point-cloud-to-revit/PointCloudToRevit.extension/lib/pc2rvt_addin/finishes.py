# -*- coding: utf-8 -*-
"""Lists the faces of the model that can be painted, makes materials from the scan, and paints them."""
from __future__ import division

import os
import shutil

from Autodesk.Revit import DB
from Autodesk.Revit.DB.Visual import (
    AppearanceAssetEditScope,
    AssetPropertyBoolean,
    AssetPropertyDistance,
    AssetPropertyDouble,
    AssetPropertyDoubleArray4d,
    AssetPropertyString,
    AssetType,
    Generic,
    UnifiedBitmap,
)
from System.Collections.Generic import IList, List

from pc2rvt_addin import FEET
from pc2rvt_addin.build import _comment
from pc2rvt_addin.finishes_plan import clean_name, make_surface, pattern_lines, pattern_name, same_place
from pc2rvt_addin.roofs import in_transaction

MARK = "Finish from point cloud"  # in the Comments of materials that this add-on made
SIDES = DB.ShellLayerType


# Faces


def _point(p):
    return [p.X * FEET, p.Y * FEET, p.Z * FEET]


def _loops(face):
    return [
        [_point(p) for curve in curves for p in list(curve.Tessellate())[:-1]] for curves in face.GetEdgesAsCurveLoops()
    ]


def _solids(geometry):
    for item in geometry:
        if isinstance(item, DB.GeometryInstance):
            for solid in _solids(item.GetInstanceGeometry()):
                yield solid
        elif isinstance(item, DB.Solid) and item.Faces.Size:
            yield item


def _solid_faces(element):
    return [face for solid in _solids(element.get_Geometry(DB.Options())) for face in solid.Faces]


def _host_faces(element, references):
    faces = []
    for reference in references:
        face = element.GetGeometryObjectFromReference(reference)
        # Split Face divides a face into regions, which are painted one by one.
        regions = list(face.GetRegions()) if face.HasRegions else []
        faces += regions or [face]
    return faces


def _normal(face):
    """Direction out of the element, halfway along the face."""
    box = face.GetBoundingBox()
    normal = face.ComputeNormal((box.Min + box.Max) * 0.5)
    return [normal.X, normal.Y, normal.Z]


def _surface(name, role, face):
    if isinstance(face, DB.PlanarFace):
        n = face.FaceNormal
        return make_surface(name, role, [n.X, n.Y, n.Z], _loops(face))
    if isinstance(face, DB.CylindricalFace) and abs(face.Axis.Z) > 0.999:
        radius, normal = face.get_Radius(0).GetLength() * FEET, _normal(face)
        centre = [face.Origin.X * FEET, face.Origin.Y * FEET]
        box = face.GetBoundingBox()
        middle = face.Evaluate((box.Min + box.Max) * 0.5)
        out = (middle.X * FEET - centre[0]) * normal[0] + (middle.Y * FEET - centre[1]) * normal[1]
        bend = {"centre": centre, "radius": radius, "out": 1 if out > 0 else -1}
        return make_surface(name, role, normal, _loops(face), bend)
    return None


def _is_shape(element):
    return isinstance(element, DB.DirectShape)


def faces_of(element):
    """[(role, face)] of what can be painted on an element. The order is always the same."""
    if _is_shape(element):
        if element.Category.BuiltInCategory == DB.BuiltInCategory.OST_Roofs:
            return [("roof", face) for face in _solid_faces(element)]
        return [("column", face) for face in _solid_faces(element)]
    if isinstance(element, DB.Wall):
        found = []
        for side in (SIDES.Exterior, SIDES.Interior):
            found += [("wall", f) for f in _host_faces(element, DB.HostObjectUtils.GetSideFaces(element, side))]
        return found
    if isinstance(element, DB.Floor):
        return [("floor", f) for f in _host_faces(element, DB.HostObjectUtils.GetTopFaces(element))]
    if isinstance(element, DB.Ceiling):
        return [("ceiling", f) for f in _host_faces(element, DB.HostObjectUtils.GetBottomFaces(element))]
    found = [("roof", f) for f in _host_faces(element, DB.HostObjectUtils.GetTopFaces(element))]
    return found + [("ceiling", f) for f in _host_faces(element, DB.HostObjectUtils.GetBottomFaces(element))]


def paintable(doc, elements=None):
    """The walls, floors, ceilings, roofs and scanned columns among the elements, or in the whole model."""
    kinds = (DB.Wall, DB.Floor, DB.Ceiling, DB.RoofBase)
    shapes = (DB.BuiltInCategory.OST_Roofs, DB.BuiltInCategory.OST_Columns)
    if elements is None:
        elements = []
        for kind in kinds + (DB.DirectShape,):
            elements += list(DB.FilteredElementCollector(doc).OfClass(kind))
    return [
        e
        for e in elements
        if isinstance(e, kinds) or (_is_shape(e) and e.Category and e.Category.BuiltInCategory in shapes)
    ]


WORDS = {"wall": "Wall", "floor": "Floor", "ceiling": "Ceiling", "roof": "Roof", "column": "Column"}


def list_surfaces(doc, elements):
    """(surfaces, number of elements that have no face that can be painted).

    See finishes_plan.py for a surface. Here each also has a "label", and in "painted" the name of
    the paint on it, unless this add-on put it there.
    """
    surfaces, without = [], 0
    for element in elements:
        try:
            faces = faces_of(element)
        except Exception:  # curtain walls and stacked walls have none
            without += 1
            continue
        found = 0
        for number, (role, face) in enumerate(faces):
            surface = _surface("{}/{}".format(element.UniqueId, number), role, face)
            if surface is None:
                continue
            found += 1
            word, more = WORDS[role], " side {}".format(found) if role == "wall" else ""
            if role == "ceiling" and isinstance(element, DB.RoofBase):
                word, more = "Roof", " underside"
            surface["label"] = "{} {}{}".format(word, element.Id, more)
            surface["painted"] = None if _is_shape(element) else _paint_of(doc, element, face)
            surfaces.append(surface)
        without += not found
    return surfaces, without


def _paint_of(doc, element, face):
    if not doc.IsPainted(element.Id, face):
        return None
    material = doc.GetElement(doc.GetPaintedMaterial(element.Id, face))
    return None if material is None or _is_ours(material) else material.Name


# Materials


def _is_ours(material):
    parameter = material.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    return bool(parameter) and (parameter.AsString() or "").startswith(MARK)


def materials(doc):
    return dict((m.Name.lower(), m) for m in DB.FilteredElementCollector(doc).OfClass(DB.Material))


def others(doc):
    """The materials that this add-on did not make."""
    return [m for m in materials(doc).values() if not _is_ours(m)]


def _pattern(doc, pattern):
    """Id of a model pattern with the scanned steps. One of that name is used again."""
    name, target = pattern_name(pattern), DB.FillPatternTarget.Model
    known = DB.FillPatternElement.GetFillPatternElementByName(doc, target, name)
    if known is not None:
        return known.Id
    fill = DB.FillPattern(name, target, DB.FillPatternHostOrientation.ToHost)
    grids = List[DB.FillGrid]()
    for angle, offset, shift, dashes in pattern_lines(pattern):
        grid = DB.FillGrid()
        grid.Angle, grid.Offset, grid.Shift = angle, offset / FEET, shift / FEET
        grid.Origin = DB.UV(0, 0)
        if dashes:
            lengths = List[float]()
            for length in dashes:
                lengths.Add(length / FEET)
            grid.SetSegments(lengths)
        grids.Add(grid)
    fill.SetFillGrids(grids)
    return DB.FillPatternElement.Create(doc, fill).Id


def _appearance(doc, name):
    """A new appearance of Revit's generic kind, to give it a colour and a picture."""
    for asset in doc.Application.GetAssets(AssetType.Appearance):
        if asset.FindByName(Generic.GenericDiffuse) is not None:
            number, free = 1, name
            while DB.AppearanceAssetElement.GetAppearanceAssetElementByName(doc, free) is not None:
                number += 1
                free = "{} {}".format(name, number)
            return DB.AppearanceAssetElement.Create(doc, free, asset)
    raise ValueError("Revit has no generic appearance to start from.")


def _own_appearance(doc, material, known):
    """The appearance of one of our materials, unless a material made from it shares it."""
    key = material.AppearanceAssetId
    if key is None or key == DB.ElementId.InvalidElementId or sum(m.AppearanceAssetId == key for m in known.values()) > 1:
        return None
    return doc.GetElement(key)


def _set(asset, name, kind, value):
    found = asset.FindByName(name)
    if isinstance(found, kind):
        found.Value = value


def _dress(doc, appearance, colour, picture, size):
    """Give an appearance its colour, and a picture that covers size metres if there is one."""
    scope = AppearanceAssetEditScope(doc)
    try:
        asset = scope.Start(appearance.Id)
        diffuse = asset.FindByName(Generic.GenericDiffuse)
        if not isinstance(diffuse, AssetPropertyDoubleArray4d):
            raise ValueError("The appearance has no colour.")
        diffuse.SetValueAsColor(colour)
        if diffuse.GetSingleConnectedAsset() is not None:
            diffuse.RemoveConnectedAsset()
        # The asset it was made from can be shiny, bumpy or see-through.
        for name in (Generic.GenericTransparency, Generic.GenericBumpMap, Generic.GenericCutoutOpacity):
            other = asset.FindByName(name)
            if other is not None and other.NumberOfConnectedProperties:
                other.RemoveConnectedAsset()
        _set(asset, Generic.GenericTransparency, AssetPropertyDouble, 0.0)
        _set(asset, Generic.GenericGlossiness, AssetPropertyDouble, 0.2)
        _set(asset, Generic.GenericReflectivityAt0deg, AssetPropertyDouble, 0.0)
        _set(asset, Generic.GenericReflectivityAt90deg, AssetPropertyDouble, 0.1)
        _set(asset, Generic.GenericIsMetal, AssetPropertyBoolean, False)
        _set(asset, Generic.CommonTintToggle, AssetPropertyBoolean, False)
        if picture:
            _set(asset, Generic.GenericDiffuseImageFade, AssetPropertyDouble, 1.0)
            diffuse.AddConnectedAsset("UnifiedBitmap")
            bitmap = diffuse.GetSingleConnectedAsset()
            _set(bitmap, UnifiedBitmap.UnifiedbitmapBitmap, AssetPropertyString, picture)
            _set(bitmap, UnifiedBitmap.TextureScaleLock, AssetPropertyBoolean, False)
            for name, metres in zip((UnifiedBitmap.TextureRealWorldScaleX, UnifiedBitmap.TextureRealWorldScaleY), size):
                scale = bitmap.FindByName(name)
                if isinstance(scale, AssetPropertyDistance):
                    scale.Value = DB.UnitUtils.Convert(metres, DB.UnitTypeId.Meters, scale.GetUnitTypeId())
        scope.Commit(False)
    finally:
        scope.Dispose()  # takes back what was not committed


def _material(doc, finish, known, folder, store, report):
    """The material for a finish. One that the user made is left as it is, and one of ours is brought up to date."""
    name = clean_name(finish["name"])
    material = known.get(name.lower())
    if material is not None and not _is_ours(material):
        return material
    if material is None:
        material = doc.GetElement(DB.Material.Create(doc, name))
        known[name.lower()] = material
    colour = DB.Color(*[int(c) for c in finish["rgb"]])
    material.Color = colour
    material.UseRenderAppearanceForShading = False
    _comment(material, "{}: {}".format(MARK, finish["why"]))
    pattern = DB.ElementId.InvalidElementId
    if finish["pattern"]:
        try:
            pattern = _pattern(doc, finish["pattern"])
        except Exception as error:
            report.append("The pattern of {} could not be made. {}".format(name, error))
    material.SurfaceForegroundPatternId = pattern
    if pattern != DB.ElementId.InvalidElementId:
        material.SurfaceForegroundPatternColor = DB.Color(*[int(c * 0.6) for c in finish["rgb"]])
    step = DB.SubTransaction(doc)
    step.Start()
    try:
        picture = None
        if finish["picture"] and finish["texture"]:
            if not os.path.isdir(store):
                os.makedirs(store)
            # Named after the job as well, so that a later run does not change an older model.
            picture = os.path.join(store, "{} {}".format(os.path.basename(folder), finish["texture"]))
            shutil.copyfile(os.path.join(folder, "textures", finish["texture"]), picture)
        appearance = _own_appearance(doc, material, known) or _appearance(doc, name)
        _dress(doc, appearance, colour, picture, finish["size"])
        material.AppearanceAssetId = appearance.Id
        step.Commit()
    except Exception as error:
        step.RollBack()
        report.append("{} has its colour, but not its look in realistic views. {}".format(name, error))
    return material


# Painting


def _corner_loops(face):
    loops = List[IList[DB.XYZ]]()
    for curves in face.GetEdgesAsCurveLoops():
        loop = List[DB.XYZ]()
        for curve in curves:
            loop.Add(curve.GetEndPoint(0))
        loops.Add(loop)
    return loops


def _repaint_shape(doc, element, colours):
    """Give the faces of a plain solid their materials. Revit does not paint those, so it is made again.

    colours holds material ids by the number of the face. Returns how many faces got theirs.
    """
    solids = list(_solids(element.get_Geometry(DB.Options())))
    shapes, number, most = List[DB.GeometryObject](), 0, list(colours.values())[0]
    for solid in solids:
        faces = list(solid.Faces)
        if all([isinstance(face, DB.PlanarFace) for face in faces]):
            builder = DB.TessellatedShapeBuilder()
            builder.OpenConnectedFaceSet(True)
            for k, face in enumerate(faces):
                builder.AddFace(DB.TessellatedFace(_corner_loops(face), colours.get(number + k, face.MaterialElementId)))
            builder.CloseConnectedFaceSet()
            builder.Target = DB.TessellatedShapeBuilderTarget.Solid
            builder.Fallback = DB.TessellatedShapeBuilderFallback.Abort
            builder.Build()
            for item in builder.GetBuildResult().GetGeometricalObjects():
                shapes.Add(item)
        else:
            # A round column. All of it gets one material.
            foot = [f for f in faces if isinstance(f, DB.PlanarFace) and f.FaceNormal.Z < -0.999]
            top = [f for f in faces if isinstance(f, DB.PlanarFace) and f.FaceNormal.Z > 0.999]
            if len(foot) != 1 or len(top) != 1:
                raise ValueError("Its shape is not a simple column.")
            options = DB.SolidOptions(most, DB.ElementId.InvalidElementId)
            shapes.Add(
                DB.GeometryCreationUtilities.CreateExtrusionGeometry(
                    foot[0].GetEdgesAsCurveLoops(), DB.XYZ(0, 0, 1), top[0].Origin.Z - foot[0].Origin.Z, options
                )
            )
        number += len(faces)
    if not shapes.Count:
        raise ValueError("It has no solid.")
    element.SetShape(shapes)
    return len(colours)


def _paint_element(doc, element, wanted, listed):
    """Paint the faces of one element. wanted holds material ids by surface id. Returns (painted, changed)."""
    painted, changed, colours = 0, 0, {}
    faces = faces_of(element)
    for key, material in wanted.items():
        number = int(key.split("/")[-1])
        now = _surface(key, faces[number][0], faces[number][1]) if number < len(faces) else None
        if now is None or not same_place(now, listed[key]):
            changed += 1
        elif _is_shape(element):
            colours[number] = material
        else:
            doc.Paint(element.Id, faces[number][1], material)
            painted += 1
    if colours:
        painted += _repaint_shape(doc, element, colours)
    return painted, changed


def paint_all(doc, folder, checked, surfaces, store):
    """Make the materials and paint every ticked face, as one step to undo. Returns report lines."""
    listed = dict((s["id"], s) for s in surfaces)
    elements = {}
    for face in checked["faces"]:
        if face["use"]:
            elements.setdefault(face["id"].rsplit("/", 1)[0], {})[face["id"]] = face["finish"]
    needed = set(finish for faces in elements.values() for finish in faces.values())
    report = []

    def work():
        known, made = materials(doc), {}
        for finish in checked["finishes"]:
            if finish["id"] in needed:
                made[finish["id"]] = _material(doc, finish, known, folder, store, report).Id
        painted = changed = gone = 0
        for unique, faces in elements.items():
            element = doc.GetElement(unique)
            if element is None:
                gone += len(faces)
                continue
            step = DB.SubTransaction(doc)
            step.Start()
            try:
                counts = _paint_element(doc, element, dict((k, made[f]) for k, f in faces.items()), listed)
                step.Commit()
                painted, changed = painted + counts[0], changed + counts[1]
            except Exception as error:
                step.RollBack()
                report.append("{} could not be painted. {}".format(listed[list(faces)[0]]["label"], error))
        if gone or changed:
            report.append(
                "Left out {} of the ticked faces, because the model has changed there since the scan was read. "
                "Choose Read the scan again.".format(gone + changed)
            )
        return painted, len(set(m.ToString() for m in made.values()))

    painted, count = in_transaction(doc, "Finishes from point cloud", work)
    line = "Painted {} {} with {} {}.".format(
        painted, "face" if painted == 1 else "faces", count, "material" if count == 1 else "materials"
    )
    return [line] + report

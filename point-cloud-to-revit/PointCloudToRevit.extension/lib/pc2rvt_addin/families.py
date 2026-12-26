# -*- coding: utf-8 -*-
"""Makes loadable families that sit in a wall, such as doors and windows, from Revit's own templates.

A family is made of boxes whose sides are tied to reference planes and wall faces, so that it
follows when its width, its height or the thickness of the wall changes. Lengths are in metres.
"""
from __future__ import division

import os

from Autodesk.Revit import DB
from System.Collections.Generic import List

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import unused_name
from pc2rvt_addin.roofs import in_transaction

TOUCH = 0.001  # planes closer together than this are one plane
FLEX = 0.10  # how much the size is changed to see if the family follows


def find_template(app, names):
    """Path of the first of these family templates that is installed, or None.

    The default folder can hold a folder for each language, so those are searched as well.
    """
    root = app.FamilyTemplatePath
    if not root or not os.path.isdir(root):
        return None
    found = {}
    for parent, _, files in os.walk(root):
        for name in files:
            found.setdefault(name.lower(), os.path.join(parent, name))
    for name in names:
        if name.lower() in found:
            return found[name.lower()]
    return None


class Edge(object):
    """A plane that the side of a box can be tied to: a reference plane, or a face of the wall."""

    def __init__(self, axis, reference, plane=None, position=None):
        self.axis = axis  # "x" along the wall, "y" across it
        self.reference = reference
        self._plane = plane
        self._position = position

    @property
    def position(self):
        """Where it is now, in feet."""
        if self._plane is None:
            return self._position
        origin = self._plane.GetPlane().Origin
        return origin.X if self.axis == "x" else origin.Y


class WallFamily(object):
    """A new family for a wall opening. After set_size it has the edges left, right, front and back.

    left and right are the edges of the opening as seen on plan, at -x and +x. centre is halfway.
    front is the exterior face of the wall. Distances across the wall count from front towards back.
    """

    def __init__(self, app, template):
        self.doc = app.NewFamilyDocument(template)
        self.fm = self.doc.FamilyManager
        self.make = self.doc.FamilyCreate
        self._offsets = {}
        self._boxes = []
        self._arcs = []
        self._dimensions = 0
        walls = list(DB.FilteredElementCollector(self.doc).OfClass(DB.Wall))
        if not walls:
            self.close()
            raise ValueError("This family template has no wall in it. Choose one for doors or windows in a wall.")
        self.wall = walls[0]
        direction = self.wall.Location.Curve.Direction
        plans = [
            v
            for v in DB.FilteredElementCollector(self.doc).OfClass(DB.ViewPlan)
            if not v.IsTemplate and v.ViewType == DB.ViewType.FloorPlan
        ]
        if abs(direction.X) < 0.999 or not plans:
            self.close()
            raise ValueError("This family template is laid out in an unusual way and cannot be used.")
        self.plan = plans[0]

    def close(self):
        self.doc.Close(False)

    # Sizes

    def set_size(self, type_name, width, height, width_key, height_key):
        """Clear the template's own frame, name the type, and set the size of the opening.

        width_key and height_key are the built-in parameters, such as DB.BuiltInParameter.DOOR_WIDTH.
        """
        in_transaction(self.doc, "Size", lambda: self._set_size(type_name, width, height, width_key, height_key))

    def _set_size(self, type_name, width, height, width_key, height_key):
        forms = List[DB.ElementId]()
        for form in DB.FilteredElementCollector(self.doc).OfClass(DB.GenericForm):
            forms.Add(form.Id)
        if forms.Count:
            self.doc.Delete(forms)
        # What is left of the template's frame, such as "Frame Width", no longer does anything.
        self.sill = self._find_sill(width_key, height_key)
        for parameter in list(self.fm.Parameters):
            if self.sill is not None and parameter.Id == self.sill.Id:
                continue
            own = parameter.Definition.BuiltInParameter == DB.BuiltInParameter.INVALID
            if own and not parameter.IsShared and parameter.StorageType == DB.StorageType.Double:
                step = DB.SubTransaction(self.doc)
                step.Start()
                try:
                    self.fm.RemoveParameter(parameter)
                    step.Commit()
                except Exception:
                    step.RollBack()
        if self.fm.CurrentType is None:
            self.fm.NewType(type_name)
        else:
            self.fm.RenameCurrentType(type_name)
        self.width = self._built_in(width_key, DB.BuiltInParameter.FAMILY_WIDTH_PARAM)
        self.height = self._built_in(height_key, DB.BuiltInParameter.FAMILY_HEIGHT_PARAM)
        self.fm.Set(self.width, width / FEET)
        self.fm.Set(self.height, height / FEET)
        self.doc.Regenerate()
        self._find_edges(width / FEET)

    def _find_sill(self, *others):
        """The parameter for the height of the opening above the floor, or None if there is none, as for doors.

        Its name depends on the language, so it is found by the upright dimension that it drives.
        """
        for dimension in DB.FilteredElementCollector(self.doc).OfClass(DB.Dimension):
            try:
                label = dimension.FamilyLabel
                line = dimension.Curve
            except Exception:  # not every dimension can have a label
                continue
            if label is None or not isinstance(line, DB.Line) or abs(line.Direction.Z) < 0.999:
                continue
            if label.Definition.BuiltInParameter not in others + (DB.BuiltInParameter.FAMILY_HEIGHT_PARAM,):
                return label
        for parameter in self.fm.Parameters:
            if parameter.Definition.Name == "Default Sill Height":
                return parameter
        return None

    def set_sill(self, metres):
        """Set how high the opening starts above the floor. Raises ValueError if the template has no such size."""
        if self.sill is None:
            raise ValueError("This family template has no sill height. Choose the one for windows.")

        def change():
            self.fm.Set(self.sill, metres / FEET)
            self.doc.Regenerate()

        in_transaction(self.doc, "Sill", change)

    def _built_in(self, *keys):
        for key in keys:
            parameter = self.fm.get_Parameter(key)
            if parameter is not None:
                return parameter
        raise ValueError("This family template has no width and height. Choose another one.")

    def _find_edges(self, width):
        planes = []
        for plane in DB.FilteredElementCollector(self.doc).OfClass(DB.ReferencePlane):
            geometry = plane.GetPlane()
            if abs(geometry.Normal.X) > 0.999:
                planes.append((geometry.Origin.X, plane))

        def at(x):
            near = [plane for position, plane in planes if abs(position - x) < TOUCH / FEET]
            if not near:
                raise ValueError("This family template has no reference planes at the sides of the opening.")
            return Edge("x", near[0].GetReference(), near[0])

        middle = self.wall.Location.Curve.Evaluate(0.5, True).X
        centres = [position for position, _ in planes if abs(position) < TOUCH / FEET]
        middle = 0.0 if centres else middle
        self.left, self.right = at(middle - width / 2), at(middle + width / 2)
        self.centre = at(middle)
        faces = []
        for layer in (DB.ShellLayerType.Exterior, DB.ShellLayerType.Interior):
            reference = list(DB.HostObjectUtils.GetSideFaces(self.wall, layer))[0]
            face = self.wall.GetGeometryObjectFromReference(reference)
            faces.append(Edge("y", reference, None, face.Origin.Y))
        self.front, self.back = faces
        self.inward = 1 if self.back.position > self.front.position else -1

    def length(self, name, metres):
        """A new type parameter for a length."""

        def add():
            parameter = self.fm.AddParameter(name, DB.GroupTypeId.Geometry, DB.SpecTypeId.Length, False)
            self.fm.Set(parameter, metres / FEET)
            return parameter

        return in_transaction(self.doc, name, add)

    def formula(self, name, text, *parameters):
        """A new length that follows from others: text has {0}, {1} where their names go."""

        def add():
            parameter = self.fm.AddParameter(name, DB.GroupTypeId.Constraints, DB.SpecTypeId.Length, False)
            self.fm.SetFormula(parameter, text.format(*[p.Definition.Name for p in parameters]))
            return parameter

        return in_transaction(self.doc, name, add)

    def material(self, name):
        """A new type parameter for a material, left empty."""
        return in_transaction(
            self.doc,
            name,
            lambda: self.fm.AddParameter(name, DB.GroupTypeId.Materials, DB.SpecTypeId.Reference.Material, False),
        )

    def comment(self, text):
        """Write the type comments."""

        def add():
            parameter = self.fm.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_COMMENTS)
            if parameter is not None:
                self.fm.Set(parameter, text)

        in_transaction(self.doc, "Comments", add)

    def value(self, size):
        """A size in feet, given in metres or as a parameter."""
        if isinstance(size, DB.FamilyParameter):
            return self.fm.CurrentType.AsDouble(size)
        return size / FEET

    # Planes and boxes

    def offset(self, edge, metres, label=None):
        """An edge at a distance from another: towards +x, or from the front of the wall towards its back.

        With a label, which is a length parameter, the distance follows it. Otherwise it is fixed.
        Returns the edge itself if the distance is nothing.
        """
        if abs(metres) < TOUCH:
            return edge
        known = (edge, round(metres, 4))
        if known in self._offsets:
            return self._offsets[known]
        step = metres / FEET * (self.inward if edge.axis == "y" else 1)

        def add():
            at, reach = edge.position + step, 3.0
            if edge.axis == "x":
                ends, up = (DB.XYZ(at, -reach, 0), DB.XYZ(at, reach, 0)), DB.XYZ.BasisZ
            else:
                ends, up = (DB.XYZ(-reach, at, 0), DB.XYZ(reach, at, 0)), DB.XYZ.BasisZ
            plane = self.make.NewReferencePlane(ends[0], ends[1], up, self.plan)
            self.doc.Regenerate()
            made = Edge(edge.axis, plane.GetReference(), plane)
            # Beside the wall and each other, so that the dimensions can be read in the family.
            self._dimensions += 1
            beside = 2.0 + 0.25 * self._dimensions
            if edge.axis == "x":
                line = DB.Line.CreateBound(DB.XYZ(edge.position, beside, 0), DB.XYZ(at, beside, 0))
            else:
                line = DB.Line.CreateBound(DB.XYZ(beside, edge.position, 0), DB.XYZ(beside, at, 0))
            both = DB.ReferenceArray()
            both.Append(edge.reference)
            both.Append(made.reference)
            dimension = self.make.NewLinearDimension(self.plan, line, both)
            if label is None:
                dimension.IsLocked = True
            else:
                dimension.FamilyLabel = label
            return made

        self._offsets[known] = in_transaction(self.doc, "Plane", add)
        return self._offsets[known]

    def _sketch_plane(self):
        return DB.SketchPlane.Create(self.doc, DB.Plane.CreateByNormalAndOrigin(DB.XYZ.BasisZ, DB.XYZ.Zero))

    def _tie(self, edge, reference):
        """Lock a side or a line to an edge. False if Revit refuses."""
        step = DB.SubTransaction(self.doc)
        step.Start()
        try:
            self.make.NewAlignment(self.plan, edge.reference, reference)
            step.Commit()
            return True
        except Exception:
            step.RollBack()
            return False

    def box(self, name, x0, x1, y0, y1, bottom, top, subcategory=None, material=None):
        """A solid between four edges, from bottom to top.

        bottom and top are metres above the floor or a length parameter. subcategory is a built-in
        category, such as DB.BuiltInCategory.OST_DoorsPanelProjection, and material a parameter.
        """
        sides = (x0, x1, y0, y1)
        try:
            made = in_transaction(
                self.doc, name, lambda: self._box(sides, bottom, top, subcategory, material, True)
            )
        except Exception:
            # Better a part that keeps its size than none.
            made = in_transaction(
                self.doc, name, lambda: self._box(sides, bottom, top, subcategory, material, False)
            )
        self._boxes.append((name, made, sides, bottom, top))
        return made

    def _box(self, sides, bottom, top, subcategory, material, tied):
        x0, x1, y0, y1 = [side.position for side in sides]
        corners = [DB.XYZ(x0, y0, 0), DB.XYZ(x1, y0, 0), DB.XYZ(x1, y1, 0), DB.XYZ(x0, y1, 0)]
        if (x1 - x0) * (y1 - y0) < 0:
            corners.reverse()
        loop, loops = DB.CurveArray(), DB.CurveArrArray()
        for k, corner in enumerate(corners):
            loop.Append(DB.Line.CreateBound(corner, corners[(k + 1) % 4]))
        loops.Append(loop)
        # It starts at full height, so that the plan shows the sides that are tied there.
        solid = self.make.NewExtrusion(True, loops, self._sketch_plane(), self.value(self.height))
        self.doc.Regenerate()
        if tied:
            self._tie_sides(solid, sides)
        solid.EndOffset = self.value(top)
        solid.StartOffset = self.value(bottom)
        for key, size in (
            (DB.BuiltInParameter.EXTRUSION_END_PARAM, top),
            (DB.BuiltInParameter.EXTRUSION_START_PARAM, bottom),
        ):
            if tied and isinstance(size, DB.FamilyParameter):
                self.fm.AssociateElementParameterToFamilyParameter(solid.get_Parameter(key), size)
        if subcategory is not None:
            category = DB.Category.GetCategory(self.doc, subcategory)
            if category is not None:
                solid.Subcategory = category
        if material is not None:
            parameter = solid.get_Parameter(DB.BuiltInParameter.MATERIAL_ID_PARAM)
            if parameter is not None:
                self.fm.AssociateElementParameterToFamilyParameter(parameter, material)
        return solid

    def _tie_sides(self, solid, sides):
        options = DB.Options()
        options.ComputeReferences = True
        faces = []
        for part in solid.get_Geometry(options):
            if isinstance(part, DB.Solid):
                faces += [face for face in part.Faces if isinstance(face, DB.PlanarFace)]
        for side in sides:
            for face in faces:
                normal, origin = face.FaceNormal, face.Origin
                across, at = (normal.X, origin.X) if side.axis == "x" else (normal.Y, origin.Y)
                if abs(across) > 0.999 and abs(at - side.position) < TOUCH / FEET:
                    self._tie(side, face.Reference)
                    break

    def hide_on_plan(self, solids):
        """Show these parts in elevations and 3D only."""

        def hide():
            for solid in solids:
                shown = DB.FamilyElementVisibility(DB.FamilyElementVisibilityType.Model)
                shown.IsShownInTopBottom = False
                shown.IsShownInPlanRCPCut = False
                solid.SetVisibility(shown)

        in_transaction(self.doc, "Visibility", hide)

    # Lines on plan

    def leaf_on_plan(self, hinge, latch, leaf_size, thickness, thickness_label):
        """Draw an open leaf and its swing on plan, in front of the wall. Raises an error if it cannot.

        The leaf turns about hinge, where it meets the front of the wall, and closes at latch.
        leaf_size is the parameter with its width.
        """
        way = 1 if latch.position > hinge.position else -1
        tip = self.offset(self.front, -self.value(leaf_size) * FEET, leaf_size)
        side = self.offset(hinge, way * thickness, thickness_label)
        in_transaction(self.doc, "Swing", lambda: self._draw_leaf(hinge, side, tip, latch, leaf_size))

    def _draw_leaf(self, hinge, side, tip, latch, leaf_size):
        plane = self._sketch_plane()
        style = self._swing_style()

        def draw(curve):
            made = self.make.NewSymbolicCurve(curve, plane)
            if style is not None:
                made.Subcategory = style
            return made

        x0, x1, y0, y1 = hinge.position, side.position, self.front.position, tip.position
        lines = []
        for edge, a, b in (
            (hinge, (x0, y0), (x0, y1)),
            (tip, (x0, y1), (x1, y1)),
            (side, (x1, y1), (x1, y0)),
            (self.front, (x1, y0), (x0, y0)),
        ):
            lines.append((edge, draw(DB.Line.CreateBound(DB.XYZ(a[0], a[1], 0), DB.XYZ(b[0], b[1], 0)))))
        radius = self.value(leaf_size)
        way, out = (1 if latch.position > x0 else -1), (1 if y1 > y0 else -1)
        half = radius * 0.5 ** 0.5
        arc = draw(
            DB.Arc.Create(
                DB.XYZ(x0, y1, 0), DB.XYZ(x0 + way * radius, y0, 0), DB.XYZ(x0 + way * half, y0 + out * half, 0)
            )
        )
        self.doc.Regenerate()
        for edge, line in lines:
            self._tie(edge, line.GeometryCurve.Reference)
        step = DB.SubTransaction(self.doc)
        step.Start()
        try:
            size = self.make.NewRadialDimension(
                self.plan, arc.GeometryCurve.Reference, DB.XYZ(x0 + way * half, y0 + out * half, 0)
            )
            size.FamilyLabel = leaf_size
            step.Commit()
        except Exception:
            step.RollBack()
        for k in (0, 3):
            if not self._tie(lines[k][0], arc.CenterPointReference):
                self._tie(Edge(lines[k][0].axis, lines[k][1].GeometryCurve.Reference), arc.CenterPointReference)
        self._arcs.append((arc, hinge, leaf_size))

    def _swing_style(self):
        """The line style that doors use for their swing on plan, or None."""
        for category in self.doc.OwnerFamily.FamilyCategory.SubCategories:
            if category.Name == "Plan Swing":
                return category.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
        return None

    # Checks and saving

    def check_flex(self):
        """Try another size, and list the parts that do not follow it. The size is put back."""
        failed = []
        transaction = DB.Transaction(self.doc, "Check")
        transaction.Start()
        try:
            for parameter in (self.width, self.height) + (() if self.sill is None else (self.sill,)):
                self.fm.Set(parameter, self.value(parameter) + FLEX / FEET)
            self.doc.Regenerate()
            for name, solid, sides, bottom, top in self._boxes:
                box = solid.get_BoundingBox(None)
                x, y = [sorted(s.position for s in pair) for pair in (sides[:2], sides[2:])]
                wanted = x + y + [self.value(bottom), self.value(top)]
                found = [box.Min.X, box.Max.X, box.Min.Y, box.Max.Y, box.Min.Z, box.Max.Z]
                if any(abs(a - b) > TOUCH / FEET for a, b in zip(wanted, found)):
                    failed.append(name)
            for arc, hinge, size in self._arcs:
                curve = arc.GeometryCurve
                near = abs(curve.Center.X - hinge.position) < TOUCH / FEET
                if not near or abs(curve.Radius - self.value(size)) > TOUCH / FEET:
                    failed.append("the swing on plan")
        except Exception as error:
            failed.append("the family as a whole ({})".format(error))
        finally:
            transaction.RollBack()
        return sorted(set(failed))

    def save_and_load(self, project, folder, name):
        """Save the family in a folder, load it into the project, and close it. Returns (family, path).

        A name that is taken gets a number behind it, so that nothing is overwritten.
        """
        if not os.path.isdir(folder):
            os.makedirs(folder)
        taken = [f.Name for f in DB.FilteredElementCollector(project).OfClass(DB.Family)]
        taken += [os.path.splitext(f)[0] for f in os.listdir(folder)]
        path = os.path.join(folder, unused_name(name, taken) + ".rfa")
        options = DB.SaveAsOptions()
        options.OverwriteExistingFile = False
        self.doc.SaveAs(path, options)
        family = self.doc.LoadFamily(project)
        self.close()
        return family, path

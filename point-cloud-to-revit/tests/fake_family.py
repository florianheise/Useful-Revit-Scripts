"""A small stand-in for Revit's family editor, to test door and window families without Revit.

It keeps the constraints that the add-on asks for and applies them on Regenerate. What is not
tied to anything stays where it was drawn, as in Revit. It cannot show what Revit refuses.
"""

import re
import sys
import types


class XYZ(object):
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.X, self.Y, self.Z = float(x), float(y), float(z)

    def __sub__(self, other):
        return XYZ(self.X - other.X, self.Y - other.Y, self.Z - other.Z)

    def Normalize(self):
        size = (self.X**2 + self.Y**2 + self.Z**2) ** 0.5
        return XYZ(self.X / size, self.Y / size, self.Z / size)


XYZ.Zero, XYZ.BasisZ = XYZ(), XYZ(0, 0, 1)


class Names(object):
    """An enumeration whose members are made when they are asked for."""

    def __init__(self, name):
        self._name = name

    def __getattr__(self, member):
        if member.startswith("__"):
            raise AttributeError(member)
        value = "{}.{}".format(self._name, member) if member != "Reference" else Names("Reference")
        setattr(self, member, value)
        return value


class Thing(object):
    def __init__(self, **values):
        self.__dict__.update(values)


class List(list):
    Add = list.append
    Append = list.append

    @property
    def Count(self):
        return len(self)


class Generic(object):
    def __getitem__(self, kind):
        return List


class FamilyParameter(object):
    def __init__(self, name, key=None, value=None):
        self.Definition = Thing(Name=name, BuiltInParameter=key or "BuiltInParameter.INVALID")
        self.value, self.formula, self.IsShared, self.StorageType = value, None, False, "StorageType.Double"
        self.Id = self


class ReferencePlane(object):
    def __init__(self, axis, at):
        self.axis, self.at, self.driver = axis, at, None

    def GetReference(self):
        return self

    def GetPlane(self):
        x = self.axis == "x"
        return Thing(Normal=XYZ(x, not x), Origin=XYZ(self.at if x else 0, 0 if x else self.at))


class Face(object):
    def __init__(self, axis, at, owner=None, index=None):
        self.axis, self.at, self.owner, self.index = axis, at, owner, index
        self.Reference = self

    FaceNormal = property(lambda self: XYZ(self.axis == "x", self.axis == "y"))
    Origin = property(lambda self: XYZ(self.at if self.axis == "x" else 0, self.at if self.axis == "y" else 0))


class PlanarFace(Face):
    pass


class Solid(object):
    def __init__(self, faces):
        self.Faces = faces


class Extrusion(object):
    def __init__(self, points, end):
        xs, ys = [p.X for p in points], [p.Y for p in points]
        self.sides = [min(xs), max(xs), min(ys), max(ys)]
        self.ties, self.links = {}, {}
        self.StartOffset, self.EndOffset = 0.0, end
        self.Subcategory = self.visible = None
        self.Id = self

    def get_Geometry(self, options):
        return [Solid([PlanarFace("xxyy"[k], self.sides[k], self, k) for k in range(4)])]

    def get_Parameter(self, key):
        return (self, key)

    def get_BoundingBox(self, view):
        a = self.sides
        low, high = sorted((self.StartOffset, self.EndOffset))
        return Thing(Min=XYZ(a[0], a[2], low), Max=XYZ(a[1], a[3], high))

    def SetVisibility(self, value):
        self.visible = value


class Line(object):
    def __init__(self, a, b):
        self.a, self.b, self.Reference = a, b, self
        if abs(a.X - b.X) + abs(a.Y - b.Y) + abs(a.Z - b.Z) < 0.003:
            raise ValueError("The line is too short.")

    CreateBound = classmethod(lambda cls, a, b: cls(a, b))

    @property
    def Direction(self):
        d = self.b.X - self.a.X, self.b.Y - self.a.Y, self.b.Z - self.a.Z
        size = sum(v * v for v in d) ** 0.5
        return XYZ(*[v / size for v in d])

    def GetEndPoint(self, end):
        return (self.a, self.b)[end]

    def Evaluate(self, at, part):
        return XYZ((self.a.X + self.b.X) / 2, self.a.Y, 0)


class Arc(object):
    def __init__(self, a, b, middle):
        # A quarter circle whose centre is square to both ends.
        self.Center = [c for c in (XYZ(a.X, b.Y), XYZ(b.X, a.Y))
                       if abs(((middle.X - c.X) ** 2 + (middle.Y - c.Y) ** 2) ** 0.5 - self._far(a, c)) < 1e-6][0]
        self.Radius, self.Reference = self._far(a, self.Center), self

    @staticmethod
    def _far(p, q):
        return ((p.X - q.X) ** 2 + (p.Y - q.Y) ** 2) ** 0.5

    Create = classmethod(lambda cls, a, b, middle: cls(a, b, middle))


class Manager(object):
    def __init__(self, document, kind="DOOR"):
        self.document, self.CurrentType = document, None
        self.Parameters = List(
            [
                FamilyParameter("Width", "BuiltInParameter.{}_WIDTH".format(kind), 3.0),
                FamilyParameter("Height", "BuiltInParameter.{}_HEIGHT".format(kind), 7.0),
                FamilyParameter("Frame Width", None, 0.25),
            ]
        )

    def NewType(self, name):
        self.CurrentType = Thing(Name=name, AsDouble=self.number)

    def number(self, parameter):
        if parameter.formula is None:
            return parameter.value
        names = dict((p.Definition.Name, p) for p in self.Parameters)
        text = parameter.formula
        for name in sorted(names, key=len, reverse=True):
            text = re.sub(r"(?<![\w#]){}(?![\w#])".format(re.escape(name)), "#{}#".format(id(names[name])), text)
        for p in names.values():
            if "#{}#".format(id(p)) in text:
                text = text.replace("#{}#".format(id(p)), repr(self.number(p)))
        return eval(text)

    def get_Parameter(self, key):
        return next((p for p in self.Parameters if p.Definition.BuiltInParameter == key), None)

    def AddParameter(self, name, group, kind, instance):
        if any(p.Definition.Name == name for p in self.Parameters):
            raise ValueError("The name {} is already in use.".format(name))
        self.Parameters.append(FamilyParameter(name))
        return self.Parameters[-1]

    def RemoveParameter(self, parameter):
        self.Parameters.remove(parameter)

    def Set(self, parameter, value):
        parameter.value = value

    def SetFormula(self, parameter, text):
        parameter.formula = text
        self.number(parameter)

    def AssociateElementParameterToFamilyParameter(self, element_parameter, parameter):
        solid, key = element_parameter
        solid.links[key] = parameter


class Factory(object):
    """FamilyCreate. With ties off, it makes everything but no constraints, like a Revit that refuses them."""

    def __init__(self, document):
        self.document = document

    def NewReferencePlane(self, a, b, up, view):
        plane = ReferencePlane("x", a.X) if abs(a.X - b.X) < 1e-9 else ReferencePlane("y", a.Y)
        self.document.elements.append(plane)
        return plane

    def NewLinearDimension(self, view, line, references):
        base, plane = references
        dimension = Dimension(plane.at - base.at, base)
        plane.driver = dimension
        return dimension

    def NewExtrusion(self, solid, loops, plane, end):
        points = [line.a for line in loops[0]]
        area = sum(p.X * q.Y - q.X * p.Y for p, q in zip(points, points[1:] + points[:1]))
        assert area > 0, "the outline runs clockwise"
        made = Extrusion(points, end)
        self.document.elements.append(made)
        return made

    def NewAlignment(self, view, first, second):
        if not self.document.ties:
            raise ValueError("The alignment was refused.")
        if isinstance(second, Face):
            assert first.axis == second.axis and abs(first.at - second.at) < 1e-6, "not aligned"
            second.owner.ties[second.index] = first
        elif isinstance(second, CentreOf):
            second.curve.centre.append(first)

    def NewSymbolicCurve(self, curve, plane):
        made = Thing(GeometryCurve=curve, Subcategory=None, centre=[], radius=None)
        made.CenterPointReference = CentreOf(made)
        curve.made = made
        self.document.elements.append(made)
        return made

    def NewRadialDimension(self, view, arc, at):
        return Radial(arc.made)


class Dimension(object):
    IsLocked, FamilyLabel = False, None

    def __init__(self, size, base):
        self.size, self.base = size, base


class CentreOf(object):
    def __init__(self, curve):
        self.curve = curve


class Radial(object):
    def __init__(self, curve):
        self.__dict__["curve"] = curve

    def __setattr__(self, name, value):
        self.curve.radius = value


class Wall(object):
    def __init__(self, outside, inside):
        self.faces = {"ShellLayerType.Exterior": Face("y", outside), "ShellLayerType.Interior": Face("y", inside)}
        self.Location = Thing(Curve=Line(XYZ(-5, 0), XYZ(5, 0)))

    def GetGeometryObjectFromReference(self, reference):
        return reference


class Collector(object):
    def __init__(self, document):
        self.document = document

    def OfClass(self, kind):
        return [e for e in self.document.elements if isinstance(e, kind)]


class ViewPlan(object):
    IsTemplate, ViewType = False, "ViewType.FloorPlan"


class GenericForm(Extrusion):
    pass


class Family(object):
    def __init__(self, name):
        self.Name = name


class Document(object):
    """A family document made from a door or window template, or an empty project."""

    def __init__(self, outside=0.25, inside=-0.25, ties=True, kind="DOOR"):
        old = GenericForm([XYZ(0, 0), XYZ(1, 1)], 1.0)
        self.ties, self.closed, self.saved = ties, False, None
        self.sides = [ReferencePlane("x", -1.5), ReferencePlane("x", 1.5)]
        self.elements = [Wall(outside, inside), ViewPlan(), ReferencePlane("x", 0.0), old] + self.sides
        self.FamilyManager, self.FamilyCreate = Manager(self, kind), Factory(self)
        if kind == "WINDOW":
            # The template has a dimension from the floor to the opening, whatever its name in this language.
            sill = FamilyParameter("Hauteur d'appui", None, 3.0)
            self.FamilyManager.Parameters.append(sill)
            upright = Dimension(3.0, None)
            upright.FamilyLabel, upright.Curve = sill, Line(XYZ(0, 0, 0), XYZ(0, 0, 3))
            self.elements.append(upright)
        self.OwnerFamily = Thing(FamilyCategory=Thing(SubCategories=[]))

    def Delete(self, ids):
        self.elements = [e for e in self.elements if e not in ids]

    def Regenerate(self):
        number = self.FamilyManager.number
        width = number(self.FamilyManager.Parameters[0])
        self.sides[0].at, self.sides[1].at = -width / 2, width / 2
        for plane in self.elements:  # in the order in which they were made
            if isinstance(plane, ReferencePlane) and plane.driver:
                d = plane.driver
                if d.FamilyLabel is not None:
                    d.size = number(d.FamilyLabel) * (1 if d.size > 0 else -1)
                if d.FamilyLabel is not None or d.IsLocked:
                    plane.at = d.base.at + d.size
        for solid in self.elements:
            if isinstance(solid, Extrusion):
                for k, tie in solid.ties.items():
                    solid.sides[k] = tie.at
                for key, parameter in solid.links.items():
                    name = "EndOffset" if key.endswith("END_PARAM") else "StartOffset"
                    if "MATERIAL" not in key:
                        setattr(solid, name, number(parameter))
            elif isinstance(solid, Thing) and isinstance(getattr(solid, "GeometryCurve", None), Arc):
                if solid.radius is not None:
                    solid.GeometryCurve.Radius = number(solid.radius)
                for edge in solid.centre:
                    setattr(solid.GeometryCurve.Center, edge.axis.upper(), edge.at)

    def SaveAs(self, path, options):
        self.saved = path

    def LoadFamily(self, project):
        import os

        family = Family(os.path.splitext(os.path.basename(self.saved))[0])
        project.elements.append(family)
        return family

    def Close(self, save):
        self.closed = True


class Step(object):
    def __init__(self, document, name=None):
        self.document = document

    def Start(self):
        manager = self.document.FamilyManager
        self.values = [(p, p.value) for p in manager.Parameters]

    def Commit(self):
        self.document.Regenerate()
        return "TransactionStatus.Committed"

    def RollBack(self):
        for parameter, value in self.values:
            parameter.value = value
        self.document.Regenerate()

    def GetFailureHandlingOptions(self):
        return Thing(SetFailuresPreprocessor=lambda v: None, SetClearAfterRollback=lambda v: None)

    def SetFailureHandlingOptions(self, options):
        pass


def install():
    """Put the stand-in where the add-on imports Revit from."""
    db = types.ModuleType("Autodesk.Revit.DB")
    for name in (
        "BuiltInParameter BuiltInCategory TransactionStatus StorageType ViewType ShellLayerType GroupTypeId "
        "SpecTypeId GraphicsStyleType FamilyElementVisibilityType FailureSeverity FailureProcessingResult"
    ).split():
        setattr(db, name, Names(name))
    for kind in (XYZ, ReferencePlane, PlanarFace, Solid, Line, Arc, Wall, ViewPlan, GenericForm, Family, FamilyParameter, Dimension):
        setattr(db, kind.__name__, kind)
    db.FilteredElementCollector, db.Transaction, db.SubTransaction = Collector, Step, Step
    db.CurveArray = db.CurveArrArray = db.ReferenceArray = List
    db.ElementId = db.IFailuresPreprocessor = object
    db.Options = db.SaveAsOptions = db.FamilyElementVisibility = lambda *values: Thing()
    db.Plane = Thing(CreateByNormalAndOrigin=lambda normal, origin: None)
    db.SketchPlane = Thing(Create=lambda document, plane: None)
    db.Category = Thing(GetCategory=lambda document, key: key)
    db.HostObjectUtils = Thing(GetSideFaces=lambda wall, layer: [wall.faces[layer]])
    generic = types.ModuleType("System.Collections.Generic")
    generic.List = Generic()
    revit = types.ModuleType("Autodesk.Revit")
    revit.DB = db
    for name, module in (
        ("Autodesk", types.ModuleType("Autodesk")),
        ("Autodesk.Revit", revit),
        ("Autodesk.Revit.DB", db),
        ("System", types.ModuleType("System")),
        ("System.Collections", types.ModuleType("System.Collections")),
        ("System.Collections.Generic", generic),
        ("clr", types.ModuleType("clr")),
    ):
        sys.modules[name] = module

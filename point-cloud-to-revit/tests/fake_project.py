"""A small stand-in for a Revit project with walls, to test placing doors and windows without Revit.

Install it after fake_family. A door or window keeps the axes of its family, so that a test can
see where its leaf and hinges end up.
"""

import sys

import fake_family as fake
from fake_family import XYZ, Thing


class Parameter(object):
    IsReadOnly, StorageType = False, "StorageType.Double"

    def __init__(self, value=None):
        self.value = value

    def Set(self, value):
        self.value = value
        return True

    def AsDouble(self):
        return self.value

    def AsString(self):
        return self.value


class Element(object):
    def __init__(self):
        self.Id = "{:x}".format(id(self))
        self.parameters = {}

    def get_Parameter(self, key):
        return self.parameters.get(key)


class ProjectWall(Element):
    def __init__(self, start, end, thickness, base, height, kind="WallKind.Basic"):
        Element.__init__(self)
        a, b = [XYZ(x / fake_feet(), y / fake_feet(), base / fake_feet()) for x, y in (start, end)]
        self.Location = sys.modules["Autodesk.Revit.DB"].LocationCurve(fake.Line(a, b))
        self.WallType, self.Width = Thing(Kind=kind), thickness / fake_feet()
        self.low, self.high = base / fake_feet(), (base + height) / fake_feet()
        self.inserts = []

    def get_BoundingBox(self, view):
        return Thing(Min=XYZ(0, 0, self.low), Max=XYZ(0, 0, self.high))

    def FindInserts(self, *kinds):
        return [insert.Id for insert in self.inserts]


def fake_feet():
    return 0.3048


class Level(Element):
    def __init__(self, z):
        Element.__init__(self)
        self.ProjectElevation = z / fake_feet()


class Symbol(Element):
    IsActive = False

    def __init__(self, family):
        Element.__init__(self)
        self.family = family

    def Activate(self):
        self.IsActive = True


class Instance(Element):
    """A door or window. At first its y axis is on the left of the wall, or on the right in a project that is turned."""

    CanFlipFacing = CanFlipHand = True

    def __init__(self, project, point, symbol, wall, level):
        Element.__init__(self)
        d = wall.Location.Curve.Direction
        way = -1 if project.turned else 1
        self.x, self.y = [way * d.X, way * d.Y], [way * -d.Y, way * d.X]
        self.symbol, self.wall, self.LevelId, self.Document = symbol, wall, level.Id, project
        self.Location = sys.modules["Autodesk.Revit.DB"].LocationPoint(point)
        self.Category = Thing(BuiltInCategory=1 if "Door" in symbol.family.Name else 2)
        kind = "DOOR" if self.Category.BuiltInCategory == 1 else "WINDOW"
        self.parameters = {
            "BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS": Parameter(),
            "BuiltInParameter.INSTANCE_SILL_HEIGHT_PARAM": Parameter(0.0),
        }
        for k, side in enumerate(("WIDTH", "HEIGHT")):
            size = symbol.family.document.FamilyManager.Parameters[k].value
            self.parameters["BuiltInParameter.{}_{}".format(kind, side)] = Parameter(size)

    def GetTypeId(self):
        return self.symbol.Id

    def flipFacing(self):
        self.y = [-v for v in self.y]
        return True

    def flipHand(self):
        self.x = [-v for v in self.x]
        return True

    def get_Geometry(self, options):
        db = sys.modules["Autodesk.Revit.DB"]
        return [db.GeometryInstance(Transform=Thing(BasisX=XYZ(*self.x), BasisY=XYZ(*self.y)))]

    def world(self, x, y):
        """Where a point of the family is in the model, in metres on plan."""
        at = self.Location.Point
        return tuple((o + x * a + y * b) * fake_feet() for o, a, b in zip((at.X, at.Y), self.x, self.y))


class Opening(Element):
    IsRectBoundary = True

    def __init__(self, wall, a, b):
        Element.__init__(self)
        self.BoundaryRect = (a, b)
        self.parameters = {"BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS": Parameter()}


class Project(object):
    def __init__(self, turned=False, refuse=()):
        self.elements, self.turned, self.refuse = [], turned, refuse
        self.Create = self

    def GetElement(self, key):
        return next((e for e in self.elements if getattr(e, "Id", None) == key), None)

    def Regenerate(self):
        pass

    def Delete(self, key):
        gone = self.GetElement(key)
        self.elements.remove(gone)
        for wall in self.elements:
            if isinstance(wall, ProjectWall) and gone in wall.inserts:
                wall.inserts.remove(gone)

    def add(self, element):
        self.elements.append(element)
        return element

    def NewFamilyInstance(self, point, symbol, wall, level, structural):
        if symbol.family.Name in self.refuse:
            raise ValueError("Can't cut instance out of wall.")
        made = self.add(Instance(self, point, symbol, wall, level))
        wall.inserts.append(made)
        return made

    def NewOpening(self, wall, a, b):
        made = self.add(Opening(wall, a, b))
        wall.inserts.append(made)
        return made

    def of(self, kind):
        return [e for e in self.elements if isinstance(e, kind)]


class Step(object):
    def __init__(self, document, name=None):
        self.document = document
        self.real = fake.Step(document) if isinstance(document, fake.Document) else None

    def Start(self):
        if self.real:
            self.real.Start()

    def Commit(self):
        return self.real.Commit() if self.real else "TransactionStatus.Committed"

    def RollBack(self):
        if self.real:
            self.real.RollBack()

    Assimilate = Commit

    def GetFailureHandlingOptions(self):
        return Thing(SetFailuresPreprocessor=lambda v: None, SetClearAfterRollback=lambda v: None)

    def SetFailureHandlingOptions(self, options):
        pass


def install():
    """Add what a project needs to the stand-in of fake_family."""
    fake.install()
    db = sys.modules["Autodesk.Revit.DB"]
    db.LocationCurve = type("LocationCurve", (), {"__init__": lambda self, curve: setattr(self, "Curve", curve)})
    db.LocationPoint = type("LocationPoint", (), {"__init__": lambda self, point: setattr(self, "Point", point)})
    db.GeometryInstance = type("GeometryInstance", (Thing,), {})
    db.Level, db.Opening = Level, Opening
    db.WallKind, db.Structure = fake.Names("WallKind"), Thing(StructuralType=fake.Names("StructuralType"))
    db.BuiltInCategory.OST_Doors, db.BuiltInCategory.OST_Windows = 1, 2
    db.Transaction = db.SubTransaction = db.TransactionGroup = Step
    collect = fake.Collector.OfClass

    def of_class(self, kind):
        if kind is fake.Wall and isinstance(self.document, Project):
            kind = ProjectWall
        return collect(self, kind)

    db.FilteredElementCollector = type("Collector", (fake.Collector,), {"OfClass": of_class})

    def load(self, project):
        import os

        family = fake.Family(os.path.splitext(os.path.basename(self.saved))[0])
        family.document = self
        symbol = Symbol(family)
        project.elements += [family, symbol]
        family.GetFamilySymbolIds = lambda: [symbol.Id]
        return family

    fake.Document.LoadFamily, before = load, fake.Document.LoadFamily
    return lambda: setattr(fake.Document, "LoadFamily", before)

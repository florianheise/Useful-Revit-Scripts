"""A small stand-in for a Revit model with a point cloud, to test reading patches and placing fittings.

It knows walls and ceilings only as flat faces. It cannot show what Revit refuses. System is left out,
so that the same file also works in IronPython, which has the real one.
"""

import sys
import types

FEET = 0.3048


class Names(object):
    """An enumeration whose members are made when they are asked for."""

    def __init__(self, name):
        self._name = name

    def __getattr__(self, member):
        if member.startswith("__"):
            raise AttributeError(member)
        return "{}.{}".format(self._name, member)


class Thing(object):
    def __init__(self, **values):
        self.__dict__.update(values)


class XYZ(object):
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.X, self.Y, self.Z = x, y, z

    def DotProduct(self, o):
        return self.X * o.X + self.Y * o.Y + self.Z * o.Z

    def Subtract(self, o):
        return XYZ(self.X - o.X, self.Y - o.Y, self.Z - o.Z)

    def DistanceTo(self, o):
        d = self.Subtract(o)
        return d.DotProduct(d) ** 0.5

    def Negate(self):
        return XYZ(-self.X, -self.Y, -self.Z)

    def __add__(self, o):
        return XYZ(self.X + o.X, self.Y + o.Y, self.Z + o.Z)

    def __mul__(self, k):
        return XYZ(self.X * k, self.Y * k, self.Z * k)


XYZ.BasisZ = XYZ(0.0, 0.0, 1.0)


class Transform(object):
    def __init__(self):
        self.BasisX, self.BasisY, self.BasisZ = XYZ(1.0, 0.0, 0.0), XYZ(0.0, 1.0, 0.0), XYZ(0.0, 0.0, 1.0)
        self.Origin = XYZ()

    def OfPoint(self, p):
        return self.BasisX * p.X + self.BasisY * p.Y + self.BasisZ * p.Z + self.Origin

    @property
    def Inverse(self):
        me = self

        class Back(object):
            def OfPoint(self, p):
                d = p.Subtract(me.Origin)
                return XYZ(d.DotProduct(me.BasisX), d.DotProduct(me.BasisY), d.DotProduct(me.BasisZ))

        return Back()


class Identity(type):
    Identity = property(lambda cls: Transform())


DBTransform = Identity("Transform", (object,), {})


class PlanarFace(object):
    """low and high are opposite corners of the flat face, in feet."""

    def __init__(self, origin, normal, low, high):
        self.Origin, self.FaceNormal, self.low, self.high = origin, normal, low, high

    def Project(self, p):
        away = p.Subtract(self.Origin).DotProduct(self.FaceNormal)
        q = p + self.FaceNormal * -away
        good = all(getattr(self.low, k) - 1e-6 <= getattr(q, k) <= getattr(self.high, k) + 1e-6 for k in "XYZ")
        return Thing(XYZPoint=q) if good else None


class Host(object):
    def __init__(self, *faces):
        self.faces = faces

    def GetGeometryObjectFromReference(self, reference):
        return reference


class Wall(Host):
    pass


class Ceiling(Host):
    pass


class Floor(Host):
    pass


class RoofBase(Host):
    pass


class GenericForm(object):
    def __init__(self, top):
        self.top = top

    def get_BoundingBox(self, view):
        return Thing(Max=XYZ(0, 0, self.top))


class Solid(GenericForm):
    def __init__(self, loops, plane, height):
        self.loops, self.plane, self.height, self.top = loops, plane, height, plane.Z + height


class LocationPoint(object):
    def __init__(self, point):
        self.Point = point


class FamilySymbol(object):
    IsActive = False

    def __init__(self, name, category):
        self.name, self.category = name, category
        self.FamilyName = name
        self.Family = Thing(Name=name, FamilyPlacementType="FamilyPlacementType.WorkPlaneBased")

    def Activate(self):
        self.IsActive = True

    def get_Parameter(self, key):
        return Thing(AsString=lambda: self.name)


class Family(object):
    def __init__(self, name, symbol):
        self.Name, self.symbol = name, symbol

    def GetFamilySymbolIds(self):
        return [self.symbol]


class FamilyInstance(object):
    def __init__(self, face, point, direction, symbol):
        assert symbol.IsActive
        self.face, self.direction, self.symbol, self.category = face, direction, symbol, symbol.category
        self.Location, self.comment = LocationPoint(point), None

    def get_Parameter(self, key):
        return Thing(IsReadOnly=False, Set=lambda text: setattr(self, "comment", text))


class Collector(object):
    def __init__(self, document):
        self.found = list(document.elements)

    def OfClass(self, kind):
        self.found = [e for e in self.found if isinstance(e, kind)]
        return self

    def OfCategory(self, category):
        self.found = [e for e in self.found if e.category == category]
        return self

    def __iter__(self):
        return iter(self.found)


class Document(object):
    def __init__(self, *elements):
        self.elements, self.closed = list(elements), False
        self.OwnerFamily = Thing(FamilyCategory=None)
        self.Create = Thing(NewFamilyInstance=self._add)
        self.FamilyCreate = Thing(NewExtrusion=self._extrude)
        self.PathName, self.Title = "", "house"

    def GetElement(self, key):
        return key

    def Regenerate(self):
        pass

    def _add(self, *values):
        self.elements.append(FamilyInstance(*values))
        return self.elements[-1]

    def _extrude(self, solid, loops, plane, height):
        assert height > 0
        self.elements.append(Solid(loops, plane, height))

    def SaveAs(self, path, options):
        self.path = path

    def LoadFamily(self, project):
        name = self.path.replace("\\", "/").split("/")[-1][: -len(".rfa")]
        symbol = FamilySymbol(name, self.OwnerFamily.FamilyCategory)
        symbol.solids = [e for e in self.elements if isinstance(e, Solid)]
        family = Family(name, symbol)
        project.elements += [family, symbol]
        return family

    def Close(self, save):
        self.closed = True


class Step(object):
    def __init__(self, document, name=None):
        pass

    def Start(self):
        pass

    def Commit(self):
        return "TransactionStatus.Committed"

    RollBack = Assimilate = Start

    def GetFailureHandlingOptions(self):
        return Thing(SetFailuresPreprocessor=lambda v: None, SetClearAfterRollback=lambda v: None)

    def SetFailureHandlingOptions(self, options):
        pass


class CurveList(list):
    Append = list.append


class CloudPoint(object):
    def __init__(self, x, y, z, colour):
        self.X, self.Y, self.Z, self.Color = x, y, z, colour


class Points(list):
    Count = property(len)


class Cloud(object):
    """A scan that is turned a quarter in the model. points are x, y, z in feet of the model, and a colour."""

    def __init__(self, points):
        self.points = [(y, -x, z, colour) for x, y, z, colour in points]
        self.transform = Transform()
        self.transform.BasisX, self.transform.BasisY = XYZ(0.0, 1.0, 0.0), XYZ(-1.0, 0.0, 0.0)

    def GetTotalTransform(self):
        return self.transform

    def GetPoints(self, planes, distance, limit):
        found = Points()
        for x, y, z, colour in self.points:
            p = self.transform.OfPoint(XYZ(x, y, z))
            if all(p.Subtract(origin).DotProduct(normal) >= 0 for normal, origin in planes):
                found.append(CloudPoint(x, y, z, colour))
        return found[:limit] if len(found) > limit else found


def install():
    """Put the stand-in where the add-on imports Revit from."""
    db = types.ModuleType("Autodesk.Revit.DB")
    for name in (
        "BuiltInParameter BuiltInCategory TransactionStatus ShellLayerType FamilyPlacementType "
        "FailureSeverity FailureProcessingResult AttachmentLocation"
    ).split():
        setattr(db, name, Names(name))
    for kind in (XYZ, PlanarFace, Wall, Ceiling, Floor, RoofBase, GenericForm, FamilySymbol, Family, FamilyInstance, LocationPoint):
        setattr(db, kind.__name__, kind)
    db.Transform = DBTransform
    db.FilteredElementCollector = Collector
    db.Transaction = db.SubTransaction = db.TransactionGroup = Step
    db.CurveArray = db.CurveArrArray = CurveList
    db.IFailuresPreprocessor = db.View3D = object
    db.SaveAsOptions = Thing
    db.Plane = Thing(CreateByNormalAndOrigin=lambda normal, origin: origin)
    db.SketchPlane = Thing(Create=lambda document, plane: plane)
    db.Line = Thing(CreateBound=lambda a, b: ("line", a, b))
    db.Arc = Thing(Create=lambda a, b, middle: ("arc", a, b, middle))
    db.Category = Thing(GetCategory=lambda document, key: key)
    db.HostObjectUtils = Thing(
        GetSideFaces=lambda wall, layer: wall.faces if layer.endswith("Exterior") else [],
        GetBottomFaces=lambda host: host.faces,
    )
    clouds = types.ModuleType("Autodesk.Revit.DB.PointClouds")
    clouds.PointCloudColorEncoding = Names("PointCloudColorEncoding")
    clouds.PointCloudFilterFactory = Thing(CreateMultiPlaneFilter=lambda planes: list(planes))
    revit = types.ModuleType("Autodesk.Revit")
    revit.DB, db.PointClouds = db, clouds
    for name, module in (
        ("Autodesk", types.ModuleType("Autodesk")),
        ("Autodesk.Revit", revit),
        ("Autodesk.Revit.DB", db),
        ("Autodesk.Revit.DB.PointClouds", clouds),
        ("clr", types.ModuleType("clr")),
    ):
        sys.modules[name] = module
    return db

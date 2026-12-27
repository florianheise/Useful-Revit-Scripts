"""Adds to fake_model what painting needs: faces with outlines, materials, patterns and appearances.

System is left out, so that the same file also works in IronPython. It cannot show what Revit refuses.
"""

import types
import sys

import fake_model as fake
from fake_model import Names, Thing, XYZ

FT = 1 / fake.FEET


class Curve(object):
    def __init__(self, a, b):
        self.ends = a, b

    def GetEndPoint(self, k):
        return self.ends[k]

    def Tessellate(self):
        return list(self.ends)


class Face(object):
    HasRegions = False
    MaterialElementId = "none"

    def __init__(self, normal, loops, regions=()):
        """loops hold corners in metres."""
        self.FaceNormal = XYZ(*normal)
        self.loops = [[XYZ(*[v * FT for v in p]) for p in loop] for loop in loops]
        self.Origin = self.loops[0][0]
        self.regions, self.HasRegions, self.paint = list(regions), bool(regions), None

    def GetRegions(self):
        return self.regions

    def GetEdgesAsCurveLoops(self):
        return [[Curve(p, q) for p, q in zip(loop, loop[1:] + loop[:1])] for loop in self.loops]


class Material(object):
    AppearanceAssetId = None

    def __init__(self, name, comment=""):
        self.Name, self.comment, self.Id = name, comment, Thing(ToString=lambda: name)
        self.Id.element = self

    def get_Parameter(self, key):
        return Thing(IsReadOnly=False, AsString=lambda: self.comment, Set=lambda t: setattr(self, "comment", t))


class DirectShape(object):
    def __init__(self, name, category, faces):
        self.UniqueId = self.Id = name
        self.Category, self.solids = Thing(BuiltInCategory=category), [Solid(faces)]

    def get_Geometry(self, options):
        return self.solids

    def SetShape(self, shapes):
        self.shapes = list(shapes)


class Solid(object):
    def __init__(self, faces):
        self.Faces = Faces(faces)


class Faces(list):
    Size = property(len)


def host(kind, name, sides=(), top=(), bottom=()):
    """A wall, floor, ceiling or roof with its faces."""
    element = kind()
    element.UniqueId = element.Id = name
    element.sides, element.top, element.bottom = list(sides), list(top), list(bottom)
    return element


class Builder(object):
    def __init__(self):
        self.faces = []

    AddFace = property(lambda self: self.faces.append)
    OpenConnectedFaceSet = lambda self, solid: None
    CloseConnectedFaceSet = Build = lambda self: None

    def GetBuildResult(self):
        return Thing(GetGeometricalObjects=lambda: [self.faces])


class Property(object):
    def __init__(self, value=None):
        self.Value, self.connected, self.NumberOfConnectedProperties = value, None, 0

    def GetSingleConnectedAsset(self):
        return self.connected

    def AddConnectedAsset(self, schema):
        assert schema == "UnifiedBitmap" and self.connected is None
        self.connected = Asset("UnifiedBitmap.")

    def SetValueAsColor(self, colour):
        self.Value = colour

    def GetUnitTypeId(self):
        return "inches"


class Text(Property):
    pass


class Switch(Property):
    pass


class Distance(Property):
    pass


class Number(Property):
    pass


class Colour(Property):
    pass


class Asset(object):
    def __init__(self, schema):
        self.schema, self.found = schema, {}

    def FindByName(self, name):
        assert name.startswith(self.schema), name
        kind = Number
        for word, other in (("GenericDiffuse", Colour), ("Bitmap.UnifiedbitmapBitmap", Text), ("RealWorldScale", Distance), ("Toggle", Switch), ("IsMetal", Switch), ("Lock", Switch)):
            if word in name and not name.endswith("Fade"):
                kind = other
        return self.found.setdefault(name, kind())


class Appearance(object):
    def __init__(self, name):
        self.Name, self.asset = name, Asset("Generic.")
        self.Id = self
        self.element = self


class Scope(object):
    def __init__(self, document):
        pass

    def Start(self, appearance):
        return appearance.asset

    def Commit(self, force):
        pass

    Dispose = lambda self: None


class Document(fake.Document):
    """refuse holds the elements that Revit does not let anyone paint."""

    refuse = ()

    def __init__(self, *elements):
        fake.Document.__init__(self, *elements)
        self.Application = Thing(GetAssets=lambda kind: [Asset("Generic.")])

    def GetElement(self, key):
        if hasattr(key, "element"):
            return key.element
        for element in self.elements:
            if getattr(element, "UniqueId", None) == key:
                return element

    def Paint(self, element, face, material):
        if element in self.refuse:
            raise ValueError("The element's face cannot be painted.")
        face.paint = material

    def IsPainted(self, element, face):
        return face.paint is not None

    def GetPaintedMaterial(self, element, face):
        return face.paint


def _add(document, thing):
    document.elements.append(thing)
    return thing


def install():
    db = fake.install()
    db.PlanarFace, db.CylindricalFace = Face, type("CylindricalFace", (object,), {})
    db.Material, db.DirectShape, db.Solid = Material, DirectShape, Solid
    db.GeometryInstance = type("GeometryInstance", (object,), {})
    db.Options = db.UV = lambda *values: values
    Material.Create = staticmethod(lambda document, name: _add(document, Material(name)).Id)
    # The fake elements hold their faces themselves.
    for kind in (db.Wall, db.Floor, db.Ceiling, db.RoofBase):
        kind.__init__ = lambda self: None
        kind.GetGeometryObjectFromReference = lambda self, face: face
    db.HostObjectUtils = Thing(
        GetSideFaces=lambda e, side: [f for k, f in enumerate(e.sides) if (k == 0) == side.endswith("Exterior")],
        GetTopFaces=lambda e: e.top,
        GetBottomFaces=lambda e: e.bottom,
    )
    db.ShellLayerType = Names("ShellLayerType")
    db.ElementId = Thing(InvalidElementId="none")
    db.Color = lambda r, g, b: (r, g, b)
    db.UnitUtils = Thing(Convert=lambda value, a, b: value / 0.0254)
    db.UnitTypeId = Names("UnitTypeId")
    db.FillPatternTarget, db.FillPatternHostOrientation = Names("Target"), Names("Orientation")

    class FillPattern(object):
        def __init__(self, name, target, way):
            self.Name = name

        def SetFillGrids(self, grids):
            self.grids = list(grids)

    db.FillPattern = FillPattern
    db.FillGrid = type("FillGrid", (object,), {"SetSegments": lambda self, s: setattr(self, "segments", list(s))})
    patterns = {}

    def create(document, pattern):
        patterns[pattern.Name] = Thing(Id=pattern)
        return patterns[pattern.Name]

    db.FillPatternElement = Thing(
        GetFillPatternElementByName=lambda document, target, name: patterns.get(name), Create=create
    )
    db.AppearanceAssetElement = Thing(
        GetAppearanceAssetElementByName=lambda document, name: next(
            (e for e in document.elements if isinstance(e, Appearance) and e.Name == name), None
        ),
        Create=lambda document, name, asset: _add(document, Appearance(name)),
    )
    db.TessellatedShapeBuilder, db.GeometryObject = Builder, object
    db.TessellatedShapeBuilderTarget = db.TessellatedShapeBuilderFallback = Names("Target")
    db.TessellatedFace = lambda loops, material: (loops, material)
    visual = types.ModuleType("Autodesk.Revit.DB.Visual")
    visual.AppearanceAssetEditScope, visual.AssetType = Scope, Names("AssetType")
    visual.AssetPropertyBoolean, visual.AssetPropertyDistance, visual.AssetPropertyDouble = Switch, Distance, Number
    visual.AssetPropertyDoubleArray4d, visual.AssetPropertyString = Colour, Text
    visual.Generic, visual.UnifiedBitmap = Names("Generic"), Names("UnifiedBitmap")
    db.Visual = sys.modules["Autodesk.Revit.DB.Visual"] = visual
    return db

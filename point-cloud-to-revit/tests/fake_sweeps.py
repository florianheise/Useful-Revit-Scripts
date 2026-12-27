"""A small stand-in for the parts of Revit that make gutters and fascias, to test roof_trim without Revit.

Roofs are given by their top faces. A sweep puts its profile on an edge after a move that the test
chooses, because it is not known beforehand which way round Revit does it.
"""

import math
import os
import sys
import types

import numpy as np

FEET = 0.3048


class Names(object):
    def __init__(self, name):
        self._name = name

    def __getattr__(self, member):
        if member.startswith("__"):
            raise AttributeError(member)
        value = "{}.{}".format(self._name, member)
        setattr(self, member, value)
        return value


class XYZ(object):
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.X, self.Y, self.Z = float(x), float(y), float(z)

    @property
    def array(self):
        return np.array([self.X, self.Y, self.Z])

    def __sub__(self, other):
        return XYZ(*(self.array - other.array))

    def DotProduct(self, other):
        return float(self.array @ other.array)


class Line(object):
    def __init__(self, a, b):
        self.ends = (a, b)

    @classmethod
    def CreateBound(cls, a, b):
        assert np.linalg.norm(a.array - b.array) * FEET > 0.0008
        return cls(a, b)

    def GetEndPoint(self, k):
        return self.ends[k]


class Arc(Line):
    @classmethod
    def Create(cls, a, b, middle):
        assert np.linalg.norm(np.cross(b.array - a.array, middle.array - a.array)) > 0
        return cls(a, b)


class Reference(object):
    def __init__(self, a, b, refused=False):
        self.a, self.b, self.refused = np.array(a, float), np.array(b, float), refused


class Edge(object):
    def __init__(self, a, b, refused=False, clockwise=False):
        self.a, self.b = a, b
        # A sweep lies on the same side of the roof, whichever way the edge runs.
        self.Reference = Reference(b, a, refused) if clockwise else Reference(a, b, refused)

    def AsCurve(self):
        return Line(XYZ(*(np.array(self.a) / FEET)), XYZ(*(np.array(self.b) / FEET)))

    def AsCurveFollowingFace(self, face):
        return self.AsCurve()


class PlanarFace(object):
    def __init__(self, face, refused):
        self.FaceNormal = XYZ(*face["normal"])
        self.Origin = XYZ(*(np.array(face["loops"][0][0]["points"][0]) / FEET))
        self.EdgeLoops = []
        for loop in face["loops"]:
            around = sum(a[0] * b[1] - b[0] * a[1] for a, b in (e["points"] for e in loop))
            self.EdgeLoops.append([Edge(*e["points"], refused=refused(e), clockwise=around < 0) for e in loop])


class Faces(list):
    @property
    def Size(self):
        return len(self)


class Solid(object):
    def __init__(self, faces=(1,), edges=()):
        self.Faces, self.Edges = Faces(faces), list(edges)


class Parameter(object):
    def __init__(self, value=None):
        self.value, self.IsReadOnly = value, False

    def Set(self, value):
        self.value = value
        return True

    def AsString(self):
        return self.value

    AsInteger = AsString


class Element(object):
    def __init__(self, doc):
        self.doc, self.parameters = doc, {}
        self.Id = len(doc.log) + 1
        doc.log.append(self)
        doc.elements.append(self)

    def get_Parameter(self, which):
        return self.parameters.setdefault(which, Parameter())


class Roof(Element):
    def __init__(self, doc, faces, refused=lambda edge: False):
        Element.__init__(self, doc)
        self.faces = [PlanarFace(f, refused) for f in faces]

    def GetGeometryObjectFromReference(self, reference):
        return reference

    def get_Geometry(self, options):
        return [Solid(self.faces)]


class SweepType(Element):
    def __init__(self, doc, name):
        Element.__init__(self, doc)
        self.get_Parameter("BuiltInParameter.SYMBOL_NAME_PARAM").Set(name)

    def Duplicate(self, name):
        return type(self)(self.doc, name)


class GutterType(SweepType):
    profile = "BuiltInParameter.GUTTER_PROFILE_PARAM"


class FasciaType(SweepType):
    profile = "BuiltInParameter.FASCIA_PROFILE_PARAM"


class Sweep(Element):
    def __init__(self, doc, kind, references):
        if any(r.refused for r in references):
            raise ValueError("The edge is not valid.")
        if doc.no_corners and len(references) > 1:
            raise ValueError("No corners.")
        Element.__init__(self, doc)
        self.kind, self.references, self.flips = kind, list(references), [False, False]

    def HorizontalFlip(self):
        self.flips[0] = not self.flips[0]

    def VerticalFlip(self):
        self.flips[1] = not self.flips[1]

    def section(self):
        """The corners of the profile as this sweep places them, in metres from the edge."""
        symbol = self.kind.get_Parameter(self.kind.profile).value
        mirror, turn, shift = self.doc.move
        corners = np.array(self.doc.profiles[symbol]) * [-1 if mirror else 1, 1]
        c, s = math.cos(turn), math.sin(turn)
        corners = corners @ np.array([[c, s], [-s, c]]) + shift
        return corners * [-1 if self.flips[0] else 1, -1 if self.flips[1] else 1]

    def get_Geometry(self, options):
        from pc2rvt_addin.roof_edges import frame_of

        edges = []
        for r in self.references:
            way, out, up = (np.array(v) for v in frame_of(tuple(r.a), tuple(r.b)))
            for u, v in self.section():
                # Mitred at the ends, as at a square corner.
                p = u * out + v * up
                edges.append(Edge(r.a + p - u * way, r.b + p + u * way))
        return [Solid(edges=edges)]


class Gutter(Sweep):
    pass


class Fascia(Sweep):
    pass


class CurveElement(Element):
    def __init__(self, doc, line):
        Element.__init__(self, doc)
        self.GeometryCurve = types.SimpleNamespace(
            Reference=Reference(line.ends[0].array * FEET, line.ends[1].array * FEET))


class RoofBase(object):
    pass


class Family(object):
    def __init__(self, doc, name, symbol):
        self.Name, self.symbol = name, symbol

    def GetFamilySymbolIds(self):
        return [self.symbol]


class Undo(object):
    """Any kind of transaction. Rolling back restores the elements that were there at its start."""

    def __init__(self, doc, name=None):
        self.doc = doc

    def Start(self):
        self.before = list(self.doc.elements), list(self.doc.families)

    def RollBack(self):
        self.doc.elements[:], self.doc.families[:] = self.before

    def Commit(self):
        return "TransactionStatus.Committed"

    Assimilate = Commit

    def GetFailureHandlingOptions(self):
        return types.SimpleNamespace(SetFailuresPreprocessor=lambda x: None, SetClearAfterRollback=lambda x: None)

    def SetFailureHandlingOptions(self, options):
        pass


class Reference2(object):
    """clr.Reference: holds what a method hands out."""

    def __class_getitem__(cls, kind):
        return cls

    def __init__(self):
        self.Value = None


class ProfileDocument(object):
    """The family editor with a new profile."""

    def __init__(self, app):
        self.app, self.corners, self.elements, self.families = app, [], [], []
        self.OwnerFamily = types.SimpleNamespace(get_Parameter=lambda which: None)
        self.FamilyCreate = types.SimpleNamespace(NewDetailCurve=self.draw)

    def draw(self, view, curve):
        # The curves have to follow each other round, or Revit finds no closed loop.
        a, b = [curve.GetEndPoint(k).array[:2] * FEET for k in (0, 1)]
        assert not self.corners or np.allclose(self.last, a)
        self.corners.append(a)
        self.last = b

    def SaveAs(self, path, options):
        assert np.allclose(self.last, self.corners[0])
        self.app.saved[path] = np.array(self.corners)

    def Close(self, save):
        pass


class Document(object):
    def __init__(self, move=(False, 0.0, (0.0, 0.0)), no_corners=False):
        self.elements, self.log, self.families, self.profiles = [], [], [], {}
        self.move, self.no_corners, self.saved, self.drawn = move, no_corners, {}, 0
        self.Application = self
        self.ShortCurveTolerance = 0.0026
        self.Create = types.SimpleNamespace(
            NewGutter=lambda kind, r: Gutter(self, kind, r), NewFascia=lambda kind, r: Fascia(self, kind, r),
            NewModelCurve=lambda line, plane: CurveElement(self, line),
        )
        GutterType(self, "Gutter"), FasciaType(self, "Fascia")

    def NewFamilyDocument(self, template):
        self.drawn += 1
        return ProfileDocument(self)

    def LoadFamily(self, path, loaded):
        symbol = "symbol {}".format(len(self.profiles))
        self.profiles[symbol] = self.saved[path]
        loaded.Value = Family(self, os.path.basename(path)[:-4], symbol)
        self.families.append(loaded.Value)
        return True

    def GetElement(self, wanted):
        if isinstance(wanted, str):
            return types.SimpleNamespace(IsActive=True, Id=wanted)
        return next((e for e in self.elements if e.Id == wanted), None)

    def Delete(self, wanted):
        self.elements[:] = [e for e in self.elements if e.Id != wanted]

    def Regenerate(self):
        pass

    def of(self, kind):
        return [e for e in self.elements if isinstance(e, kind)]


class Collector(object):
    def __init__(self, doc):
        self.doc = doc

    def OfClass(self, kind):
        if kind in (Gutter, Fascia):
            raise ValueError("The input type is not part of Revit's native object model.")
        if kind is Family:
            return list(self.doc.families)
        if kind is View:
            return [View()]
        return self.doc.of(kind)


class View(object):
    IsTemplate = False
    Origin = XYZ()


class Wall(object):
    pass


class ReferenceArray(list):
    Append = list.append


def install(monkeypatch, home):
    """Put the stand-in where the add-on looks for Revit and .NET."""

    def module(name, **values):
        made = types.ModuleType(name)
        made.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, made)
        return made

    monkeypatch.setenv("LOCALAPPDATA", str(home))
    for name in ("roof_trim", "railings", "roofs", "cloud", "jobs"):
        monkeypatch.delitem(sys.modules, "pc2rvt_addin." + name, raising=False)
    module("clr", Reference=Reference2, GetClrType=lambda kind: kind, AddReference=lambda name: None)
    arch = module("Autodesk.Revit.DB.Architecture", Gutter=Gutter, Fascia=Fascia, GutterType=GutterType, FasciaType=FasciaType)
    clouds = module("Autodesk.Revit.DB.PointClouds", PointCloudFilterFactory=None)
    db = module(
        "Autodesk.Revit.DB", Architecture=arch, PointClouds=clouds, XYZ=XYZ, Line=Line, Arc=Arc, Solid=Solid,
        GeometryInstance=type("GeometryInstance", (), {}), PlanarFace=PlanarFace, Options=type("Options", (), {}),
        HostObjectUtils=types.SimpleNamespace(GetTopFaces=lambda roof: roof.faces), FilteredElementCollector=Collector,
        Wall=Wall, ViewPlan=View, View=View, LocationCurve=type("LocationCurve", (), {}), CurveElement=CurveElement, HostedSweep=Sweep, Family=Family,
        BuiltInParameter=Names("BuiltInParameter"), ReferenceArray=ReferenceArray, Transaction=Undo,
        TransactionGroup=Undo, SubTransaction=Undo, TransactionStatus=Names("TransactionStatus"),
        IFailuresPreprocessor=object, SaveAsOptions=type("SaveAsOptions", (), {}),
        ElementId=types.SimpleNamespace(InvalidElementId=None), ProfileFamilyUsage=Names("ProfileFamilyUsage"),
        SketchPlane=types.SimpleNamespace(Create=lambda doc, plane: plane),
        Plane=types.SimpleNamespace(CreateByThreePoints=lambda a, b, c: (a, b, c)),
    )
    revit = module("Autodesk.Revit", DB=db)
    module("Autodesk", Revit=revit)
    module("System", Array=None, Buffer=None, Byte=None, Single=None)
    module("System.Collections")
    module("System.Collections.Generic", List=list)
    module("System.IO", Directory=None, File=None, SearchOption=None)
    module("System.Diagnostics", Process=None, ProcessStartInfo=None)
    from pc2rvt_addin import roof_trim

    return roof_trim

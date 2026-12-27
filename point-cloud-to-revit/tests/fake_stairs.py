"""A small stand-in for the parts of Revit that make stairs, to test stairs.py without Revit.

It keeps to the rules in Revit's documentation: runs only inside an edit scope and a
transaction, no other transaction open when the scope is closed, heights relative to the foot
of the stair and in whole risers, and chains of curves that join up.
"""

import math
import sys
import types

import numpy as np

FEET = 0.3048
TOLERANCE = 0.0026  # feet, Revit's shortest curve


class Names(object):
    def __init__(self, name):
        self._name = name

    def __getattr__(self, member):
        if member.startswith("__"):
            raise AttributeError(member)
        return "{}.{}".format(self._name, member)


class XYZ(object):
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.X, self.Y, self.Z = float(x), float(y), float(z)

    @property
    def array(self):
        return np.array([self.X, self.Y, self.Z])


XYZ.BasisX, XYZ.BasisY = XYZ(1, 0, 0), XYZ(0, 1, 0)


class Curve(object):
    def __init__(self, a, b):
        assert np.linalg.norm(a.array - b.array) > TOLERANCE, "curve too short"
        self.ends = (a, b)

    def GetEndPoint(self, k):
        return self.ends[k]


class Line(Curve):
    @classmethod
    def CreateBound(cls, a, b):
        return cls(a, b)


class Arc(Curve):
    @classmethod
    def Create(cls, centre, radius, start, end, x, y):
        assert radius > 0 and 0 < end - start < 2 * math.pi
        ends = [XYZ(centre.X + radius * math.cos(a), centre.Y + radius * math.sin(a), centre.Z) for a in (start, end)]
        return cls(*ends)


class CurveLoop(object):
    def __init__(self):
        self.curves = []

    def Append(self, curve):
        if self.curves:
            assert np.allclose(self.curves[-1].GetEndPoint(1).array, curve.GetEndPoint(0).array)
        self.curves.append(curve)

    def __iter__(self):
        return iter(self.curves)


class Id(object):
    count = 0

    def __init__(self):
        Id.count += 1
        self.number = Id.count


Id.InvalidElementId = Id()


class Parameter(object):
    IsReadOnly = False

    def __init__(self, element, name):
        self.element, self.name = element, name

    def AsString(self):
        return self.element.name

    def Set(self, value):
        self.element.doc.need_transaction()
        self.element.parameters[self.name.split(".")[-1]] = value
        return True


class Element(object):
    def __init__(self, doc, name=""):
        self.doc, self.name, self.Id, self.parameters = doc, name, Id(), {}
        doc.elements.append(self)

    def get_Parameter(self, name):
        return Parameter(self, name)


class Level(Element):
    def __init__(self, doc, height):
        Element.__init__(self, doc)
        self.ProjectElevation = height / FEET


class StairsType(Element):
    FamilyName = "Assembled Stair"

    def __init__(self, doc, name, rise=0.19, going=0.25):
        Element.__init__(self, doc, name)
        self.MaxRiserHeight, self.MinTreadDepth, self.MinRunWidth = rise / FEET, going / FEET, 1.0 / FEET

    def Duplicate(self, name):
        self.doc.need_transaction()
        assert name not in [e.name for e in self.doc.elements if isinstance(e, StairsType)]
        return StairsType(self.doc, name, self.MaxRiserHeight * FEET, self.MinTreadDepth * FEET)


class RailingType(StairsType):
    FamilyName = "Railing"


class Stairs(Element):
    def __init__(self, doc, foot, head):
        Element.__init__(self, doc)
        self.foot, self.head, self.runs, self.landings, self.type = foot, head, [], [], None
        self.free_height, self.ActualTreadDepth, self.DesiredRisersNumber = None, None, None

    def ChangeTypeId(self, type_id):
        self.type = self.doc.GetElement(type_id)

    @property
    def base(self):
        return self.foot.ProjectElevation + self.parameters.get("STAIRS_BASE_OFFSET", 0.0)

    @property
    def Height(self):
        if self.parameters.get("STAIRS_TOP_LEVEL_PARAM") is Id.InvalidElementId:
            return self.free_height
        return self.head.ProjectElevation + self.parameters.get("STAIRS_TOP_OFFSET", 0.0) - self.base

    @Height.setter
    def Height(self, value):
        assert self.parameters.get("STAIRS_TOP_LEVEL_PARAM") is Id.InvalidElementId
        self.free_height = value

    @property
    def ActualRiserHeight(self):
        return self.Height / self.DesiredRisersNumber

    @property
    def ActualRisersNumber(self):
        return sum(run.ActualRisersNumber for run in self.runs)


class Run(object):
    """bottom is the number of risers below the run."""

    def __init__(self, stairs, kind, bottom, risers, outline):
        assert abs(bottom - round(bottom)) < 0.01, "not at a whole riser"
        assert round(bottom) >= 0
        self.stairs, self.kind, self.bottom, self.count, self.outline = stairs, kind, int(round(bottom)), risers, outline
        self.Id, self.ActualRunWidth = Id(), None
        self.BeginsWithRiser, self.EndsWithRiser = True, stairs.doc.ends_with_riser
        stairs.runs.append(self)
        stairs.doc.made.append(self)

    @property
    def ActualRisersNumber(self):
        return self.count - (not self.EndsWithRiser)

    @property
    def TopElevation(self):
        return (self.bottom + self.ActualRisersNumber) * self.stairs.ActualRiserHeight

    @TopElevation.setter
    def TopElevation(self, value):
        self.count = int(round(value / self.stairs.ActualRiserHeight)) - self.bottom

    def GetFootprintBoundary(self):
        """The outline moved by what the test wants to see go wrong."""
        points = self.outline(self.ActualRunWidth) if callable(self.outline) else self.outline
        points = [XYZ(p[0] + self.stairs.doc.shift / FEET, p[1], 0) for p in points]
        return [Line(a, b) for a, b in zip(points, points[1:] + points[:1])]


def _stairs(doc, stairs_id):
    doc.need_transaction()
    stairs = doc.GetElement(stairs_id)
    assert doc.scope is not None and doc.scope.stairs is stairs, "not in its edit scope"
    return stairs


def _chains(curves):
    chains = []
    for curve in curves:
        if chains and np.allclose(chains[-1][-1].GetEndPoint(1).array, curve.GetEndPoint(0).array):
            chains[-1].append(curve)
        else:
            chains.append([curve])
    return chains


class StairsRun(object):
    @staticmethod
    def CreateStraightRun(doc, stairs_id, line, justification):
        stairs = _stairs(doc, stairs_id)
        a, b = line.GetEndPoint(0).array, line.GetEndPoint(1).array
        assert abs(a[2] - b[2]) < 1e-9 and a[2] > stairs.base - 1e-6
        length = np.linalg.norm(b - a)
        risers = int(round(length / stairs.ActualTreadDepth)) + 1
        side = np.array([b[1] - a[1], a[0] - b[0]]) / length

        def outline(width):
            return [a[:2] - side * width / 2, a[:2] + side * width / 2, b[:2] + side * width / 2, b[:2] - side * width / 2]

        return Run(stairs, "straight", (a[2] - stairs.base) / stairs.ActualRiserHeight, risers, outline)

    @staticmethod
    def CreateSpiralRun(doc, stairs_id, centre, radius, start, included, clockwise, justification):
        stairs = _stairs(doc, stairs_id)
        assert included > 0 and isinstance(clockwise, bool)
        risers = int(round(included * radius / stairs.ActualTreadDepth)) + 1
        return Run(stairs, "spiral", (centre.Z - stairs.base) / stairs.ActualRiserHeight, risers, [])

    @staticmethod
    def CreateSketchedRun(doc, stairs_id, base, boundary, risers, path):
        stairs = _stairs(doc, stairs_id)
        sides, path = _chains(boundary), _chains(path)
        assert len(sides) == 2 and len(path) == 1
        assert not any(np.allclose(a.GetEndPoint(i).array, b.GetEndPoint(j).array, atol=1e-3)
                       for a in sides[0] for b in sides[1] for i in (0, 1) for j in (0, 1))
        # Every riser reaches from the one side to the other.
        for riser in risers:
            for end, side in zip((0, 1), sides):
                if all(isinstance(curve, Line) for curve in side):
                    assert min(_away(curve, riser.GetEndPoint(end)) for curve in side) < 0.01
        return Run(stairs, "sketched", base / stairs.ActualRiserHeight, len(risers), [])


def _away(line, point):
    a, b, p = line.GetEndPoint(0).array[:2], line.GetEndPoint(1).array[:2], point.array[:2]
    t = np.clip((p - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
    return np.linalg.norm(a + t * (b - a) - p)


class StairsLanding(object):
    @staticmethod
    def CreateSketchedLanding(doc, stairs_id, loop, base):
        stairs = _stairs(doc, stairs_id)
        if doc.refuse_landing:
            raise ValueError("refused")
        assert np.allclose(loop.curves[-1].GetEndPoint(1).array, loop.curves[0].GetEndPoint(0).array)
        step = base / stairs.ActualRiserHeight
        assert abs(step - round(step)) < 0.01
        stairs.landings.append(("sketched", int(round(step))))

    @staticmethod
    def CreateAutomaticLanding(doc, first, second):
        doc.need_transaction()
        doc.scope.stairs.landings.append(("automatic", None))


class Railing(object):
    @staticmethod
    def Create(doc, stairs_id, type_id, position):
        doc.need_transaction()
        assert doc.scope is None
        doc.railings.append((doc.GetElement(stairs_id), doc.GetElement(type_id)))


class StairsEditScope(object):
    def __init__(self, doc, name):
        self.doc, self.IsActive, self.stairs = doc, False, None

    def Start(self, foot, head):
        assert self.doc.open == 0 and self.doc.scope is None
        foot, head = self.doc.GetElement(foot), self.doc.GetElement(head)
        assert head.ProjectElevation > foot.ProjectElevation
        self.stairs, self.IsActive, self.doc.scope = Stairs(self.doc, foot, head), True, self
        return self.stairs.Id

    def Commit(self, failures):
        assert self.doc.open == 0 and self.IsActive
        self.IsActive, self.doc.scope = False, None

    def Cancel(self):
        assert self.doc.open == 0 and self.IsActive
        self.doc.elements.remove(self.stairs)
        self.IsActive, self.doc.scope = False, None


class Options(object):
    def SetFailuresPreprocessor(self, _):
        pass

    def SetClearAfterRollback(self, _):
        pass


class Transaction(object):
    def __init__(self, doc, name):
        self.doc = doc

    def Start(self):
        assert self.doc.open == 0
        self.doc.open = 1

    def GetFailureHandlingOptions(self):
        return Options()

    def SetFailureHandlingOptions(self, _):
        pass

    def Commit(self):
        self.doc.open = 0
        return "TransactionStatus.Committed"

    def RollBack(self):
        self.doc.open = 0


class SubTransaction(object):
    def __init__(self, doc):
        self.doc = doc

    def Start(self):
        assert self.doc.open == 1
        self.before = [(s, list(s.runs), list(s.landings)) for s in self.doc.elements if isinstance(s, Stairs)]

    def Commit(self):
        pass

    def RollBack(self):
        for stairs, runs, landings in self.before:
            stairs.runs, stairs.landings = runs, landings


class Document(object):
    ends_with_riser, shift, refuse_landing = True, 0.0, False

    def __init__(self, levels=(0.0, 3.0)):
        self.elements, self.made, self.railings, self.open, self.scope = [], [], [], 0, None
        self.Application = types.SimpleNamespace(ShortCurveTolerance=TOLERANCE)
        for height in levels:
            Level(self, height)

    def need_transaction(self):
        assert self.open == 1, "no transaction"

    def GetElement(self, element_id):
        return next((e for e in self.elements if e.Id is element_id), None)

    def Regenerate(self):
        self.need_transaction()

    def stairs(self):
        return [e for e in self.elements if isinstance(e, Stairs)]


class FilteredElementCollector(object):
    def __init__(self, doc):
        self.doc = doc

    def OfClass(self, kind):
        return [e for e in self.doc.elements if type(e) is kind]


class NetList(list):
    Add = list.append

    def __class_getitem__(cls, item):
        return cls


def install():
    """Put the stand-in where the add-on looks for Revit, and return the add-on's stairs module."""
    db = types.ModuleType("Autodesk.Revit.DB")
    for item in (XYZ, Curve, Line, Arc, CurveLoop, Level, StairsEditScope, Transaction, SubTransaction,
                 FilteredElementCollector):
        setattr(db, item.__name__, item)
    db.ElementId, db.IFailuresPreprocessor = Id, object
    for name in ("BuiltInParameter", "TransactionStatus", "FailureSeverity", "FailureProcessingResult"):
        setattr(db, name, Names(name))
    architecture = types.ModuleType("Autodesk.Revit.DB.Architecture")
    for item in (Railing, RailingType, StairsLanding, StairsRun, StairsType):
        setattr(architecture, item.__name__, item)
    architecture.RailingPlacementPosition = Names("RailingPlacementPosition")
    architecture.StairsRunJustification = Names("StairsRunJustification")
    modules = {name: types.ModuleType(name) for name in ("clr", "Autodesk", "Autodesk.Revit", "System",
                                                         "System.Collections", "System.Collections.Generic")}
    modules.update({"Autodesk.Revit.DB": db, "Autodesk.Revit.DB.Architecture": architecture})
    modules["Autodesk.Revit"].DB = db
    modules["System.Collections.Generic"].List = NetList
    names = ["pc2rvt_addin.roofs", "pc2rvt_addin.stairs"]
    before = {name: sys.modules.get(name) for name in list(modules) + names}
    for name in names:
        sys.modules.pop(name, None)
    sys.modules.update(modules)
    try:
        import importlib

        return importlib.import_module("pc2rvt_addin.stairs")
    finally:
        for name, module in before.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

import math
import os
import sys

import pytest

import fake_family as fake
from pc2rvt_addin import FEET
from pc2rvt_addin.joinery_plan import group_types, place_of, shelves_of


def unit(kind="base", width=2.4, depth=0.6, bottom=0.0, top=0.9, **changes):
    made = {
        "kind": kind, "number": 1.0, "storey": 1.0, "elevation": 3.0, "sure": True, "confidence": 0.9,
        "start": [width, 0.0], "end": [0.0, 0.0], "out": [0.0, -1.0], "width": width, "depth": depth, "bottom": bottom, "top": top,
        "kick": {"height": 0.12, "setback": 0.05} if bottom == 0 and kind != "shelves" else None,
        "benchtop": {"thickness": 0.04, "overhang": 0.02} if kind in ("base", "island") else None,
        "shelves": [], "to_ceiling": False,
    }
    return dict(made, **changes)


class Parameter(object):
    IsReadOnly = False

    def __init__(self, values, name):
        self.values, self.name = values, name

    def AsString(self):
        return self.values["name"]

    def AsDouble(self):
        return self.values[self.name]

    def Set(self, value):
        self.values[self.name] = value
        return True


class FamilySymbol(object):
    IsActive = True

    def __init__(self, project, family, values):
        self.project, self.FamilyName, self.values = project, family, values
        project.elements.append(self)

    def get_Parameter(self, key):
        return Parameter(self.values, "name") if key.endswith("SYMBOL_NAME_PARAM") else None

    def LookupParameter(self, name):
        return Parameter(self.values, name) if name in self.values else None

    def Duplicate(self, name):
        return FamilySymbol(self.project, self.FamilyName, dict(self.values, name=name))


class Place(object):
    def __init__(self, point):
        self.Point = point


class FamilyInstance(object):
    def __init__(self, point, symbol, level):
        self.Symbol, self.level, self.Location, self.Id, self.angle, self.comment = symbol, level, Place(point), self, 0.0, {}

    def get_Parameter(self, key):
        return Parameter(self.comment, "text")


class Level(object):
    def __init__(self, z):
        self.ProjectElevation = z


class Project(fake.Document):
    def __init__(self):
        super(Project, self).__init__()
        self.elements = [Level(0.0), Level(3.0 / FEET)]
        self.Create = fake.Thing(NewFamilyInstance=self.add)

    def add(self, point, symbol, level, kind):
        # Revit can take the height as one above the level.
        made = FamilyInstance(fake.XYZ(point.X, point.Y, point.Z + level.ProjectElevation), symbol, level)
        self.elements.append(made)
        return made

    instances = property(lambda self: [e for e in self.elements if isinstance(e, FamilyInstance)])
    symbols = property(lambda self: [e for e in self.elements if isinstance(e, FamilySymbol)])


class Casework(fake.Document):
    """A family document that has one plane through its middle each way, and a wider pair of its own."""

    def __init__(self, ties=True):
        super(Casework, self).__init__(ties=ties, kind="CASEWORK")
        self.elements = [e for e in self.elements if not isinstance(e, fake.Wall)] + [fake.ReferencePlane("y", 0.0)]
        self.OwnerFamily = fake.Thing(FamilyCategory=fake.Thing(Id="generic"))
        self.FamilyManager.MakeType = lambda parameter: None

    def Delete(self, element):
        self.elements.remove(element)

    def LoadFamily(self, project):
        name = os.path.splitext(os.path.basename(self.saved))[0]
        number = self.FamilyManager.number
        values = dict((p.Definition.Name, number(p)) for p in self.FamilyManager.Parameters if p.value is not None or p.formula)
        FamilySymbol(project, name, dict(values, name=self.FamilyManager.CurrentType.Name))
        family = fake.Family(name)
        project.elements.append(family)
        return family


@pytest.fixture
def joinery(monkeypatch):
    before = dict(sys.modules)
    fake.install()
    db = sys.modules["Autodesk.Revit.DB"]
    for kind in (FamilySymbol, FamilyInstance, Level):
        setattr(db, kind.__name__, kind)
    db.LocationPoint = Place
    db.Category = fake.Thing(GetCategory=lambda document, key: fake.Thing(Id=key))
    db.Structure = fake.Thing(StructuralType=fake.Thing(NonStructural=None))

    def move(doc, element, by):
        element.Location.Point.Z += by.Z

    def turn(doc, element, axis, angle):
        element.angle += angle

    db.ElementTransformUtils = fake.Thing(MoveElement=move, RotateElement=turn)
    for name, value in (("IsReadOnly", False), ("IsDeterminedByFormula", False), ("IsInstance", False)):
        monkeypatch.setattr(fake.FamilyParameter, name, value, raising=False)
    monkeypatch.setattr(fake.ReferencePlane, "get_Parameter", lambda self, key: None, raising=False)
    monkeypatch.setattr(
        fake.XYZ, "DistanceTo", lambda a, b: math.sqrt((a.X - b.X) ** 2 + (a.Y - b.Y) ** 2 + (a.Z - b.Z) ** 2), raising=False
    )
    for name in [n for n in sys.modules if n.startswith("pc2rvt_addin.")]:
        if name.split(".")[1] in ("joinery", "families", "roofs"):
            del sys.modules[name]
    from pc2rvt_addin import joinery

    yield joinery
    for name in [n for n in sys.modules if n not in before]:
        del sys.modules[name]


def make(joinery, folder, units, project=None, place=True, ties=True):
    documents = []

    def new(template):
        documents.append(Casework(ties))
        return documents[-1]

    project = project or Project()
    report = joinery.create_joinery(fake.Thing(NewFamilyDocument=new), project, "Metric Casework.rft", units, str(folder), place)
    assert all(document.closed for document in documents)
    return project, documents, report


def boxes(document):
    """Solids as (x0, x1, y0, y1, z0, z1) in mm."""
    return sorted(
        tuple(round(v * FEET * 1000) for v in e.sides + sorted((e.StartOffset, e.EndOffset)))
        for e in document.elements
        if isinstance(e, fake.Extrusion)
    )


def test_base_unit(joinery, tmp_path):
    _, (document,), report = make(joinery, tmp_path, [unit()])
    assert not any("did not follow" in line or "could not" in line for line in report)
    assert boxes(document) == sorted([
        (-1200, 1200, -600, 0, 860, 900),  # benchtop
        (-1200, 1200, -580, -562, 120, 860),  # fronts
        (-1200, 1200, -562, 0, 120, 860),
        (-1200, 1200, -530, 0, 0, 120),  # kickboard
    ])
    manager = document.FamilyManager
    names = dict((p.Definition.Name, p) for p in manager.Parameters)
    manager.Set(names["Width"], 1.0 / FEET)
    manager.Set(names["Depth"], 0.7 / FEET)
    manager.Set(names["Height"], 0.95 / FEET)
    document.Regenerate()
    found = boxes(document)
    assert (-500, 500, -700, 0, 910, 950) in found and (-500, 500, -630, 0, 0, 120) in found


def test_a_revit_that_refuses_constraints_is_reported(joinery, tmp_path):
    _, _, report = make(joinery, tmp_path, [unit()], ties=False)
    assert any("did not follow" in line for line in report)


def test_shelves(joinery, tmp_path):
    shelves = unit("shelves", 1.0, 0.3, 0.0, 1.7, shelves=[0.1, 0.5, 0.52, 0.9, 1.3])
    assert shelves_of(shelves) == [0.1, 0.5, 0.9, 1.3]
    _, (document,), report = make(joinery, tmp_path, [shelves])
    assert not any("did not follow" in line for line in report)
    found = boxes(document)
    assert len(found) == 7
    assert (-482, 482, -300, 0, 882, 900) in found and (-500, -482, -300, 0, 0, 1700) in found


def test_island_overhang(joinery, tmp_path):
    _, (document,), _ = make(joinery, tmp_path, [unit("island", 1.8, 1.2, back_overhang=0.3)])
    found = boxes(document)
    assert (-900, 900, -1200, 0, 860, 900) in found and (-900, 900, -1162, -300, 120, 860) in found


def test_units_are_placed_where_they_were_scanned(joinery, tmp_path):
    wall = unit("overhead", 1.6, 0.35, 1.5, 2.2, start=[5.0, 2.0], end=[5.0, 3.6], out=[-1.0, 0.0], number=2.0)
    same = unit(start=[2.405, 9.0], end=[0.0, 9.0], width=2.405, number=3.0)
    project, documents, report = make(joinery, tmp_path, [unit(), wall, same])
    assert len(documents) == 2 and len(project.symbols) == 2 and len(project.instances) == 3
    assert "Placed 3 unit(s)" in report[0]
    high = next(i for i in project.instances if "Wall Unit" in i.Symbol.FamilyName)
    point = high.Location.Point
    assert [round(v * FEET, 3) for v in (point.X, point.Y, point.Z)] == [5.0, 2.8, 4.5]
    # The front, which faces -Y in the family, now faces -X.
    assert (round(math.sin(high.angle)), round(-math.cos(high.angle))) == (-1, 0)
    assert high.level.ProjectElevation == pytest.approx(3.0 / FEET)

    # A second run uses the families again and does not put units on top of each other.
    longer = unit(width=3.0, start=[13.0, 0.0], end=[10.0, 0.0])
    project, documents, report = make(joinery, tmp_path, [unit(), longer], project)
    assert not documents and len(project.symbols) == 3 and len(project.instances) == 4
    assert "left alone: 1." in report[0]
    assert sorted(s.values["name"] for s in project.symbols if "Base" in s.FamilyName) == [
        "2400 x 600 x 900 mm", "3000 x 600 x 900 mm",
    ]


def test_types_without_placing(joinery, tmp_path):
    project, _, report = make(joinery, tmp_path, [unit()], place=False)
    assert not project.instances and "Placed" not in report[0]


def test_equal_sizes_with_other_parts_get_their_own_type():
    low = unit(kick={"height": 0.05, "setback": 0.05})
    groups = group_types([unit(), low, unit(benchtop=None)])
    assert sorted((g["family"], g["type"]) for g in groups) == [
        ("Existing Base Unit", "2400 x 600 x 900 mm"),
        ("Existing Base Unit", "2400 x 600 x 900 mm (2)"),
        ("Existing Base Unit No Benchtop", "2400 x 600 x 900 mm"),
    ]


def test_place():
    (x, y, z), angle = place_of(unit())
    assert (x, y, z) == (1.2, 0.0, 3.0) and angle == pytest.approx(0.0)

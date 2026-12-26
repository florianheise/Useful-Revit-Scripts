import copy
import sys

import pytest

import fake_family as fake
from pc2rvt_addin import FEET
from pc2rvt_addin.plan import standard_door

DOOR = {
    "width": 0.822, "height": 2.041, "leaves": 1, "leaf_thickness": 0.035, "inset": 0.0, "hinge": "left",
    "trim_pull": {"width": 0.066, "projection": 0.018}, "trim_push": {"width": 0.040, "projection": 0.012},
    "glass": None, "notes": [],
}


@pytest.fixture
def doors(monkeypatch):
    before = dict(sys.modules)
    fake.install()
    for name in [n for n in sys.modules if n.startswith("pc2rvt_addin.")]:
        if name.split(".")[1] in ("doors", "families", "roofs"):
            del sys.modules[name]
    from pc2rvt_addin import doors

    yield doors
    for name in [n for n in sys.modules if n not in before]:
        del sys.modules[name]


def make(doors, folder, document, width=0.82, **changes):
    door = dict(copy.deepcopy(DOOR), **changes)
    project = fake.Document()
    app = fake.Thing(NewFamilyDocument=lambda template: document)
    report = doors.create_door(app, project, "Metric Door.rft", door, width, 2.04, "Existing Door", "820 x 2040 mm", str(folder))
    assert document.closed
    return report


def boxes(document, subcategory):
    """Solids of a subcategory as (x0, x1, y0, y1, z0, z1) in mm."""
    out = []
    for e in document.elements:
        if isinstance(e, fake.Extrusion) and subcategory in str(e.Subcategory):
            z = sorted((e.StartOffset, e.EndOffset))
            out.append(tuple(round(v * FEET * 1000) for v in e.sides + z))
    return sorted(out)


def swing(document):
    return [e for e in document.elements if isinstance(getattr(e, "GeometryCurve", None), fake.Arc)]


@pytest.mark.parametrize("outside", [0.25, -0.25])
def test_door_family_follows_its_size(doors, tmp_path, outside):
    document = fake.Document(outside, -outside)
    report = make(doors, tmp_path, document)
    assert not any("did not follow" in line for line in report)
    face = round(outside * FEET * 1000)
    inward = -1 if outside > 0 else 1
    leaf = boxes(document, "Panel")
    assert leaf == [(-410, 410) + tuple(sorted((face, face + inward * 35))) + (0, 2040)]
    trims = [b for b in boxes(document, "Frame") if b[4:] == (0, 2106)]
    assert {b[:2] for b in trims} == {(-476, -410), (410, 476)}

    manager = document.FamilyManager
    manager.Set(manager.Parameters[0], 0.92 / FEET)
    manager.Set(manager.Parameters[1], 2.34 / FEET)
    document.Regenerate()
    assert boxes(document, "Panel")[0][:2] == (-460, 460) and boxes(document, "Panel")[0][5] == 2340
    assert {b[:2] for b in boxes(document, "Frame") if b[5] == 2406} == {(-526, -460), (460, 526), (-460, 460)}
    curve = swing(document)[0].GeometryCurve
    assert curve.Radius * FEET == pytest.approx(0.92)


@pytest.mark.parametrize("hinge, outside, x", [("left", 0.25, 410), ("right", 0.25, -410), ("left", -0.25, -410)])
def test_hinges_are_on_the_side_seen_from_the_front(doors, tmp_path, hinge, outside, x):
    document = fake.Document(outside, -outside)
    make(doors, tmp_path, document, hinge=hinge)
    curve = swing(document)[0].GeometryCurve
    assert round(curve.Center.X * FEET * 1000) == x
    assert curve.Center.Y == pytest.approx(outside)


def test_double_door(doors, tmp_path):
    document = fake.Document()
    report = make(doors, tmp_path, document, width=1.64, leaves=2, inset=0.012)
    assert not any("did not follow" in line for line in report)
    assert [b[:2] for b in boxes(document, "Panel")] == [(-820, 0), (0, 820)]
    assert {round(e.GeometryCurve.Radius * FEET, 3) for e in swing(document)} == {0.82}


def test_glazed_door(doors, tmp_path):
    document = fake.Document()
    report = make(doors, tmp_path, document, glass={"left": 0.12, "right": 0.14, "sill": 0.9, "head": 1.9})
    assert not any("did not follow" in line for line in report)
    # The exterior is at +y here, so someone in front of it has +x on their left.
    assert [b[:2] + b[4:] for b in boxes(document, "Glass")] == [(-270, 290, 900, 1900)]
    assert len(boxes(document, "Panel")) == 4


def test_parts_that_revit_does_not_tie_are_reported(doors, tmp_path):
    document = fake.Document(ties=False)
    report = make(doors, tmp_path, document)
    line = next(line for line in report if "did not follow" in line)
    assert "Leaf" in line and "swing" in line
    assert boxes(document, "Panel")[0][:2] == (-410, 410)  # and the size is right again


def test_family_that_exists_is_not_overwritten(doors, tmp_path):
    (tmp_path / "Existing Door.rfa").write_text("")
    document = fake.Document()
    make(doors, tmp_path, document)
    assert document.saved.endswith("Existing Door 2.rfa")


def test_standard_sizes():
    assert standard_door(0.824, 2.043) == (0.82, 2.04)
    assert standard_door(1.646, 2.338, 2) == (1.64, 2.34)
    assert standard_door(0.795, 2.04) is None
    assert standard_door(0.824, 2.10) is None

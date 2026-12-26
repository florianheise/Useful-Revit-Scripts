"""Making the families of a checked list and putting them into walls, with a stand-in for Revit."""
import sys
import types

import pytest

import fake_family as fake
import fake_project as model
from pc2rvt_addin import FEET

DOOR = {
    "width": 0.822, "height": 2.041, "leaves": 1, "leaf_thickness": 0.035, "inset": 0.0, "hinge": "right",
    "trim_pull": None, "trim_push": None, "glass": None, "notes": [],
}


@pytest.fixture
def schedule():
    before = dict(sys.modules)
    undo = model.install()
    for name in [n for n in sys.modules if n.startswith("pc2rvt_addin.")]:
        if name.split(".")[1] in ("doors", "windows", "families", "roofs", "inserts", "export", "schedule", "jobs"):
            del sys.modules[name]
    # Files are all that is needed of jobs.
    import json

    jobs = types.ModuleType("pc2rvt_addin.jobs")
    jobs.read_json = lambda path: json.load(open(path))
    jobs.write_json = lambda path, data: json.dump(data, open(path, "w"))
    sys.modules["pc2rvt_addin.jobs"] = jobs
    import pc2rvt_addin

    pc2rvt_addin.jobs = jobs
    from pc2rvt_addin import schedule

    yield schedule
    undo()
    for name in [n for n in sys.modules if n not in before or n.startswith("pc2rvt_addin.")]:
        del sys.modules[name]
    for name in ("jobs", "schedule", "export", "inserts", "doors", "windows", "families", "roofs"):
        if hasattr(pc2rvt_addin, name):
            delattr(pc2rvt_addin, name)


def entry(number, kind, x, y=0.0, along=(1.0, 0.0), **changes):
    item = {
        "id": str(number), "kind": kind, "name": "{} {}".format(kind.title(), number), "storey": 1.0, "at": [x, y],
        "along": list(along), "ends": [-0.41, 0.41], "faces": [-0.05, 0.05], "size": [0.82, 2.04], "low": 0.0, "base": 3.0,
        "type": "t1" if kind == "door" else "t2", "use": True, "measured": True,
    }
    item.update({"hinge": -1.0, "opens": 1.0, "leaves": 1.0} if kind == "door" else {"outside": 1.0, "low": 0.9, "size": [0.6, 0.6]})
    return dict(item, **changes)


def listing(*items):
    sizes = lambda w, h: [{"key": "width", "label": "Width", "value": w}, {"key": "height", "label": "Height", "value": h}]
    return {"items": list(items), "types": [
        {"id": "t1", "kind": "door", "name": "Existing Door 820", "pattern": "1", "sizes": sizes(0.82, 2.04)},
        {"id": "t2", "kind": "window", "name": "Existing Window 600", "pattern": None, "sizes": sizes(0.6, 0.6)},
    ]}


def build(schedule, project, checklist, folder, outside=0.25, replace=False):
    """Make and place everything. Returns (counts, report, family documents made)."""
    documents = []

    def new_family(template):
        documents.append(fake.Document(outside, -outside, kind=template))
        return documents[-1]

    report = []
    places = schedule.find_places(project, checklist)
    families = schedule.make_families(
        fake.Thing(NewFamilyDocument=new_family), project, str(folder), checklist, {"1": {"design": DOOR, "outside": 1}},
        lambda kind: kind.upper(), str(folder / "families"), lambda done, total: True, report,
    )
    counts = schedule.place_all(project, checklist, places, families, replace, report)
    return counts, report, documents


def project_with_walls(**options):
    project = model.Project(**options)
    project.elements += [model.Level(0.0), model.Level(3.0)]
    project.add(model.ProjectWall((0, 0), (10, 0), 0.1, 3.0, 2.7))
    project.add(model.ProjectWall((0, 0), (0, 8), 0.1, 3.0, 2.7))
    return project


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("outside", [0.25, -0.25])
def test_every_door_hangs_as_in_the_list(schedule, tmp_path, turned, outside):
    project = project_with_walls(turned=turned)
    items = [
        entry(k + 1, "door", 2.0 * k + 1, hinge=hinge, opens=opens)
        for k, (hinge, opens) in enumerate([(-1.0, 1.0), (1.0, 1.0), (-1.0, -1.0), (1.0, -1.0)])
    ]
    # In the second wall, listed the other way round than the wall in the model runs.
    items.append(entry(5, "door", 0.0, 4.0, along=(0.0, -1.0), hinge=1.0, opens=1.0))
    counts, report, documents = build(schedule, project, listing(*items), tmp_path, outside)
    assert counts == {"door": 5, "window": 0, "opening": 0} and not report
    assert len(documents) == 1  # one family for both hands
    leaf = next(e for e in documents[0].elements if isinstance(getattr(e, "GeometryCurve", None), fake.Arc))
    centre = leaf.GeometryCurve.Center
    for item, door in zip(items, project.of(model.Instance)):
        (x, y), (dx, dy) = item["at"], item["along"]
        hinge, opens = item["hinge"], item["opens"]
        found = door.world(centre.X, centre.Y)
        # The hinge is at that end of the opening, on the face that the door opens to.
        face = 0.25 * FEET  # half of the wall in the template
        wanted = x + hinge * 0.41 * dx - opens * face * dy, y + hinge * 0.41 * dy + opens * face * dx
        assert found == pytest.approx(wanted, abs=1e-6)
        assert door.LevelId == project.of(model.Level)[1].Id
        assert "measured closely" in door.get_Parameter("BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS").AsString()


def test_windows_face_outside_at_their_sill(schedule, tmp_path):
    project = project_with_walls()
    items = [entry(1, "window", 2.0, outside=1.0), entry(2, "window", 5.0, outside=-1.0, measured=False)]
    counts, report, _ = build(schedule, project, listing(*items), tmp_path)
    assert counts["window"] == 2 and not report
    for item, window in zip(items, project.of(model.Instance)):
        # The exterior of this family is at +y.
        assert window.y[1] == item["outside"]
        assert window.get_Parameter("BuiltInParameter.INSTANCE_SILL_HEIGHT_PARAM").value * FEET == pytest.approx(0.9)


def test_plain_openings_and_items_without_a_wall(schedule, tmp_path):
    project = project_with_walls()
    checklist = listing(
        entry(1, "door", 2.0, type=None, size=[1.6, 2.1]), entry(2, "door", 20.0), entry(3, "door", 6.0, use=False)
    )
    counts, report, documents = build(schedule, project, checklist, tmp_path)
    assert counts == {"door": 0, "window": 0, "opening": 1}
    (a, b), = [o.BoundaryRect for o in project.of(model.Opening)]
    assert [v * FEET for v in (a.X, b.X, a.Z, b.Z)] == pytest.approx([1.2, 2.8, 3.0, 5.1])
    assert len(report) == 1 and "Door 2" in report[0] and "no wall" in report[0]


def test_what_is_there_already_is_replaced_only_if_it_is_ours(schedule, tmp_path):
    project = project_with_walls()
    checklist = listing(entry(1, "door", 2.0), entry(2, "door", 6.0))
    build(schedule, project, checklist, tmp_path)
    ours, theirs = project.of(model.Instance)
    theirs.get_Parameter("BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS").Set("Fire door")

    counts, report, documents = build(schedule, project, checklist, tmp_path)
    assert counts["door"] == 0 and len(report) == 2 and project.of(model.Instance) == [ours, theirs]
    counts, report, documents = build(schedule, project, checklist, tmp_path, replace=True)
    assert counts["door"] == 1 and len(report) == 1 and "Door 2" in report[0]
    assert not documents  # the family from the first time serves again
    assert ours not in project.elements and theirs in project.elements


def test_a_door_that_revit_refuses_does_not_stop_the_rest(schedule, tmp_path):
    project = project_with_walls(refuse=("Existing Door 820",))
    counts, report, _ = build(schedule, project, listing(entry(1, "door", 2.0), entry(2, "window", 5.0)), tmp_path)
    assert counts == {"door": 0, "window": 1, "opening": 0}
    assert any("Door 1 could not be placed" in line for line in report)


def test_a_door_that_cannot_be_flipped_is_reported(schedule, tmp_path, monkeypatch):
    monkeypatch.setattr(model.Instance, "CanFlipHand", False)
    project = project_with_walls()
    _, report, _ = build(schedule, project, listing(entry(1, "door", 2.0, hinge=-1.0), entry(2, "door", 5.0, hinge=1.0)), tmp_path)
    assert len(report) == 1 and "hinges are on the wrong side" in report[0]

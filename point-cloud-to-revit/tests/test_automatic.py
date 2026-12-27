"""The automatic conversion: its choices, its report, and whole runs with the real engine.

Revit is replaced by a stand-in, and what writes to the model by stand-ins with the same arguments.
Those functions have tests of their own.
"""
import importlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import types
from unittest import mock

import numpy as np
import pytest

import service_scene
import stairs_made
import synthetic
from conftest import EXTENSION
from fake_model import DBTransform, Thing, XYZ
from pc2rvt.services import RECORD
from pc2rvt_addin import auto_plan
from test_finishes import in_patches
from test_roof_edges import GABLE
from trim_scans import outside_of, strip

FEET = 0.3048


def wall(confidence, *openings):
    return {"confidence": confidence, "openings": [{"confidence": c} for c in openings]}


def test_doubtful_finds_are_left_out_and_counted():
    result = {"storeys": [{"walls": [wall(0.9, 0.8, 0.3), wall(0.4, 0.9)], "columns": [{"confidence": 0.2}]}], "roofs": []}
    kept, line = auto_plan.likely(result)
    assert [w["confidence"] for w in kept["storeys"][0]["walls"]] == [0.9]
    assert len(kept["storeys"][0]["walls"][0]["openings"]) == 1 and kept["storeys"][0]["columns"] == []
    assert line == "1 wall, 1 column, and 1 door or window in the other walls"
    assert len(result["storeys"][0]["walls"]) == 2  # the result itself is not changed
    assert auto_plan.likely({"storeys": [], "roofs": []})[1] is None


def test_a_drawing_is_only_used_when_it_is_clear_which():
    assert auto_plan.choose_survey(["a"], {}) == "a"
    assert auto_plan.choose_survey(["a", "b"], {}) is None
    assert auto_plan.choose_survey(["a", "b"], {"b": {"walls": ["W"], "roof": []}}) == "b"
    assert auto_plan.choose_survey(["a"], {"a": {"walls": [], "roof": []}}) is None  # turned down before
    layers = {"BUILDING": [], "GUTTER": [], "FENCE": []}
    assert auto_plan.choose_layers(layers, None) == (["BUILDING"], ["GUTTER"])
    assert auto_plan.choose_layers(layers, {"walls": ["FENCE"], "roof": []}) == (["FENCE"], [])


@pytest.mark.parametrize("line,made", [
    ("Created 0 walls, 0 doors, 0 floors and 0 roofs. Skipped 12 walls below the chosen confidence.", False),
    ("Created 0 walls, 3 floors and 0 roofs. Skipped 0 walls below the chosen confidence.", True),
    ("0 joinery type(s) are ready in the model. Placed 0 unit(s).", False),
    ("Created on 4 edges: gutter.", True),
    ("Revit accepted none of them, so nothing was created.", False),
    ("Created 1 toposolid.", True),
    ("No stairs were found.", False),
])
def test_what_counts_as_made(line, made):
    assert auto_plan.made_any([line]) == made


def steps(**actions):
    outcomes = [auto_plan.Outcome(key, key.title()) for key in actions]
    return outcomes, actions


def test_a_failure_does_not_stop_the_others():
    def fail(outcome):
        raise ValueError("Revit said <no>.")

    outcomes, actions = steps(first=fail, second=lambda o: o.lines.append("Created 2 things."), third=lambda o: None)
    seen = []
    auto_plan.run_steps(outcomes, actions, lambda: seen.append([o.status for o in outcomes]), iter(range(99)).__next__, None)
    assert [o.status for o in outcomes] == ["Failed", "Made", "Nothing made"]
    assert seen[0] == ["Running", "Not run", "Not run"]
    page = auto_plan.make_page("My <house>", outcomes, True)
    assert "Revit said &lt;no&gt;." in page and "My &lt;house&gt;" in page and "Failed: 1" in page
    assert any("in fail" in line for line in auto_plan.as_text(outcomes))  # to find the fault
    assert "Still running" in auto_plan.make_page("House", outcomes, False)


@pytest.mark.parametrize("go_on,last", [(True, "Made"), (False, "Not run")])
def test_a_cancelled_step_can_be_skipped_or_end_the_run(go_on, last):
    def cancel(outcome):
        raise auto_plan.Cancelled()

    outcomes, actions = steps(first=cancel, second=lambda o: o.lines.append("Created 2 things."))
    auto_plan.run_steps(outcomes, actions, lambda: None, lambda: 0, lambda outcome: go_on)
    assert [o.status for o in outcomes] == ["Skipped", last]


# Whole runs


class Kind(type):
    def __getattr__(cls, member):
        if member.startswith("__"):
            raise AttributeError(member)
        return "{}.{}".format(cls.__name__, member)


class Revit(types.ModuleType):
    """A module in which every name is a class of its own, whose members are their own names."""

    __path__ = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        made = Kind(name, (object,), {})
        setattr(self, name, made)
        return made


class Model(object):
    """The Revit document."""

    PathName, Title, IsModified = "", "House", False

    def __init__(self, db):
        self.db, self.elements = db, []
        self.add(db.Level, ProjectElevation=0.0)
        self.types = dict((k, self.add(getattr(db, k), name="Default " + k, Id=k)) for k in ("FloorType", "CeilingType", "RoofType"))
        self.elements.insert(0, self._make(db.FloorType, name="Another", Id="other"))

    def _make(self, kind, name="", comment=None, **values):
        element = kind()
        text = {"BuiltInParameter.SYMBOL_NAME_PARAM": name, "BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS": comment}
        element.get_Parameter = lambda key: Thing(AsString=lambda: text[key])
        element.IsFoundationSlab, element.GetCompoundStructure = False, lambda: 1
        element.__dict__.update(values)
        return element

    def add(self, kind, **values):
        self.elements.append(self._make(kind, **values))
        return self.elements[-1]

    def GetDefaultElementTypeId(self, group):
        return group.split(".")[1]

    def GetElement(self, key):
        return key


class Bar(object):
    cancel_at = None  # part of the title of the bar that the user cancels

    def __init__(self, title, cancellable):
        self.title, self.cancelled = title, False

    def __enter__(self):
        return self

    def __exit__(self, *error):
        pass

    def update_progress(self, done, total):
        self.cancelled = bool(Bar.cancel_at) and Bar.cancel_at in self.title


@pytest.fixture
def addin(tmp_path, monkeypatch):
    """The automatic module with everything round it. Gives an object with its parts."""
    before = dict(sys.modules)
    import pc2rvt_addin

    names = set(vars(pc2rvt_addin))
    for name in [n for n in sys.modules if n.startswith("pc2rvt_addin.") and n.split(".")[1] not in ("auto_plan", "plan")]:
        del sys.modules[name]
    db = Revit("Autodesk.Revit.DB")
    db.Transform, db.XYZ = DBTransform, XYZ

    class Collector(object):
        def __init__(self, document):
            self.found = document.elements

        def OfClass(self, kind):
            return [e for e in self.found if isinstance(e, kind)]

    db.FilteredElementCollector = Collector
    forms = Thing(ProgressBar=Bar)
    for name in ("Autodesk", "Autodesk.Revit", "Autodesk.Revit.DB.Architecture", "Autodesk.Revit.DB.Events",
                 "Autodesk.Revit.DB.PointClouds", "Autodesk.Revit.DB.Structure", "Autodesk.Revit.DB.Visual", "System",
                 "System.Collections", "System.Collections.Generic", "System.Diagnostics", "System.IO",
                 "System.Runtime", "System.Runtime.InteropServices"):
        monkeypatch.setitem(sys.modules, name, Revit(name))
    sys.modules["System"].EventHandler = {sys.modules["Autodesk.Revit.DB.Events"].FailuresProcessingEventArgs: lambda f: f}
    sys.modules["System.IO"].File = Thing(Move=os.rename)
    sys.modules["System.IO"].Directory = Thing(Delete=lambda path, everything: shutil.rmtree(path))
    monkeypatch.setitem(sys.modules, "Autodesk.Revit.DB", db)
    sys.modules["Autodesk.Revit"].DB = db
    monkeypatch.setitem(sys.modules, "clr", Thing(AddReference=lambda name: None, GetClrType=lambda kind: kind))
    monkeypatch.setitem(sys.modules, "pyrevit", Thing(forms=forms, DB=db, revit=None, script=None, HOST_APP=None))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    automatic = importlib.import_module("pc2rvt_addin.automatic")
    jobs = automatic.jobs
    calls = []

    def run_engine(*folders, **options):
        calls.append(options.get("module", "pc2rvt"))
        done = subprocess.run(
            [sys.executable, "-m", calls[-1]] + list(folders), capture_output=True, text=True,
            env=dict(os.environ, PYTHONPATH=str(EXTENSION / "engine")),
        )
        if done.returncode:
            raise RuntimeError(done.stderr or done.stdout)
        return done.stdout

    monkeypatch.setattr(jobs, "run_engine", run_engine)
    monkeypatch.setattr(automatic, "find_template", lambda app, names: names[0])
    monkeypatch.setattr(automatic.roof_trim, "find_template", lambda app: __file__)

    def writes(module, name, answer):
        made = mock.create_autospec(getattr(module, name), side_effect=answer if callable(answer) else None)
        if not callable(answer):
            made.return_value = answer
        monkeypatch.setattr(module, name, made)
        return made

    app = types.SimpleNamespace(FailuresProcessing=Handlers())
    yield Thing(automatic=automatic, jobs=jobs, calls=calls, db=db, model=Model(db), writes=writes, patch=monkeypatch, app=app)
    Bar.cancel_at = None
    for name in [n for n in sys.modules if n not in before or n.startswith("pc2rvt_addin.")]:
        del sys.modules[name]
    sys.modules.update((k, v) for k, v in before.items() if k.startswith("pc2rvt_addin."))
    for name in set(vars(pc2rvt_addin)) - names:
        delattr(pc2rvt_addin, name)


class Handlers(list):
    def __iadd__(self, handler):
        self.append(handler)
        return self

    def __isub__(self, handler):
        self.remove(handler)
        return self


def scanned(addin, points):
    """A view with a section box round the points, and reading that gives those in the region asked for."""
    low, high = points.min(axis=0) / FEET - 0.5, points.max(axis=0) / FEET + 0.5
    box = Thing(Min=XYZ(*low), Max=XYZ(*high), Transform=DBTransform.Identity)
    view = addin.db.View3D()
    view.IsSectionBoxActive, view.GetSectionBox = True, lambda: box
    rng = np.random.default_rng(0)

    def extract(cloud, region, folder, spacing, progress):
        a, b, frame = region
        axes = np.array([[v.X, v.Y, v.Z] for v in (frame.BasisX, frame.BasisY, frame.BasisZ)], float)
        local = (points - np.array([frame.Origin.X, frame.Origin.Y, frame.Origin.Z]) * FEET) @ axes.T
        found = points[((local >= np.array(a) * FEET) & (local <= np.array(b) * FEET)).all(axis=1)]
        if not progress(0, 1):
            return None
        if not len(found):
            raise ValueError("No points were found in the chosen region.")
        if spacing >= 0.05:
            found = found[rng.random(len(found)) < 0.3]
        found.astype("<f4").tofile(os.path.join(folder, "points.f32"))
        return len(found), [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]

    addin.patch.setattr(addin.automatic.reader, "extract", extract)
    return view


def house():
    """A furnished storey under a gable roof, and a stair beside it."""
    rng = np.random.default_rng(3)
    stair = stairs_made.with_landing(density=2500)
    stair = stair[0] if isinstance(stair, tuple) else stair
    return np.vstack([
        synthetic.furnished_house(1, 3000), synthetic.gable_roof(rng, 2.75), synthetic.rotate(np.asarray(stair), 0, (20, 2, 0)),
    ])


def test_whole_run(addin):
    points = house()
    view = scanned(addin, points)
    automatic, db, model, writes = addin.automatic, addin.db, addin.model, addin.writes

    build = writes(automatic.build, "build", ["Created 9 walls, 1 floors and 2 roofs. Skipped 0 walls."])
    opening, door = db.Opening(), db.FamilyInstance()
    placed = []

    def places(doc, checklist):
        # As if the close look had confirmed the first four, and the user had changed the second one earlier.
        for number, item in enumerate(checklist["items"]):
            item["use"] = number < 4
        first = [item for item in checklist["items"] if item["use"]]
        return [(item, {"wall": 1}, [door if k == 1 else opening], 0) for k, item in enumerate(first)]

    writes(automatic.schedule, "find_places", places)
    families = writes(automatic.schedule, "make_families", {"t1": ("symbol", 1)})
    placing = writes(automatic.schedule, "place_all", {"door": 2, "window": 1, "opening": 0})
    stairs = writes(automatic.stairs, "create_stairs", ["Created 1 stair."])
    writes(automatic.stairs, "stairs_types", {"Monolithic": model.add(db.StairsType, name="Monolithic", Id="StairsType")})
    writes(automatic.joinery, "create_joinery", ["1 joinery type(s) are ready in the model. Placed 1 unit(s)."])
    writes(automatic.fittings, "place_all", ["Placed 1 light, 0 switches, 0 power outlets."])
    ground = writes(automatic.toposolids, "create_toposolids", ["Created 1 toposolid."])
    writes(automatic.toposolids, "toposolid_types", {"Grass": "grass", "Earth": "earth"})
    writes(automatic.roof_trim, "earlier", [])
    writes(automatic.roof_trim, "read_edges", ([], [], ["Roof 1 has curved surfaces."]))
    writes(automatic, "colours_of", (False, False))
    writes(automatic, "read_patches", lambda cloud, patches, folder, progress: service_patches(patches, folder, points))
    trees = Thing(AutomaticTrees=Thing(Run=lambda doc, cloud, section, doubtful, progress: [3, 1, 2]))

    conversion = automatic.Conversion(model, addin.app, None, view, trees=trees)
    page, outcomes = automatic.run(conversion, [key for key, _, _ in auto_plan.STEPS], None)
    status = {o.key: o.status for o in outcomes}
    failures = {o.key: o.lines for o in outcomes if o.status == "Failed"}
    assert failures == {"finishes": ["The point cloud has no colour, so there are no finishes to read."]}
    assert status["building"] == status["inserts"] == status["stairs"] == status["ground"] == status["trees"] == "Made"
    assert status["trim"] == "Nothing made"

    # Detect ran once, and nothing was asked: types are the defaults of the model.
    assert addin.calls.count("pc2rvt") == 1
    _, result, floor, roof, minimum, new_levels, inserts, columns, ceiling, _ = build.call_args.args
    assert floor is model.types["FloorType"] and roof is model.types["RoofType"] and ceiling is model.types["CeilingType"]
    assert result["storeys"] and result["roofs"] and new_levels and columns and inserts == {"door": "plain", "window": "plain"}
    assert all(w["confidence"] >= 0.5 for s in result["storeys"] for w in s["walls"])
    # The door that was there before stays, and the openings of Create make way.
    assert len(placing.call_args.args[2]) == 3 and placing.call_args.args[4] is True
    assert len(families.call_args.args[3]["items"]) == 3
    assert list(stairs.call_args.args[1])[0].startswith("Stair 1: 16 risers")
    assert ground.call_args.args[2] == "earth"
    # No points stay behind, and the handler is taken off.
    left = [name for _, _, names in os.walk(str(addin.jobs.JOBS)) for name in names]
    assert "points.f32" not in left and "patches.bin" not in left
    assert not addin.app.FailuresProcessing

    text = open(page, encoding="utf-8").read()
    links = re.findall(r'href="([^"]+)"', text)
    assert len(links) >= 4 and all(os.path.isfile(os.path.join(os.path.dirname(page), link)) for link in links)
    assert "Still running" not in text and "Placed 3 trees." in text


def service_patches(patches, folder, points, colours=None):
    """Write patches.bin as the add-on would."""
    data, start = [], 0
    for patch, found, rgb in service_scene.cut(patches, points, colours):
        record = np.zeros(len(found), RECORD)
        record["xyz"] = found
        if rgb is not None:
            record["colour"][:, :3] = rgb
        patch["start"], patch["count"] = start, len(record)
        start += len(record)
        data.append(record)
    np.concatenate(data).tofile(os.path.join(folder, "patches.bin"))
    return [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]


def one_step(addin, key, view, reuse=None, doubtful=False):
    conversion = addin.automatic.Conversion(addin.model, addin.app, None, view, reuse=reuse, doubtful=doubtful)
    _, (outcome,) = addin.automatic.run(conversion, [key], None)
    return outcome


@pytest.mark.parametrize("doubtful,count,words", [
    (False, 7, "2 doubtful ones were not made. Click Lights and power to choose among them."),
    (True, 9, "2 of the finds are doubtful. Delete what is wrong. The confidence is in the Comments."),
])
def test_doubtful_lights_and_plates_are_placed_only_if_wanted(addin, doubtful, count, words):
    points, colours = service_scene.scan()
    result = dict(service_scene.result(), engine="", roofs=[], levels_given=False, edited=True)
    writes, automatic = addin.writes, addin.automatic
    writes(automatic, "read_patches", lambda cloud, patches, folder, progress: service_patches(patches, folder, points, colours))
    writes(automatic, "colours_of", (True, False))
    place = writes(automatic.fittings, "place_all", ["Placed 4 lights, 1 switch, 2 power outlets."])
    outcome = one_step(addin, "services", scanned(addin, points), (str(addin.jobs.HOME), result), doubtful)
    assert outcome.status == "Made", outcome.lines
    assert len(place.call_args.args[2]) == count
    assert words in outcome.checks


def test_only_scanned_gutters_are_made(addin):
    from pc2rvt_addin.roof_edges import sort_edges

    edges = [dict(e, wall=False) for e in sort_edges(GABLE) if e["kind"] == "eaves"]
    rng = np.random.default_rng(1)
    lines = (outside_of("quad", 0.115, 0.09, 0, -0.02), [(0, -0.11), (0, -0.2)], [(0, -0.2), (-0.5, -0.2)])
    points = np.vstack([strip(rng, edges[0], line) for line in lines])

    def read(cloud, found, folder, progress):
        points.astype("<f4").tofile(os.path.join(folder, "points.f32"))
        addin.jobs.write_json(os.path.join(folder, "job.json"), {
            "transform": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]],
            "edges": [dict(e, count=0 if k else len(points)) for k, e in enumerate(found)],
        })
        return len(points)

    trim, writes = addin.automatic.roof_trim, addin.writes
    writes(trim, "read_edges", (edges, ["a", "b"], []))
    writes(trim, "read_points", read)
    writes(trim, "earlier", [])
    create = writes(trim, "create", ["Created on 1 edge: gutter."])
    outcome = one_step(addin, "trim", scanned(addin, points))
    assert outcome.status == "Made", outcome.lines
    assert create.call_args.args[5] == [0]
    assert "1 usual gutter, barge or flashing was not made" in outcome.checks[0]


def test_only_elements_from_the_scan_are_painted(addin):
    import finish_scene

    model, db, writes, finishes = addin.model, addin.db, addin.writes, addin.automatic.finishes
    ours, theirs = model.add(db.Wall, comment="Point cloud: 110 mm"), model.add(db.Wall, comment="New design")
    surfaces = [dict(finish_scene.flat("a/0", "wall", (1, 0, 0)), label="Wall a", painted=None)]
    writes(finishes, "paintable", [ours, theirs])
    listing = writes(finishes, "list_surfaces", (surfaces, 0))
    writes(finishes, "others", [])
    writes(addin.automatic, "colours_of", (True, True))

    def read(cloud, patches, folder, progress):
        in_patches(patches, surfaces, ["brick"], pathlib.Path(folder))
        return [[1, 0, 0, 100], [0, 1, 0, 0], [0, 0, 1, 0]]

    writes(addin.automatic, "read_patches", read)
    paint = writes(finishes, "paint_all", ["Painted 1 face with 1 material."])
    everything = addin.db.ViewPlan()
    addin.patch.setattr(addin.automatic.reader, "region_of", lambda view, cloud: (0, 0, None, False))
    outcome = one_step(addin, "finishes", everything)
    assert outcome.status == "Made", outcome.lines
    assert listing.call_args.args[1] == [ours]
    assert paint.call_args.args[2]["finishes"][0]["kind"] == "Brick"
    # The button finds the list again, to correct it.
    assert json.load(open(os.path.join(paint.call_args.args[1], "finishes.json")))["document"] == "House"


@pytest.mark.parametrize("doubtful", [False, True])
def test_doubtful_walls_and_openings(addin, doubtful):
    """The building, and the families for openings that the close look does not confirm."""
    def full(x, confidence):
        door = {"kind": "door", "position": 2.0, "width": 0.82, "height": 2.04, "sill": 0.0, "confidence": 0.8}
        return {"start": [x, 0.0], "end": [x, 5.0], "middle": None, "thickness": 0.11, "base": 0.0, "height": 2.4,
                "confidence": confidence, "openings": [door], "under_roof": []}

    result = {"storeys": [{"elevation": 0.0, "walls": [full(0.0, 0.9), full(4.0, 0.3)], "columns": [], "ceilings": [], "floors": []}],
              "roofs": [], "levels_given": True}
    automatic, writes = addin.automatic, addin.writes
    build = writes(automatic.build, "build", ["Created 1 walls."])
    writes(automatic.schedule, "find_places", lambda doc, listed: [(i, {}, [], 0) for i in listed["items"] if i["use"]])
    writes(automatic.schedule, "make_families", {})
    place = writes(automatic.schedule, "place_all", {"door": 1, "window": 0, "opening": 0})
    folder = addin.jobs.new_job()
    # Too few points to confirm anything.
    view = scanned(addin, np.random.default_rng(0).random((400, 3)) * [4, 5, 2.4])
    conversion = automatic.Conversion(addin.model, addin.app, None, view, reuse=(folder, result), doubtful=doubtful)
    _, (building, openings) = automatic.run(conversion, ["building", "inserts"], None)
    assert len(build.call_args.args[1]["storeys"][0]["walls"]) == 1 + doubtful
    words = "1 wall, 0 columns, and 0 doors or windows in the other walls"
    assert any(words in line for line in (building.checks if doubtful else building.lines))
    assert len(place.call_args.args[2]) == 2 * doubtful, openings.lines
    saved = json.load(open(os.path.join(folder, "checklist.json")))
    assert [item["use"] for item in saved["items"]] == ([True, True] if doubtful else [False])


def test_unclear_faces_are_painted_if_wanted_but_not_over_other_paint(addin):
    model, db, writes, finishes = addin.model, addin.db, addin.writes, addin.automatic.finishes
    surfaces = [{"id": k, "painted": paint} for k, paint in (("a/0", None), ("b/0", "Blue"), ("c/0", None))]
    faces = [{"id": s["id"], "label": s["id"], "finish": "f1", "use": s["id"] == "c/0"} for s in surfaces]
    writes(finishes, "paintable", [])
    writes(finishes, "list_surfaces", (surfaces, 0))
    writes(finishes, "others", [])
    writes(addin.automatic, "colours_of", (True, True))
    writes(addin.automatic, "make_patches", lambda s, spacing, windows=None, contains=None: [{"surface": k} for k in range(3)])
    writes(addin.automatic, "read_patches", [])

    def engine(folder, module):
        addin.jobs.write_json(os.path.join(folder, "looked.json"), {"windows": []})
        addin.jobs.write_json(os.path.join(folder, "finish-list.json"), {"finishes": [{"id": "f1"}], "faces": faces})

    addin.patch.setattr(addin.jobs, "run_engine", engine)
    paint = writes(finishes, "paint_all", ["Painted 2 faces with 1 material."])
    outcome = one_step(addin, "finishes", scanned(addin, np.zeros((5, 3))), doubtful=True)
    assert [f["use"] for f in paint.call_args.args[2]["faces"]] == [True, False, True], outcome.lines
    assert "Painted although unclear: a/0." in outcome.checks


def test_going_on_from_a_plan_that_was_corrected(addin):
    result = {"storeys": [{"elevation": 0, "walls": [wall(0.2, 0.1)], "columns": [], "ceilings": [], "floors": []}],
              "roofs": [], "levels_given": True, "edited": True}
    build = addin.writes(addin.automatic.build, "build", ["Created 1 walls."])
    outcome = one_step(addin, "building", scanned(addin, np.zeros((5, 3))), (str(addin.jobs.HOME), result))
    assert outcome.status == "Made" and not addin.calls
    assert len(build.call_args.args[1]["storeys"][0]["walls"][0]["openings"]) == 1
    assert build.call_args.args[5] is False  # the levels of the model


def test_a_failed_detection_is_not_repeated(addin):
    view = scanned(addin, np.zeros((5, 3)))
    addin.patch.setattr(addin.automatic.reader, "extract", mock.Mock(side_effect=ValueError("No points.")))
    conversion = addin.automatic.Conversion(addin.model, addin.app, None, view)
    _, outcomes = addin.automatic.run(conversion, ["building", "inserts", "joinery"], None)
    assert [o.status for o in outcomes] == ["Failed"] * 3
    assert addin.automatic.reader.extract.call_count == 1
    assert outcomes[1].lines == ["Detect did not work, and this step needs it. No points."]


def test_cancelling_while_the_scan_is_read(addin):
    view = scanned(addin, house())
    Bar.cancel_at = "Reading the scan"
    conversion = addin.automatic.Conversion(addin.model, addin.app, None, view)
    page, outcomes = addin.automatic.run(conversion, ["building", "ground"], lambda outcome: False)
    assert [o.status for o in outcomes] == ["Skipped", "Not run"] and os.path.isfile(page)


def test_errors_in_the_building_are_resolved_and_others_left_alone(addin):
    quiet = addin.automatic.Quiet(addin.app)

    def errors(name, resolvable):
        failure = mock.Mock(**{"GetSeverity.return_value": "FailureSeverity.Error", "HasResolutions.return_value": resolvable,
                               "GetDescriptionText.return_value": "Can't keep elements joined."})
        accessor = mock.Mock(**{"GetTransactionName.return_value": name, "GetFailureMessages.return_value": [failure]})
        args = mock.Mock(**{"GetFailuresAccessor.return_value": accessor})
        quiet._handle(None, args)
        assert accessor.DeleteAllWarnings.called
        return [c.args[0] for c in args.SetProcessingResult.call_args_list], accessor.ResolveFailure.called

    assert errors("Create stair", True) == ([], False)
    assert errors("Create from point cloud", True) == (["FailureProcessingResult.ProceedWithCommit"], True)
    assert quiet.messages == ["Can't keep elements joined."]
    for _ in range(5):
        last = errors("Create from point cloud", True)
    assert last == (["FailureProcessingResult.ProceedWithRollBack"], False)  # no endless loop

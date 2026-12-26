"""All doors and windows of a building: close look, grouping, the page, and which wall they go into."""
import copy
import json
import threading

import numpy as np
import pytest

import door_scene
import window_scene
from pc2rvt import checklist, closeup, markup
from pc2rvt_addin import schedule_plan as plan
from synthetic import rotate
from test_markup_and_examples import ask

TURN, SHIFT = 30, (400, 200, 12)
WALL = door_scene.WALL


def opening(kind, position, width, height, sill=0.0):
    return {"kind": kind, "position": position, "width": width, "sill": sill, "height": height, "confidence": 0.9}


def turned(x, y):
    return rotate(np.array([[x, y, 0.0]]), TURN, SHIFT)[0, :2].tolist()


def wall(start, end, thickness, openings):
    return {
        "start": turned(*start), "end": turned(*end), "middle": None, "thickness": thickness, "base": 12.0,
        "height": 2.7, "confidence": 0.9, "openings": openings,
    }


@pytest.fixture(scope="module")
def house():
    """(result as Detect gives it, points): three doors in one wall, and a window in another that runs the other way."""
    parts = []
    doors = [(1.0, dict(angle=80, hinge=-1)), (4.0, dict(angle=75, hinge=1)), (7.0, dict(has_leaf=False, width=1.6))]
    for x, kind in doors:
        points = door_scene.Door(**kind).scan([door_scene.FRONT, door_scene.BACK], step=0.16)
        parts.append(points + (x, 0, 0))
    window = window_scene.Window(**window_scene.SLIDING).scan([window_scene.INSIDE], margin=0.5, low=-0.1)
    parts.append(window + (2.0, 6.0, 0))
    result = {"storeys": [{
        "elevation": 12.0, "floors": [[[turned(*p) for p in ((0, 0), (10, 0), (10, 6.1), (0, 6.1))]]],
        "walls": [
            # As rough as Detect is.
            wall((0, WALL / 2), (10, WALL / 2), WALL, [
                opening("door", 1.44, 0.85, 2.0), opening("door", 4.38, 0.78, 2.05), opening("door", 7.8, 1.62, 2.04)]),
            wall((10, 6.1), (0, 6.1), 0.2, [opening("window", 10 - 2.9, 1.85, 1.0, 0.92), opening("window", 2.0, 0.6, 0.6, 1.0)]),
        ],
    }]}
    return result, rotate(np.vstack(parts), TURN, SHIFT)


@pytest.fixture(scope="module")
def job(house, tmp_path_factory):
    """A job folder after the close look, with the items and what was measured."""
    result, points = house
    folder = tmp_path_factory.mktemp("job")
    items = plan.items_of(result)
    for item in items:
        place = folder / "closeups" / item["id"]
        place.mkdir(parents=True)
        local = closeup.frame_of(item).local(points, item["base"])
        low, high = plan.reading_box(item)
        (points[((local > low) & (local < high)).all(axis=1)] - SHIFT).astype("<f4").tofile(place / "points.f32")
        shift = np.column_stack([np.eye(3), SHIFT])
        (place / "job.json").write_text(json.dumps({"transform": shift.tolist()}))
    (folder / "closeups.json").write_text(json.dumps({"items": items}))
    closeup.run(str(folder), [item["id"] for item in items])
    looks = {i["id"]: json.loads((folder / "closeups" / (i["id"] + ".json")).read_text()) for i in items}
    listed = plan.make_checklist(result, items, looks)
    (folder / "checklist.json").write_text(json.dumps(listed))
    return folder, items, looks, listed


def by_name(listed, name):
    return next(item for item in listed["items"] if item["name"] == name)


def test_every_opening_is_measured_closely(job):
    _, items, looks, listed = job
    assert sorted(i["name"] for i in items) == ["Door 1", "Door 2", "Door 3", "Window 1", "Window 2"]
    for name, x, width, hinge in (("Door 1", 1.41, 0.82, -1), ("Door 2", 4.41, 0.82, 1)):
        item = by_name(listed, name)
        assert item["size"] == pytest.approx([width, 2.04], abs=0.012)
        assert plan.centre_of(item) == pytest.approx(turned(x, WALL / 2), abs=0.012)
        assert item["hinge"] == hinge and item["opens"] == 1 and item["use"]
    window = by_name(listed, "Window 2")
    assert window["size"] == pytest.approx([1.81, 1.03], abs=0.01) and window["low"] == pytest.approx(0.9, abs=0.01)
    # This wall runs the other way, so its left side is where the floor is.
    assert window["outside"] == -1


def test_matching_doors_share_a_type_and_the_rest_waits(job):
    listed = job[3]
    names = {kind["id"]: kind["name"] for kind in listed["types"]}
    of = {item["name"]: names.get(item["type"]) for item in listed["items"]}
    assert of["Door 1"] == of["Door 2"] == "Existing Door 820 x 2040 mm"
    assert of["Door 3"] is None  # a wide passage is a plain opening
    assert of["Window 2"] == "Existing Window Sliding 1810 x 1030 mm"
    missed = by_name(listed, "Window 1")
    assert not missed["use"] and missed["check"] and of["Window 1"] == "Existing Window 600 x 600 mm"


def test_doors_of_other_sizes_get_other_types():
    def door(width, **changes):
        look = {"design": {
            "width": width, "height": 2.04, "leaves": 1, "leaf": "closed", "open_angle": 90, "glass": None,
            "measured": {"swing": True, "hinge": True}, "fit": 1}, "measured": True, "ends": [0, 1], "faces": [0, 0.1], "reason": None}
        look["design"].update(changes)
        return look

    glass = {"left": 0.12, "right": 0.12, "sill": 0.3, "head": 1.9}
    looks = [door(0.823), door(0.818), door(0.722), door(0.822, glass=glass), door(0.841)]
    row = [opening("door", k * 2 + 1, 0.8, 2.0) for k in range(5)]
    result = {"storeys": [{"elevation": 0, "floors": [], "walls": [
        {"start": [0, 0], "end": [12, 0], "middle": None, "thickness": 0.1, "base": 0, "height": 2.7, "confidence": 1, "openings": row}]}]}
    items = plan.items_of(result)
    listed = plan.make_checklist(result, items, {i["id"]: look for i, look in zip(items, looks)})
    kinds = [[t["name"] for t in listed["types"] if t["id"] == i["type"]][0] for i in listed["items"]]
    assert kinds == ["Existing Door 820 x 2040 mm"] * 2 + [
        "Existing Door 720 x 2040 mm", "Existing Door Glazed 820 x 2040 mm", "Existing Door 840 x 2040 mm"]


def test_design_is_turned_to_the_hand_and_side_of_the_list(job):
    _, _, looks, listed = job
    listed = copy.deepcopy(listed)
    door, window = listed["types"][0], next(t for t in listed["types"] if "Sliding" in t["name"])
    assert plan.design_of(door, listed, looks)[0]["hinge"] == "left"
    before = plan.design_of(window, listed, looks)[0]
    by_name(listed, "Window 2")["outside"] = 1
    after = plan.design_of(window, listed, looks)[0]
    assert after["seen_from"] != before["seen_from"]
    window["sizes"][0]["value"] = 2.4
    design, note = plan.design_of(window, listed, looks)
    assert len(design["panes"]) == 1 and "plain design" in note


def test_one_opening_found_in_two_walls_is_built_once():
    walls = [
        {"start": [0, y], "end": [5, y], "middle": None, "thickness": 0.1, "base": 0, "height": 2.7, "confidence": 1,
         "openings": [opening("door", 2.0, 0.8, 2.0)]}
        for y in (0, 0.15)
    ]
    first, second = plan.items_of({"storeys": [{"elevation": 0, "floors": [], "walls": walls}]})
    assert first["twin"] is None and second["twin"] == "Door 1"


def test_wall_of_an_item():
    item = {"at": [2.0, 0.0], "along": [1.0, 0.0], "ends": [-0.4, 0.4], "faces": [-0.05, 0.05], "base": 0.0, "low": 0.0}
    straight = {"start": [0, 0.04], "end": [5, 0.04], "middle": None, "thickness": 0.1, "base": 0, "top": 2.7}
    across = dict(straight, start=[2, -2], end=[2, 2])
    above = dict(straight, base=2.9, top=5.6)
    bent = dict(straight, start=[0, 0.4], end=[4, 0.4], middle=[2, 0.0])
    assert plan.wall_for(item, 2.0, [across, above]) is None
    assert plan.wall_for(item, 2.0, [across, above, straight]) is straight
    assert plan.wall_for(item, 2.0, [straight, bent]) is bent
    door = {"position": 2.3, "width": 0.8, "sill": 0.0, "height": 2.0}
    assert plan.overlaps(straight, item, (0.8, 2.0), door) and plan.overlaps(bent, item, (0.8, 2.0), door)
    assert not plan.overlaps(straight, item, (0.8, 2.0), dict(door, position=3.0))


@pytest.fixture
def page(job):
    folder = job[0]
    opened, ready = [], threading.Event()

    def open_page(address):
        opened.append(address)
        ready.set()

    server = threading.Thread(target=markup.serve, args=(str(folder), open_page, 1.0, checklist.Server))
    server.start()
    assert ready.wait(10)
    yield folder, opened[0]
    server.join(10)
    assert not server.is_alive()
    (folder / "checked.json").unlink(missing_ok=True)


def test_page_saves_the_checked_list(page):
    folder, address = page
    listed = ask(address, "/data")
    listed["items"][0]["use"] = False
    ask(address, "/save", listed)
    assert json.loads((folder / "checked.json").read_text()) == listed == ask(address, "/data")
    assert ask(address, "/original")["items"][0]["use"]
    views = ask(address, "/views", {"id": listed["items"][0]["id"]})
    assert views["plan"]["image"].startswith("data:image/png") and "<svg" in views["elevation"]


def test_damaged_lists_are_refused(job):
    good = job[3]
    checklist.check(good, good)
    for spoil in (
        lambda c: c["items"].pop(),
        lambda c: c["items"][0].update(type="t99"),
        lambda c: c["items"][0].update(hinge=0),
        lambda c: c["types"][0].update(name=" "),
        lambda c: c["types"][0].update(name=c["types"][1]["name"].upper()),
        lambda c: c["types"][0]["sizes"][0].update(value=0),
        lambda c: c["types"][0]["sizes"][0].update(value=None),
        lambda c: c["items"][0].update(type=next(t["id"] for t in c["types"] if t["kind"] == "window")),
    ):
        bad = copy.deepcopy(good)
        spoil(bad)
        with pytest.raises(ValueError):
            checklist.check(bad, good)

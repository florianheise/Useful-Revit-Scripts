import copy
import json

import numpy as np
import pytest

from joinery_scene import Scene
from pc2rvt.detect import detect
from pc2rvt.geometry import thin
from pc2rvt.job import save_scan
from pc2rvt.joinery import add_joinery, clean, corners_of, run
from pc2rvt.joinery_item import measure_items
from synthetic import rotate

DENSE = 40000


def cut(points, low, high):
    return points[((points >= low) & (points <= high)).all(axis=1)]


def sizes(item):
    return [item[key] for key in ("width", "depth", "bottom", "top")]


def kitchen(density):
    return Scene(density).bench(1.0, 3.4).box(1.0, 2.6, 0, 0.35, 1.5, 2.2).box(3.4, 4.0, 0, 0.6, 0, 2.2)


def test_kitchen_run_in_a_section_box():
    points = rotate(cut(kitchen(DENSE).points(), (0.6, -0.1, -0.1), (4.4, 1.1, 2.6)), 27, (100, 50, 3))
    units, floor, notes = measure_items(points)
    assert floor == pytest.approx(3.0, abs=0.005) and not notes
    found = {unit["kind"]: unit for unit in units}
    assert len(units) == 3
    assert sizes(found["base"]) == pytest.approx([2.4, 0.6, 0, 0.9], abs=0.01)
    assert sizes(found["overhead"]) == pytest.approx([1.6, 0.35, 1.5, 2.2], abs=0.01)
    assert sizes(found["tall"]) == pytest.approx([0.6, 0.6, 0, 2.2], abs=0.01)
    assert found["base"]["benchtop"] == pytest.approx({"thickness": 0.04, "overhang": 0.02}, abs=0.006)
    assert found["base"]["kick"] == pytest.approx({"height": 0.12, "setback": 0.06}, abs=0.006)
    turned = rotate(np.array([[1.0, 0, 0], [3.4, 0, 0]]), 27, (100, 50, 3))[:, :2]
    ends = np.array([found["base"]["start"], found["base"]["end"]])
    assert np.abs(ends - turned).max() < 0.015


def test_shelves_in_a_section_box():
    scene = Scene(DENSE).shelves(2, 3, 0.3, (0.1, 0.5, 0.9, 1.3), 1.7)
    units, _, _ = measure_items(cut(scene.points(), (1.8, -0.1, -0.1), (3.2, 0.7, 2.1)))
    assert [unit["kind"] for unit in units] == ["shelves"]
    assert sizes(units[0]) == pytest.approx([1.0, 0.3, 0, 1.7], abs=0.012)
    assert units[0]["shelves"] == pytest.approx([0.1, 0.5, 0.9, 1.3], abs=0.02)


def test_island_with_an_overhang():
    scene = Scene(DENSE).box(1.5, 3.3, 1.6, 2.5, 0.1, 0.86).box(1.55, 3.25, 1.65, 2.45, 0, 0.1).box(1.48, 3.32, 1.3, 2.52, 0.86, 0.9)
    units, _, _ = measure_items(cut(scene.points(), (1.2, 1.0, -0.1), (3.6, 2.9, 1.3)))
    assert [unit["kind"] for unit in units] == ["island"]
    assert sizes(units[0]) == pytest.approx([1.84, 1.22, 0, 0.9], abs=0.012)
    assert units[0]["out"][1] == pytest.approx(1.0, abs=0.01) and units[0]["back_overhang"] >= 0.0


def test_robe_between_two_walls():
    robe = Scene(DENSE).box(0, 5, 0, 0.62, 0, 2.5)
    units, _, notes = measure_items(cut(robe.points(), (0.3, 0.3, -0.1), (4.7, 1.5, 2.6)))
    assert [unit["kind"] for unit in units] == ["tall"]
    assert units[0]["depth"] == pytest.approx(0.6, abs=0.01) and any("assumed" in note for note in notes)


def test_an_empty_room_has_no_joinery():
    with pytest.raises(ValueError):
        measure_items(cut(Scene(DENSE).table(2, 3.2, 1.2, 2.0, 0.74).points(), (1.5, 0.9, -0.1), (3.6, 2.3, 1.2)))


@pytest.fixture(scope="module")
def room():
    scene = kitchen(4000).table(1.8, 3.2, 1.9, 2.7, 0.74).box(4.1, 5, 1.5, 3.5, 0, 0.45).box(4.8, 5, 1.5, 3.5, 0.45, 0.85)
    points = thin(rotate(scene.points(), 20, (10, 20, 1)), 0.025)
    return points, detect(points)


def test_building(room):
    points, result = copy.deepcopy(room)
    add_joinery(points, result, log=lambda text: None)
    units = result["storeys"][0]["joinery"]
    # Not the table, nor the sofa.
    assert sorted(unit["kind"] for unit in units) == ["base", "overhead", "tall"]
    base = next(unit for unit in units if unit["kind"] == "base")
    assert sizes(base) == pytest.approx([2.4, 0.6, 0, 0.9], abs=0.025)
    assert len(result["storeys"][0]["walls"]) == 4


def test_cupboards_do_not_stay_walls_doors_or_windows(room):
    points, result = copy.deepcopy(room)
    storey = result["storeys"][0]
    add_joinery(points, result, log=lambda text: None)
    tall, base = [next(u for u in storey["joinery"] if u["kind"] == kind) for kind in ("tall", "base")]
    a, b, out = (np.array(tall[key]) for key in ("start", "end", "out"))
    front = {
        **storey["walls"][0], "start": (a + out * 0.55).tolist(), "end": (b + out * 0.55).tolist(), "thickness": 0.1,
        "thickness_measured": False, "openings": [], "middle": None,
    }
    behind = min(storey["walls"], key=lambda w: np.abs((np.array([w["start"], w["end"]]) - base["start"]) @ base["out"]).max())
    along = (np.array(behind["end"]) - behind["start"]) / np.linalg.norm(np.subtract(behind["end"], behind["start"]))
    at = float((np.array([base["start"], base["end"]]).mean(axis=0) - behind["start"]) @ along)
    cupboard = {"kind": "window", "position": at, "width": 0.9, "sill": 0.2, "height": 0.6, "confidence": 0.8}
    window = {"kind": "window", "position": at, "width": 0.9, "sill": 1.0, "height": 0.45, "confidence": 0.8}
    behind["openings"] = [cupboard, window]
    count = len(storey["walls"])
    storey["walls"].append(front)
    assert clean(points, storey, storey["joinery"]) == {"walls": 1, "openings": 1}
    assert len(storey["walls"]) == count and behind["openings"] == [window]


def test_job_folder(room, tmp_path):
    points, result = copy.deepcopy(room)
    save_scan(str(tmp_path / "scan.npz"), points)
    (tmp_path / "result.json").write_text(json.dumps(result))
    run(str(tmp_path), log=lambda text: None)
    units = json.loads((tmp_path / "joinery.json").read_text())["units"]
    assert [unit["number"] for unit in units] == [1, 2, 3] and all(unit["sure"] for unit in units)
    page = (tmp_path / "joinery.html").read_text()
    assert "Wall unit" in page and "<polygon" in page
    assert corners_of(units[0]).shape == (4, 2)

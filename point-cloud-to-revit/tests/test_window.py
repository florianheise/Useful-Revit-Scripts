import json

import numpy as np
import pytest

import window_scene as scene
from pc2rvt.window import measure_window, run
from synthetic import rectangle, rotate


def check(window, size, panes, reach=0.008):
    assert window["width"] == pytest.approx(size["width"], abs=reach)
    assert window["height"] == pytest.approx(size["height"], abs=reach)
    assert len(window["panes"]) == len(panes)
    for x0, x1, z0, z1, front in panes:
        found = min(window["panes"], key=lambda p: abs(p["low"][0] - x0) + abs(p["low"][1] - z0))
        assert found["low"] + found["high"] == pytest.approx([x0, z0, x1, z1], abs=reach)
        assert found["front"] == pytest.approx(front, abs=0.006)


@pytest.mark.parametrize("size, glass", [(scene.SLIDING, 0.3), (scene.THREE, 0.0), (scene.ONE, 0.8)])
def test_window_seen_from_inside(size, glass):
    points = scene.Window(glass=glass, **size).scan([scene.INSIDE])
    window = measure_window(rotate(points, 33, (5, 7, 20)))
    check(window, size, size["panes"])
    assert window["kind"] == ("sliding" if size is scene.SLIDING else "fixed")
    assert not window["measured"]["wall_thickness"] and not window["measured"]["inside"]
    assert window["sill"] is None  # the box ends above the floor
    assert window["place"]["bottom"] == pytest.approx(20.9, abs=0.008)


def test_architrave_sill_and_inside():
    points = scene.Window(trim=(0.066, 0.018), **scene.AWNING).scan([scene.INSIDE], margin=0.8, low=-0.1)
    window = measure_window(rotate(points, 120))
    check(window, scene.AWNING, scene.AWNING["panes"])
    assert window["sill"] == pytest.approx(0.9, abs=0.008)
    assert window["seen_from"] == "inside" and window["measured"]["inside"]
    assert window["trim_inside"]["width"] == pytest.approx(0.066, abs=0.012)
    assert window["trim_inside"]["projection"] == pytest.approx(0.018, abs=0.004)
    assert window["trim_inside"]["bottom"] and window["trim_outside"] is None


def test_both_sides_of_the_wall():
    points = scene.Window(trim=(0.066, 0.018), **scene.SLIDING).scan([scene.INSIDE, scene.OUTSIDE], margin=0.8, low=-0.1)
    window = measure_window(rotate(points, 200))
    check(window, scene.SLIDING, scene.SLIDING["panes"])
    assert window["wall_thickness"] == pytest.approx(0.2, abs=0.004) and window["measured"]["wall_thickness"]
    assert window["trim_inside"] and not window["trim_outside"]


def test_coarse_scan():
    points = scene.Window(**scene.SLIDING).scan([scene.INSIDE], step=0.25)
    check(measure_window(points), scene.SLIDING, scene.SLIDING["panes"], reach=0.018)


def test_wall_without_a_window():
    rng = np.random.default_rng(1)
    wall = rectangle(rng, (0, 0, 0), (2, 0, 0), (0, 0, 2.4), 20000)
    floor = rectangle(rng, (0, 0, 0), (2, 0, 0), (0, 1, 0), 20000)
    with pytest.raises(ValueError):
        measure_window(np.vstack([wall, floor]) + rng.normal(0, 0.002, (len(wall) + len(floor), 3)))


def test_job_folder(tmp_path):
    points = scene.Window(**scene.ONE).scan([scene.INSIDE])
    points.astype("<f4").tofile(tmp_path / "points.f32")
    (tmp_path / "job.json").write_text(json.dumps({"kind": "window", "transform": np.eye(4)[:3].tolist()}))
    run(str(tmp_path), lambda text: None)
    assert json.loads((tmp_path / "window.json").read_text())["width"] == pytest.approx(0.61, abs=0.01)
    assert "Check the window" in (tmp_path / "window.html").read_text()

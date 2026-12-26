import json

import numpy as np
import pytest

import synthetic as syn
from door_scene import BACK, FRONT, Door
from pc2rvt.door import measure_door, run

FACING = (1.4, 2.2, 1.5)  # sees past a leaf that is hinged at the start of the wall


def measured(door, scanners, turn=33.0, **scan):
    return measure_door(syn.rotate(door.scan(scanners, **scan), turn, (300, -40, 12)))


@pytest.mark.parametrize(
    "made, scanners, state, hinge",
    [
        (dict(), (FRONT, BACK), "closed", "right"),
        (dict(hinge=1, width=0.92, height=2.34), (FRONT, BACK), "closed", "left"),
        (dict(trim=None), (BACK,), "closed", "right"),
        (dict(angle=90), (FACING, BACK), "open", "right"),
        (dict(angle=60), (FACING, BACK), "open", "right"),
        (dict(angle=80), (BACK,), "open", "right"),
        (dict(angle=90, hinge=1), (FRONT, BACK), "open", "left"),
    ],
)
def test_size_and_hinges(made, scanners, state, hinge):
    door = Door(**made)
    found = measured(door, scanners)
    assert found["width"] == pytest.approx(door.width, abs=0.010)
    assert found["height"] == pytest.approx(door.height, abs=0.010)
    assert (found["leaf"], found["hinge"], found["leaves"]) == (state, hinge, 1)
    assert found["measured"]["hinge"] and found["measured"]["swing"]
    if state == "open":
        assert found["open_angle"] == pytest.approx(made["angle"], abs=2)


def test_everything_that_both_sides_show():
    found = measured(Door(), (FRONT, BACK))
    assert found["wall_thickness"] == pytest.approx(0.11, abs=0.004)
    assert found["leaf_thickness"] == pytest.approx(0.035, abs=0.003)
    assert found["inset"] == pytest.approx(0.0, abs=0.003)
    for trim in (found["trim_pull"], found["trim_push"]):
        assert trim["width"] == pytest.approx(0.066, abs=0.015)
        assert trim["projection"] == pytest.approx(0.018, abs=0.003)
    assert found["glass"] is None and found["notes"] == []


def test_leaf_that_hides_the_wall_next_to_it():
    found = measured(Door(angle=80, hinge=1), ((-0.3, 2.6, 1.5),))
    assert found["leaf"] == "open" and found["hinge"] == "left"
    assert found["width"] == pytest.approx(0.82, abs=0.035)
    assert any("hides" in note for note in found["notes"])


@pytest.mark.parametrize("angle, hinge", [(80, -1), (75, 1)])
def test_open_leaf_is_not_taken_for_the_frame(angle, hinge):
    found = measured(Door(angle=angle, hinge=hinge), (FRONT, BACK))
    assert found["leaf"] == "open" and found["width"] == pytest.approx(0.82, abs=0.010)


def test_glass_and_double_doors():
    glass = measured(Door(glass=(0.12, 0.9, 1.9)), (FRONT, BACK))["glass"]
    assert [glass[k] for k in ("left", "right", "sill", "head")] == pytest.approx([0.12, 0.12, 0.9, 1.9], abs=0.03)
    double = measured(Door(width=1.64, leaves=2), (FRONT, BACK))
    assert double["leaves"] == 2 and double["width"] == pytest.approx(1.64, abs=0.01)


def test_opening_without_a_leaf_says_what_is_assumed():
    found = measured(Door(has_leaf=False), (FRONT, BACK))
    assert found["leaf"] == "missing" and not found["measured"]["hinge"]
    assert found["width"] == pytest.approx(0.82, abs=0.01)


def test_wide_gaps_between_the_points():
    found = measured(Door(angle=90), (FACING, BACK), step=0.3, noise=0.004)
    assert (found["width"], found["height"]) == pytest.approx((0.82, 2.04), abs=0.015)


def test_a_plain_wall_is_not_a_door():
    rng = np.random.default_rng(1)
    wall = np.vstack([
        syn.rectangle(rng, (0, y, 0), (1.6, 0, 0), (0, 0, 2.4), 20000) for y in (0, 0.11)
    ] + [syn.rectangle(rng, (0, -1, 0), (1.6, 0, 0), (0, 1, 0), 20000)])
    with pytest.raises(ValueError):
        measure_door(wall + rng.normal(0, 0.002, wall.shape))


def test_run_writes_the_measurements_and_the_page(tmp_path):
    points = Door().scan((FRONT, BACK)).astype("<f4")
    points.tofile(tmp_path / "points.f32")
    transform = [[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 3]]
    (tmp_path / "job.json").write_text(json.dumps({"kind": "door", "transform": transform}))
    run(str(tmp_path), log=lambda text: None)
    door = json.loads((tmp_path / "door.json").read_text())
    assert door["width"] == pytest.approx(0.82, abs=0.01) and door["floor"] == pytest.approx(3, abs=0.01)
    assert (tmp_path / "door.html").read_text().count("<svg") == 3

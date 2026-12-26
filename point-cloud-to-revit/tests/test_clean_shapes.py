"""Roofs and floors must come out the way they are built, also where the scan has gaps."""

import numpy as np
import pytest

import synthetic as syn
from pc2rvt.detect import detect
from pc2rvt.geometry import inside, polygon_area
from pc2rvt.skeleton import slopes
from pc2rvt.tidy import tidy_floors
from test_roofs_and_levels import has_corners, outside_scan


def test_hip_roof_of_which_half_was_scanned():
    def roof(rng):
        points = syn.hip_roof(rng, 2.8)
        # From the street in the south west, with a ragged edge.
        limit = 3.2 + 0.5 * np.sin(5 * points[:, 0])
        return points[(points[:, 1] < limit) & (points[:, 0] < 10)]

    roofs = detect(outside_scan(roof))["roofs"]
    assert sorted(len(r["outline"]) for r in roofs) == [3, 3, 4, 4]
    south, north, west, east = [
        next(r for r in roofs if np.dot(r["downhill"], d) > 0.99) for d in ((0, -1), (0, 1), (-1, 0), (1, 0))
    ]
    assert has_corners(south, [(-0.5, -0.5, 2.8), (12.5, -0.5, 2.8), (8, 4, 5.05), (4, 4, 5.05)], 0.12)
    assert has_corners(north, [(-0.5, 8.5, 2.8), (12.5, 8.5, 2.8), (8, 4, 5.05), (4, 4, 5.05)], 0.12)
    assert south["seen"] > 0.5 and west["seen"] > 0.3
    assert north["seen"] < 0.1 and east["seen"] < 0.1


def test_gable_roof_scanned_from_one_side():
    def roof(rng):
        points = syn.gable_roof(rng, 2.8)
        return points[points[:, 1] < 4 - 0.3 * np.abs(np.sin(3 * points[:, 0]))]

    roofs = detect(outside_scan(roof))["roofs"]
    assert len(roofs) == 2
    north = max(roofs, key=lambda r: r["downhill"][1])
    assert has_corners(north, [(-0.5, 8.5, 2.8), (12.5, 8.5, 2.8), (12.5, 4, 5.05), (-0.5, 4, 5.05)], 0.12)


def test_slopes_of_an_l_shaped_house():
    outline = np.array([(0, 0), (12, 0), (12, 6), (5, 6), (5, 12), (0, 12)], float)
    faces = slopes(outline, [True] * 6)
    assert sum(polygon_area(f) for f in faces) == pytest.approx(polygon_area(outline))
    for k, face in enumerate(faces):
        a, b = outline[k], outline[(k + 1) % 6]
        out = np.array([b[1] - a[1], a[0] - b[0]]) / np.hypot(*(b - a))
        # Every place belongs to the side whose slope is reached first from the eaves.
        depth = (a - face) @ out
        assert depth.min() > -1e-6 and depth.max() <= 3 + 1e-6
    # The gable of the short wing stands still and its neighbours run up to it.
    faces = slopes(outline, [True, True, True, True, False, True])
    assert faces[4] is None
    assert any(np.allclose(p, (2.5, 12)) for p in faces[3])


def test_slopes_fill_any_plan():
    rng = np.random.default_rng(3)
    done = 0
    for _ in range(60):
        # Rows of rooms of different depth, with straight or skewed ends.
        x = np.cumsum(rng.uniform(3, 6, 4)) - 3
        south, north = rng.uniform(0, 2, 3), rng.uniform(6, 9, 3)
        bottom = [(x[k + j], south[k]) for k in range(3) for j in (0, 1)]
        top = [(x[k + j], north[k]) for k in (2, 1, 0) for j in (1, 0)]
        faces = slopes(np.array(bottom + top), [True] * 12)
        done += faces is not None
    assert done >= 57


def test_ragged_floors_become_straight_and_keep_a_common_edge():
    y = np.arange(0, 8.01, 0.25)
    ragged = np.column_stack([5 + 0.12 * np.sin(4 * y), y])
    west = np.vstack([[(0, 0)], ragged, [(0, 8)]])
    # The second floor has a cupboard that was not seen and a bump by a wall.
    east = np.vstack(
        [[(5, 0), (8, 0), (8, 0.7), (8.6, 0.7), (8.6, 0), (12, 0), (12, 5), (12.2, 5), (12.2, 5.3), (12, 5.3), (12, 8)],
         ragged[::-1]]
    )
    (first,), (second,) = tidy_floors([[[west]], [[east]]], [[0, 1]], 0.0, 1.5)
    assert len(first[0]) == 4 and len(second[0]) == 4
    assert polygon_area(first[0]) + polygon_area(second[0]) == pytest.approx(96, abs=0.3)
    xy = np.random.default_rng(0).uniform((0.1, 0.1), (11.9, 7.9), (2000, 2))
    assert (inside(first[0], xy) ^ inside(second[0], xy)).all()


def test_tidy_floors_keeps_a_stair_void_and_a_wing():
    outer = np.array([(0, 0), (12, 0), (12, 5), (7, 5), (7, 9), (0, 9)], float)
    hole = np.array([(2, 2), (2, 4), (4, 4), (4, 2)], float)
    ((loops,),) = tidy_floors([[[outer, hole]]], [[0]], 0.0, 1.5)
    assert [len(loop) for loop in loops] == [6, 4]
    assert polygon_area(loops[0]) == pytest.approx(polygon_area(outer), abs=0.05)
    assert polygon_area(loops[1]) == pytest.approx(-4, abs=0.05)


def test_ceilings_are_level_and_run_from_wall_to_wall():
    points = syn.furnished_house(1)
    top = points[:, 2] > syn.HEIGHT - 0.02
    # The south east room was built 15 mm lower, and its ceiling was seen with a ragged gap by the wall.
    south_east = (points[:, 0] > 5.06) & (points[:, 1] < 3.44)
    points[top & south_east, 2] -= 0.015
    gap = 11.2 + 0.25 * np.sin(6 * points[:, 1])
    points = points[~(top & south_east & (points[:, 0] > gap))]
    ceilings = detect(points)["storeys"][0]["ceilings"]
    assert len(ceilings) == 3
    assert len({c["elevation"] for c in ceilings}) == 1
    assert all(len(c["outline"]) == 1 and len(c["outline"][0]) == 4 for c in ceilings)
    corner = max((np.array(c["outline"][0]) for c in ceilings), key=lambda o: o[:, 0].max() - 0.1 * o[:, 1].max())
    assert corner[:, 0].max() == pytest.approx(12 - syn.EXTERNAL / 2, abs=0.03)

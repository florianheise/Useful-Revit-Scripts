import json

import numpy as np
import pytest

import synthetic as syn
from pc2rvt.detect import detect
from pc2rvt.geometry import is_simple, polygon_area
from pc2rvt.job import run_job
from pc2rvt.settings import Settings


def centre_lines(storey, degrees=0, shift=(0, 0, 0)):
    """Detected walls as (x0, y0, x1, y1, thickness), turned back to the model axes."""
    out = []
    for wall in storey["walls"]:
        ends = np.array([wall["start"] + [0], wall["end"] + [0]]) - np.array([*shift[:2], 0])
        ends = syn.rotate(ends, -degrees)[:, :2]
        out.append((ends, wall))
    return out


def match(expected, found, tolerance):
    """The detected wall whose two ends both land on the expected ends."""
    x0, y0, x1, y1 = expected[:4]
    a, b = np.array([x0, y0]), np.array([x1, y1])
    for ends, wall in found:
        for p, q in ((ends[0], ends[1]), (ends[1], ends[0])):
            if np.hypot(*(p - a)) < tolerance and np.hypot(*(q - b)) < tolerance:
                return wall
    return None


@pytest.mark.parametrize("degrees, shift", [(0, (0, 0, 0)), (23.7, (310, -84, 42)), (88.5, (5, 5, -3))])
def test_walls_scanned_from_both_sides(degrees, shift):
    points = syn.rotate(syn.building(outside=True), degrees, shift)
    result = detect(points)
    assert len(result["storeys"]) == 2
    for level, storey in enumerate(result["storeys"]):
        assert storey["elevation"] == pytest.approx(shift[2] + level * 2.95, abs=0.005)
        assert storey["height"] == pytest.approx(syn.HEIGHT, abs=0.005)
        found = centre_lines(storey, degrees, shift)
        assert len(found) == len(syn.WALLS)
        for expected in syn.WALLS:
            wall = match(expected, found, 0.03)
            assert wall, "missing wall %s" % (expected[:4],)
            assert wall["thickness_measured"]
            assert wall["thickness"] == pytest.approx(expected[4], abs=0.005)
    assert result["storeys"][0]["slab_thickness"] is None
    assert result["storeys"][1]["slab_thickness"] == pytest.approx(syn.SLAB, abs=0.005)


def test_interior_scan_puts_the_wall_behind_the_scanned_face():
    result = detect(syn.building(storeys=1))
    storey = result["storeys"][0]
    found = centre_lines(storey)
    assert len(found) == len(syn.WALLS)
    # Inner face at 0.145 and an assumed 200 mm wall put the centre line at 0.045.
    west = match((0.045, 0.045, 0.045, 7.955), found, 0.03)
    assert west and not west["thickness_measured"]
    assert west["confidence"] < 0.75
    inner = [w for _, w in found if w["thickness_measured"]]
    assert len(inner) == 2
    assert any("one side" in w for w in result["warnings"])


def test_sparse_noisy_scan():
    points = syn.building(storeys=1, density=1600, noise=0.008, outside=True)
    storey = detect(points)["storeys"][0]
    found = centre_lines(storey)
    for expected in syn.WALLS:
        wall = match(expected, found, 0.04)
        assert wall and wall["thickness"] == pytest.approx(expected[4], abs=0.015)


def test_floor_outline_is_a_clean_rectangle():
    storey = detect(syn.building(storeys=1, outside=True))["storeys"][0]
    assert len(storey["floors"]) == 1
    loops = storey["floors"][0]
    assert len(loops) == 1 and len(loops[0]) == 4
    assert polygon_area(loops[0]) == pytest.approx(12.29 * 8.29, rel=0.01)


def test_stair_void_becomes_a_hole():
    points = syn.building(storeys=2, outside=True)
    x, y, z = points.T
    void = (x > 8) & (x < 10.5) & (y > 1.2) & (y < 2.4) & (z > 2.4) & (z < 3.8)
    storeys = detect(points[~void])["storeys"]
    assert len(storeys[0]["floors"][0]) == 1
    outer, hole = storeys[1]["floors"][0]
    assert is_simple(hole)
    assert polygon_area(hole) == pytest.approx(-2.5 * 1.2, abs=0.4)


def test_scan_without_ceiling_still_gives_walls():
    points = syn.building(storeys=1, outside=True)
    result = detect(points[points[:, 2] < 2.6])
    storey = result["storeys"][0]
    assert not storey["ceiling_found"]
    assert len(storey["walls"]) == len(syn.WALLS)
    assert any("no ceiling" in w for w in result["warnings"])


def test_no_floor_is_reported():
    points = syn.building(storeys=1)
    result = detect(points[(points[:, 2] > 0.5) & (points[:, 2] < 2.0)])
    assert result["storeys"] == []
    assert result["warnings"]


def test_too_few_points_is_an_error():
    with pytest.raises(ValueError):
        detect(np.zeros((10, 3)))


def test_job_folder_applies_transform(tmp_path):
    # Raw cloud in feet, turned 90 degrees and moved, as a linked cloud can be.
    feet = 0.3048
    model = syn.building(storeys=1, outside=True)
    turn = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]], float)
    raw = (model - [100, 50, 7]) @ turn / feet
    raw.astype("<f4").tofile(tmp_path / "points.f32")
    matrix = np.hstack([turn * feet, [[100], [50], [7]]])
    (tmp_path / "job.json").write_text(json.dumps({"transform": matrix.tolist(), "settings": {}}))
    run_job(str(tmp_path), log=lambda m: None)
    storey = json.loads((tmp_path / "result.json").read_text())["storeys"][0]
    found = centre_lines(storey)
    assert all(match(expected, found, 0.03) for expected in syn.WALLS)
    assert "<svg" in (tmp_path / "preview.html").read_text(encoding="utf-8")


def test_unknown_setting_is_rejected():
    with pytest.raises(ValueError):
        Settings.from_dict({"spacng": 1})

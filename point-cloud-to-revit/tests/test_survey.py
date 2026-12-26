import json

import numpy as np
import pytest

import synthetic as syn
from pc2rvt.detect import detect
from pc2rvt.geometry import inside, polygon_area
from pc2rvt.job import run_job
from pc2rvt.settings import Settings

T = syn.EXTERNAL
OUTLINE = np.array([[0, 0], [12, 0], [12, 8], [0, 8.0]]) + T / 2 * np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
GUTTER = [(-0.5, -0.5), (12.5, -0.5), (12.5, 8.5), (-0.5, 8.5)]
WEST, EAST = (4, 4), (8, 4)


def loop(corners, z=0.0, move=(0, 0)):
    return [[*np.add(p, move), z] for p in [*corners, corners[0]]]


def line(a, b, za=0.0, zb=0.0):
    return [[*a, za], [*b, zb]]


def house(roof=None):
    points = syn.building(1, 1500, furniture=False)
    return points if roof is None else np.vstack([points, roof])


def without_wall(points):
    """The east end was not reached: no wall there, and nothing near it."""
    return points[points[:, 0] < 12 - T / 2 - 0.02]


def corners(roofs, xy):
    return [p[2] for r in roofs for p in r["outline"] if np.hypot(p[0] - xy[0], p[1] - xy[1]) < 0.3]


@pytest.mark.parametrize("move, degrees", [((0, 0), 0), ((0.7, -0.4), 0), ((0.7, -0.4), 25)])
def test_wall_that_was_not_scanned_comes_from_the_outline(move, degrees):
    shift = (500, -300, 40)
    points = syn.rotate(without_wall(house()), degrees, shift)
    drawn = syn.rotate(np.array(loop(OUTLINE, 0, move)), degrees, shift).tolist()
    # The yard and a shed next door are on the same layer.
    shed = syn.rotate(np.array(loop([(14, 0), (17, 0), (17, 3), (14, 3)], 0, move)), degrees, shift).tolist()
    result = detect(points, Settings(default_wall_thickness=T), survey={"name": "Survey.dwg", "walls": [drawn, shed]})
    walls = [w for w in result["storeys"][0]["walls"] if w["surveyed"]]
    assert len(walls) == 1
    ends = syn.rotate(np.array([[*walls[0][k], 40] for k in ("start", "end")]) - shift, -degrees)[:, :2]
    assert ends[:, 0] == pytest.approx([12, 12], abs=0.05)
    assert sorted(ends[:, 1]) == pytest.approx([0, 8], abs=0.2)
    back = syn.rotate(np.array([[*result["survey"]["moved"], 0.0]]), -degrees)[0, :2]
    assert back == pytest.approx(np.negative(move), abs=0.04)
    assert result["survey"]["used"]


def test_scan_wins_over_the_outline():
    # All walls were scanned, and the drawing has one more across the big room.
    lines = [loop(OUTLINE), line((3, 0), (3, 4))]
    plain = detect(house())
    result = detect(house(), survey={"name": "Survey.dwg", "walls": lines})
    assert len(result["storeys"][0]["walls"]) == len(plain["storeys"][0]["walls"])
    assert not any(w["surveyed"] for w in result["storeys"][0]["walls"])


def test_drawing_shows_that_the_assumed_thickness_is_wrong():
    result = detect(house(), Settings(default_wall_thickness=T - 0.1), survey={"name": "S.dwg", "walls": [loop(OUTLINE)]})
    assert np.hypot(*result["survey"]["moved"]) < 0.03
    assert any("about %.0f mm thick" % (T * 1000) in w for w in result["warnings"])


@pytest.mark.parametrize("move", [(5000, 0), (2.5, 2.5)])
def test_drawing_in_the_wrong_place_is_not_used(move):
    result = detect(house(), survey={"name": "S.dwg", "walls": [loop(OUTLINE, 0, move)], "roof": [loop(GUTTER, 0, move)]})
    assert not result["survey"]["used"]
    assert not any(w["surveyed"] for w in result["storeys"][0]["walls"])
    assert any("not used" in w for w in result["warnings"])


HIP = [line(GUTTER[0], WEST), line(GUTTER[3], WEST), line(GUTTER[1], EAST), line(GUTTER[2], EAST), line(WEST, EAST)]


@pytest.mark.parametrize("lines", [HIP, []], ids=["all lines", "gutter only"])
def test_roof_from_surveyed_lines_and_one_scanned_slope(lines):
    slopes = syn.hip_roof(np.random.default_rng(1), 2.8, 600)
    south = (slopes[:, 1] < 4) & (slopes[:, 0] > 4) & (slopes[:, 0] < 8)
    result = detect(house(slopes[south]), survey={"name": "S.dwg", "walls": [loop(OUTLINE)], "roof": [loop(GUTTER)] + lines})
    roofs = result["roofs"]
    assert len(roofs) == 4
    assert sum(polygon_area(np.array(r["outline"])[:, :2]) for r in roofs) == pytest.approx(117, abs=1)
    assert corners(roofs, GUTTER[0]) == pytest.approx([2.8] * 2, abs=0.05)
    if lines:
        assert corners(roofs, WEST) == pytest.approx([5.05] * 3, abs=0.06)


def test_roof_lines_that_the_scan_contradicts_are_left_out():
    slopes = syn.gable_roof(np.random.default_rng(1), 2.8, 600)
    plain = detect(house(slopes))["roofs"]
    # An old survey, from before the roof was turned round.
    lines = [loop(GUTTER), line((6, -0.5), (6, 8.5))]
    result = detect(house(slopes), survey={"name": "S.dwg", "walls": [loop(OUTLINE)], "roof": lines})
    assert result["roofs"] == plain
    assert any("do not fit the slopes" in w for w in result["warnings"])


def test_surveyed_heights_help_where_the_scan_bears_them_out():
    from pc2rvt.rooflines import rebuild, scanned_slopes

    # The west hip is steeper than the rest, which only the survey knows. It has another zero.
    west, east = (2, 4), (8, 4)
    slopes = syn.hip_roof(np.random.default_rng(1), 2.8, 600)
    south = slopes[(slopes[:, 1] < 4) & (slopes[:, 0] > 4) & (slopes[:, 0] < 8) & (slopes[:, 2] - 2.8 - 0.5 * (slopes[:, 1] + 0.5) < 0.01)]
    ring = list(zip(GUTTER, GUTTER[1:] + GUTTER[:1]))
    lines = ring + [(west, east), (GUTTER[0], west), (GUTTER[3], west), (GUTTER[1], east), (GUTTER[2], east)]
    old = [{"outline": [[*p, 3.0] for p in GUTTER], "slope": 0.0, "downhill": None, "scanned_face": "top", "thickness": None}]
    zero = 17.3
    heights = [[*p, 2.8 + zero] for p in GUTTER] + [[*west, 5.05 + zero], [*east, 5.05 + zero]]
    planes = scanned_slopes(np.vstack([south, syn.level_area(np.random.default_rng(2), 0, 0, 12, 8, 2.7, 300)]))

    def hip(roofs):
        return next(r["slope"] for r in roofs if r["downhill"] and r["downhill"][0] < -0.9)

    assert hip(rebuild(planes, lines, old, heights)["roofs"]) == pytest.approx(0.9, abs=0.05)
    assert hip(rebuild(planes, lines, old)["roofs"]) < 0.85
    wrong = [[x, y, z + (3 if x < 0 else 0)] for x, y, z in heights]
    assert hip(rebuild(planes, lines, old, wrong)["roofs"]) < 0.85


def test_job_reads_the_survey_and_shows_it(tmp_path):
    points = without_wall(house()).astype("<f4")
    points.tofile(tmp_path / "points.f32")
    identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    (tmp_path / "job.json").write_text(json.dumps({"transform": identity, "settings": {"default_wall_thickness": T}}))
    data = {"name": "Häuser & Co.dwg", "walls": [loop(OUTLINE)], "roof": []}
    (tmp_path / "survey.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    run_job(str(tmp_path), lambda m: None)
    result = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert len(result["survey"]["walls"]) == 4
    assert "Häuser &amp; Co.dwg" in (tmp_path / "preview.html").read_text(encoding="utf-8")

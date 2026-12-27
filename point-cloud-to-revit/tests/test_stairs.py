import json

import numpy as np
import pytest

import stairs_made as made
import synthetic as syn
from pc2rvt.geometry import polygon_area
from pc2rvt.stairs import detect_stairs, run_stairs

PLACE = (500, -200, 30)


def quiet(*_):
    pass


def one(points, levels=()):
    (stair,) = detect_stairs(points, levels, quiet)["stairs"]
    return stair


def risers_of(stair):
    return np.array([line for flight in stair["flights"] for line in flight["lines"]])


@pytest.mark.parametrize("degrees", [0, 17, 101])
@pytest.mark.parametrize("density", [2500, 900])
def test_straight_stair(degrees, density):
    points = syn.rotate(made.straight(density=density, hide=0.06), degrees, PLACE)
    stair = one(points)
    assert stair["risers"] == 16 and stair["rise"] == pytest.approx(0.175, abs=0.001)
    assert stair["base"] == pytest.approx(30, abs=0.005) and not stair["notes"]
    flight = stair["flights"][0]
    assert flight["kind"] == "straight" and flight["going"] == pytest.approx(0.25, abs=0.002)
    assert flight["width"] == pytest.approx(1.0, abs=0.03 if density > 2000 else 0.05)
    corners = np.array([[(k * 0.25, 1.0, 0), (k * 0.25, 0.0, 0)] for k in range(16)]).reshape(-1, 3)
    true = syn.rotate(corners, degrees, PLACE)[:, :2]
    assert np.abs(np.hypot(*(risers_of(stair).reshape(-1, 2) - true).T)).max() < (0.03 if density > 2000 else 0.07)


@pytest.mark.parametrize("turn", ["U", "L"])
def test_two_flights_with_a_landing(turn):
    stair = one(syn.rotate(made.with_landing(turn=turn), 31, PLACE))
    assert [f["risers"] for f in stair["flights"]] == [8, 8] and stair["risers"] == 16
    (landing,) = stair["landings"]
    assert landing["step"] == 8 and landing["height"] == pytest.approx(30 + 8 * 0.17, abs=0.005)
    size = 2.1 if turn == "U" else 1.0
    assert abs(polygon_area(np.array(landing["outline"]))) == pytest.approx(size, abs=0.06)


def test_a_level_at_the_landing_ends_the_stair_there():
    result = detect_stairs(made.with_landing(), [0.0, 1.35], quiet)
    assert [s["risers"] for s in result["stairs"]] == [8, 8]


@pytest.mark.parametrize("mirrored", [False, True])
@pytest.mark.parametrize("shape, risers", [(made.quarter_winder, 14), (made.half_winder, 17)])
def test_winders(shape, risers, mirrored):
    points = shape() * (1, -1 if mirrored else 1, 1)
    stair = one(syn.rotate(points, 45, PLACE))
    assert stair["risers"] == risers and stair["rise"] == pytest.approx(0.18, abs=0.002)
    (flight,) = stair["flights"]
    assert flight["kind"] == "winding"
    outer = flight["left" if mirrored else "right"]
    assert len(outer) == (3 if shape is made.quarter_winder else 4)
    size = np.hypot(*np.diff(outer, axis=0).T).sum()
    true = 1.25 + 0.9 + 0.9 + 1.25 if shape is made.quarter_winder else 2 * (1.25 + 0.9) + 1.86
    assert size == pytest.approx(true, abs=0.08)


@pytest.mark.parametrize("mirrored", [False, True])
def test_curved_stair(mirrored):
    points = made.curved() * (1, -1 if mirrored else 1, 1) + (3, 4, 0)
    (flight,) = one(points)["flights"]
    assert flight["kind"] == "curved" and flight["risers"] == 15
    assert np.hypot(*(np.array(flight["centre"]) - (3, 4))) < 0.03
    assert flight["inner"] == pytest.approx(0.6, abs=0.03) and flight["outer"] == pytest.approx(1.6, abs=0.03)
    assert np.degrees(flight["turn"]) == pytest.approx(-200 if mirrored else 200, abs=3)


def test_hidden_treads_are_filled_in_and_mentioned():
    stair = one(made.straight(fronts=False, skip=(5, 6), hide=0.08))
    assert stair["risers"] == 16 and any("tread 5, 6" in note for note in stair["notes"])


def test_floor_that_was_not_scanned():
    points = made.straight()
    cut = points[points[:, 0] < 15 * 0.25 - 0.02]
    stair = one(cut)
    assert stair["risers"] == 16 and any("top was not scanned" in note for note in stair["notes"])
    assert one(cut, [15 * 0.175])["risers"] == 15


def test_furniture_and_shelves_are_not_stairs():
    rng = np.random.default_rng(3)
    shelves = [made.surface(rng, made.box(3, 2, 4, 2.3), 0.2 * k, 2500) for k in range(1, 8)]
    blocks = [made.surface(rng, made.box(6 + k, 3, 6.6 + k, 3.6), 0.18 * k, 2500) for k in range(1, 5)]
    points = np.vstack([syn.building(storeys=1), *shelves, *blocks])
    assert detect_stairs(points, (), quiet)["stairs"] == []


def test_job(tmp_path):
    made.with_landing().astype("<f4").tofile(tmp_path / "points.f32")
    job = {"transform": np.eye(3, 4).tolist(), "levels": [0.0, 2.72]}
    (tmp_path / "job.json").write_text(json.dumps(job))
    run_stairs(str(tmp_path), quiet)
    assert json.loads((tmp_path / "stairs.json").read_text())["stairs"][0]["risers"] == 16
    page = (tmp_path / "stairs.html").read_text(encoding="utf-8")
    assert page.count("<svg") == 3 and "16 risers of 170 mm" in page

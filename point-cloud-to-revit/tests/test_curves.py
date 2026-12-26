import json

import numpy as np
import pytest

import synthetic as syn
from pc2rvt.curves import Arc, arcs_in, line_of, neat, split_stroke, traced_arcs
from pc2rvt.detect import detect
from pc2rvt.geometry import inside, polygon_area, thin, trace_loops
from pc2rvt.markup import check
from pc2rvt.score import compare
from pc2rvt.sketch import trace_wall
from pc2rvt_addin.plan import _arc_runs, along_wall, outline_parts


def test_positions_along_an_arc():
    arc = Arc([0, 0], [1, 1], [2, 0])  # turns right
    assert arc.radius == pytest.approx(1) and arc.length == pytest.approx(np.pi)
    along, across = arc.local(np.array([[1, 1], [1, 0.5], [1, 1.5]]))
    assert along == pytest.approx([np.pi / 2] * 3)
    assert across == pytest.approx([0, -0.5, 0.5])
    assert arc.at(along, across) == pytest.approx(np.array([[1, 1], [1, 0.5], [1, 1.5]]))


def raster(outline, cell=0.05):
    low = outline.min(axis=0) - 0.5
    count = np.ceil((np.ptp(outline, axis=0) + 1) / cell).astype(int)
    xy = low + (np.stack(np.indices(count), axis=-1).reshape(-1, 2) + 0.5) * cell
    return trace_loops(inside(outline, xy).reshape(count))[0] * cell + low


def test_arcs_are_told_from_corners_in_a_traced_outline():
    round_end = np.vstack([[[0, 0]], Arc([6, 0], [8, 2], [6, 4]).points(), [[0, 4]]])
    (arc,) = traced_arcs(raster(round_end))
    assert arc.radius == pytest.approx(2, abs=0.05)
    assert arc.centre == pytest.approx([6, 2], abs=0.05)
    steps = np.array([[0, 0], [6, 0], [6, 3], [4, 3], [4, 5], [0, 5.0]])
    octagon = 2.5 * np.array([[np.cos(t), np.sin(t)] for t in np.arange(8) * np.pi / 4])
    assert not traced_arcs(raster(steps)) and not traced_arcs(raster(octagon))


@pytest.mark.parametrize("sweep", [40, 120, 180])
def test_engine_and_addin_read_the_same_arcs(sweep):
    a, b = np.radians([-sweep / 2, sweep / 2])
    ends = [np.array([3 * np.cos(t), 3 * np.sin(t)]) for t in (a, 0, b)]
    outline = np.vstack([Arc(*ends).points(), [[-3, ends[2][1]], [-3, ends[0][1]]]])
    runs = arcs_in(outline)
    assert len(runs) == 1 and runs == _arc_runs(outline.tolist())
    parts = outline_parts(outline.tolist())
    assert sum(middle is not None for _, _, middle, _ in parts) == 1 and len(parts) == 4
    for one, after in zip(parts, parts[1:] + parts[:1]):
        assert one[3] == after[1]


def test_a_circle_becomes_two_arcs():
    outline = [[np.cos(t), np.sin(t)] for t in np.arange(48) * np.pi / 24]
    assert [middle is not None for _, _, middle, _ in outline_parts(outline)] == [True, True]


def test_neat_ends_an_arc_in_the_corner_beside_it():
    arc = Arc([6, 0], [8, 2], [6, 4]).points()
    loop = np.vstack([[[0, 0], [6.05, 0]], arc[1:-1], [[6.02, 4.0], [0, 4]]])
    (run,) = arcs_in(neat(loop))
    assert len(neat(loop)) == len(run) + 2


@pytest.fixture(scope="module", params=[0, 30])
def house(request):
    result = detect(syn.rotate(syn.curved_house(), request.param))
    c, s = np.cos(np.radians(request.param)), np.sin(np.radians(request.param))
    return result, np.array([[c, s], [-s, c]])


def test_curved_walls_with_openings(house):
    result, back = house
    walls = result["storeys"][0]["walls"]
    curved = sorted((w for w in walls if w["middle"]), key=lambda w: w["thickness"])
    assert len(walls) == 5 and len(curved) == 2
    for wall, centre, radius, thickness in zip(
        curved, ((0, 0), (10, 4)), (3, syn.BOW + syn.EXTERNAL / 2), (syn.INTERNAL, syn.EXTERNAL)
    ):
        arc = line_of(wall)
        assert back @ arc.centre == pytest.approx(centre, abs=0.03)
        assert arc.radius == pytest.approx(radius, abs=0.03)
        assert wall["thickness"] == pytest.approx(thickness, abs=0.01) and wall["thickness_measured"]
    (door,), (window,) = (w["openings"] for w in curved)
    assert door["kind"] == "door" and door["width"] == pytest.approx(0.82, abs=0.03)
    assert window["kind"] == "window" and window["sill"] == pytest.approx(0.9, abs=0.03)
    # The add-on finds the same place on the wall.
    for wall, opening in zip(curved, (door, window)):
        assert along_wall(wall, opening["position"]) == pytest.approx(line_of(wall).at(opening["position"]))
    assert back @ along_wall(curved[1], window["position"]) == pytest.approx([10 + syn.BOW + syn.EXTERNAL / 2, 4], abs=0.05)


def test_curved_edges_of_floor_ceilings_and_roof(house):
    result, _ = house
    storey = result["storeys"][0]
    (floor,) = storey["floors"]
    outside = syn.BOW + syn.EXTERNAL
    expected = (10 + syn.EXTERNAL) * 2 * outside + np.pi * outside**2 / 2
    assert polygon_area(floor[0]) == pytest.approx(expected, rel=0.01)
    rooms = [c for c in storey["ceilings"] if not c["soffit"]]
    assert sorted(len(arcs_in(c["outline"][0])) for c in rooms) == [1, 2]
    for outline in (floor[0], result["roofs"][0]["outline"]):
        assert len(arcs_in(outline)) == 1


def test_soffit_runs_round_the_house(house):
    result, _ = house
    (soffit,) = [c for c in result["storeys"][0]["ceilings"] if c["soffit"]]
    assert soffit["elevation"] == pytest.approx(2.55, abs=0.01)
    assert len(soffit["outline"]) == 2  # the eaves and the walls
    inner, outer = sorted(abs(polygon_area(loop)) for loop in soffit["outline"])
    for area, grow in ((inner, syn.EXTERNAL), (outer, syn.EXTERNAL + syn.BOW_EAVES)):
        r = syn.BOW + grow
        assert area == pytest.approx((10 + grow) * 2 * r + np.pi * r**2 / 2, rel=0.01)


def test_corrections_and_scores_know_curves(house):
    result, _ = house
    check(json.loads(json.dumps(result)), result)
    for found, right, *_ in compare(result, result).values():
        assert found == pytest.approx(right)
    damaged = json.loads(json.dumps(result))
    wall = next(w for w in damaged["storeys"][0]["walls"] if w["middle"])
    wall["middle"] = wall["start"]
    with pytest.raises(ValueError):
        check(damaged, result)


def test_freehand_curves():
    stroke = np.vstack(
        [np.linspace([0, 0], [5, 0], 50), Arc([5, 0], [7, 2], [5, 4]).points(0.1)[1:], np.linspace([5, 4], [0, 4], 50)[1:]]
    )
    stroke += 0.02 * np.sin(np.arange(len(stroke)))[:, None]
    parts = split_stroke(stroke, 0.05)
    assert [middle is not None for _, middle, _ in parts] == [False, True, False]
    points = thin(syn.curved_house(), 0.025)
    found = trace_wall(points, [10.1, 0.1], [9.9, 8.1], 0, 2.7, 0.2, [14.0, 3.9])
    assert found["found"] and found["thickness"] == pytest.approx(syn.EXTERNAL, abs=0.01)
    assert line_of(found).radius == pytest.approx(syn.BOW + syn.EXTERNAL / 2, abs=0.03)
    assert not trace_wall(points, [5, 3], [5, 5], 0, 2.7, 0.2, [6, 4])["found"]

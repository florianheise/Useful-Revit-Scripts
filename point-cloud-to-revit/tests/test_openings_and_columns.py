import numpy as np
import pytest

import synthetic as syn
from pc2rvt.detect import detect


def placed(result, storey=0):
    """Openings as (kind, centre x, centre y, width, sill, height)."""
    out = []
    for wall in result["storeys"][storey]["walls"]:
        a, b = np.array(wall["start"]), np.array(wall["end"])
        for o in wall["openings"]:
            centre = a + (b - a) / np.linalg.norm(b - a) * o["position"]
            out.append((o["kind"], centre, o["width"], o["sill"], o["height"]))
    return out


def expected(turn=lambda xy: xy):
    out = []
    for x0, y0, x1, y1, _, openings in syn.WALLS:
        a, b = np.array([x0, y0], float), np.array([x1, y1], float)
        for start, end, sill, head in openings:
            centre = a + (b - a) / np.linalg.norm(b - a) * (start + end) / 2
            kind = "window" if sill else "door"
            out.append((kind, turn(centre), end - start, sill, head - sill))
    return out


@pytest.mark.parametrize("degrees, storeys", [(0, 2), (23.7, 1)])
def test_every_door_and_window_is_found_and_nothing_else(degrees, storeys):
    points = syn.rotate(syn.furnished_house(storeys), degrees, (300, 200, 10))
    result = detect(points)

    def turn(xy):
        return syn.rotate(np.array([[*xy, 0]]), degrees, (300, 200, 10))[0, :2]

    for storey in range(storeys):
        found, wanted = placed(result, storey), expected(turn)
        assert len(found) == len(wanted)
        for kind, centre, width, sill, height in wanted:
            near = min(found, key=lambda f: np.linalg.norm(f[1] - centre))
            assert near[0] == kind
            assert np.linalg.norm(near[1] - centre) < 0.03
            assert near[2:] == pytest.approx((width, sill, height), abs=0.03)


def test_door_past_the_end_of_a_wall_makes_the_wall_longer():
    from pc2rvt.openings import add_openings
    from pc2rvt.walls import Wall

    points = syn.furnished_house()
    wall = Wall(np.array([5.0, 1.9]), np.array([5.0, 5.9]), syn.INTERNAL, True, confidence=1.0)
    add_openings(points, [wall], lambda w: (0.0, syn.HEIGHT))
    assert [o.kind for o in wall.openings] == ["door", "door"]
    assert wall.start[1] == pytest.approx(1.0, abs=0.05) and wall.end[1] == pytest.approx(6.82, abs=0.05)
    assert wall.openings[0].low == pytest.approx(0.0, abs=0.05)


def test_columns():
    storey = detect(syn.furnished_house())["storeys"][0]
    assert len(storey["columns"]) == len(syn.COLUMNS)
    for x, y, width, depth, is_round in syn.COLUMNS:
        column = min(storey["columns"], key=lambda c: abs(c["centre"][0] - x))
        assert column["centre"] == pytest.approx([x, y], abs=0.02)
        assert (column["width"], column["depth"]) == pytest.approx((width, depth), abs=0.02)
        assert column["round"] == is_round
        assert column["height"] == pytest.approx(syn.HEIGHT, abs=0.03)
    # They are not walls as well.
    for wall in storey["walls"]:
        middle = (np.array(wall["start"]) + wall["end"]) / 2
        assert all(np.hypot(middle[0] - c[0], middle[1] - c[1]) > 0.5 for c in syn.COLUMNS)


def test_furniture_is_not_a_column():
    assert detect(syn.building(storeys=1))["storeys"][0]["columns"] == []


def test_create_accepts_results_of_this_engine():
    import pc2rvt
    import pc2rvt_addin

    assert pc2rvt_addin.ENGINE == pc2rvt.__version__

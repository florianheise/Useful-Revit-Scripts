import numpy as np
import pytest

import synthetic as syn
from pc2rvt.geometry import polygon_area
from pc2rvt.rooflines import rebuild, scanned_slopes

E, T = 2.8, 5.05  # eaves and ridge of syn.hip_roof
SW, SE, NE, NW, W, O = (-0.5, -0.5), (12.5, -0.5), (12.5, 8.5), (-0.5, 8.5), (4, 4), (8, 4)
GUTTERS = [(SW, SE), (SE, NE), (NE, NW), (NW, SW)]
HIP = GUTTERS + [(W, O), (SW, W), (NW, W), (SE, O), (NE, O)]


def flat(z=3.0, slope=0.0):
    return {
        "outline": [[*p, z] for p in (SW, SE, NE, NW)], "slope": slope, "downhill": None,
        "scanned_face": "top", "thickness": 0.2, "eaves": None, "seen": 0.1,
    }


def height(roofs, xy):
    return [p[2] for r in roofs for p in r["outline"] if np.hypot(p[0] - xy[0], p[1] - xy[1]) < 0.3]


def shaken(lines, size=0.08):
    rng = np.random.default_rng(4)
    return [tuple(tuple(np.add(p, rng.uniform(-size, size, 2))) for p in line) for line in lines]


@pytest.mark.parametrize("lines", [HIP, shaken(HIP)])
def test_hip_roof_from_lines_and_one_scanned_slope(lines):
    points = syn.hip_roof(np.random.default_rng(1), E, 600)
    south = points[(points[:, 2] - E - 0.5 * (points[:, 1] + 0.5) < 0.01) & (points[:, 0] > 4) & (points[:, 0] < 8) & (points[:, 1] < 4)]
    ceiling = syn.level_area(np.random.default_rng(2), 0, 0, 12, 8, 2.7, 300)
    result = rebuild(scanned_slopes(np.vstack([south, ceiling])), lines, [flat()])
    roofs = result["roofs"]
    assert len(roofs) == 4 and result["replaced"] == [0] and not result["open"]
    assert sum(polygon_area(np.array(r["outline"])[:, :2]) for r in roofs) == pytest.approx(117, abs=2.5)
    assert height(roofs, W) == pytest.approx([T] * 3, abs=0.12)
    assert height(roofs, SW) == pytest.approx([E] * 2, abs=0.12)
    south = min(roofs, key=lambda r: r["downhill"][1] if r["downhill"] else 0)
    assert south["slope"] == pytest.approx(0.5, abs=0.02) and south["seen"] > 0.3
    assert south["thickness"] == 0.2


def test_gable_roof_rises_from_its_gutters():
    left, right = (-0.5, 4), (12.5, 4)
    lines = [(SW, SE), (SE, right), (right, NE), (NE, NW), (NW, left), (left, SW), (left, right)]
    points = syn.gable_roof(np.random.default_rng(1), E, 300)
    roofs = rebuild(scanned_slopes(points[points[:, 1] < 4]), lines, [flat()])["roofs"]
    assert len(roofs) == 2
    assert height(roofs, left) + height(roofs, right) == pytest.approx([T] * 4, abs=0.05)
    assert height(roofs, NW) == pytest.approx([E], abs=0.05)


def test_wing_with_valleys_and_lines_that_only_cross():
    # A gabled wing, 6 m wide, runs into the south slope. Its ridge is lower than the main one.
    a, b, c, d = (3, -0.5), (9, -0.5), (9, -5), (3, -5)
    top, end = (6, 2.5), (6, -5)
    lines = [(SW, a), (b, SE), *GUTTERS[1:], (W, O), (SW, W), (NW, W), (SE, O), (NE, O)]
    lines += [(a, d), (d, end), (end, c), (c, b), (end, top), (a, top), (b, top)]
    points = syn.hip_roof(np.random.default_rng(1), E, 300)
    result = rebuild(scanned_slopes(points[points[:, 1] > 4]), lines, [flat()])
    roofs = result["roofs"]
    assert len(roofs) == 6
    assert height(roofs, top) == pytest.approx([E + 1.5] * 3, abs=0.1)
    assert height(roofs, end) == pytest.approx([E + 1.5] * 2, abs=0.1)


def test_lines_that_lead_nowhere_are_reported():
    result = rebuild([], HIP + [((4, 4), (5, 6))], [flat()])
    assert len(result["roofs"]) == 4 and result["open"] == [[5, 6]]
    with pytest.raises(ValueError, match="close off"):
        rebuild([], HIP[4:6], [flat()])


def test_only_the_upper_of_two_roofs_is_replaced():
    result = rebuild([], HIP, [flat(3.0), flat(8.0, 0.0)])
    assert result["replaced"] == [1]
    assert min(p[2] for r in result["roofs"] for p in r["outline"]) == pytest.approx(8.0, abs=0.1)

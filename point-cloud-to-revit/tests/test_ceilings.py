import numpy as np
import pytest

import synthetic as syn
from pc2rvt.detect import detect
from pc2rvt.geometry import polygon_area


def ceilings(result, storey=0):
    """(height above the floor, area, outline) of every ceiling, largest first."""
    level = result["storeys"][storey]
    found = []
    for c in level["ceilings"]:
        area = abs(polygon_area(c["outline"][0])) - sum(abs(polygon_area(h)) for h in c["outline"][1:])
        found.append((c["elevation"] - level["elevation"], area, np.array(c["outline"][0])))
    return sorted(found, key=lambda item: -item[1])


@pytest.mark.parametrize("degrees", [0, 23.7])
def test_each_room_gets_its_ceiling_between_the_wall_faces(degrees):
    result = detect(syn.rotate(syn.furnished_house(1), degrees, (300, 200, 10)))
    found = ceilings(result)
    half, inner = syn.EXTERNAL / 2, syn.INTERNAL / 2
    rooms = [
        (5 - half - inner, 8 - 2 * half),
        (7 - half - inner, 4.5 - half - inner),
        (7 - half - inner, 3.5 - half - inner),
    ]
    assert [round(area, 1) for _, area, _ in found] == pytest.approx([a * b for a, b in rooms], abs=0.5)
    assert all(z == pytest.approx(syn.HEIGHT, abs=0.01) and len(loop) == 4 for z, _, loop in found)


def test_a_bulkhead_is_a_ceiling_of_its_own():
    points = syn.furnished_house(1)
    # The west room, 2 m wide along its south side and 300 mm lower there.
    here = (points[:, 0] < 4.94) & (points[:, 0] > 0.15) & (points[:, 1] < 2.0) & (points[:, 1] > 0.15)
    over = here & (points[:, 2] > syn.HEIGHT - 0.02)
    points[over, 2] -= 0.3
    points = points[~(here & ~over & (points[:, 2] > syn.HEIGHT - 0.3))]
    found = [c for c in ceilings(detect(points)) if c[2][:, 0].max() < 5]
    assert sorted(round(z, 2) for z, _, _ in found) == pytest.approx([syn.HEIGHT - 0.3, syn.HEIGHT], abs=0.02)
    lower = min(found, key=lambda c: c[0])
    assert lower[2][:, 1].max() == pytest.approx(2.0, abs=0.08)


def test_no_ceiling_over_a_stair_void():
    points = syn.furnished_house(1)
    void = (np.abs(points[:, 0] - 9) < 1) & (np.abs(points[:, 1] - 2.2) < 1) & (points[:, 2] > syn.HEIGHT - 0.1)
    found = ceilings(detect(points[~void]))
    assert sum(area for _, area, _ in found) == pytest.approx(
        sum(area for _, area, _ in ceilings(detect(points))) - 4, abs=0.4
    )


def test_a_raked_ceiling_is_left_to_the_roofs():
    result = detect(syn.raked_room(np.random.default_rng(1)))
    assert len(result["roofs"]) == 2
    assert not any(storey["ceilings"] for storey in result["storeys"])


def test_a_sparse_scan_gives_the_same_rooms():
    points = syn.furnished_house(1)
    points = points[np.random.default_rng(3).random(len(points)) < 0.15]
    result = detect(points)
    assert len(result["storeys"]) == 1 and len(result["storeys"][0]["floors"]) == 1
    assert len(ceilings(result)) == 3


def test_a_corridor_scanned_in_part_still_gets_its_ceiling():
    rng = np.random.default_rng(1)
    points = np.vstack(
        [syn.level_area(rng, 0, 0, 9, 3, z, 4000) for z in (0, 2.6)]
        + [syn.polygon(rng, [(0, 0, 0), (9, 0, 0), (9, 0, 2.6), (0, 0, 2.6)], 4000)]
    )
    found = ceilings(detect(points + rng.normal(0, 0.003, points.shape)))
    assert len(found) == 1
    assert found[0][0] == pytest.approx(2.6, abs=0.01) and found[0][1] == pytest.approx(27, abs=1.5)

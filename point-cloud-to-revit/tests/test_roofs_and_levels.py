import numpy as np
import pytest

import synthetic as syn
from pc2rvt.detect import detect
from pc2rvt.geometry import polygon_area


def outside_scan(roof, storeys=1):
    rng = np.random.default_rng(5)
    parts = [syn.building(storeys=storeys, outside=True), roof(rng)]
    parts.append(syn.level_area(rng, -8, -8, 20, -0.2, 0))
    points = np.vstack(parts)
    return points + rng.normal(0, 0.003, points.shape)


def has_corners(roof, expected, tolerance=0.1):
    outline = np.array(roof["outline"])
    return len(outline) == len(expected) and all(
        np.linalg.norm(outline - corner, axis=1).min() < tolerance for corner in expected
    )


def test_gable_roof_from_outside():
    result = detect(outside_scan(lambda rng: syn.gable_roof(rng, 2.8)))
    assert len(result["storeys"]) == 1
    south, north = sorted(result["roofs"], key=lambda r: r["downhill"][1])
    for roof, y in ((south, -0.5), (north, 8.5)):
        assert roof["slope"] == pytest.approx(0.5, abs=0.01)
        assert roof["scanned_face"] == "top"
        assert has_corners(roof, [(-0.5, y, 2.8), (12.5, y, 2.8), (12.5, 4, 5.05), (-0.5, 4, 5.05)])


def test_hip_roof_planes_meet_at_the_hips():
    result = detect(outside_scan(lambda rng: syn.hip_roof(rng, 2.8)))
    roofs = result["roofs"]
    assert sorted(len(r["outline"]) for r in roofs) == [3, 3, 4, 4]
    west = min(roofs, key=lambda r: np.mean(r["outline"], axis=0)[0])
    assert has_corners(west, [(-0.5, -0.5, 2.8), (-0.5, 8.5, 2.8), (4, 4, 5.05)])


def test_both_faces_give_the_roof_thickness():
    def roof(rng):
        return np.vstack([syn.level_area(rng, -0.3, -0.3, 12.3, 8.3, z) for z in (3.0,)])

    roofs = detect(outside_scan(roof))["roofs"]
    assert len(roofs) == 1
    assert roofs[0]["slope"] == 0 and roofs[0]["downhill"] is None
    assert roofs[0]["thickness"] == pytest.approx(0.30, abs=0.01)
    assert polygon_area(np.array(roofs[0]["outline"])[:, :2]) == pytest.approx(12.6 * 8.6, rel=0.02)


def test_raked_ceiling_from_inside():
    result = detect(syn.raked_room(np.random.default_rng(2)))
    roofs, (storey,) = result["roofs"], result["storeys"]
    assert len(roofs) == 2
    assert all(r["scanned_face"] == "underside" for r in roofs)
    assert len(storey["walls"]) == 4
    for wall in storey["walls"]:
        gable = abs(wall["start"][0] - wall["end"][0]) < 0.1
        assert wall["height"] == pytest.approx(4.4 if gable else 2.4, abs=0.1)
        assert len(wall["under_roof"]) == (2 if gable else 1)


def test_flat_ceiling_seen_from_inside_is_not_a_roof():
    assert detect(syn.building(storeys=1))["roofs"] == []


def house_with_garden():
    """Garden just below the floor, a deck roof just below the upper floor, a shed roof."""
    rng = np.random.default_rng(4)
    parts = [
        syn.building(storeys=2, outside=True),
        syn.level_area(rng, -6, -7, 20, -0.2, -0.2),
        syn.level_area(rng, -6, 8.2, 20, 16, -0.2),
        syn.level_area(rng, 4, -5, 10, -0.2, 2.58),
        syn.level_area(rng, 13, 10, 18, 15, 3.3),
        syn.rectangle(rng, (-6, -7, -0.2), (25, 0, 0), (0, 0, 2.2), 2000),
    ]
    points = np.vstack(parts)
    return points + rng.normal(0, 0.003, points.shape)


def test_garden_and_low_roofs_do_not_repeat_the_walls():
    result = detect(house_with_garden())
    assert [round(s["elevation"], 1) for s in result["storeys"]] == [0.0, 3.0]
    assert [len(s["walls"]) for s in result["storeys"]] == [len(syn.WALLS)] * 2
    assert len(result["roofs"]) == 2
    # The ground shows under both, so they were scanned from below.
    assert all(r["scanned_face"] == "underside" for r in result["roofs"])


def test_chosen_levels_are_the_only_storeys():
    result = detect(house_with_garden(), levels=[3.0])
    (storey,) = result["storeys"]
    assert result["levels_given"]
    assert storey["elevation"] == 3.0
    assert len(storey["walls"]) == len(syn.WALLS) and len(storey["floors"]) == 1
    # The scanned floor is at 2.95 and the ceiling at 5.65.
    assert storey["height"] == pytest.approx(2.65, abs=0.01)


def test_chosen_level_without_a_scanned_floor_still_gives_walls():
    points = syn.building(storeys=1, outside=True)
    result = detect(points[points[:, 2] > 0.5], levels=[0.0])
    (storey,) = result["storeys"]
    assert storey["floors"] == []
    assert len(storey["walls"]) >= len(syn.WALLS)
    assert any("no floor was found" in w for w in result["warnings"])

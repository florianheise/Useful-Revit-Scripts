from types import SimpleNamespace

import numpy as np
import pytest

import synthetic as syn
from pc2rvt.roofs import find_roofs
from pc2rvt.settings import Settings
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


def side_wall(result, x):
    """The garage wall running north along the given x."""
    return [
        (storey, wall)
        for storey in result["storeys"]
        for wall in storey["walls"]
        if abs(wall["start"][0] - x) < 0.05
        and abs(wall["end"][0] - x) < 0.05
        and max(wall["start"][1], wall["end"][1]) > 13
    ]


@pytest.mark.parametrize("levels", [None, [0.0, 2.95]])
def test_sunken_garage(levels):
    rng = np.random.default_rng(8)
    points = np.vstack([house_with_garden(), syn.garage(rng)])
    inside = (points[:, 0] > 1.8) & (points[:, 0] < 8.2) & (points[:, 1] > 8.16) & (points[:, 1] < 24)
    points = points[~(inside & (np.abs(points[:, 2] + 0.2) < 0.02))]  # no garden in the garage
    result = detect(points, levels=levels)

    (annex,) = [s for s in result["storeys"] if s["annex"]]
    assert annex["elevation"] == pytest.approx(-0.53, abs=0.06)
    assert len(annex["floors"]) == 1
    area = polygon_area(np.array(annex["floors"][0][0]))
    assert area == pytest.approx(6.1 * 6.1, rel=0.08)  # not the drive outside
    for x in (2 - syn.INTERNAL / 2, 8 + syn.INTERNAL / 2):
        ((_, wall),) = side_wall(result, x)
        assert wall["base"] == pytest.approx(annex["elevation"], abs=0.01)
        assert wall["base"] + wall["height"] == pytest.approx(2.9, abs=0.12)
        assert wall["thickness"] == pytest.approx(syn.INTERNAL, abs=0.01)
    # Below the house's north wall, a short one closes the gap down to the garage floor.
    (stub,) = [w for w in annex["walls"] if abs(w["start"][1] + w["end"][1] - 16) < 0.1]
    assert stub["base"] + stub["height"] == pytest.approx(0, abs=0.02)
    # The house keeps its own walls, once each.
    house = [s for s in result["storeys"] if not s["annex"]]
    assert [len(s["walls"]) for s in house] == [len(syn.WALLS)] * 2
    assert all(w["height"] == pytest.approx(2.7, abs=0.06) for s in house for w in s["walls"])


@pytest.mark.parametrize("levels", [None, [-0.13, 0.0]])
def test_rooms_with_different_floors_and_ceilings(levels):
    result = detect(syn.stepped_house(np.random.default_rng(6)), levels=levels)
    low, high = result["storeys"]
    assert low["annex"] and not high["annex"]
    assert low["elevation"] == pytest.approx(-0.13, abs=0.01)
    assert high["elevation"] == pytest.approx(0, abs=0.01)

    # Every wall once, and nothing but the fence besides.
    certain = [w for s in (low, high) for w in s["walls"] if w["confidence"] >= 0.6]
    expected = [(0, 0, 12, 0), (0, 8, 12, 8), (0, 0, 0, 8), (12, 0, 12, 8), (5, 0, 5, 8)]
    for x0, y0, x1, y1 in expected:
        length = 0
        for wall in certain:
            ends = np.array([wall["start"], wall["end"]])
            across = ends[:, 1] - y0 if y0 == y1 else ends[:, 0] - x0
            if np.abs(across).max() < 0.05:
                length += np.hypot(*(ends[1] - ends[0]))
        assert length == pytest.approx(12 if y0 == y1 else 8, abs=0.5)
    assert sum(np.hypot(*np.subtract(w["end"], w["start"])) for w in certain) < 50

    # The floors fill their rooms up to the walls, without the terrace or the sofa's shadow.
    areas = [[polygon_area(np.array(loops[0])) for loops in s["floors"]] for s in (low, high)]
    assert [len(a) for a in areas] == [1, 1]
    assert areas[0][0] + areas[1][0] == pytest.approx(12.29 * 8.29, rel=0.02)
    assert all(len(loops) == 1 for s in (low, high) for loops in s["floors"])


def test_two_levels_on_one_floor_give_one_storey():
    result = detect(syn.building(storeys=1, outside=True), levels=[-0.15, 0.0])
    (storey,) = result["storeys"]
    assert storey["elevation"] == 0.0
    assert len(storey["walls"]) == len(syn.WALLS)
    assert any("No separate floor" in w for w in result["warnings"])


@pytest.mark.parametrize("ceiling, face", [(True, "top"), (False, "underside")])
def test_slope_over_a_garage_with_a_ceiling_was_seen_from_above(ceiling, face):
    # The ground under it was scanned too, but it is not a level that was asked for.
    rng = np.random.default_rng(5)
    slope = syn.polygon(rng, [(0, 0, 3.0), (8, 0, 3.0), (8, 5, 5.5), (0, 5, 5.5)], 600)
    parts = [slope, syn.level_area(rng, 0, 0, 8, 5, 0, 600)]
    if ceiling:
        parts.append(syn.level_area(rng, 0.2, 0.2, 7.8, 4.8, 2.6, 600))
    points = np.vstack(parts)
    storey = SimpleNamespace(floor=SimpleNamespace(z=0.0), ceiling_z=2.6, ceiling_found=False, seen=None)
    grid = SimpleNamespace(sample=lambda raster, xy: np.zeros(len(xy), bool))
    roofs = [r for r in find_roofs(points, [storey], grid, Settings()) if r.plane.slope > 0.3]
    assert [r.scanned_face for r in roofs] == [face]

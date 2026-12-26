import json
import re

import numpy as np
import pytest
from scipy.interpolate import LinearNDInterpolator

import synthetic as syn
from pc2rvt.geometry import inside, is_simple, polygon_area
from pc2rvt.ground import detect_ground, run_ground

DENSITY = 400  # points per m2, as read from Revit at 50 mm


def terrain(rng, height, x0=-10, y0=-10, x1=24, y1=20):
    """Points on the ground, whose height is a function of x and y."""
    count = int((x1 - x0) * (y1 - y0) * DENSITY)
    xy = rng.uniform((x0, y0), (x1, y1), (count, 2))
    return np.column_stack([xy, height(*xy.T)])


def in_house(p, grow=0.145):
    return (p[:, 0] > -grow) & (p[:, 0] < 12 + grow) & (p[:, 1] > -grow) & (p[:, 1] < 8 + grow)


def site(height, floor=0.0, extras=(), noise=0.004, seed=3):
    """A one-storey house of 12 x 8 m, open doors and windows included, on the given ground."""
    rng = np.random.default_rng(seed)
    ground = terrain(rng, height)
    house = syn.building(storeys=1, density=DENSITY, outside=True, seed=seed)
    walls_down = [
        syn.rectangle(rng, (x, y, floor - 1.5), u, (0, 0, 1.5), DENSITY)
        for x, y, u in ((-0.145, -0.145, (12.29, 0, 0)), (-0.145, 8.145, (12.29, 0, 0)),
                        (-0.145, -0.145, (0, 8.29, 0)), (12.145, -0.145, (0, 8.29, 0)))
    ]
    base = np.vstack(walls_down)
    base = base[base[:, 2] > height(*base[:, :2].T)]
    roof = syn.gable_roof(rng, floor + 2.7, DENSITY)
    points = np.vstack([ground[~in_house(ground)], house + (0, 0, floor), base, roof, *[e(rng) for e in extras]])
    return points + rng.normal(0, noise, points.shape)


def surface_of(area):
    corners = np.array(area["outline"] + area["points"])
    return LinearNDInterpolator(corners[:, :2], corners[:, 2])


def errors(area, height, keep=lambda p: ~in_house(p, 0.7)):
    """Differences between the toposolid and the true ground, half a metre from its edge."""
    x, y = np.meshgrid(np.arange(-9.5, 23.6, 0.2), np.arange(-9.5, 19.6, 0.2))
    p = np.column_stack([x.ravel(), y.ravel()])
    p = p[keep(p) & inside(np.array(area["outline"])[:, :2], p)]
    return surface_of(area)(p) - height(*p.T)


def slope(x, y):
    return -0.4 + 0.06 * (y - 4) + 0.25 * np.sin(x / 6)


def test_slope_around_a_house():
    result, _ = detect_ground(site(slope), print)
    (area,) = result["areas"]
    outline = np.array(area["outline"])
    assert is_simple(outline[:, :2]) and polygon_area(outline[:, :2]) == pytest.approx(34 * 30, rel=0.02)
    assert inside(outline[:, :2], np.array(area["points"])[:, :2]).all()
    off = errors(area, slope)
    assert np.percentile(np.abs(off), 95) < 0.03 and np.abs(off).max() < 0.10
    # Under the house it carries on from outside, and never reaches the floor.
    x, y = np.meshgrid(np.arange(0.5, 11.6, 0.25), np.arange(0.5, 7.6, 0.25))
    under = surface_of(area)(np.column_stack([x.ravel(), y.ravel()]))
    assert under.max() < -0.2 and under.min() > -1.2
    assert len(outline) + len(area["points"]) < 2500


@pytest.mark.parametrize("degrees", [0, 31])
def test_section_box_gives_a_clean_edge(degrees):
    points = syn.rotate(site(lambda x, y: 0 * x - 0.3), degrees, (500, -200, 30))
    result, _ = detect_ground(points, print)
    outline = np.array(result["areas"][0]["outline"])
    assert polygon_area(outline[:, :2]) == pytest.approx(34 * 30, rel=0.03)
    assert len(outline) <= 8
    assert outline[:, 2] == pytest.approx(29.7, abs=0.02)


def terraced(x, y):
    return np.where(y > 13, 1.2, -0.3) + 0.02 * x



def test_terrace_behind_a_retaining_wall_is_kept():
    def face(rng):
        points = syn.rectangle(rng, (-10, 13, -0.6), (34, 0, 0), (0, 0, 2.3), DENSITY)
        z = 0.02 * points[:, 0]
        return points[(points[:, 2] > z - 0.3) & (points[:, 2] < z + 1.2)]

    result, _ = detect_ground(site(terraced, extras=[face]), print)
    (area,) = result["areas"]
    off = errors(area, terraced, lambda p: ~in_house(p, 0.7) & (np.abs(p[:, 1] - 13) > 0.5))
    assert np.abs(off).max() < 0.10


def car(rng):
    body = np.vstack(
        syn._box(rng, (15, 2, 0.05), (4.4, 1.8, 0.75), DENSITY) + syn._box(rng, (16, 2.1, 0.8), (2.4, 1.6, 0.6), DENSITY)
    )
    return body[body[:, 2] > 0.06]  # nothing sees its underside


def bush(rng, at=(17, 12), size=1.2):
    p = rng.normal(size=(6000, 3))
    p *= (rng.random((6000, 1)) ** 0.3) / np.linalg.norm(p, axis=1)[:, None]
    p = p * size + (*at, size * 0.9)
    return p[p[:, 2] > 0.15]


def tree(rng):
    crown = bush(rng, (-6, 14), 2.8) + (0, 0, 2.5)
    a, z = rng.uniform(0, 2 * np.pi, 3000), rng.uniform(-0.3, 3, 3000)
    return np.vstack([crown, np.column_stack([-6 + 0.2 * np.cos(a), 14 + 0.2 * np.sin(a), z])])


def shed(rng):
    """A garage of which only the outside was scanned: a flat roof and four walls."""
    points = np.vstack(syn._box(rng, (15, -7, -0.3), (6, 6, 2.9), DENSITY))
    return points[points[:, 2] > -0.25]


def stray(rng):
    return np.column_stack([rng.uniform(13, 22, 40), rng.uniform(5, 9, 40), rng.uniform(-6, -1.5, 40)])


def test_things_standing_on_the_ground_are_left_out():
    def flat(x, y):
        return 0 * x - 0.15 + 0.01 * y

    points = site(flat, extras=[car, bush, tree, shed, stray])
    hidden = [((15, 2), (19.4, 3.8)), ((15, -7), (21, -1))]
    for low, high in hidden:
        within = ((points[:, :2] > low) & (points[:, :2] < high)).all(axis=1)
        points = points[~(within & (points[:, 2] < -0.02))]
    result, _ = detect_ground(points, print)
    (area,) = result["areas"]
    assert np.abs(errors(area, flat)).max() < 0.10
    assert any("roof" in note for note in result["notes"])


def test_sunken_floor_stays_free():
    """A house cut 1.2 m into the ground: the ground must not come up through its floor."""
    def height(x, y):
        return 0 * x + 0.9

    result, _ = detect_ground(site(height, floor=-0.3), print)
    x, y = np.meshgrid(np.arange(0.4, 11.7, 0.1), np.arange(0.4, 7.7, 0.1))
    under = surface_of(result["areas"][0])(np.column_stack([x.ravel(), y.ravel()]))
    assert under.max() < -0.3
    assert np.abs(errors(result["areas"][0], height)).max() < 0.05


def test_ground_under_a_carport_comes_from_the_scan():
    def height(x, y):
        return 0 * x - 0.15

    def carport(rng):
        posts = [syn._box(rng, (x, y, -0.15), (0.1, 0.1, 2.6), 4 * DENSITY) for x in (12.4, 17.9) for y in (1, 6.9)]
        return np.vstack([syn.level_area(rng, 12.2, 1, 18, 7, 2.45, DENSITY)] + [f for p in posts for f in p])

    result, _ = detect_ground(site(height, extras=[carport]), print)
    assert np.abs(errors(result["areas"][0], height)).max() < 0.05


def test_floors_of_the_detection_outline_the_building():
    points = site(slope)
    house = [[-0.145, -0.145], [12.145, -0.145], [12.145, 8.145], [-0.145, 8.145]]
    floors = [{"elevation": 0.0, "outline": [house]}, {"elevation": 2.95, "outline": [[[-9, -9], [20, -9], [20, 9]]]}]
    result, pictures = detect_ground(points, print, floors)
    assert "latest Detect" in result["notes"][0]
    assert pictures["building"].sum() * pictures["columns"].cell ** 2 == pytest.approx(12.29 * 8.29, rel=0.06)
    # Floors of another part are no guide.
    result, _ = detect_ground(points, print, [{"elevation": 0.0, "outline": [[[0, 0], [3, 0], [3, 3], [0, 3]]]}])
    assert "latest Detect" not in result["notes"][0]


def test_scan_without_ground_is_refused():
    with pytest.raises(ValueError, match="No ground"):
        detect_ground(syn.building(storeys=1, density=DENSITY), print)


def test_job_folder_round_trip(tmp_path):
    points = site(slope)
    points[::3].astype("<f4").tofile(tmp_path / "points.f32")
    shift = [[1, 0, 0, 1000], [0, 1, 0, 0], [0, 0, 1, 50]]
    (tmp_path / "job.json").write_text(json.dumps({"kind": "ground", "transform": shift}))
    run_ground(str(tmp_path))
    result = json.loads((tmp_path / "ground.json").read_text())
    outline = np.array(result["areas"][0]["outline"])
    assert outline[:, 0].min() == pytest.approx(990, abs=0.4) and 48 < outline[:, 2].min() < 51
    page = (tmp_path / "ground.html").read_text(encoding="utf-8")
    assert "<svg" in page and "nan" not in re.sub('base64,[^"]*', "", page)

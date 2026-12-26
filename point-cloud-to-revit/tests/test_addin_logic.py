import random

import pytest

from pc2rvt_addin.plan import (
    ROOF_WORDS,
    WALL_WORDS,
    clean_loop,
    column_outline,
    decimals,
    fraction_inside,
    guess_layers,
    height_groups,
    nearest,
    round_size,
    size_name,
    slope_edge,
    unused_name,
    wall_type_name,
)
from pc2rvt_addin.tiles import make_tiles, read_tile


def reader(points):
    def read(low, high):
        inside = [p for p in points if all(low[k] <= p[k] < high[k] for k in range(3))]
        return min(len(inside), 100), inside[:100]

    return read


def test_every_point_is_read_once_when_tiles_are_full():
    rng = random.Random(1)
    points = [(rng.random() * 10, rng.random() * 7, rng.random() ** 3 * 3) for _ in range(5000)]
    seen = []
    for low, high in make_tiles((0, 0, 0), (10, 7, 3), 5):
        for _, _, count, part in read_tile(low, high, reader(points), 100, 0.01):
            assert count < 100
            seen += part
    assert sorted(seen) == sorted(points)


def test_area_too_dense_to_read_completely_is_an_error():
    points = [(0.5, 0.5, 0.5)] * 200
    with pytest.raises(ValueError):
        list(read_tile((0, 0, 0), (1, 1, 1), reader(points), 100, 0.1))


def test_nearest():
    assert nearest(0.11, [0.09, 0.1, 0.2], lambda v: v) == 0.1
    assert nearest(1, [], lambda v: v) is None


def test_clean_loop():
    square = [(0, 0), (0, 0.001), (1, 0), (1, 1), (0, 1), (0.001, 0)]
    assert clean_loop(square, 0.01) == [(0, 0), (1, 0), (1, 1), (0, 1)]
    assert clean_loop([(0, 0), (1, 0), (1, 0.001)], 0.01) is None


def test_fraction_inside():
    assert fraction_inside([(0, 0, 0), (5, 0, 0)], (-1, -1, -1), (1, 1, 1), 0) == 0.5


def test_slope_edge_is_the_lowest_level_side():
    # An L-shaped plane falling towards -Y, with eaves at two heights.
    outline = [(0, 0, 3), (4, 0, 3), (4, 2, 4), (8, 2, 4), (8, 6, 6), (0, 6, 6)]
    points, side, z = slope_edge(outline, (0, -1))
    assert points == outline and side == 0 and z == 3
    points, side, z = slope_edge(outline[::-1], (0, -1))
    assert points[side][2] == points[side + 1][2] == z == 3


def test_slope_edge_is_made_at_a_pointed_corner():
    outline = [(0, 0, 3), (4, 4, 5), (-4, 4, 5)]
    points, side, z = slope_edge(outline, (0, -1))
    a, b = points[side], points[side + 1]
    assert len(points) == 4
    assert a[1] == pytest.approx(0.1) and b[1] == pytest.approx(0.1)
    assert z == pytest.approx(3.05)


def test_equal_doors_share_a_type_name():
    sizes = [[round_size(v) for v in door] for door in ((0.822, 2.041), (0.818, 2.038))]
    assert size_name("Single", sizes[0]) == size_name("Single", sizes[1]) == "Single 820 x 2040 mm (scan)"


def test_column_outline_turns_with_the_building():
    column = {"centre": (10, 20), "width": 0.6, "depth": 0.2, "angle": 1.5707963, "round": False}
    corners = column_outline(column)
    assert corners[0] == pytest.approx((10.1, 19.7))
    assert corners[2] == pytest.approx((9.9, 20.3))
    ring = column_outline(dict(column, width=0.4, depth=0.4, round=True))
    assert all(((x - 10) ** 2 + (y - 20) ** 2) ** 0.5 == pytest.approx(0.2) for x, y in ring)


def test_roofs_of_about_the_same_height_share_a_level():
    heights = [8.42, 5.57, 5.06, 5.12, 6.16, 6.18]
    assert height_groups(heights, 0.6) == [(5.06, [2, 3, 1]), (6.16, [4, 5]), (8.42, [0])]
    assert height_groups([], 0.6) == []


def test_unused_name():
    assert unused_name("Roof", ["Level 1"]) == "Roof"
    assert unused_name("Roof", ["Roof", "Roof 2"]) == "Roof 3"


def test_wall_types_are_named_after_their_thickness():
    assert wall_type_name(round_size(0.1124)) == "Existing 110 mm"
    assert wall_type_name(round_size(0.2876)) == "Existing 290 mm"


def test_whole_numbers_from_the_browser_become_decimals():
    # IronPython 2.7 cannot format 1 with two decimals.
    data = {"walls": [{"confidence": 1, "start": [0, 2.5], "under_roof": [0, 3], "thickness_measured": True}], "engine": "1"}
    wall = decimals(data)["walls"][0]
    assert [type(v) for v in [wall["confidence"]] + wall["start"]] == [float] * 3
    assert [type(v) for v in wall["under_roof"]] == [int] * 2
    assert wall["thickness_measured"] is True and decimals(data)["engine"] == "1"


def test_survey_layers_are_guessed_from_their_names():
    names = ["BUILDING", "Bldg Text", "RETAINING WALL", "V-ROOF-GUTTER", "RIDGE", "Roof Heights", "FENCE", "TREE"]
    assert guess_layers(names, WALL_WORDS) == ["BUILDING"]
    assert guess_layers(names, ROOF_WORDS) == ["V-ROOF-GUTTER", "RIDGE"]

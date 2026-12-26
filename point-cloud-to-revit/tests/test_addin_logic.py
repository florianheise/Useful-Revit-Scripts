import random

import pytest

from pc2rvt_addin.plan import clean_loop, fraction_inside, nearest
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

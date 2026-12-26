import numpy as np
import pytest

import synthetic as syn
from pc2rvt.ceilings import Ceiling
from pc2rvt.framing import _porches, _simplest, frame
from pc2rvt.geometry import Grid, inside, polygon_area
from pc2rvt.roofs import Plane

PITCH, EAVES, OVER = 0.5, 3.0, 0.5
ROOMS = np.array([[0, 0], [10, 0], [10, 4], [8, 4], [8, 10], [0, 10.0]])  # a porch fills the corner
SQUARE = np.array([[0, 0], [10, 0], [10, 10], [0, 10.0]])


def scanned(faces):
    """What a scanner sees of the given slopes."""
    rng = np.random.default_rng(3)
    found = []
    for plane, loop, _ in faces:
        corners = np.column_stack([loop, plane.z(loop)])
        points = syn.polygon(rng, corners, 300) + rng.normal(0, 0.005, (1, 3))
        found.append(Plane(plane.a, plane.b, plane.c, points))
    return found


def top(roof):
    return max(float(plane.z(loop).max()) for plane, loop, _ in roof[0])


def test_roof_reaches_the_ridge_that_the_scan_shows():
    faces = frame(SQUARE, [], PITCH, EAVES)[0]
    west = [f for f in faces if f[0].a > 0.4]
    apex = EAVES + PITCH * (5 + OVER)
    # Over the rooms alone, the slope would be cut off below its ridge.
    assert top(frame(ROOMS, scanned(west))) < apex - 0.2
    roof, shape = _simplest(ROOMS, scanned(west), [])
    assert top(roof) == pytest.approx(apex, abs=0.05)
    assert polygon_area(shape) == pytest.approx(100, abs=0.1)


def test_roof_that_was_seen_whole_keeps_its_corner():
    roof, shape = _simplest(ROOMS, scanned(frame(ROOMS, [], PITCH, EAVES)[0]), [])
    assert polygon_area(shape) == pytest.approx(polygon_area(ROOMS), abs=0.1)


class _Storey:
    def __init__(self, z):
        self.floor = type("Floor", (), {"z": z})


def test_roof_covers_porches_but_not_the_strip_under_the_eaves():
    grid = Grid(np.zeros(2), np.array([10.0, 10.0]), 0.1, 2.0)
    xy = grid.origin + (np.stack(np.indices(grid.shape), axis=-1).reshape(-1, 2) + 0.5) * grid.cell
    rooms = inside(ROOMS, xy).reshape(grid.shape)
    porch = np.array([[8, 4], [10.5, 4], [10.5, 10.5], [8, 10.5]])
    strip = np.array([[-0.5, 0], [0, 0], [0, 10], [-0.5, 10]])
    soffits = [Ceiling([loop], 2.9, 1.0, True) for loop in (porch, strip)]
    more = _porches(soffits, [_Storey(0.0)], np.eye(2), grid, xy, rooms)
    assert more.sum() * grid.cell**2 == pytest.approx(12, abs=1.2)
    assert not (more & (xy[:, 0] < 0).reshape(grid.shape)).any()
    # Under a balcony there is a floor and no roof.
    assert not _porches(soffits, [_Storey(0.0), _Storey(3.1)], np.eye(2), grid, xy, rooms).any()

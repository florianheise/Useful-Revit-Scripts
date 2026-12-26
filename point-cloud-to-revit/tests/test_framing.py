import numpy as np
import pytest

import synthetic as syn
from pc2rvt.ceilings import Ceiling
from pc2rvt.framing import _gutter, _porches, _simplest, frame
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


def test_roof_goes_down_to_the_gutter_past_tiles_that_were_not_scanned():
    # The lowest tiles are missing. The gutter behind them is in line with the slope.
    faces = frame(SQUARE, [], PITCH, EAVES)[0]
    south = scanned([f for f in faces if f[0].b > 0.4])[0]
    south.points = south.points[south.points[:, 2] > EAVES + 0.4]
    rng = np.random.default_rng(4)
    gutter = syn.level_area(rng, 0, -OVER - 0.05, 10, -OVER + 0.05, EAVES, 600)
    leaves = syn.level_area(rng, 0, -OVER + 0.05, 10, 0.3, EAVES - 0.1, 300)
    fence = syn.level_area(rng, 0, -OVER - 0.65, 10, -OVER - 0.55, EAVES - 0.3, 600)
    assert _gutter(south, np.vstack([south.points, leaves])) is None
    south.gutter = _gutter(south, np.vstack([south.points, gutter, leaves, fence]))
    assert south.gutter == pytest.approx(EAVES, abs=0.07)
    roof = frame(SQUARE, [south])
    low = np.vstack([loop for _, loop, _ in roof[0]]).min(axis=0)
    assert low == pytest.approx([-OVER, -OVER], abs=0.15)

"""The layout of a roof as an aerial picture shows it."""

import base64

import numpy as np
import pytest

from pc2rvt.aerial import Picture, Shape, arrange
from pc2rvt.geometry import inside, polygon_area
from pc2rvt.markup import lay_out
from pc2rvt.roofs import Plane

CELL = 0.08
PITCH, EAVES = 0.5, 2.7
LIGHT = np.array([0.8, 0.6])


def box(x0, y0, x1, y1):
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], float)


def turned(xy, angle):
    c, s = np.cos(angle), np.sin(angle)
    return np.asarray(xy, float) @ np.array([[c, s], [-s, c]])


def photo(roofs, sheets=(), angle=0.0, off=(0.0, 0.0), low=(-6, -6), high=(20, 26)):
    """Pixels, north first, of tiled roofs and ribbed sheet roofs in the sun, on a lawn."""
    size = ((np.array(high) - low) / CELL).astype(int)
    x, y = (low[k] + (np.arange(size[k]) + 0.5) * CELL for k in (0, 1))
    at = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 2) - off
    rng = np.random.default_rng(1)
    colour = np.array([90.0, 120, 70]) + rng.normal(0, 12, (len(at), 1))
    for outline in sheets:
        on = inside(turned(outline, angle), at)
        across = at[on] @ turned([[1, 0]], angle)[0]
        colour[on] = 170 + 30 * np.sign(np.sin(2 * np.pi * across / 0.4))[:, None]
    for shape in roofs:
        for k, loop in shape.faces():
            on = inside(turned(loop, angle), at)
            sun = 1 + 0.35 * turned(shape.normal[k][None], angle)[0] @ LIGHT
            colour[on] = np.array([170.0, 90, 60]) * sun + rng.normal(0, 12, (on.sum(), 1))
    return np.clip(colour, 0, 255).astype(np.uint8).reshape(size[1], size[0], 3)[::-1], np.array(low, float)


def as_detected(shape, angle=0.0, seen=0.0):
    roofs = []
    for k, loop in shape.faces():
        z = EAVES + PITCH * (shape.far[k] - loop @ shape.normal[k])
        roofs.append(
            {
                "outline": np.column_stack([turned(loop, angle), z]).tolist(),
                "slope": PITCH,
                "downhill": turned(shape.normal[k][None], angle)[0].tolist(),
                "scanned_face": "top",
                "thickness": None,
                "eaves": EAVES,
                "seen": seen,
            }
        )
    return roofs


def storey(outline, inner=(), angle=0.0):
    sides = list(zip(outline, np.roll(outline, -1, axis=0))) + list(inner)
    walls = [{"start": a.tolist(), "end": b.tolist(), "middle": None} for a, b in (turned(s, angle) for s in sides)]
    return {"elevation": 0.0, "height": 2.4, "walls": walls, "floors": [[turned(outline, angle).tolist()]]}


def scanned(shape, k, angle):
    """Slope k of a roof as the scan shows it."""
    loop = dict(shape.faces())[k]
    rng = np.random.default_rng(0)
    xy = loop.min(axis=0) + rng.random((4000, 2)) * np.ptp(loop, axis=0)
    xy = xy[inside(loop, xy)]
    z = EAVES + PITCH * (shape.far[k] - xy @ shape.normal[k])
    a, b = -PITCH * turned(shape.normal[k][None], angle)[0]
    return Plane(float(a), float(b), EAVES + PITCH * float(shape.far[k]), np.column_stack([turned(xy, angle), z]))


@pytest.mark.parametrize("angle", [0.0, 0.3])
def test_separate_roofs_with_a_low_one_between(angle):
    # Detect took it for one long roof. Really there are two pyramids with a sheet roof between.
    whole = Shape.of(box(-0.5, -0.5, 8.5, 20.5))
    south, north = Shape.of(box(-0.5, -0.5, 8.5, 8.5)), Shape.of(box(-0.5, 13.5, 6.5, 20.5))
    inner = [np.array(line, float) for line in ([[0, 8], [8, 8]], [[0, 14], [8, 14]], [[6, 14], [6, 20]])]
    rooms = storey(box(0, 0, 8, 20), inner, angle)
    # The picture is off by 0.4 m, and that must not move the roofs.
    pixels, origin = photo([south, north], [box(-0.3, 8.5, 8.3, 13.5)], angle, off=(0.4, -0.2), low=(-14, -6))
    found = arrange([scanned(south, 0, angle)], [rooms], as_detected(whole, angle), Picture(pixels, origin, CELL))

    assert sorted(found["replaced"]) == [0, 1, 2, 3]
    assert [part["kind"] for part in found["parts"][:2]] == ["hip", "hip"]
    steep = [roof for roof in found["roofs"] if roof["slope"] > 0.3]
    low = [roof for roof in found["roofs"] if roof["slope"] < 0.1]
    assert len(steep) == 8 and low
    corners = turned(np.vstack([np.array(roof["outline"])[:, :2] for roof in steep]), -angle)
    for shape in (south, north):
        for corner in shape.outline():
            assert np.hypot(*(corners - corner).T).min() < 0.08
    assert max(np.array(roof["outline"])[:, 2].max() for roof in steep) == pytest.approx(EAVES + PITCH * 4.5, abs=0.05)
    # The scan of one slope is found again in it.
    assert max(roof["seen"] for roof in steep) > 0.6
    # The sheets of the low roof fall along their ribs, and it clears the ceiling.
    largest = max(low, key=lambda roof: polygon_area(np.array(roof["outline"])[:, :2]))
    assert abs(np.dot(largest["downhill"], turned([[0, 1]], angle)[0])) > 0.99
    assert np.array(largest["outline"])[:, 2].min() == pytest.approx(2.6, abs=0.01)


def test_a_roof_that_the_picture_bears_out_stays():
    loop = np.array([[-0.5, -0.5], [12.5, -0.5], [12.5, 7.5], [6.5, 7.5], [6.5, 14.5], [-0.5, 14.5]])
    shape = Shape.of(loop)
    rooms = storey(np.array([[0, 0], [12, 0], [12, 7], [6, 7], [6, 14], [0, 14]], float))
    pixels, origin = photo([shape])
    found = arrange([], [rooms], as_detected(shape), Picture(pixels, origin, CELL))
    assert found["roofs"] == [] and found["replaced"] == []
    assert [part["kind"] for part in found["parts"]] == ["kept"]


def test_gables_are_recognised():
    loop = box(-0.5, -0.5, 8.5, 14.5)
    real = Shape.of(loop, np.array([True, False, True, False]))
    pixels, origin = photo([real])
    found = arrange([], [storey(box(0, 0, 8, 14))], as_detected(Shape.of(loop)), Picture(pixels, origin, CELL))
    assert [part["kind"] for part in found["parts"]] == ["gable"]
    assert len(found["roofs"]) == 2


def test_a_picture_of_something_else_changes_nothing():
    pixels, origin = photo([])
    roofs = as_detected(Shape.of(box(-0.5, -0.5, 8.5, 14.5)))
    found = arrange([], [storey(box(0, 0, 8, 14))], roofs, Picture(pixels, origin, CELL))
    assert found["replaced"] == []


def test_without_a_pitched_roof_there_is_nothing_to_lay_out():
    pixels, origin = photo([])
    with pytest.raises(ValueError, match="no pitched roof"):
        arrange([], [storey(box(0, 0, 8, 14))], [], Picture(pixels, origin, CELL))


def test_the_page_sends_plain_pixels():
    import threading

    class Server:
        looking, seen = threading.Lock(), 0

        def slopes(self):
            return []

    pixels, origin = photo([])
    picture = {
        "pixels": base64.b64encode(pixels.tobytes()).decode(),
        "width": pixels.shape[1],
        "height": pixels.shape[0],
        "origin": origin.tolist(),
        "cell": CELL,
    }
    rooms, roofs = [storey(box(0, 0, 8, 14))], as_detected(Shape.of(box(-0.5, -0.5, 8.5, 14.5)))
    assert lay_out(Server(), rooms, roofs, picture)["replaced"] == []
    with pytest.raises(ValueError, match="damaged"):
        lay_out(Server(), rooms, roofs, dict(picture, width=7))

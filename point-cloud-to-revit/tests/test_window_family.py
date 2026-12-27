import copy
import sys

import pytest

import fake_family as fake
from pc2rvt_addin import FEET
from pc2rvt_addin.plan import fit_panes, sill_above, split_panes, turned_window


def pane(x0, x1, z0, z1, front=0.08):
    return {"low": [x0, z0], "high": [x1, z1], "front": front, "back": front + 0.05, "glass": front + 0.025}


def window(width, height, panes, **changes):
    return dict(
        {
            "width": width, "height": height, "panes": panes, "wall_thickness": 0.2, "seen_from": "inside",
            "trim_inside": None, "trim_outside": None, "notes": [],
        },
        **changes
    )


SLIDING = window(1.812, 1.031, [pane(0.061, 0.881, 0.06, 0.972, 0.09), pane(0.932, 1.75, 0.062, 0.97, 0.12)])
THREE = window(
    2.4, 1.2, [pane(0.05, 0.75, 0.05, 1.15), pane(0.83, 1.58, 0.05, 1.15), pane(1.66, 2.35, 0.05, 0.5), pane(1.66, 2.35, 0.58, 1.15)]
)


@pytest.fixture
def windows():
    before = dict(sys.modules)
    fake.install()
    for name in [n for n in sys.modules if n.startswith("pc2rvt_addin.")]:
        if name.split(".")[1] in ("doors", "windows", "families", "roofs"):
            del sys.modules[name]
    from pc2rvt_addin import windows

    yield windows
    for name in [n for n in sys.modules if n not in before]:
        del sys.modules[name]


def make(windows, folder, document, measured, width, height):
    app = fake.Thing(NewFamilyDocument=lambda template: document)
    report = windows.create_window(
        app, fake.Document(), "Metric Window.rft", copy.deepcopy(measured), width, height, 0.9, "Existing Window", "size", str(folder)
    )
    assert document.closed
    return report


def boxes(document, subcategory):
    """Solids of a subcategory as (x0, x1, y0, y1, z0, z1) in mm."""
    return sorted(
        tuple(round(v * FEET * 1000) for v in e.sides + sorted((e.StartOffset, e.EndOffset)))
        for e in document.elements
        if isinstance(e, fake.Extrusion) and subcategory in str(e.Subcategory)
    )


def area(solids):
    return sum((b[1] - b[0]) * (b[5] - b[4]) for b in solids)


@pytest.mark.parametrize("outside", [0.25, -0.25])
def test_sliding_window(windows, tmp_path, outside):
    document = fake.Document(outside, -outside, kind="WINDOW")
    report = make(windows, tmp_path, document, SLIDING, 1.81, 1.03)
    assert not any("did not follow" in line for line in report)
    glass = boxes(document, "Glass")
    # Left as seen from inside is at -x if the inside of the wall is at -y.
    way = 1 if outside > 0 else -1
    wanted = [sorted((way * (a - 905), way * (b - 905))) for a, b in ((60, 880), (930, 1750))]
    assert sorted(b[:2] for b in glass) == sorted(tuple(w) for w in wanted)
    assert all(b[4:] == (960, 1870) for b in glass)
    # The left sash is nearer to the inside.
    left = next(b for b in glass if list(b[:2]) == wanted[0])
    right = next(b for b in glass if list(b[:2]) == wanted[1])
    inside = round(-outside * FEET * 1000)
    assert abs(abs((left[2] + left[3]) / 2 - inside) - 115) <= 1
    assert abs(abs((right[2] + right[3]) / 2 - inside) - 145) <= 1


def test_bars_follow_the_size(windows, tmp_path):
    document = fake.Document(kind="WINDOW")
    report = make(windows, tmp_path, document, THREE, 2.4, 1.2)
    assert not any("did not follow" in line for line in report)
    glass, frame = boxes(document, "Glass"), boxes(document, "Frame")
    assert len(glass) == 4
    # Glass and frame fill the opening, and do not overlap.
    assert area(glass) + area(frame) == pytest.approx(2400 * 1200, rel=1e-3)

    manager = document.FamilyManager
    for k, size in ((0, 3.0), (1, 1.5), (2, 0.6)):
        manager.Set(manager.Parameters[k], size / FEET)
    document.Regenerate()
    glass, frame = boxes(document, "Glass"), boxes(document, "Frame")
    assert area(glass) + area(frame) == pytest.approx(3000 * 1500, rel=2e-3)
    assert min(b[0] for b in glass) == -1450 and max(b[1] for b in glass) == 1450
    assert min(b[4] for b in frame) == 600 and max(b[5] for b in frame) == 2100


def test_architraves_and_the_scanned_side(windows, tmp_path):
    trim = {"width": 0.066, "projection": 0.018, "bottom": True}
    document = fake.Document(kind="WINDOW")
    seen = window(0.61, 0.61, [pane(0.05, 0.56, 0.05, 0.56)], trim_inside=trim, seen_from="outside")
    make(windows, tmp_path, document, seen, 0.61, 0.61)
    trims = [b for b in boxes(document, "Frame") if b[0] == -371 or b[1] == 371]
    assert len(trims) == 2 and all(b[4:] == (834, 1576) for b in trims)
    inside = round(-0.25 * FEET * 1000)
    assert all(b[2:4] == (inside - 18, inside) for b in trims)
    # Scanned from outside, the glass keeps its distance from the outside face: 200 - 105 mm.
    glass = boxes(document, "Glass")[0]
    assert abs(76 - (glass[2] + glass[3]) / 2 - 95) <= 1


def test_uneven_panes(windows, tmp_path):
    # One pane does not start in line with the others, and no straight bar divides the second window.
    document = fake.Document(kind="WINDOW")
    uneven = window(1.2, 1.2, [pane(0.05, 1.15, 0.05, 0.4), pane(0.12, 1.15, 0.48, 1.15)])
    report = make(windows, tmp_path, document, uneven, 1.2, 1.2)
    assert not any("did not follow" in line for line in report)
    assert len(boxes(document, "Glass")) == 2
    wheel = [pane(0.05, 0.7, 0.05, 0.4), pane(0.8, 1.15, 0.05, 0.7), pane(0.5, 1.15, 0.8, 1.15), pane(0.05, 0.4, 0.5, 1.15),
             pane(0.5, 0.7, 0.5, 0.7)]
    document = fake.Document(kind="WINDOW")
    report = make(windows, tmp_path / "2", document, window(1.2, 1.2, wheel), 1.2, 1.2)
    assert any("one pane" in line for line in report)
    assert len(boxes(document, "Glass")) == 1


def test_template_without_a_sill_is_refused(windows, tmp_path):
    with pytest.raises(ValueError):
        document = fake.Document(kind="WINDOW")
        document.elements = [e for e in document.elements if not isinstance(e, fake.Dimension)]
        make(windows, tmp_path, document, SLIDING, 1.81, 1.03)


def test_turning_a_window_twice_changes_nothing():
    twice = turned_window(turned_window(SLIDING))
    assert twice["seen_from"] == "inside"
    for a, b in zip(twice["panes"], SLIDING["panes"]):
        assert a["low"] == pytest.approx(b["low"]) and a["front"] == pytest.approx(b["front"])
    once = turned_window(SLIDING)["panes"][0]
    assert once["low"][0] == pytest.approx(1.812 - 0.881) and once["front"] == pytest.approx(0.2 - 0.14)


def test_panes_line_up_and_split():
    panes = fit_panes(THREE, 2.41, 1.2)
    assert panes[0]["low"] == pytest.approx([0.055, 0.05])
    part = split_panes(panes, (0, 0), (2.41, 1.2))
    assert part[0] == "split" and part[1] == 0


def test_sill_counts_from_the_nearest_level_below():
    assert sill_above(3.92, [0.0, 3.02, 6.0]) == pytest.approx(0.9)
    assert sill_above(3.92, [5.0]) is None

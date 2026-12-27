import pytest

import fake_stairs as fake
import stairs_made as made
from pc2rvt.stairs import detect_stairs
from pc2rvt_addin.stair_plan import choose_levels, off_place, stair_label

FEET = fake.FEET


@pytest.fixture(scope="module")
def addin():
    return fake.install()


@pytest.fixture(scope="module")
def found():
    """Detected once, as {name: stair}."""
    shapes = {"U": made.with_landing, "quarter": made.quarter_winder, "curved": made.curved, "straight": made.straight}
    return {name: detect_stairs(shape(), (), lambda *_: None)["stairs"][0] for name, shape in shapes.items()}


def create(addin, doc, stair, railing=False, rise=0.19, going=0.25):
    chosen = fake.StairsType(doc, "Timber", rise, going)
    rails = fake.RailingType(doc, "Rail") if railing else None
    report = addin.create_stairs(doc, {stair_label(1, stair): stair}, chosen, rails)
    assert doc.open == 0 and doc.scope is None
    return report


def test_flights_and_landing(addin, found):
    doc = fake.Document((0.0, 2.7))
    report = create(addin, doc, found["U"], railing=True)
    (stairs,) = doc.stairs()
    assert [(r.kind, r.bottom, r.ActualRisersNumber) for r in stairs.runs] == [("straight", 0, 8), ("straight", 8, 8)]
    assert stairs.landings == [("sketched", 8)]
    assert stairs.Height * FEET == pytest.approx(2.72, abs=0.005) and stairs.type.name == "Timber"
    assert doc.railings[0][0] is stairs
    assert report[0] == "Created 1 stair." and len(report) == 2


def test_run_that_comes_out_a_riser_short_is_corrected(addin, found):
    doc = fake.Document()
    doc.ends_with_riser = False
    create(addin, doc, found["straight"])
    assert doc.stairs()[0].ActualRisersNumber == 16 and doc.stairs()[0].runs[0].kind == "straight"


def test_run_in_another_place_is_sketched(addin, found):
    doc = fake.Document()
    doc.shift = 0.3
    report = create(addin, doc, found["straight"])
    (run,) = doc.stairs()[0].runs
    assert run.kind == "sketched" and run.ActualRisersNumber == 16
    assert any("sketched run" in line for line in report)


def test_winders_are_sketched_and_curves_are_spirals(addin, found):
    for name, kind, risers in (("quarter", "sketched", 14), ("curved", "spiral", 15)):
        doc = fake.Document()
        create(addin, doc, found[name])
        (run,) = doc.stairs()[0].runs
        assert (run.kind, run.ActualRisersNumber) == (kind, risers)


def test_steep_stair_gets_a_type_that_allows_it(addin, found):
    doc = fake.Document()
    create(addin, doc, found["straight"], rise=0.15, going=0.30)
    made_type = doc.stairs()[0].type
    assert made_type.name == "Timber (scan)"
    assert made_type.MaxRiserHeight * FEET >= 0.175 and made_type.MinTreadDepth * FEET <= 0.25


def test_no_level_near_the_top(addin, found):
    doc = fake.Document((0.0, 6.0))
    report = create(addin, doc, found["straight"])
    assert doc.stairs()[0].Height * FEET == pytest.approx(2.8, abs=0.005)
    assert any("height of its own" in line for line in report)


def test_refused_landing_falls_back_to_revits_own(addin, found):
    doc = fake.Document()
    doc.refuse_landing = True
    report = create(addin, doc, found["U"])
    assert doc.stairs()[0].landings == [("automatic", None)]
    assert any("Revit's own shape" in line for line in report)


def test_one_level_is_not_enough(addin, found):
    doc = fake.Document((0.0,))
    report = create(addin, doc, found["straight"])
    assert not doc.stairs() and "two levels" in report[1]


def test_choose_levels():
    assert choose_levels(0.02, 2.8, [3.0, 0.0, 6.0]) == (1, 0, True)
    assert choose_levels(0.0, 1.4, [3.0, 0.0]) == (1, 0, False)
    assert choose_levels(3.0, 5.7, [3.0, 0.0]) == (1, 0, False)


def test_off_place():
    square = [(0, 0), (0, 1), (2, 1), (2, 0)]
    assert off_place(square, square[::-1]) == 0
    assert off_place(square, [(x + 0.1, y) for x, y in square]) == pytest.approx(0.1)

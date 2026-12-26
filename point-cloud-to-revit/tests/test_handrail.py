import json
import math

import numpy as np
import pytest

from handrails import AROUND, FRONT, ROUND_42, balcony, balustrade, bar, wall_rail
from pc2rvt.geometry import thin
from pc2rvt.handrail import detect_handrail, run
from pc2rvt.section import box_outline, fit_section
from pc2rvt_addin.railing_plan import (
    describe,
    profile_name,
    profile_parts,
    rail_roles,
    set_out,
    support_layout,
    tidy,
    type_name,
    with_height,
)

STAIR = 0.65


def quiet(*_):
    pass


def detect(points):
    return detect_handrail(points, quiet)[0]


def scattered(outline, part=(0, 360), noise=0.0015):
    """Points on a section, of which only some directions were scanned."""
    rng = np.random.default_rng(3)
    ends = np.roll(outline, -1, axis=0)
    lengths = np.hypot(*(ends - outline).T)
    pick = rng.choice(len(outline), 3000, p=lengths / lengths.sum())
    points = outline[pick] + (ends - outline)[pick] * rng.random((3000, 1))
    angle = np.degrees(np.arctan2(points[:, 1], points[:, 0]))
    points = points[(angle - part[0]) % 360 <= part[1] - part[0]]
    return points + rng.normal(0, noise, points.shape) + [0.3, 0.9]


@pytest.mark.parametrize("part", [(0, 360), (-20, 200), (30, 200)])
def test_round_section_is_measured_from_one_side(part):
    found = fit_section(scattered(ROUND_42, part))
    assert found["shape"] == "round"
    assert found["width"] == pytest.approx(0.0424, abs=0.002)
    assert found["centre"] == pytest.approx([0.3, 0.9], abs=0.001)


def test_other_sections():
    found = fit_section(scattered(bar(0.065, 0.042)))
    assert found["shape"] == "rectangle"
    assert (found["width"], found["height"]) == pytest.approx((0.065, 0.042), abs=0.002)
    found = fit_section(scattered(box_outline(0.06, 0.03, 0.015)))
    assert found["shape"] == "oval"
    assert (found["width"], found["height"]) == pytest.approx((0.06, 0.03), abs=0.002)


def test_moulded_section_is_traced():
    half = [(0.035, -0.02), (0.035, 0), (0.02, 0.008), (0.02, 0.02), (0, 0.027)]
    outline = np.array(half + [(-x, y) for x, y in half[-2::-1]])
    found = fit_section(scattered(outline))
    assert found["shape"] == "traced"
    assert (found["width"], found["height"]) == pytest.approx((0.07, 0.047), abs=0.003)


@pytest.mark.parametrize("slope, scanners", [(0, FRONT), (STAIR, [(0.3, -2.2, 1.8), (1.8, -2, 2.8)])])
def test_handrail_on_a_wall(slope, scanners):
    result = detect(wall_rail(slope=slope).scan(scanners, turn=33, shift=(100, 50, 3)))
    assert result["kind"] == "wall"
    assert abs(result["slope"]) == pytest.approx(math.degrees(math.atan(slope)), abs=0.3)
    (rail,) = result["rails"]
    assert rail["shape"] == "round"
    assert rail["width"] == pytest.approx(0.0424, abs=0.003)
    assert rail["top"] == pytest.approx(0.9, abs=0.008)
    assert rail["clearance"] == pytest.approx(0.05, abs=0.004)


@pytest.mark.parametrize("slope", [0, STAIR])
def test_balustrade_with_balusters(slope):
    scanners = [(0.3, -2.2, 1.8), (1.7, 2, 2.8)] if slope else AROUND
    result = detect(balustrade(slope=slope).scan(scanners, turn=25))
    assert result["kind"] == "balusters"
    (rail,) = result["rails"]
    assert (rail["shape"], rail["role"]) == ("rectangle", "top")
    assert (rail["width"], rail["height"]) == pytest.approx((0.065, 0.042), abs=0.004)
    assert rail["top"] == pytest.approx(1.0, abs=0.008)
    assert result["balusters"]["width"] == pytest.approx(0.016, abs=0.002)
    assert result["balusters"]["spacing"] == pytest.approx(0.115, abs=0.002)
    assert result["posts"] is None


def test_posts_balusters_and_bottom_rail_are_told_apart():
    scene = balustrade(post=bar(0.05), bottom_rail=bar(0.04))
    result = detect(scene.scan(AROUND, turn=5))
    assert [rail["role"] for rail in result["rails"]] == ["top", "rail"]
    assert result["posts"]["count"] == 3
    assert result["posts"]["width"] == pytest.approx(0.05, abs=0.003)
    assert result["balusters"]["width"] == pytest.approx(0.016, abs=0.002)
    pattern, ends = set_out(result)
    assert ends and [what for what, _ in pattern] == ["baluster"] * 7 + ["post"]
    assert sum(step for _, step in pattern) == pytest.approx(0.97, abs=0.01)


def test_posts_with_a_handrail_beside():
    scene = balustrade(baluster=None, post=bar(0.05))
    scene.rail(ROUND_42, -0.1, 0.85)
    result = detect(scene.scan(AROUND, turn=5))
    assert result["kind"] == "posts"
    top, hands, others = rail_roles(result)
    assert top["shape"] == "rectangle" and not others
    assert abs(hands[0]["offset"]) == pytest.approx(0.1, abs=0.003)


def test_cap_on_a_solid_panel():
    scene = balustrade(baluster=None, top=bar(0.15, 0.04))
    scene.plane((0, 0.05, 0), (0, 0, 0.96), (2, 0, 0))
    scene.plane((0, -0.05, 0), (2, 0, 0), (0, 0, 0.96))
    result = detect(scene.scan(AROUND, turn=5))
    assert result["kind"] == "panel"
    top = result["rails"][0]
    assert top["shape"] == "rectangle"
    assert (top["width"], top["height"]) == pytest.approx((0.15, 0.04), abs=0.005)


def test_profile_stops_above_close_balusters():
    result = detect(balustrade(baluster=bar(0.04), spacing=0.12).scan(AROUND, turn=5))
    assert result["kind"] == "balusters"
    top = result["rails"][0]
    assert top["shape"] == "rectangle"
    assert (top["width"], top["height"]) == pytest.approx((0.065, 0.042), abs=0.005)


def test_tube_on_a_wall_seen_only_from_above():
    result = detect(wall_rail().scan([(0.3, -1.0, 2.4)]))
    assert result["kind"] == "wall"
    assert result["rails"][0]["shape"] == "round"
    assert result["rails"][0]["width"] == pytest.approx(0.0424, abs=0.004)


def test_wall_brackets_are_found():
    for slope, scanners in ((0, FRONT), (STAIR, [(0.3, -2.2, 1.8), (1.8, -2, 2.8)])):  # 12 degrees cuts the wall in two
        rail = detect(wall_rail(slope=slope).scan(scanners, turn=12))["rails"][0]
        assert rail["supports"]["count"] == 3
        assert rail["supports"]["spacing"] == pytest.approx(0.7, abs=0.01)
        assert support_layout(rail, False) == ("distance", rail["supports"]["spacing"], True)


def test_no_brackets_where_there_are_none():
    scene = wall_rail()
    scene.points, scene.normals = scene.points[:3], scene.normals[:3]
    rail = detect(scene.scan(FRONT))["rails"][0]
    assert rail["supports"] is None
    assert support_layout(rail, False) == ("distance", 1.0, False)
    assert support_layout(rail, True) == ("posts", None, True)


def test_railing_on_a_low_wall():
    result = detect(balcony().scan(AROUND, turn=5))
    assert result["kind"] == "posts"
    assert [rail["top"] for rail in result["rails"]] == pytest.approx([1.0, 0.81, 0.62], abs=0.008)
    assert result["low_wall"] == pytest.approx(0.4, abs=0.02)
    assert result["posts"]["count"] == 2


def test_coarse_scan_gives_heights_and_posts_but_no_section():
    points = thin(balcony().scan(AROUND, turn=5), 0.05)
    result = detect(points)
    assert [rail["top"] for rail in result["rails"]] == pytest.approx([1.0, 0.81, 0.62], abs=0.02)
    assert all(rail["assumed"] for rail in result["rails"])
    assert result["posts"]["count"] == 2
    assert result["low_wall"] == pytest.approx(0.4, abs=0.08)
    assert "assumed" in profile_name(result["rails"][0]) and "assumed" in type_name(result)
    assert "too coarse" in result["notes"][0]


def test_only_a_wall_is_no_handrail():
    scene = wall_rail()
    scene.points, scene.normals = scene.points[1:3], scene.normals[1:3]
    with pytest.raises(ValueError, match="No rail was found"):
        detect(scene.scan(FRONT))


def test_job_folder(tmp_path):
    points = balustrade().scan(AROUND).astype("<f4")
    points.tofile(tmp_path / "points.f32")
    same = [[1, 0, 0, 5], [0, 1, 0, 6], [0, 0, 1, 7]]
    (tmp_path / "job.json").write_text(json.dumps({"transform": same, "kind": "handrail"}))
    run(str(tmp_path), quiet)
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["kind"] == "balusters"
    page = (tmp_path / "preview.html").read_text(encoding="utf-8")
    assert "Balustrade with balusters" in page and "nan" not in page.split("base64")[0]


def rail(shape, width, height, radius=0.0, outline=()):
    return {"shape": shape, "width": width, "height": height, "radius": radius, "outline": outline,
            "role": "top", "top": 1.0, "offset": 0.001, "supports": None}


@pytest.mark.parametrize(
    "shape",
    [
        rail("round", 0.0424, 0.0424, 0.0212),
        rail("oval", 0.06, 0.03, 0.015),
        rail("oval", 0.04, 0.04, 0.02),
        rail("rounded", 0.09, 0.045, 0.008),
        rail("rectangle", 0.065, 0.042),
        rail("traced", 0.07, 0.04, outline=[(0.035, -0.02), (0.035, 0.0), (0.0, 0.02), (-0.035, 0.0), (-0.035, -0.02)]),
    ],
)
def test_profile_is_closed_with_its_top_at_the_origin(shape):
    parts = profile_parts(shape)
    for part, following in zip(parts, parts[1:] + parts[:1]):
        assert part[2] == following[0]
        assert math.hypot(part[0][0] - part[2][0], part[0][1] - part[2][1]) > 0.0008  # Revit's shortest line
    corners = [p for part in parts for p in part if p]
    assert max(y for _, y in corners) == pytest.approx(0, abs=1e-6)
    assert min(y for _, y in corners) == pytest.approx(-shape["height"], abs=0.001)
    assert max(x for x, _ in corners) == pytest.approx(shape["width"] / 2, abs=0.001)
    area = sum(a[0] * c[1] - c[0] * a[1] for a, _, c in parts)
    assert shape["shape"] == "round" or area > 0  # counter-clockwise
    assert max(y for part in profile_parts(shape, 0.01) for _, y in part[::2]) <= 0.01 + 1e-9


def test_names_and_heights():
    result = {"kind": "rail", "rails": [rail("round", 0.0424, 0.0424)], "posts": None, "balusters": None,
              "low_wall": None}
    assert profile_name(result["rails"][0]) == "Handrail round 42 mm (scan)"
    assert type_name(with_height(result, 0.95)) == "Rail, round 42 mm, 950 mm high (scan)"
    assert describe(result)[1] == "Top rail: round 42 mm, top at 1000 mm"
    assert tidy(result)["rails"][0]["offset"] == 0
    assert result["rails"][0]["offset"] == 0.001


def test_two_posts_at_the_ends_do_not_repeat():
    posts = {"count": 2, "spacing": 1.9, "places": [0.03, 1.93]}
    result = {"posts": posts, "balusters": {"spacing": 0.1}, "length": 2.0}
    assert set_out(result) == ([("baluster", 0.1)], True)

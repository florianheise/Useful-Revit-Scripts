import json

import numpy as np
import pytest

from pc2rvt.trim import Edge, find_trim, gutter_line, gutter_outline, run, thicken
from pc2rvt.geometry import polygon_area
from pc2rvt_addin.plan import outline_parts
from pc2rvt_addin.roof_edges import sort_edges
from trim_scans import as_job, moved, outside_of, roof_line, strip
from test_roof_edges import GABLE, HIP, face

SKILLION = [face([(0, 0, 3), (6, 0, 3), (6, 4, 3.4), (0, 4, 3.4)], "a")]


def pick(faces, kind, number=0):
    return [e for e in sort_edges(faces) if e["kind"] == kind][number]


def scan(edge, *lines, density=40000, noise=0.002, part=(0.0, 1.0), seed=1):
    rng = np.random.default_rng(seed)
    points = np.vstack([strip(rng, edge, line, density, noise, part) for line in lines])
    return Edge(as_job(edge, points), points)


def nothing(edge, **more):
    return Edge(as_job(edge, [], **more), np.zeros((0, 3)))


def only(edge):
    found = find_trim([edge])
    result = found["edges"][0]
    return result, None if result["type"] is None else found["types"][result["type"]]


def fascia(top=-0.02, low=-0.2):
    return [(0, top), (0, low)]


SOFFIT = [(0, -0.2), (-0.5, -0.2)]


@pytest.mark.parametrize("shape,width,height", [
    ("quad", 0.115, 0.09), ("quad", 0.15, 0.10), ("half round", 0.15, 0.075), ("square", 0.125, 0.125), ("ogee", 0.125, 0.10),
])
def test_gutter_seen_from_the_ground(shape, width, height):
    edge = pick(GABLE, "eaves")
    result, made = only(scan(edge, outside_of(shape, width, height, 0, -0.02), [(0, -height - 0.02), (0, -0.2)], SOFFIT))
    assert result["trim"] == "gutter" and result["source"] == "scan" and not result.get("shift")
    outline = np.array(made["outline"])
    assert made["name"].lower().startswith(shape)
    assert np.ptp(outline[:, 0]) == pytest.approx(width, abs=0.008)
    assert np.ptp(outline[:, 1]) == pytest.approx(height, abs=0.008)
    assert outline[:, 1].max() == pytest.approx(-0.02, abs=0.008)


def test_gutter_seen_from_above():
    edge = pick(GABLE, "eaves")
    inside = moved(gutter_line("quad", 0.115, 0.09), 0, -0.02)[1:]
    result, made = only(scan(edge, inside, roof_line(edge)))
    assert result["trim"] == "gutter" and result["source"] == "scan"
    assert np.ptp(np.array(made["outline"])[:, 0]) == pytest.approx(0.115, abs=0.012)


def test_gutter_further_in_than_the_edge_of_the_model():
    edge = pick(GABLE, "eaves")  # falls 1 in 2
    result, made = only(scan(edge, outside_of("quad", 0.115, 0.09, -0.1, 0.03), [(-0.1, -0.06), (-0.1, -0.2)], moved(SOFFIT, -0.1)))
    assert result["shift"] == pytest.approx(-0.1, abs=0.01)
    outline = np.array(made["outline"])
    # It goes to the edge of the roof in the model, as far below the roofing as in the scan.
    assert outline[:, 0].min() == pytest.approx(0) and outline[:, 1].max() == pytest.approx(-0.02, abs=0.01)


def test_bare_fascia_with_a_soffit_is_no_gutter():
    result, _ = only(scan(pick(GABLE, "eaves"), fascia(), SOFFIT))
    assert result["trim"] is None and "without a gutter" in result["note"]


def test_brackets_and_downpipes_are_no_gutter():
    edge = pick(GABLE, "eaves")
    box = outside_of("square", 0.1, 0.1, 0, -0.02)
    rng = np.random.default_rng(1)
    brackets = [strip(rng, edge, box, part=(k / 5, k / 5 + 0.02)) for k in range(5)]
    world = np.vstack([strip(rng, edge, line) for line in (fascia(), SOFFIT)] + brackets)
    result, _ = only(Edge(as_job(edge, world), world))
    assert result["trim"] is None


def test_edges_that_were_not_scanned_get_the_gutter_of_the_others():
    eaves = [e for e in sort_edges(HIP) if e["kind"] == "eaves"]
    seen = scan(eaves[0], outside_of("quad", 0.15, 0.10, 0, -0.02), [(0, -0.12), (0, -0.2)], SOFFIT)
    found = find_trim([seen, nothing(eaves[1])])
    assert [r["source"] for r in found["edges"]] == ["scan", "assumed"]
    assert found["edges"][0]["type"] == found["edges"][1]["type"]
    result, made = only(nothing(eaves[1]))
    assert result["source"] == "assumed" and made["name"] == "Quad gutter 115 x 90 mm, 20 mm down (assumed)"


def test_coarse_scan_shows_a_gutter_but_no_size():
    edge = pick(GABLE, "eaves")
    result, made = only(scan(edge, outside_of("quad", 0.115, 0.09, 0, -0.02), fascia(-0.11), SOFFIT, density=700))
    assert result["trim"] == "gutter" and result["source"] == "assumed"
    assert made["source"] == "assumed"


def test_barge_board_and_capping():
    edge = pick(GABLE, "rake")
    result, made = only(scan(edge, [(0.025, 0.0), (0.025, -0.19)], roof_line(edge)))
    assert result["trim"] == "barge" and made["name"].startswith("Barge board 190 x 25 mm")
    capped = [(-0.12, 0.05), (0.025, 0.05), (0.025, -0.15)]
    result, made = only(scan(edge, capped, roof_line(edge, start=0.12)))
    outline = np.array(made["outline"])
    assert made["name"].startswith("Barge capping") and result["source"] == "scan"
    assert outline[:, 0].min() == pytest.approx(-0.12, abs=0.01)
    assert outline[:, 1].max() == pytest.approx(0.05, abs=0.006)
    assert np.ptp(outline[:, 1]) == pytest.approx(0.2, abs=0.01)


def test_gable_wall_flush_with_the_roof_has_no_barge():
    result, _ = only(scan(pick(GABLE, "rake"), [(0, 0), (0, -0.5)], roof_line(pick(GABLE, "rake"))))
    assert result["trim"] is None


def test_apron_flashing():
    edge = pick(SKILLION, "head")
    way = np.array(roof_line(edge)[1]) / 0.5
    wall = [(0, 0), (0, 0.5)]
    apron = [tuple(way * 0.15 + [0, 0.008]), (-0.008, 0.008), (-0.008, 0.1)]
    result, made = only(scan(edge, wall, roof_line(edge), apron))
    assert result["trim"] == "wall flashing" and result["source"] in ("scan", "partly assumed")
    # Without any flashing in the scan, the usual one is taken, because water would get in without it.
    result, made = only(scan(edge, wall, roof_line(edge)))
    assert result["source"] == "assumed" and made["name"].startswith("Apron flashing 150 x 100 mm")
    outline = np.array(made["outline"])
    assert outline[:, 0].max() <= 0 and outline[:, 1].min() > -0.02
    # Not scanned, but the model has a wall there.
    assert only(nothing(edge, wall=True))[0]["trim"] == "wall flashing"
    assert only(nothing(edge))[0]["trim"] is None


def test_flashing_that_stands_out_is_measured():
    edge = pick(SKILLION, "head")
    way = np.array(roof_line(edge)[1]) / 0.5
    lines = [[(0, 0.12), (0, 0.5)], roof_line(edge, start=0.18), [tuple(way * 0.18 + [0, 0.01]), (-0.01, 0.01), (-0.01, 0.12)]]
    result, made = only(scan(edge, *lines, noise=0.001))
    assert result["source"] == "scan" and made["name"].startswith(("Apron flashing 180 x 120", "Apron flashing 190 x 120", "Apron flashing 180 x 130", "Apron flashing 190 x 130"))


def test_ridge_capping_and_valley():
    edge = pick(GABLE, "ridge")
    cap = [np.array(roof_line(edge, side)[1]) / 0.5 for side in ("own", "other")]
    lines = [[tuple(cap[0] * 0.18 + [0, 0.03]), (0, 0.03), tuple(cap[1] * 0.18 + [0, 0.03])],
             roof_line(edge, "own", 0.18), roof_line(edge, "other", 0.18)]
    result, made = only(scan(edge, *lines))
    assert result["source"] == "scan" and result["trim"] == "ridge or hip capping"
    assert np.ptp(np.array(made["outline"])[:, 0]) == pytest.approx(2 * 0.18 * 0.894, abs=0.03)
    result, made = only(nothing(edge))
    assert result["source"] == "assumed" and "26.5 and 26.5 deg" in made["name"]
    assert np.array(made["outline"])[:, 1].max() < 0.01


def test_low_edge_against_a_wall_gets_no_eaves_gutter():
    edge = pick(GABLE, "eaves")
    result, _ = only(scan(edge, [(0.02, -0.3), (0.02, 0.5)], roof_line(edge)))
    assert result["trim"] is None and "box gutter" in result["note"]


@pytest.mark.parametrize("shape", ["quad", "half round", "square", "ogee"])
def test_profiles_are_simple_closed_loops_with_arcs(shape):
    outline = gutter_outline({"shape": shape, "width": 0.15, "height": 0.09 if shape != "half round" else 0.075, "top": 0})
    from pc2rvt.geometry import is_simple
    assert is_simple(outline)
    assert 0.0004 < abs(polygon_area(outline)) < 0.0009
    parts = outline_parts([tuple(p) for p in outline])
    assert any(middle for _, _, middle, _ in parts) == (shape != "square")
    assert min(np.hypot(b[0] - a[0], b[1] - a[1]) for _, a, _, b in parts) > 0.0008


def test_thicken_keeps_the_thickness_round_a_corner():
    outline = thicken([(0, 0), (1, 0), (1, 1)], 0.1, 0.2)
    assert np.allclose(outline, [(0, 0.1), (0.9, 0.1), (0.9, 1), (0.7, 1), (0.7, 0.3), (0, 0.3)])


def test_job_folder(tmp_path):
    rng = np.random.default_rng(2)
    edges, points = [], []
    for edge in sort_edges(GABLE):
        lines = [roof_line(edge)]
        if edge["kind"] == "eaves":
            lines += [outside_of("quad", 0.115, 0.09, 0, -0.02), fascia(-0.11), SOFFIT]
        part = np.vstack([strip(rng, edge, line, 20000) for line in lines])
        points.append(part)
        edges.append(as_job(edge, part))
    np.vstack(points).astype("<f4").tofile(tmp_path / "points.f32")
    (tmp_path / "job.json").write_text(json.dumps({"transform": np.eye(3, 4).tolist(), "edges": edges}))
    result = run(str(tmp_path))
    assert [r["trim"] for r in result["edges"] if r["kind"] == "eaves"] == ["gutter"] * 2
    assert len(result["edges"]) == 7
    assert "Quad gutter" in (tmp_path / "preview.html").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "result.json").read_text())["types"]

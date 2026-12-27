import numpy as np
import pytest

import fake_sweeps
from pc2rvt.trim import Edge, find_trim
from trim_scans import as_job, outside_of, strip
from test_roof_edges import GABLE, HIP

MOVES = [
    (False, 0.0, (0.0, 0.0)),
    (True, 0.0, (0.0, 0.0)),  # one flip puts it right
    (False, np.pi, (0.0, 0.0)),  # both flips do
    (False, 0.46, (0.0, 0.0)),  # turned with the slope
    (True, -np.pi / 2, (0.02, -0.01)),
]


def found_on(edges, scanned=("eaves",)):
    """What the engine finds, with a quad gutter in the scan along the eaves."""
    seen = []
    for k, edge in enumerate(edges):
        points = np.zeros((0, 3))
        if edge["kind"] in scanned:
            rng = np.random.default_rng(k)
            lines = [outside_of("quad", 0.115, 0.09, 0, -0.02), [(0, -0.11), (0, -0.2)]]
            points = np.vstack([strip(rng, edge, line, 15000) for line in lines])
        seen.append(Edge(as_job(edge, points), points))
    return find_trim(seen)


def built(monkeypatch, tmp_path, faces, doc, refused=lambda edge: False, times=1):
    roof_trim = fake_sweeps.install(monkeypatch, tmp_path)
    roofs = [fake_sweeps.Roof(doc, [face], refused) for face in faces]  # as Create makes them, one for each slope
    edges, references, notes = roof_trim.read_edges(doc, roofs)
    assert not notes
    result = found_on(edges)
    chosen = [k for k, e in enumerate(result["edges"]) if e["trim"]]
    for _ in range(times):
        report = roof_trim.create(
            doc, "template", result, edges, references, chosen, str(tmp_path), roof_trim.earlier(doc))
    return report, edges, result


def check_places(doc, result):
    """Every sweep has the outline that the engine asked for."""
    outlines = [np.array(t["outline"]) for t in result["types"]]
    for sweep in doc.of(fake_sweeps.Sweep):
        got = sweep.section()
        assert any(
            max(np.hypot(*(outline - corner).T).min() for corner in got) < 0.003 for outline in outlines
        )


@pytest.mark.parametrize("move", MOVES)
def test_sweeps_end_up_where_the_scan_shows_them(monkeypatch, tmp_path, move):
    doc = fake_sweeps.Document(move)
    report, _, result = built(monkeypatch, tmp_path, HIP, doc)
    check_places(doc, result)
    # One gutter runs round the whole house. Every hip and the ridge has its own capping.
    assert [len(g.references) for g in doc.of(fake_sweeps.Gutter)] == [4]
    assert len(doc.of(fake_sweeps.Fascia)) == 5
    assert report[:2] == ["Created on 4 edges: gutter.", "Created on 5 edges: ridge or hip capping."]
    assert len(report) == 2


def test_running_again_replaces_and_draws_nothing_new(monkeypatch, tmp_path):
    doc = fake_sweeps.Document(MOVES[3])
    built(monkeypatch, tmp_path, GABLE, doc)
    count, drawn, families = len(doc.elements), doc.drawn, len(doc.families)
    doc = fake_sweeps.Document(MOVES[3])
    built(monkeypatch, tmp_path, GABLE, doc, times=2)
    assert (len(doc.elements), doc.drawn, len(doc.families)) == (count, drawn, families)


def test_a_refused_edge_gets_a_model_line(monkeypatch, tmp_path):
    doc = fake_sweeps.Document()
    refused = lambda edge: edge["points"][0][2] == edge["points"][1][2] == 5  # the ridge
    report, _, result = built(monkeypatch, tmp_path, GABLE, doc, refused)
    assert len(doc.of(fake_sweeps.CurveElement)) == 1
    assert any("model line" in line for line in report)
    check_places(doc, result)


def test_edges_one_by_one_if_revit_makes_no_corners(monkeypatch, tmp_path):
    doc = fake_sweeps.Document(no_corners=True)
    built(monkeypatch, tmp_path, HIP, doc)
    assert [len(g.references) for g in doc.of(fake_sweeps.Gutter)] == [1] * 4


def test_comments_say_what_was_measured(monkeypatch, tmp_path):
    doc = fake_sweeps.Document()
    built(monkeypatch, tmp_path, GABLE, doc)
    comments = sorted(set(
        e.get_Parameter("BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS").value for e in doc.of(fake_sweeps.Sweep)))
    assert comments == [
        "Point cloud trim: barge, measured on 0 of 2 edges", "Point cloud trim: gutter, measured",
        "Point cloud trim: ridge or hip capping, assumed",
    ]

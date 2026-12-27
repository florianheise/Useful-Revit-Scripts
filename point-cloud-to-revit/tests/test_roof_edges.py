import math

import numpy as np
import pytest

from pc2rvt_addin.roof_edges import (
    beside_wall, chains, drawn_as, fit_moves, frame_of, misplaced, sort_edges,
)


def face(corners, name):
    corners = [tuple(map(float, c)) for c in corners]
    a, b, c = (np.array(p) for p in corners[:3])
    normal = np.cross(b - a, c - a)
    normal = normal / np.linalg.norm(normal) * np.sign(normal[2])
    loop = [
        {"key": (name, k), "points": [p, q]} for k, (p, q) in enumerate(zip(corners, corners[1:] + corners[:1]))
    ]
    return {"normal": tuple(normal), "loops": [loop]}


GABLE = [
    face([(0, 0, 3), (10, 0, 3), (10, 4, 5), (0, 4, 5)], "south"),
    face([(10, 8, 3), (10, 4, 5), (0, 4, 5), (0, 8, 3)], "north"),  # clockwise, as Revit may give it
]
HIP = [
    face([(0, 0, 3), (12, 0, 3), (8, 4, 5), (4, 4, 5)], "s"),
    face([(12, 0, 3), (12, 8, 3), (8, 4, 5)], "e"),
    face([(12, 8, 3), (0, 8, 3), (4, 4, 5), (8, 4, 5)], "n"),
    face([(0, 8, 3), (0, 0, 3), (4, 4, 5)], "w"),
]


def kinds(faces):
    found = [e["kind"] for e in sort_edges(faces)]
    return {k: found.count(k) for k in set(found)}


def test_gable_and_hip_roofs():
    assert kinds(GABLE) == {"eaves": 2, "rake": 4, "ridge": 1}
    assert kinds(HIP) == {"eaves": 4, "hip": 4, "ridge": 1}


def test_valley_between_two_slopes():
    faces = [face([(0, 0, 4), (4, 4, 3), (4, 8, 3), (0, 8, 4)], "a"), face([(0, 0, 4), (8, 0, 4), (8, 4, 3), (4, 4, 3)], "b")]
    # Both slopes fall towards the edge between them.
    valley = [e for e in sort_edges(faces) if e["other"]]
    assert len(valley) == 1 and valley[0]["kind"] == "valley"
    lifted = [face([(0, 0, 3), (4, 4, 4), (4, 8, 4), (0, 8, 3)], "a"), face([(0, 0, 3), (8, 0, 3), (8, 4, 4), (4, 4, 4)], "b")]
    assert [e["kind"] for e in sort_edges(lifted) if e["other"]] == ["hip"]


def test_skillion_and_flat_roof():
    assert kinds([face([(0, 0, 3), (6, 0, 3), (6, 4, 3.3), (0, 4, 3.3)], "a")]) == {"eaves": 1, "head": 1, "rake": 2}
    assert kinds([face([(0, 0, 3), (6, 0, 3), (6, 4, 3), (0, 4, 3)], "a")]) == {"flat": 4}


def test_a_long_ridge_beside_two_slopes_is_not_counted_twice():
    south = GABLE[0]
    north = [
        face([(10, 8, 3), (6, 8, 3), (6, 4, 5), (10, 4, 5)], "n1"), face([(6, 8, 3), (0, 8, 3), (0, 4, 5), (6, 4, 5)], "n2")
    ]
    ridges = [e for e in sort_edges([south] + north) if e["kind"] == "ridge"]
    assert sorted(e["length"] for e in ridges) == [4, 6]


def test_the_roof_is_left_of_every_edge_and_the_frame_is_right_handed():
    for edge in sort_edges(GABLE + HIP):
        along, out, up = frame_of(*edge["points"])
        assert np.allclose(np.cross(out, along), up) and up[2] > 0
        own = np.array(edge["own"])
        assert abs(own @ along) < 1e-9


def test_eaves_of_a_hip_roof_form_one_chain():
    eaves = [e for e in sort_edges(HIP) if e["kind"] == "eaves"]
    assert [len(c) for c in chains(eaves)] == [4]
    rakes = [e for e in sort_edges(GABLE) if e["kind"] == "rake"]
    assert sorted(len(c) for c in chains(rakes)) == [2, 2]


def test_wall_beside_an_edge():
    head = [e for e in sort_edges([face([(0, 0, 3), (6, 0, 3), (6, 4, 3.3), (0, 4, 3.3)], "a")]) if e["kind"] == "head"][0]
    assert beside_wall(head, [((-1, 4.1), (7, 4.1), 0.2, 0, 6)])
    assert not beside_wall(head, [((-1, 4.1), (7, 4.1), 0.2, 0, 3.3)])
    assert not beside_wall(head, [((-1, 3.0), (7, 3.0), 0.2, 0, 6)])


L_SHAPE = [(0.0, 0.0), (0.1, 0.0), (0.1, 0.002), (0.002, 0.002), (0.002, 0.06), (0.0, 0.06)]


def sweep(edge, section):
    """Corners of a sweep with square ends."""
    a, b = edge["points"]
    _, out, up = (np.array(v) for v in frame_of(a, b))
    return [tuple(np.array(end) + u * out + v * up) for end in (a, b) for u, v in section]


def test_a_sweep_in_the_wrong_place_is_noticed_and_corrected():
    for edge in sort_edges(GABLE):
        piece = [edge["points"]]
        assert misplaced(sweep(edge, L_SHAPE), piece, L_SHAPE) < 1e-9
        for mirror, angle, shift in ((True, 0, (0, 0)), (False, 0.4, (0.03, -0.02)), (True, -1.2, (0.1, 0))):
            c, s = math.cos(angle), math.sin(angle)

            def revit(points):
                points = [(-x if mirror else x, y) for x, y in points]
                return [(x * c - y * s + shift[0], x * s + y * c + shift[1]) for x, y in points]

            seen = revit(L_SHAPE)
            assert misplaced(sweep(edge, seen), piece, L_SHAPE) > 0.01
            (move,) = fit_moves(L_SHAPE, seen)
            again = revit(drawn_as(L_SHAPE, move))
            assert misplaced(sweep(edge, again), piece, L_SHAPE) == pytest.approx(0, abs=1e-6)


def test_a_symmetrical_profile_can_have_been_moved_in_several_ways():
    box = [(0.0, 0.0), (0.02, 0.0), (0.02, 0.1), (0.0, 0.1)]
    assert len(fit_moves(box, box)) == 4
    assert fit_moves(box, [(0, 0), (1, 1)]) == []


def test_a_lower_roof_against_an_upper_storey():
    low = face([(0, -3, 2.5), (6, -3, 2.5), (6, 0, 3.0), (0, 0, 3.0)], "low")
    high = face([(-0.5, -0.5, 5.5), (6.5, -0.5, 5.5), (6.5, 4, 7), (-0.5, 4, 7)], "high")
    assert [e["kind"] for e in sort_edges([low, high]) if e["below"]] == ["head"]

import copy
import json
import threading
import urllib.error
import urllib.request

import numpy as np
import pytest

import synthetic as syn
from pc2rvt import markup
from pc2rvt.example import save_example
from pc2rvt.job import load_scan, run_job, save_scan
from pc2rvt.geometry import polygon_area
from pc2rvt.score import score_library
from pc2rvt.sketch import paint, trace_wall


@pytest.fixture(scope="module")
def finished_job(tmp_path_factory):
    folder = tmp_path_factory.mktemp("jobs") / "20260101-120000"
    folder.mkdir()
    syn.furnished_house(1).astype("<f4").tofile(folder / "points.f32")
    job = {"document": "Private name", "transform": np.eye(3, 4).tolist(), "levels": None, "settings": {}}
    (folder / "job.json").write_text(json.dumps(job))
    run_job(str(folder), log=lambda message: None)
    return folder


def ask(address, path, data=None, token=None, host=None):
    base, own = address.split("?")
    request = urllib.request.Request(base.rstrip("/") + path, json.dumps(data or {}).encode())
    request.add_header("X-Token", own if token is None else token)
    if host:
        request.add_header("Host", host)
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
        return json.load(answer)


@pytest.fixture
def page(finished_job):
    opened, ready = [], threading.Event()

    def open_page(address):
        opened.append(address)
        ready.set()

    server = threading.Thread(target=markup.serve, args=(str(finished_job), open_page, 1.0))
    server.start()
    assert ready.wait(10)
    yield opened[0]
    server.join(10)
    assert not server.is_alive() and not (finished_job / "markup.json").exists()
    (finished_job / "edited.json").unlink(missing_ok=True)


def test_corrections_are_saved_beside_the_detection(finished_job, page):
    data = ask(page, "/data")
    assert not data["edited"] and data["plans"]["storeys"][0]["plan"]["png"].startswith("data:image/png")
    result = data["result"]
    result["storeys"][0]["walls"].pop()
    ask(page, "/save", result)
    assert json.loads((finished_job / "edited.json").read_text()) == result
    again = ask(page, "/data")
    assert again["edited"] and again["result"] == result
    assert len(ask(page, "/original")["storeys"][0]["walls"]) == len(result["storeys"][0]["walls"]) + 1


def test_only_the_page_itself_can_save(finished_job, page):
    for wrong in ({"token": "guess"}, {"host": "example.com"}):
        with pytest.raises(urllib.error.HTTPError) as error:
            ask(page, "/data", **wrong)
        assert error.value.code == 403


def test_damaged_corrections_are_refused(finished_job):
    good = json.loads((finished_job / "result.json").read_text())
    markup.check(good, good)
    for spoil in (
        lambda r: r["storeys"][0]["walls"][0].update(thickness=None),
        lambda r: r["storeys"][0]["walls"][0].update(end=r["storeys"][0]["walls"][0]["start"]),
        lambda r: r["storeys"][0]["walls"][0].update(under_roof=[3]),
        lambda r: r["storeys"][0]["floors"][0][0].__delitem__(slice(2, None)),
        lambda r: r["storeys"].pop(),
    ):
        bad = copy.deepcopy(good)
        spoil(bad)
        with pytest.raises(ValueError):
            markup.check(bad, good)


def test_scan_file_keeps_every_point(tmp_path):
    points = np.random.default_rng(1).random((5000, 3)) * (30, 20, 6) + (400, -300, 5)
    save_scan(tmp_path / "scan.npz", points)
    found = load_scan(tmp_path / "scan.npz")
    order = [np.lexsort(np.round(p, 2).T) for p in (points, found)]
    assert found[order[1]].sum(axis=0) == pytest.approx(points[order[0]].sum(axis=0), rel=1e-6)
    assert len(found) == len(points)


def test_example_from_the_marked_up_version(finished_job, tmp_path):
    result = json.loads((finished_job / "result.json").read_text())
    lost = result["storeys"][0]["walls"].pop(0)
    (finished_job / "edited.json").write_text(json.dumps(result))
    try:
        target = save_example(str(finished_job), str(tmp_path))
        assert save_example(str(finished_job), str(tmp_path)) == target  # replaced, not repeated
    finally:
        (finished_job / "edited.json").unlink()
    assert "Private name" not in "".join(p.read_text() for p in tmp_path.rglob("*.json"))
    scores = score_library(str(tmp_path), log=lambda message: None)
    matched, total, right, detected = scores["walls"]
    assert matched == pytest.approx(total)
    length = np.hypot(*np.subtract(lost["end"], lost["start"]))
    assert detected - right == pytest.approx(length, abs=0.6)
    assert scores["doors"].tolist()[:2] == [3 - len([o for o in lost["openings"] if o["kind"] == "door"])] * 2
    assert scores["ceilings"][0] == pytest.approx(scores["ceilings"][1], rel=0.02)


def test_example_from_the_finished_model(finished_job, tmp_path):
    result = json.loads((finished_job / "result.json").read_text())
    storey = result["storeys"][0]
    walls = [
        {k: w[k] for k in ("start", "end", "thickness", "base", "height", "openings")} | {"level": 0.0}
        for w in storey["walls"]
    ]
    walls.append(dict(walls[0], start=[50, 50], end=[55, 50]))  # another building
    square = [[2, 2], [2.3, 2], [2.3, 2.5], [2, 2.5]]
    pitched = [[0, 0, 3], [12, 0, 3], [12, 4, 5], [0, 4, 5]]
    model = {
        "walls": walls,
        "floors": [{"outline": storey["floors"][0], "top": 0.0, "level": 0.0}],
        "ceilings": [],
        "columns": [{"footprint": square, "base": 0.0, "height": 2.7, "level": 0.0}],
        "roofs": [{"loops": [[[x, y, z - 1.5] for x, y, z in pitched]], "normal": [0, -0.4472, 0.8944], "level": None}],
    }
    (finished_job / "model.json").write_text(json.dumps(model))
    try:
        target = save_example(str(finished_job), str(tmp_path))
    finally:
        (finished_job / "model.json").unlink()
    final = json.loads(open(target + "/final.json").read())
    assert len(final["storeys"]) == 1 and len(final["storeys"][0]["walls"]) == len(walls) - 1
    column = final["storeys"][0]["columns"][0]
    assert sorted([column["width"], column["depth"]]) == pytest.approx([0.3, 0.5]) and not column["round"]
    assert final["roofs"][0]["slope"] == pytest.approx(0.5, abs=0.01)
    assert final["roofs"][0]["downhill"] == pytest.approx([0, -1])


def test_a_rough_stroke_becomes_the_scanned_wall():
    points = syn.furnished_house(1)
    # Along the inside wall at x = 5, up to 150 mm off it.
    wall = trace_wall(points, (5.15, 2.2), (4.9, 5.8), 0, syn.HEIGHT, 0.2)
    assert wall["found"] and wall["thickness_measured"]
    assert wall["thickness"] == pytest.approx(syn.INTERNAL, abs=0.005)
    assert [wall["start"][0], wall["end"][0]] == pytest.approx([5, 5], abs=0.01)
    # An outside wall scanned from the inside only goes behind its face.
    wall = trace_wall(syn.building(1), (11.7, 5), (11.9, 7.5), 0, syn.HEIGHT, 0.2)
    assert wall["found"] and not wall["thickness_measured"]
    assert wall["start"][0] == pytest.approx(12 - syn.EXTERNAL / 2 + 0.1, abs=0.01)
    # In the middle of a room it stays where it was drawn.
    assert not trace_wall(points, (2, 2), (4, 2), 0, syn.HEIGHT, 0.2)["found"]


def test_painting_extends_and_cuts_an_area():
    square = [[[0, 0], [4, 0], [4, 3], [0, 3]]]
    (shape,) = paint([square], [[4, 1.5], [5.5, 1.5]], 0.5, False, 0.0)
    assert polygon_area(shape[0]) == pytest.approx(12 + 1.5 + np.pi / 8, abs=0.25)
    for corner in square[0]:  # what the brush did not touch stays exactly the same
        assert np.hypot(*(np.array(shape[0]) - corner).T).min() < 0.005
    halves = paint([square], [[2, -1], [2, 4]], 0.3, True, 0.0)
    assert [polygon_area(half[0]) for half in halves] == pytest.approx([5.1, 5.1], abs=0.15)
    assert all(len(half[0]) == 4 for half in halves)
    (ring,) = paint([square], [[2, 1.5]], 0.5, True, 0.0)
    assert len(ring) == 2 and polygon_area(ring[1]) < 0
    assert paint([square], [[0, 1.5], [4, 1.5]], 2, True, 0.0) == []


def test_painted_edges_are_drawn_to_the_walls():
    walls = [([0, 0], [4, 0]), ([0, 3], [4, 3]), ([0, 0], [0, 3]), ([4, 0], [4, 3])]
    stroke = [[0.5, y] if k % 2 else [3.5, y] for k, y in enumerate(np.arange(0.5, 2.6, 0.5))]
    (shape,) = paint([], [[0.5, 0.5]] + stroke + [[0.5, 2.5], [0.5, 0.5], [3.5, 0.5], [3.5, 2.5]], 0.47, False, 0.0, walls)
    assert polygon_area(shape[0]) == pytest.approx(12, abs=0.4)


def test_aerial_picture_is_kept_and_removed(finished_job, page):
    assert ask(page, "/data")["aerial"] is None
    aerial = {"image": "data:image/jpeg;base64,AAAA", "w": 40, "h": 30, "turn": [0.1, 0.02], "at": [5, 6], "lined_up": True}
    ask(page, "/aerial", aerial)
    assert ask(page, "/data")["aerial"] == aerial
    for wrong in ({"image": "https://example.com/a.jpg"}, {"at": [5]}):
        with pytest.raises(urllib.error.HTTPError):
            ask(page, "/aerial", {**aerial, **wrong})
    ask(page, "/aerial", None)
    assert ask(page, "/data")["aerial"] is None


def test_page_builds_a_roof_from_lines(finished_job, page):
    corners = [[0, 0], [12, 0], [12, 8], [0, 8]]
    lines = [[a, b] for a, b in zip(corners, corners[1:] + corners[:1])]
    lines += [[[4, 4], [8, 4]], [[0, 0], [4, 4]], [[0, 8], [4, 4]], [[12, 0], [8, 4]], [[12, 8], [8, 4]]]
    made = ask(page, "/roof", {"lines": lines, "roofs": []})
    assert len(made["roofs"]) == 4 and made["replaced"] == []
    result = ask(page, "/data")["result"]
    result["roofs"] += made["roofs"]
    ask(page, "/save", {**result, "roof_lines": lines})

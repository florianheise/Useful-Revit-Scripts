"""Finishes: finding them on made-up faces, checking the list, and what the add-on does with it in Revit."""

import importlib
import json
import math
import sys
import types
import urllib.request

import finish_scene as scene
import numpy as np
import pytest

from pc2rvt import colour, finish_page, finishes, surface
from pc2rvt.services import RECORD
from pc2rvt_addin import finishes_plan as plan

FINISHES = {
    "paint": ("wall", (0, 1, 0), "Paint", None),
    "brick": ("wall", (1, 0, 0), "Brick", (0.086, 0.240)),
    "tiles": ("wall", (0.6, 0.8, 0), "Tile", (0.603, 0.303)),
    "weatherboard": ("wall", (-1, 0, 0), "Cladding", (0.180, None)),
    "boards": ("floor", (0, 0, 1), "Timber", (None, 0.130)),
    "corrugated": ("roof", (0.3, 0, 0.954), "Corrugated Metal", (None, 0.076)),
}


def in_patches(patches, surfaces, kinds, folder, seed=0, **scan):
    """Write patches.bin as the add-on would for faces with these finishes."""
    data, start = [], 0
    clouds = {}
    for patch in patches:
        k = patch["surface"]
        if k not in clouds:
            clouds[k] = scene.scan(surfaces[k], kinds[k], patch["spacing"], **scan)
        points, rgb = clouds[k]
        local = (points - patch["origin"]) @ np.array(patch["axes"]).T
        on = ((local >= patch["low"]) & (local <= patch["high"])).all(axis=1)
        record = np.zeros(on.sum(), RECORD)
        record["xyz"], record["colour"][:, :3] = points[on] - [100, 0, 0], rgb[on][:, ::-1]
        patch["start"], patch["count"] = start, len(record)
        start += len(record)
        data.append(record)
    np.concatenate(data).tofile(str(folder / "patches.bin"))


def find(surfaces, kinds, folder, materials=(), **scan):
    for s in surfaces:
        s.setdefault("label", s["id"])
        s.setdefault("painted", None)
    job = {"transform": [[1, 0, 0, 100], [0, 1, 0, 0], [0, 0, 1, 0]], "swapped": True, "surfaces": surfaces, "materials": list(materials)}
    windows = None
    for stage, spacing in (("look", plan.COARSE), ("sort", plan.FINE)):
        patches = plan.make_patches(surfaces, spacing, windows)
        in_patches(patches, surfaces, kinds, folder, **scan)
        (folder / "finishes.json").write_text(json.dumps(dict(job, stage=stage, patches=patches)))
        finishes.run(str(folder))
        windows = json.loads((folder / "looked.json").read_text())["windows"]
    return json.loads((folder / "finish-list.json").read_text())


def by_face(listed):
    known = {f["id"]: f for f in listed["finishes"]}
    return {face["id"]: (known[face["finish"]], face) for face in listed["faces"]}


@pytest.fixture(scope="module")
def house(tmp_path_factory):
    folder = tmp_path_factory.mktemp("finishes")
    surfaces = [scene.flat(kind, role, normal) for kind, (role, normal, _, _) in FINISHES.items()]
    surfaces += [scene.flat("same", "wall", (0, -1, 0)), scene.flat("two", "wall", (0, -1, 0)), scene.flat("lid", "ceiling", (0, 0, -1))]
    kinds = list(FINISHES) + ["paint", "two", "paint"]
    return folder, find(surfaces, kinds, folder)


@pytest.mark.parametrize("name", list(FINISHES))
def test_finishes_are_told_apart(house, name):
    finish, face = by_face(house[1])[name]
    _, _, kind, steps = FINISHES[name]
    assert finish["kind"] == kind and face["use"]
    if steps is None:
        assert finish["pattern"] is None and not finish["picture"]
    else:
        assert finish["pattern"]["stagger"] == (name == "brick")
        for key, size in zip(("rows", "columns"), steps):
            assert finish["pattern"][key] == (size and pytest.approx(size, abs=0.005))
        assert finish["picture"] and (house[0] / "textures" / finish["texture"]).stat().st_size > 1000


def test_colours_are_right_and_equal_ones_share_a_finish(house):
    found = by_face(house[1])
    assert found["paint"][0]["rgb"] == pytest.approx([214, 208, 196], abs=5)
    assert found["paint"][0] is found["same"][0]
    assert found["lid"][0] is not found["paint"][0]  # ceilings are kept apart from walls
    assert found["paint"][0]["name"].startswith("Existing Paint Off White")
    assert found["brick"][0]["name"] == "Existing Brick Red Brown"


def test_two_colours_on_one_face_are_reported(house):
    finish, face = by_face(house[1])["two"]
    assert finish["name"].startswith("Existing Paint")
    assert len(face["notes"]) == 1 and "Blue (37%)" in face["notes"][0]


def test_texture_repeats_without_seams(house):
    finish = by_face(house[1])["brick"][0]
    image = np.load(house[0] / "textures" / (finish["texture"][:-4] + ".npy")).astype(float)
    assert finish["size"][0] / 0.240 == pytest.approx(round(finish["size"][0] / 0.240), abs=0.05)
    assert finish["size"][1] / 0.172 == pytest.approx(round(finish["size"][1] / 0.172), abs=0.05)
    for axis in (0, 1):  # the step from the end to the start is like any other
        steps = np.abs(np.diff(image, axis=axis)).mean(axis=(1 - axis, 2))
        seam = np.abs(np.take(image, 0, axis) - np.take(image, -1, axis)).mean()
        assert seam <= 1.1 * steps.max()


def test_picture_on_a_wall_is_neither_colour_nor_pattern(tmp_path):
    wall = scene.flat("wall", "wall", (0, 1, 0))
    points, rgb = scene.scan(wall, "paint", 0.004)
    p = surface.local(wall, points)
    low = np.array(wall["low"])
    on = (np.abs(p[:, 0] - low[0] - 0.7) < 0.2) & (np.abs(p[:, 1] - low[1] - 0.7) < 0.3)
    rgb[on] = 30, 60, 160
    near = ((p[:, :2] > low) & (p[:, :2] < low + 1.5)).all(axis=1)
    detail = surface.Detail(p[near], rgb[near], 0.0, low, low + 1.5)
    assert detail.pattern is None
    image, _ = detail.texture([214, 208, 196])
    assert (image[..., 0] > 150).mean() > 0.995


def test_unseen_faces_are_counted_and_thin_ones_not_ticked(tmp_path):
    surfaces = [scene.flat("half", "wall", (0, 1, 0)), scene.flat("unseen", "wall", (0, 1, 0))]
    points, rgb = scene.scan(surfaces[0], "paint", 0.02)
    p = surface.local(surfaces[0], points)
    few = p[:, 0] < surfaces[0]["low"][0] + 0.6
    parts = [(p[few], rgb[few]), (p[:0], rgb[:0])]
    looked = finishes.look(types.SimpleNamespace(of=lambda k: parts[k]), surfaces)
    assert looked["looks"][1] is None and looked["windows"][1] is None
    job = {"surfaces": [dict(s, label=s["id"], painted=None) for s in surfaces]}
    _, (face,), _ = finishes.sort(types.SimpleNamespace(of=lambda k: parts[k]), job, looked)
    assert not face["use"] and face["notes"] == ["Only 15% of it was scanned"]


# Plan


def test_holes_are_left_out():
    wall = scene.flat("a", "wall", (0, 1, 0), holes=[(1, 0, 2, 2.1)])
    assert wall["area"] == pytest.approx(4 * 2.7 - 2.1)
    points, rgb = scene.scan(wall, "paint", 0.02)
    look = surface.Look(wall, surface.local(wall, points), rgb)
    assert look.face.mean() == pytest.approx(wall["area"] / (4 * 2.7), abs=0.02)
    assert scene.flat("b", "wall", (0, 1, 0), size=(4, 0.1)) is None


@pytest.mark.parametrize("normal", [(0, 1, 0), (0.6, -0.8, 0), (0, 0, 1), (0, 0, -1), (0.3, 0.1, 0.9), (0.2, 0, -0.9)])
def test_axes_are_square_and_right_handed(normal):
    face = scene.flat("a", "roof", normal)
    axes = np.array(face["axes"])
    assert axes @ axes.T == pytest.approx(np.eye(3), abs=1e-9) and np.linalg.det(axes) == pytest.approx(1)
    assert axes[0][2] == pytest.approx(0)
    assert np.sort(np.subtract(face["high"], face["low"])) == pytest.approx([2.7, 4])
    p = np.array(face["origin"]) + [0.3, 0.2, 0.4]
    assert surface.local(face, p[None])[0] == pytest.approx(plan.to_local(face, p))


def curved(out):
    centre, radius, n = [5.0, 5.0], 3.0, [math.cos(1.0), math.sin(1.0), 0.0]
    n = [out * c for c in n]
    turn = [1.0 + 0.1 * k for k in range(-6, 7)]
    ring = [[centre[0] + radius * math.cos(a), centre[1] + radius * math.sin(a), z] for z, way in ((0, 1), (2.7, -1)) for a in turn[::way]]
    return plan.make_surface("bow", "wall", n, [ring], {"centre": centre, "radius": radius, "out": out})


@pytest.mark.parametrize("out", [1, -1])
def test_curved_walls(out, tmp_path):
    wall = curved(out)
    assert wall["area"] == pytest.approx(3.6 * 2.7, rel=0.01)
    points, rgb = scene.scan(wall, "brick", 0.02)
    p = surface.local(wall, points)
    assert np.abs(p[:, 2]).max() < 0.02
    patches = plan.make_patches([wall], 0.02)
    held = np.zeros(len(points), bool)
    for patch in patches:
        local = (points - patch["origin"]) @ np.array(patch["axes"]).T
        held |= ((local >= patch["low"]) & (local <= patch["high"])).all(axis=1)
    assert len(patches) == 4 and held.mean() > 0.97
    listed = find([wall], ["brick"], tmp_path)
    assert listed["finishes"][0]["kind"] == "Brick"


def test_section_box_limits_what_is_read():
    wall = scene.flat("a", "wall", (0, 1, 0), corner=(4, 2, 0))
    (patch,) = plan.make_patches([wall], 0.02, contains=lambda x, y, z: x > 2 and z < 1.5 and y > 2.01)
    assert patch["high"][0] - patch["low"][0] == pytest.approx(2, abs=0.2)
    assert patch["high"][1] == pytest.approx(1.5, abs=0.15)
    assert plan.make_patches([wall], 0.02, contains=lambda x, y, z: False) == []


def test_brick_pattern_lines_are_a_running_bond():
    level, upright = plan.pattern_lines({"rows": 0.086, "columns": 0.240, "stagger": True})
    assert level == (0.0, 0.086, 0.0, None)
    assert upright == (math.pi / 2, 0.120, 0.086, (0.086, 0.086))
    assert plan.pattern_name({"rows": 0.086, "columns": 0.240, "stagger": True}) == "Existing Brick 240 x 86 mm"
    assert plan.clean_name(" Brick [red]; {a} ") == "Brick red a"


def test_colour_names_and_round_trip():
    names = {(250, 250, 250): "White", (214, 208, 196): "Off White", (128, 128, 128): "Grey", (20, 20, 20): "Black", (150, 82, 62): "Red Brown", (156, 112, 72): "Brown", (40, 70, 150): "Dark Blue", (90, 140, 80): "Green"}
    for rgb, name in names.items():
        assert colour.name_of(rgb) == name
        assert colour.to_rgb(colour.to_lab(rgb)) == pytest.approx(rgb, abs=0.5)


# Page


def test_calling_a_finish_white_corrects_the_others(house):
    listed = json.loads(json.dumps(house[1]))
    paint = by_face(listed)["paint"][0]
    brick = by_face(listed)["brick"][0]
    brick["name"], brick["named"] = "Mine", True
    white = finish_page.whiten(listed, paint["id"])
    assert paint["rgb"] == pytest.approx([242, 242, 240], abs=1) and paint["name"] == "Existing Paint White"
    assert brick["rgb"][2] > brick["scanned"][2] and brick["name"] == "Mine"
    paint["rgb"] = [1, 2, 3]  # by hand
    back = finish_page.whiten(white, None)
    assert brick["rgb"] == brick["scanned"] and paint["rgb"] == [1, 2, 3] and back["white"] is None


def test_page_saves_and_refuses(house):
    folder = str(house[0])
    server = finish_page.Server(folder)
    import threading

    threading.Thread(target=server.serve_forever, daemon=True).start()
    address, token = server.address.split("?")

    def post(path, body):
        request = urllib.request.Request(address + path, json.dumps(body).encode(), {"X-Token": token})
        return json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20).read())

    try:
        listed = post("data", {})
        brick = by_face(listed)["brick"][0]
        assert post("picture", {"id": brick["id"], "rgb": [9, 9, 9]})["picture"].startswith("data:image/png")
        path = house[0] / "textures" / brick["texture"]
        before = path.read_bytes()
        brick["rgb"] = [40, 40, 200]
        post("save", listed)
        assert path.read_bytes() != before
        assert by_face(json.loads((house[0] / "finish-checked.json").read_text()))["brick"][0]["rgb"] == [40, 40, 200]
        brick["name"] = by_face(listed)["paint"][0]["name"]
        with pytest.raises(urllib.error.HTTPError):
            post("save", listed)
    finally:
        server.shutdown()
        server.server_close()
        (house[0] / "finish-checked.json").unlink()


# Revit


@pytest.fixture
def revit():
    before = dict(sys.modules)
    import fake_paint

    db = fake_paint.install()

    class Net(list):
        Add = list.append
        Count = property(len)

    class Generic(object):
        def __getitem__(self, kind):
            return Net

    for name, values in (("System", {}), ("System.Collections", {}), ("System.Collections.Generic", {"List": Generic(), "IList": Generic()})):
        module = types.ModuleType(name)
        module.__dict__.update(values)
        sys.modules[name] = module
    for name in [n for n in sys.modules if n.startswith("pc2rvt_addin.") and not n.endswith("plan")]:
        del sys.modules[name]
    yield types.SimpleNamespace(fake=fake_paint, db=db, finishes=importlib.import_module("pc2rvt_addin.finishes"))
    for name in [n for n in sys.modules if n not in before]:
        del sys.modules[name]
    sys.modules.update(before)


def model(revit):
    db, face, host = revit.db, revit.fake.Face, revit.fake.host

    def upright(y, normal, x=0.0):
        return face(normal, [[(x, y, 0), (x + 4, y, 0), (x + 4, y, 2.7), (x, y, 2.7)]])

    def level(z, up, low=(0, 0), high=(4, 3)):
        (a, b), (c, d) = low, high
        return face((0, 0, up), [[(a, b, z), (c, b, z), (c, d, z), (a, d, z)]])

    wall = host(db.Wall, "wall", sides=[upright(0, (0, -1, 0)), upright(0.1, (0, 1, 0))])
    halves = [level(0, 1), level(0, 1, (1, 1), (3, 2))]
    floor = host(db.Floor, "floor", top=[face((0, 0, 1), halves[0] and [[(0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)]], halves)])
    ceiling = host(db.Ceiling, "ceiling", bottom=[level(2.7, -1)])
    roof = revit.fake.DirectShape("roof", "BuiltInCategory.OST_Roofs", [level(3, 1), level(2.8, -1), upright(0, (0, -1, 0))])
    return revit.fake.Document(wall, floor, ceiling, roof, revit.fake.Material("Finish"))


def checked_list(surfaces, finishes_by_face, **changes):
    made = {}
    for name in finishes_by_face.values():
        made[name] = dict(
            {"id": name, "name": name, "why": "one even colour", "rgb": [200.0, 100.0, 50.0], "pattern": None, "texture": None, "size": None, "picture": False},
            **changes.get(name.replace(" ", "_"), {})
        )
    faces = [{"id": s["id"], "finish": finishes_by_face.get(s["id"], list(made)[0]), "use": s["id"] in finishes_by_face} for s in surfaces]
    return {"finishes": list(made.values()), "faces": faces}


def test_faces_of_the_model_are_listed(revit):
    doc = model(revit)
    surfaces, without = revit.finishes.list_surfaces(doc, revit.finishes.paintable(doc))
    assert without == 0
    assert [s["id"] for s in surfaces] == ["wall/0", "wall/1", "floor/0", "floor/1", "ceiling/0", "roof/0", "roof/1", "roof/2"]
    assert surfaces[1]["label"] == "Wall wall side 2" and surfaces[3]["area"] == pytest.approx(2)
    assert surfaces[0]["axes"][2] == pytest.approx([0, -1, 0])


def test_faces_are_painted_and_solids_made_again(revit, tmp_path):
    doc = model(revit)
    surfaces, _ = revit.finishes.list_surfaces(doc, revit.finishes.paintable(doc))
    (tmp_path / "textures").mkdir()
    (tmp_path / "textures" / "finish-1.png").write_bytes(b"png")
    bricks = {"pattern": {"rows": 0.086, "columns": 0.24, "stagger": True}, "texture": "finish-1.png", "size": [0.96, 1.032], "picture": True}
    listed = checked_list(surfaces, {"wall/1": "Brick", "floor/1": "Finish", "ceiling/0": "White", "roof/0": "White"}, Brick=bricks)
    report = revit.finishes.paint_all(doc, str(tmp_path), listed, surfaces, str(tmp_path / "store"))
    assert report == ["Painted 4 faces with 3 materials."]
    wall, floor, ceiling, roof = doc.elements[:4]
    assert wall.sides[0].paint is None and wall.sides[1].paint.element.Name == "Brick"
    brick = wall.sides[1].paint.element
    assert brick.Color == (200, 100, 50) and brick.comment.startswith("Finish from point cloud")
    assert brick.SurfaceForegroundPatternId.grids[1].segments == pytest.approx([0.086 / 0.3048] * 2)
    diffuse = brick.AppearanceAssetId.asset.found["Generic.GenericDiffuse"]
    bitmap = diffuse.connected.found
    assert bitmap["UnifiedBitmap.UnifiedbitmapBitmap"].Value.endswith("finish-1.png")
    assert bitmap["UnifiedBitmap.TextureRealWorldScaleY"].Value == pytest.approx(1.032 / 0.0254)
    # The material of the user is painted on, and not changed.
    own = floor.top[0].regions[1].paint.element
    assert own is doc.elements[4] and own.AppearanceAssetId is None and own.comment == ""
    assert [m if m == "none" else m.element.Name for _, m in roof.shapes[0]] == ["White", "none", "none"]
    # Ours are brought up to date, and their paint does not count as the user's.
    again, _ = revit.finishes.list_surfaces(doc, revit.finishes.paintable(doc))
    assert [s["painted"] for s in again][:5] == [None, None, None, "Finish", None]
    listed["finishes"][0]["rgb"] = [1.0, 2.0, 3.0]
    revit.finishes.paint_all(doc, str(tmp_path), listed, surfaces, str(tmp_path / "store"))
    assert sum(isinstance(e, revit.fake.Appearance) for e in doc.elements) == 2  # used again
    assert brick.Color == (1, 2, 3) and wall.sides[1].paint.element is brick
    assert [m.Name for m in revit.finishes.others(doc)] == ["Finish"]


def test_changed_and_refused_faces_are_reported(revit, tmp_path):
    doc = model(revit)
    surfaces, _ = revit.finishes.list_surfaces(doc, revit.finishes.paintable(doc))
    listed = checked_list(surfaces, {"wall/0": "A", "wall/1": "A", "floor/0": "A", "ceiling/0": "A"})
    doc.elements[0].sides[0].loops[0][2].Z = 5.0
    doc.refuse = ("floor",)
    doc.elements = [e for e in doc.elements if getattr(e, "UniqueId", None) != "ceiling"]
    report = revit.finishes.paint_all(doc, str(tmp_path), listed, surfaces, str(tmp_path))
    assert report[0] == "Painted 1 face with 1 material."
    assert "Floor floor could not be painted. The element's face cannot be painted." in report[1]
    assert report[2].startswith("Left out 2 of the ticked faces")

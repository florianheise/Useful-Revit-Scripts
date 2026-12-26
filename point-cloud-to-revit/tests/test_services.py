"""Lights, switches and outlets: finding them in a made-up scan, and what the add-on does with them."""

import importlib
import json
import sys
import types

import numpy as np
import pytest
import service_scene as scene

from pc2rvt import services
from pc2rvt_addin import FEET
from pc2rvt_addin import services_plan as plan


def find(points, colours, parts=False):
    result = scene.result(parts)
    patches = plan.wall_patches(result) + plan.ceiling_patches(result)
    return services.find_services(scene.cut(patches, points, colours), result)


@pytest.fixture(scope="module", params=[(0.004, 0.0015, True), (0.004, 0.0015, False), (0.007, 0.003, True)])
def found(request):
    spacing, noise, coloured = request.param
    points, colours = scene.scan(spacing, noise)
    return find(points, colours if coloured else None, parts=True)[0]


def near(items, kind, place, reach=0.02):
    return [i for i in items if i["kind"] == kind and np.hypot(*np.subtract(i["place"], place)[[0, 2 if kind != "light" else 1]]) < reach]


def test_plates_are_found_and_told_apart(found):
    plates = [i for i in found if i["kind"] != "light"]
    assert len(plates) == 3  # not the picture, the skirting or the door
    for name, (x, z, width, height, depth) in scene.PLATES.items():
        (item,) = near(found, name.split()[-1], (x, 0, z))
        assert item["sure"]
        assert item["width"] == pytest.approx(width, abs=0.015)
        assert item["height"] == pytest.approx(height, abs=0.015)
        assert item["depth"] == pytest.approx(depth, abs=0.004)
        assert item["facing"] == pytest.approx([0, 1, 0])


@pytest.mark.parametrize(
    "form,x,y,width,height",
    [("downlight", 1.0, 1.0, 0.10, 0.10), ("round", 2.5, 1.0, 0.35, 0.35), ("linear", 1.5, 3.0, 1.2, 0.1), ("panel", 3.9, 3.0, 1.2, 0.3)],
)
def test_lights_are_found(found, form, x, y, width, height):
    (item,) = near(found, "light", (x, y, scene.HEIGHT))
    assert item["form"] == form and item["sure"]
    assert (item["width"], item["height"]) == pytest.approx((width, height), abs=0.035)


def test_pendant_and_smoke_alarm_are_doubtful(found):
    (pendant,) = near(found, "light", (2.6, 2.2, scene.HEIGHT))
    assert pendant["form"] == "pendant" and not pendant["sure"]
    assert pendant["width"] == pytest.approx(0.30, abs=0.03)
    assert pendant["drop"] == pytest.approx(0.65, abs=0.06)
    (alarm,) = near(found, "light", (4.0, 1.0, scene.HEIGHT))
    assert not alarm["sure"] and "smoke alarm" in alarm["note"]
    assert len([i for i in found if i["kind"] == "light"]) == 6


def test_surface_seen_from_the_other_side():
    # The wall is there with the wrong thickness, so that its other face lies on the scan.
    points, colours = scene.scan()
    result = scene.result()
    wall = result["storeys"][0]["walls"][0]
    wall["start"], wall["end"] = [0, 0.055], [5, 0.055]
    patches = plan.wall_patches(result)
    items, _ = services.find_services(scene.cut(patches, points, colours), result)
    assert len(items) == 3
    assert all(item["facing"] == pytest.approx([0, 1, 0]) for item in items)


def test_coarse_scan_is_reported():
    points, colours = scene.scan(0.02, 0.003)
    _, notes = find(points, colours)
    assert any("likely to be missed" in note for note in notes)


def test_empty_wall_gives_nothing():
    rng = np.random.default_rng(1)
    points = np.stack([rng.random(200000) * 5, rng.normal(0, 0.002, 200000), rng.random(200000) * 1.9], axis=1)
    assert find(points, None)[0] == []


def test_job_folder_is_read_and_page_written(tmp_path):
    points, colours = scene.scan(0.006)
    result = scene.result()
    data, patches = [], []
    for patch, part, rgb in scene.cut(plan.wall_patches(result) + plan.ceiling_patches(result), points, colours):
        record = np.zeros(len(part), services.RECORD)
        record["xyz"], record["colour"][:, :3] = part - [100, 0, 0], rgb[:, ::-1]
        patches.append(dict(patch, start=sum(map(len, data)), count=len(part)))
        data.append(record)
    np.concatenate(data).tofile(str(tmp_path / "patches.bin"))
    transform = [[1, 0, 0, 100], [0, 1, 0, 0], [0, 0, 1, 0]]
    job = {"transform": transform, "colours": True, "swapped": True, "patches": patches, "result": result}
    (tmp_path / "services.json").write_text(json.dumps(job))
    services.run(str(tmp_path))
    items = json.loads((tmp_path / "found.json").read_text())["items"]
    assert [i["number"] for i in items] == list(range(1, len(items) + 1))
    assert len(items) == 9
    page = (tmp_path / "services.html").read_text(encoding="utf-8")
    assert page.count("<figure") == 9 and "Found 6 lights, 1 switches, 2 power outlets" in page


def test_section_box_limits_what_is_read():
    patches = plan.wall_patches(scene.result()) + plan.ceiling_patches(scene.result())
    kept = plan.clip(patches, lambda x, y, z: 2 < x < 4 and -1 < y < 2 and z < 2.65)
    wall = [p for p in kept if p["kind"] == "wall"]
    assert [p["item"] for p in wall] == [0, 0]
    assert wall[0]["low"][0] == pytest.approx(2, abs=0.11) and wall[0]["high"][0] == pytest.approx(4, abs=0.11)
    assert [p["kind"] for p in kept[2:]] == ["ceiling", "below"]  # though the box ends below it
    assert plan.clip(patches, lambda x, y, z: False) == []


def test_ceilings_at_one_height_are_read_together():
    result = scene.result(True)
    result["storeys"][0]["ceilings"].append({"outline": [[[6, 0], [8, 0], [8, 3]]], "elevation": 2.4})
    assert [p["item"] for p in plan.ceiling_patches(result)] == [[2], [2], [0, 1], [0, 1]]


# Revit


@pytest.fixture
def revit():
    """The add-on's Revit side, with a stand-in for Revit and for the parts of .NET that it uses."""
    before = dict(sys.modules)
    import fake_model as fake

    fake.install()
    import struct

    class Bytes(bytearray):
        pass

    def copy_to(value):
        data = struct.pack("<i" if isinstance(value, int) else "<f", value)
        return fake.Thing(CopyTo=lambda target, at: target.__setitem__(slice(at, at + 4), data))

    def refuse(*values):
        raise ValueError("no pointer here")

    class Stream(object):
        def __init__(self, path):
            self.file = open(path, "wb")
            self.Close = self.file.close

        def Write(self, data, start, count):
            self.file.write(bytes(data[start : start + count]))

    names = {
        "System": dict(
            Array=fake.Thing(CreateInstance=lambda kind, size: Bytes(size)), Byte=None, Single=None, Buffer=None,
            BitConverter=fake.Thing(GetBytes=copy_to),
        ),
        "System.IO": dict(File=fake.Thing(Create=Stream)),
        "System.Runtime": {},
        "System.Runtime.InteropServices": dict(Marshal=fake.Thing(Copy=refuse)),
        "System.Collections": {},
        "System.Collections.Generic": {},
    }
    for name, values in names.items():
        module = types.ModuleType(name)
        module.__dict__.update(values)
        sys.modules[name] = module

    class Planes(list):
        Add = Append = list.append

    class Generic(object):
        def __getitem__(self, kind):
            return Planes

    sys.modules["System.Collections.Generic"].List = Generic()
    sys.modules["Autodesk.Revit.DB"].Plane = fake.Thing(CreateByNormalAndOrigin=lambda normal, origin: (normal, origin))
    for name in [n for n in sys.modules if n.startswith("pc2rvt_addin.") and not n.endswith("plan")]:
        del sys.modules[name]
    # Not "from pc2rvt_addin import", which can give the modules of an earlier test.
    fittings, patches = [importlib.import_module("pc2rvt_addin." + name) for name in ("fittings", "patches")]

    sys.modules["Autodesk.Revit.DB"].SketchPlane = fake.Thing(Create=lambda document, plane: plane[1])
    yield fake.Thing(fake=fake, fittings=fittings, patches=patches)
    for name in [n for n in sys.modules if n not in before]:
        del sys.modules[name]
    sys.modules.update(before)


def test_patches_are_read_from_the_cloud(revit, tmp_path):
    points = [(0.5 * k, 0.01, 1.0 + 0.5 * (k % 7), 0x112233 + k) for k in range(1, 30)]
    patches = plan.wall_patches(scene.result())
    rows = revit.patches.read_patches(revit.fake.Cloud(points), patches, str(tmp_path), lambda done, total: True)
    data = np.fromfile(str(tmp_path / "patches.bin"), services.RECORD)
    assert sum(p["count"] for p in patches) == len(data) == patches[0]["count"]
    matrix = np.array(rows)
    placed = data["xyz"] @ matrix[:, :3].T + matrix[:, 3]
    expected = np.array([p[:3] for p in points if p[0] * FEET < 5]) * FEET
    assert sorted(placed[:, 0]) == pytest.approx(sorted(expected[:, 0]), abs=1e-5)
    assert set(data["colour"].copy().view("<u4").ravel()) <= {p[3] for p in points}




def model(fake):
    ft = 1 / fake.FEET
    wall = fake.Wall(fake.PlanarFace(fake.XYZ(0, 0, 0), fake.XYZ(0, 1, 0), fake.XYZ(0, 0, 0), fake.XYZ(5 * ft, 0, 2.7 * ft)))
    z = 2.7 * ft
    ceiling = fake.Ceiling(fake.PlanarFace(fake.XYZ(0, 0, z), fake.XYZ(0, 0, -1), fake.XYZ(0, 0, z), fake.XYZ(5 * ft, 4 * ft, z)))
    return fake.Document(wall, ceiling)


def test_items_are_placed_on_faces(revit, tmp_path):
    fake = revit.fake
    items = find(*scene.scan(0.006))[0]
    doc, drawn = model(fake), []

    def new_family(template):
        drawn.append(fake.Document(fake.GenericForm(1.0)))
        return drawn[-1]

    app = fake.Thing(NewFamilyDocument=new_family)
    report = revit.fittings.place_all(app, doc, items, {}, "x.rft", str(tmp_path))
    assert report == ["Placed 6 lights, 1 switch, 2 power outlets."]
    placed = [e for e in doc.elements if isinstance(e, fake.FamilyInstance)]
    assert {e.category.split("OST_")[1] for e in placed} == {"LightingFixtures", "LightingDevices", "ElectricalFixtures"}
    assert all(d.closed for d in drawn)
    switch = next(e for e in placed if "Switch" in e.symbol.name)
    assert switch.symbol.name == "Existing Switch 76 x 116 mm"
    assert switch.Location.Point.Y == pytest.approx(0) and abs(switch.direction.X) == 1
    assert switch.symbol.solids[0].plane.Z == 1.0  # on top of the block in the template
    pendant = next(e for e in placed if "Pendant" in e.symbol.name)
    assert len(pendant.symbol.solids) == 3
    # Again: everything is there, so nothing is added and no family is made.
    count = len(drawn)
    report = revit.fittings.place_all(app, doc, items, {}, "x.rft", str(tmp_path))
    assert report[0] == "Placed 0 lights, 0 switches, 0 power outlets." and len(report) == 10 and len(drawn) == count


def test_items_without_a_wall_or_ceiling_are_reported(revit, tmp_path):
    fake = revit.fake
    items = find(*scene.scan(0.006))[0]
    doc = model(fake)
    doc.elements = doc.elements[:1]
    symbol = fake.FamilySymbol("Own", "BuiltInCategory.OST_ElectricalFixtures")
    app = fake.Thing(NewFamilyDocument=lambda template: fake.Document())
    chosen = {"outlet": symbol}
    report = revit.fittings.place_all(app, doc, items, chosen, "x.rft", str(tmp_path))
    assert report[0] == "Placed 0 lights, 1 switch, 2 power outlets."
    assert sum("there is no ceiling there" in line for line in report) == 6
    assert sum(e.symbol is symbol for e in doc.elements if isinstance(e, fake.FamilyInstance)) == 2


def test_names_and_swapping():
    items = find(*scene.scan(0.006))[0]
    outlet = next(i for i in items if i["kind"] == "outlet")
    assert plan.family_name(outlet) == "Existing Power Outlet 116 x 76 mm"
    assert plan.family_name(plan.swapped(outlet)) == "Existing Switch 116 x 76 mm"
    assert plan.label(outlet).endswith("mm above the floor, level 1")
    assert len({plan.label(i) for i in items}) == len(items)

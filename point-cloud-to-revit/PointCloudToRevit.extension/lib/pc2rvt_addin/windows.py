# -*- coding: utf-8 -*-
"""Makes a loadable window family from the measurements of an isolated window, see window.py of the engine."""
from __future__ import division

from Autodesk.Revit import DB

from pc2rvt_addin.families import WallFamily
from pc2rvt_addin.plan import fit_panes, split_panes

TEMPLATES = ("Metric Window.rft", "Window.rft")
PANE = 0.006
FRAME = DB.BuiltInCategory.OST_WindowsFrameMullionProjection
GLASS = DB.BuiltInCategory.OST_WindowsGlassProjection
SAME = 0.0005


def create_window(app, project, template, window, width, height, sill, name, type_name, folder):
    """Make the family, save it in folder and load it into the project. Returns report lines. See make_window."""
    return make_window(app, project, template, window, width, height, sill, name, type_name, folder)[2]


def make_window(app, project, template, window, width, height, sill, name, type_name, folder):
    """Make the family, save it in folder and load it into the project.

    Returns (family, 1 or -1 for its exterior side towards +y or -y, report lines). width, height and
    sill are the size of the opening and its height above the floor, in metres.
    """
    family = WallFamily(app, template)
    try:
        report = _Window(family, window, width, height).build(sill, type_name)
        stiff = family.check_flex()
    except Exception:
        family.close()
        raise
    if stiff:
        report.append(
            "These parts did not follow when another size was tried: {}. The family is right at {}, "
            "but do not change its size without checking them.".format(", ".join(stiff), type_name)
        )
    try:
        loaded, path = family.save_and_load(project, folder, name)
    except Exception:
        family.close()
        raise
    report = ["Loaded the window family {}, type {}.".format(loaded.Name, type_name), "Saved as {}".format(path)] + report
    return loaded, -family.inward, report


class _Window(object):
    """Draws one window. Places along the wall and up count from the lower left corner, seen from inside."""

    def __init__(self, family, window, width, height):
        self.family, self.window = family, window
        self.width, self.height = width, height
        self.panes = fit_panes(window, width, height)
        self._across, self._up = {}, {}
        self._bars, self._edges = [0, 0], 0

    def build(self, sill, type_name):
        family, report = self.family, []
        family.set_size(
            type_name, self.width, self.height, DB.BuiltInParameter.WINDOW_WIDTH, DB.BuiltInParameter.WINDOW_HEIGHT
        )
        family.set_sill(sill)
        # Someone inside looks towards the front of the wall, the exterior.
        self.way = 1 if family.inward < 0 else -1
        self.left, self.right = (family.left, family.right) if self.way > 0 else (family.right, family.left)
        self.head = family.formula("Opening Top", "{0} + {1}", family.sill, family.height)
        self.frame_material = family.material("Frame Material")
        self.glass_material = family.material("Glass Material")
        try:
            parts = split_panes(self.panes, (0.0, 0.0), (self.width, self.height))
        except ValueError:
            largest = max(self.panes, key=lambda p: (p["high"][0] - p["low"][0]) * (p["high"][1] - p["low"][1]))
            whole = dict(
                largest,
                low=[min(p["low"][k] for p in self.panes) for k in (0, 1)],
                high=[max(p["high"][k] for p in self.panes) for k in (0, 1)],
            )
            self.panes = [whole]
            parts = split_panes(self.panes, (0.0, 0.0), (self.width, self.height))
            report.append("The bars do not divide the window in a regular way, so the family has one pane. Add the bars by hand.")
        self._outer_edges()
        self._draw(parts)
        for name, edge, trim in (
            ("Inside", family.back, self.window["trim_inside"]),
            ("Outside", family.front, self.window["trim_outside"]),
        ):
            if trim:
                self._architrave(name, edge, trim)
        family.comment(
            "From the point cloud, {:.0f} x {:.0f} mm measured".format(
                self.window["width"] * 1000, self.window["height"] * 1000
            )
        )
        return report

    # Places

    def _outer_edges(self):
        """The frame keeps its width when the size of the window changes."""
        family, panes = self.family, self.panes
        self._across = {self._key(0.0): self.left, self._key(self.width): self.right}
        self._up = {self._key(0.0): family.sill, self._key(self.height): self.head}
        low, high = [[f(p[end][k] for p in panes) for k in (0, 1)] for f, end in ((min, "low"), (max, "high"))]
        size = family.length("Left Frame Width", low[0])
        self._across[self._key(low[0])] = family.offset(self.left, self.way * low[0], size)
        size = family.length("Right Frame Width", self.width - high[0])
        self._across[self._key(high[0])] = family.offset(self.right, -self.way * (self.width - high[0]), size)
        size = family.length("Bottom Frame Height", low[1])
        self._up[self._key(low[1])] = family.formula("Glass Bottom", "{0} + {1}", family.sill, size)
        size = family.length("Top Frame Height", self.height - high[1])
        self._up[self._key(high[1])] = family.formula("Glass Top", "{0} - {1}", self.head, size)

    @staticmethod
    def _key(at):
        return int(round(at * 1000))

    def _bar(self, axis, a, b):
        """Places for the two sides of a bar. It keeps its thickness, and its share of the window."""
        family = self.family
        known = self._up if axis else self._across
        if self._key(a) in known and self._key(b) in known:
            return
        self._bars[axis] += 1
        name = "{} {}".format("Transom" if axis else "Mullion", self._bars[axis])
        thickness = family.length("{} Thickness".format(name), b - a)
        share = "{{0}} * {:.5f}".format(a / (self.height if axis else self.width))
        if axis:
            low = family.formula("{} Bottom".format(name), "{0} + " + share.replace("{0}", "{1}"), family.sill, family.height)
            known.setdefault(self._key(a), low)
            known.setdefault(self._key(b), family.formula("{} Top".format(name), "{0} + {1}", low, thickness))
        else:
            place = family.formula("{} Position".format(name), share, family.width)
            low = family.offset(self.left, self.way * a, place)
            known.setdefault(self._key(a), low)
            known.setdefault(self._key(b), family.offset(low, self.way * (b - a), thickness))

    def _place(self, axis, at):
        """The plane or height at a place. Edges that are no side of a bar keep their distance from the frame."""
        known, size = (self._up, self.height) if axis else (self._across, self.width)
        key = self._key(at)
        if key not in known:
            family = self.family
            if axis:
                self._edges += 1
                name = "Edge {}".format(self._edges)
                from_head = at > size / 2
                distance = family.length("{} Distance".format(name), size - at if from_head else at)
                base = self.head if from_head else family.sill
                known[key] = family.formula("{} Height".format(name), "{0} - {1}" if from_head else "{0} + {1}", base, distance)
            elif at > size / 2:
                known[key] = family.offset(self.right, -self.way * (size - at))
            else:
                known[key] = family.offset(self.left, self.way * at)
        return known[key]

    def _deep(self, depth):
        """A plane at a depth behind the inside face. It keeps its distance from the face that was scanned."""
        family = self.family
        if self.window["seen_from"] == "outside":
            return family.offset(family.front, self.window["wall_thickness"] - depth)
        return family.offset(family.back, -depth)

    # Parts

    def _box(self, name, low, high, front, back, category, material):
        """A box, unless it has no size."""
        if high[0] - low[0] < SAME or high[1] - low[1] < SAME:
            return
        x = [self._place(0, v) for v in (low[0], high[0])]
        z = [self._place(1, v) for v in (low[1], high[1])]
        self.family.box(name, x[0], x[1], front, back, z[0], z[1], category, material)

    def _draw(self, part):
        if part[0] == "split":
            _, axis, a, b, first, second = part
            self._bar(axis, a, b)
            low, high = _extent(part)
            fronts = [pane["front"] for pane in _panes(part)]
            backs = [pane["back"] for pane in _panes(part)]
            if _extent(first)[1][axis] <= a + SAME:
                low[axis], high[axis] = a, b
                front, back = self._deep(sum(fronts) / len(fronts)), self._deep(sum(backs) / len(backs))
                self._box("Transom" if axis else "Mullion", low, high, front, back, FRAME, self.frame_material)
            self._draw(first)
            self._draw(second)
            return
        _, pane, low, high = part
        a, b = pane["low"], pane["high"]
        front, back = self._deep(pane["front"]), self._deep(pane["back"])
        for corners in (
            (low, (a[0], high[1])),
            ((b[0], low[1]), high),
            ((a[0], low[1]), (b[0], a[1])),
            ((a[0], b[1]), (b[0], high[1])),
        ):
            self._box("Frame", corners[0], corners[1], front, back, FRAME, self.frame_material)
        self._box(
            "Glass", a, b, self._deep(pane["glass"] - PANE / 2), self._deep(pane["glass"] + PANE / 2), GLASS, self.glass_material
        )

    def _architrave(self, side, edge, trim):
        family, material = self.family, self.frame_material
        width = family.length("{} Architrave Width".format(side), trim["width"])
        depth = family.length("{} Architrave Projection".format(side), trim["projection"])
        out = -1 if edge is family.front else 1
        face = family.offset(edge, out * trim["projection"], depth)
        a = family.offset(family.left, -trim["width"], width)
        b = family.offset(family.right, trim["width"], width)
        top = family.formula("{} Architrave Top".format(side), "{0} + {1}", self.head, width)
        name = "{} architrave".format(side)
        bottom = family.sill
        if trim.get("bottom"):
            bottom = family.formula("{} Architrave Bottom".format(side), "{0} - {1}", family.sill, width)
            family.box(name, family.left, family.right, edge, face, bottom, family.sill, FRAME, material)
        family.box(name, a, family.left, edge, face, bottom, top, FRAME, material)
        family.box(name, family.right, b, edge, face, bottom, top, FRAME, material)
        family.box(name, family.left, family.right, edge, face, self.head, top, FRAME, material)


def _panes(part):
    return [part[1]] if part[0] == "pane" else _panes(part[4]) + _panes(part[5])


def _extent(part):
    """Lower left and upper right corner of a part."""
    if part[0] == "pane":
        return [list(part[2]), list(part[3])]
    first, second = _extent(part[4]), _extent(part[5])
    return [[min(first[0][k], second[0][k]) for k in (0, 1)], [max(first[1][k], second[1][k]) for k in (0, 1)]]

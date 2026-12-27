"""Writes an HTML page with the plan and section of each stair over the scanned points."""

import base64
import html

import numpy as np

from .preview import _png

PAGE = """<!doctype html><meta charset="utf-8"><title>Stairs preview</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff}
.views{display:flex;flex-wrap:wrap;gap:20px;align-items:flex-start}
figure{margin:0;flex:1 1 420px;max-width:760px}figcaption{margin:4px 0 12px;color:#4d5a68}
svg{width:100%%;max-height:70vh;border:1px solid #d5dbe1}
.key span{display:inline-block;width:18px;height:0;margin:0 6px 0 18px;vertical-align:4px;border-top:3px solid}
.key span:first-child{margin-left:0}
</style><h1>Check the stairs before creating them</h1>
<p class="key"><span style="border-color:#FC7D13"></span>riser that was found
<span style="border-color:#c62f2f;border-top-style:dashed"></span>riser of a tread or floor that was hidden, filled in
<span style="border-color:#2f6fd0"></span>landing. Grey is the scan. The arrow points up.</p>
%s"""

FOUND, ASSUMED, LANDING, DARK = "#FC7D13", "#c62f2f", "#2f6fd0", "#1d2733"


def _picture(places, low, size):
    """The points as an SVG image, darker where there are more."""
    cell = max(size) / 700
    shape = np.ceil(size / cell).astype(int) + 1
    ij = ((places - low) / cell).astype(int)
    ij = ij[((ij >= 0) & (ij < shape)).all(axis=1)]
    counts = np.zeros(shape)
    np.add.at(counts, tuple(ij.T), 1)
    usual = np.median(counts[counts > 0]) if len(ij) else 1
    grey = np.where(counts > 0, 205 - 95 * np.minimum(counts / (3 * usual), 1), 255).astype(np.uint8)
    png = base64.b64encode(_png(grey.T[::-1])).decode()
    return '<image width="%.3f" height="%.3f" y="%.3f" href="data:image/png;base64,%s"/>' % (
        shape[0] * cell, shape[1] * cell, size[1] - shape[1] * cell, png)


class _Drawing:
    def __init__(self, places, low, high):
        self.low, self.size = np.asarray(low, float), np.asarray(high, float) - low
        self.unit = max(self.size) / 100
        self.parts = [_picture(places, self.low, self.size)]

    def at(self, p):
        return "%.3f,%.3f" % (p[0] - self.low[0], self.low[1] + self.size[1] - p[1])

    def line(self, points, colour, width=0.5, dashed=False):
        dash = ' stroke-dasharray="%.3f"' % (1.2 * self.unit) if dashed else ""
        self.parts.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="%.3f"%s/>' % (
            " ".join(self.at(p) for p in points), colour, width * self.unit, dash))

    def text(self, p, words):
        x, y = self.at(p).split(",")
        self.parts.append(
            '<text x="%s" y="%s" font-size="%.3f" text-anchor="middle" dominant-baseline="central" fill="%s" '
            'stroke="#fff" stroke-width="%.3f" paint-order="stroke">%s</text>'
            % (x, y, 2.6 * self.unit, DARK, 0.7 * self.unit, words))

    def figure(self, caption):
        return '<figure><svg viewBox="0 0 %.3f %.3f">%s</svg><figcaption>%s</figcaption></figure>' % (
            *self.size, "".join(self.parts), caption)


def _is_seen(flight, k):
    """Whether the surface above riser k was scanned."""
    return flight["scanned"][k]


def _plan(points, stair):
    corners = np.vstack([np.array(f["lines"]).reshape(-1, 2) for f in stair["flights"]]
                        + [np.array(landing["outline"]) for landing in stair["landings"]])
    low, high = corners.min(axis=0) - 0.6, corners.max(axis=0) + 0.6
    near = ((points[:, :2] > low) & (points[:, :2] < high)).all(axis=1)
    near &= (points[:, 2] > stair["base"] - 0.05) & (points[:, 2] < stair["top"] + 0.05)
    drawing = _Drawing(points[near, :2], low, high)
    for landing in stair["landings"]:
        drawing.line(landing["outline"] + landing["outline"][:1], LANDING, 0.6)
    for flight in stair["flights"]:
        lines = np.array(flight["lines"])
        for side, key in ((0, "left"), (1, "right")):
            drawing.line(flight.get(key) or lines[:, side], FOUND, 0.35)
        middles = lines.mean(axis=1)
        drawing.line(middles, DARK, 0.25)
        way = middles[-1] - middles[-2]
        way = way / np.hypot(*way) * 2.2 * drawing.unit
        across = np.array([-way[1], way[0]]) / 2
        drawing.line([middles[-1] - way + across, middles[-1], middles[-1] - way - across], DARK, 0.4)
        for k, line in enumerate(lines, 1):
            seen = _is_seen(flight, k)
            drawing.line(line, FOUND if seen else ASSUMED, 0.5, not seen)
            if k in (1, len(lines)) or (flight["first"] + k) % 5 == 0:
                drawing.text(line.mean(axis=0), "%d" % (flight["first"] + k))
    return drawing.figure("Plan. The numbers count the risers from the bottom.")


def _section(points, stair, flight, number):
    lines = np.array(flight["lines"])
    middles = lines.mean(axis=1)
    length = np.hypot(*(middles[-1] - middles[0]))
    up = (middles[-1] - middles[0]) / length
    side = np.array([up[1], -up[0]])
    start, centre = middles[0] @ up, middles[0] @ side
    rise, count = stair["rise"], len(lines)
    base = stair["base"] + flight["first"] * rise
    along, across = points[:, :2] @ up - start, points[:, :2] @ side - centre
    low, high = np.array([-0.8, base - 0.2]), np.array([length + 0.8, base + count * rise + 0.3])
    near = (np.abs(across) < flight["width"] / 2 - 0.05) & (along > low[0]) & (along < high[0])
    near &= (points[:, 2] > low[1]) & (points[:, 2] < high[1])
    drawing = _Drawing(np.column_stack([along[near], points[near, 2]]), low, high)
    places = middles @ up - start
    drawing.line([(low[0], base), (0, base)], FOUND if flight["scanned"][0] else ASSUMED, 0.4, not flight["scanned"][0])
    for k in range(1, count + 1):
        z, end = base + k * rise, places[k] if k < count else high[0]
        seen = _is_seen(flight, k)
        drawing.line([(places[k - 1], z - rise), (places[k - 1], z), (end, z)], FOUND if seen else ASSUMED, 0.4, not seen)
    return drawing.figure("Flight %d in section, as Revit will make it." % number)


def write_stairs_page(path, points, result):
    parts = ["<p>%s</p>" % html.escape(note) for note in result["notes"]]
    if not result["stairs"]:
        parts.append("<p><b>No stairs were found.</b></p>")
    for number, stair in enumerate(result["stairs"], 1):
        parts.append("<h2>Stair %d</h2><p>%d risers of %.0f mm, %.3f m in all.%s</p>" % (
            number, stair["risers"], stair["rise"] * 1000, stair["top"] - stair["base"],
            "".join("<br>Flight %d: %d risers, going %.0f mm, %.2f m wide%s." % (
                k, f["risers"], f["going"] * 1000, f["width"],
                {"straight": "", "curved": ", curved", "winding": ", with winders"}[f["kind"]])
                for k, f in enumerate(stair["flights"], 1))))
        if stair["notes"]:
            parts.append("<ul>%s</ul>" % "".join("<li>%s</li>" % html.escape(n) for n in stair["notes"]))
        views = [_plan(points, stair)]
        views += [_section(points, stair, f, k) for k, f in enumerate(stair["flights"], 1) if f["kind"] == "straight"]
        parts.append('<div class="views">%s</div>' % "".join(views))
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % "".join(parts))

"""Writes an HTML page with a plan of each storey over the scanned points."""

import base64
import html
import json
import struct
import zlib

import numpy as np
from scipy.spatial import cKDTree

from .curves import Straight, line_of
from .geometry import inside

PAGE = """<!doctype html><meta charset="utf-8"><title>Point cloud preview</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff}
svg{width:100%%;max-height:85vh;border:1px solid #d5dbe1}
.key span{display:inline-block;width:14px;height:14px;margin:0 6px 0 18px;vertical-align:-2px}
table{border-collapse:collapse;margin:12px 0 32px}td,th{padding:3px 14px 3px 0;text-align:left}
</style><h1>Check before creating</h1>
<p class="key">Walls:<span style="background:#1c7c54"></span>confidence 0.75 or more
<span style="background:#d98200"></span>0.5 to 0.75<span style="background:#c62f2f"></span>below 0.5
<span style="border:2px solid #2f6fd0;box-sizing:border-box"></span>floor outline.<br>
<span style="border:2px solid #7a3ea8;background:#fff;box-sizing:border-box"></span>door or other opening from the floor
<span style="border:2px solid #0e8fb3;background:#c9eef7;box-sizing:border-box"></span>window
<span style="background:#1d2733"></span>column. Hold the pointer over one to see its size.<br>
%sDashed walls were scanned from one side, so their thickness is assumed. Grey is the scan.</p>
%s"""

SURVEY = '''<span style="background:#d0006f;height:4px;vertical-align:4px;margin-left:0"></span>lines from the survey drawing %s<br>
'''


def _png(pixels):
    """Encode a uint8 array as a PNG: height x width for grey, or x 3 for colour."""
    height, width = pixels.shape[:2]
    rows = np.hstack([np.zeros((height, 1), np.uint8), pixels.reshape(height, -1)]).tobytes()

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 0 if pixels.ndim == 2 else 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 6))
        + chunk(b"IEND", b"")
    )


def _cut(points, storey):
    """Plan positions of the points between the floor and the ceiling."""
    low = storey["elevation"] + 0.1
    high = storey["elevation"] + storey["height"] - 0.1
    return points[(points[:, 2] > low) & (points[:, 2] < high), :2]


def _near_ceilings(points, storey):
    """Plan positions of the points around the ceilings, or None if there are none."""
    heights = [c["elevation"] for c in storey["ceilings"]]
    if not heights:
        return None
    return points[(points[:, 2] > min(heights) - 0.1) & (points[:, 2] < max(heights) + 0.1), :2]


def _raster(band, finest=0.03, largest=2000):
    """Picture of points on plan: (data URI, lower left corner, size), in metres."""
    low, high = band.min(axis=0) - 0.5, band.max(axis=0) + 0.5
    pixel = max(finest, (high - low).max() / largest)
    shape = np.ceil((high - low) / pixel).astype(int)
    ij = np.minimum(((band - low) / pixel).astype(int), shape - 1)
    counts = np.bincount(ij[:, 0] * shape[1] + ij[:, 1], minlength=shape[0] * shape[1])
    counts = counts.reshape(shape).T[::-1]
    top = max(1.0, np.percentile(counts[counts > 0], 95))
    image = (255 - 130 * np.sqrt(np.minimum(counts / top, 1))).astype(np.uint8)
    return "data:image/png;base64," + base64.b64encode(_png(image)).decode(), low, shape * pixel


def write_plans(path, points, result):
    """Writes the pictures of the scan that the page for corrections shows, see markup.py."""

    def picture(band):
        if band is None or not len(band):
            return None
        png, low, size = _raster(band, 0.02, 2500)
        return {"png": png, "x": low[0], "y": low[1], "w": size[0], "h": size[1]}

    plans = {
        "storeys": [
            {"plan": picture(_cut(points, s)), "ceilings": picture(_near_ceilings(points, s))}
            for s in result["storeys"]
        ],
        "roofs": picture(points[:, :2]),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plans, f)


def _plan(points, storey, survey):
    return _drawing(_cut(points, storey), storey["floors"], storey["walls"], [], storey["columns"], survey=survey)


HARDLY_SEEN = 0.1  # share of a roof below which it counts as assumed


def _strip(line, low, high, half):
    """Outline of the part of a wall between two distances from its start."""
    steps = 1 if isinstance(line, Straight) else max(2, int(np.ceil((high - low) / line.radius / 0.1)))
    t = np.linspace(low, high, steps + 1)
    return np.vstack([line.at(t, half), line.at(t[::-1], -half)])


def _drawing(band, floors, walls, roofs, columns=(), ceilings=(), survey=()):
    if not len(band):
        return ""
    png, low, size = _raster(band)
    top = low[1] + size[1]

    def xy(p):
        return "%.3f,%.3f" % (p[0] - low[0], top - p[1])

    parts = [
        '<svg viewBox="0 0 %.3f %.3f"><image width="%.3f" height="%.3f" href="%s"/>' % (*size, *size, png)
    ]
    for loops in floors:
        path = " ".join("M" + " L".join(xy(p) for p in loop) + " Z" for loop in loops)
        parts.append(
            '<path d="%s" fill="#2f6fd0" fill-opacity=".08" fill-rule="evenodd" stroke="#2f6fd0" stroke-width=".04"/>'
            % path
        )
    for number, wall in enumerate(walls, 1):
        line, half = line_of(wall), wall["thickness"] / 2
        c = wall["confidence"]
        colour = "#1c7c54" if c >= 0.75 else "#d98200" if c >= 0.5 else "#c62f2f"
        label = "%s %d: %.0f mm%s, confidence %.2f%s" % (
            "Curved wall, radius %.2f m," % line.radius if wall.get("middle") else "Wall",
            number,
            wall["thickness"] * 1000,
            "" if wall["thickness_measured"] else " (assumed)",
            c,
            ", from the survey drawing" if wall.get("surveyed") else "",
        )
        parts.append(
            '<polygon points="%s" fill="%s" fill-opacity=".45" stroke="%s" stroke-width=".03"%s><title>%s</title></polygon>'
            % (
                " ".join(xy(p) for p in _strip(line, 0, line.length, half)),
                colour,
                colour,
                "" if wall["thickness_measured"] else ' stroke-dasharray=".15 .1"',
                html.escape(label),
            )
        )
        for opening in wall["openings"]:
            door = opening["kind"] == "door"
            first, last = (opening["position"] + side * opening["width"] / 2 for side in (-1, 1))
            text = "%s in wall %d: %.0f x %.0f mm" % (
                "Door" if door else "Window",
                number,
                opening["width"] * 1000,
                opening["height"] * 1000,
            )
            if not door:
                text += ", sill at %.0f mm" % (opening["sill"] * 1000)
            corners = _strip(line, first, last, max(half, 0.05))
            parts.append(
                '<polygon points="%s" fill="%s" stroke="%s" stroke-width=".04"><title>%s</title></polygon>'
                % (
                    " ".join(xy(p) for p in corners),
                    "#fff" if door else "#c9eef7",
                    "#7a3ea8" if door else "#0e8fb3",
                    text,
                )
            )
    for column in columns:
        size = np.array([column["width"], column["depth"]]) / 2
        c, s = np.cos(column["angle"]), np.sin(column["angle"])
        turn = np.array([[c, s], [-s, c]])
        steps = (
            [(np.cos(t), np.sin(t)) for t in np.linspace(0, 2 * np.pi, 24, endpoint=False)]
            if column["round"]
            else [(1, 1), (-1, 1), (-1, -1), (1, -1)]
        )
        parts.append(
            '<polygon points="%s" fill="#1d2733"><title>Column: %.0f x %.0f mm, confidence %.2f</title></polygon>'
            % (
                " ".join(xy(column["centre"] + (p * size) @ turn) for p in np.array(steps)),
                column["width"] * 1000,
                column["depth"] * 1000,
                column["confidence"],
            )
        )
    for ceiling in ceilings:
        loops = ceiling["outline"]
        path = " ".join("M" + " L".join(xy(p) for p in loop) + " Z" for loop in loops)
        x, y = xy(_label_place(loops)).split(",")
        parts.append(
            '<path d="%s" fill="%s" fill-opacity=".2" fill-rule="evenodd" stroke="%s" stroke-width=".04"/>'
            '<text x="%s" y="%s" font-size=".35" text-anchor="middle">%.3f</text>'
            % (path, *(("#7a3ea8",) * 2 if ceiling.get("soffit") else ("#0a8f8f", "#0a6b6b")), x, y, ceiling["elevation"])
        )
    for number, roof in enumerate(roofs, 1):
        outline = np.array(roof["outline"])
        middle = xy(outline.mean(axis=0)).split(",")
        parts.append(
            '<polygon points="%s" fill="#FC7D13" fill-opacity="%s" stroke="#b85200" stroke-width=".05"%s/>'
            '<text x="%s" y="%s" font-size=".45" text-anchor="middle">%d</text>'
            % (
                " ".join(xy(p) for p in outline),
                ".25" if roof.get("seen", 1) >= HARDLY_SEEN else ".08",
                "" if roof.get("seen", 1) >= HARDLY_SEEN else ' stroke-dasharray=".25 .15"',
                middle[0],
                middle[1],
                number,
            )
        )
        if roof["downhill"]:
            tip = outline.mean(axis=0)[:2] + np.array(roof["downhill"]) * 1.2
            start = outline.mean(axis=0)[:2] + np.array(roof["downhill"]) * 0.3
            (x0, y0), (x1, y1) = (xy(p).split(",") for p in (start, tip))
            parts.append(
                '<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#b85200" stroke-width=".06"/>'
                '<circle cx="%s" cy="%s" r=".12" fill="#b85200"/>' % (x0, y0, x1, y1, x1, y1)
            )
    for a, b in survey:
        (x0, y0), (x1, y1) = xy(a).split(","), xy(b).split(",")
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#d0006f" stroke-width=".035"/>' % (x0, y0, x1, y1))
    return "".join(parts) + "</svg>"


def _label_place(loops):
    """A point well inside an outline."""
    outer = np.array(loops[0])
    low, high = outer.min(axis=0), outer.max(axis=0)
    x, y = np.meshgrid(*(np.linspace(low[k], high[k], 40)[1:-1] for k in (0, 1)))
    places = np.stack([x.ravel(), y.ravel()], axis=1)
    within = inside(outer, places)
    for hole in loops[1:]:
        within &= ~inside(np.array(hole), places)
    if not within.any():
        return outer.mean(axis=0)
    edge = np.vstack([np.linspace(a, b, 30) for loop in loops for a, b in zip(loop, np.roll(loop, -1, axis=0))])
    places = places[within]
    return places[cKDTree(edge).query(places)[0].argmax()]


def _ceiling_section(points, storey):
    ceilings = storey["ceilings"]
    if not ceilings:
        return ""
    return "<h3>Ceilings, with their elevation in metres. Purple ones are soffits outside.</h3>" + _drawing(
        _near_ceilings(points, storey), [], storey["walls"], [], ceilings=ceilings
    )


def _roof_section(points, roofs, survey):
    rows = "".join(
        "<tr><td>%d<td>%.1f&deg;<td>%.3f m<td>%s<td>%s<td>%.0f%%"
        % (
            number,
            np.degrees(np.arctan(roof["slope"])),
            min(p[2] for p in roof["outline"]),
            "above" if roof["scanned_face"] == "top" else "below",
            "%.0f mm" % (roof["thickness"] * 1000) if roof["thickness"] else "not measured",
            100 * roof.get("seen", 1),
        )
        for number, roof in enumerate(roofs, 1)
    )
    return (
        "<h2>Roofs</h2><p>Each line runs downhill to its dot. Dashed parts were hardly scanned. They follow from "
        "the other slopes, the walls and how roofs are usually built.</p>%s<table><tr><th>Roof<th>Slope"
        "<th>Lowest point<th>Scanned from<th>Thickness<th>Seen in the scan%s</table>"
        % (_drawing(points[:, :2], [], [], roofs, survey=survey), rows)
    )


def write_preview(path, points, result):
    survey = result.get("survey") or {"walls": (), "roof": ()}
    body = ["<p>%s</p>" % html.escape(w) for w in result["warnings"]]
    for number, storey in enumerate(result["storeys"], 1):
        slab = storey["slab_thickness"]
        body.append(
            "<h2>%s %d</h2>%s<table><tr><th>Elevation<td>%.3f m<tr><th>Floor to ceiling<td>%.3f m"
            "<tr><th>Slab thickness<td>%s<tr><th>Walls<td>%d<tr><th>Doors<td>%d<tr><th>Windows<td>%d<tr><th>Columns<td>%d<tr><th>Floor areas<td>%d<tr><th>Ceilings<td>%d<tr><th>Soffits<td>%d</table>%s"
            % (
                "Room off the main level," if storey["annex"] else "Level",
                number,
                _plan(points, storey, survey["walls"]),
                storey["elevation"],
                storey["height"],
                "%.0f mm" % (slab * 1000) if slab else "not measured",
                len(storey["walls"]),
                *(
                    sum(o["kind"] == kind for w in storey["walls"] for o in w["openings"])
                    for kind in ("door", "window")
                ),
                len(storey["columns"]),
                len(storey["floors"]),
                sum(not c.get("soffit") for c in storey["ceilings"]),
                sum(bool(c.get("soffit")) for c in storey["ceilings"]),
                _ceiling_section(points, storey),
            )
        )
    if result["roofs"]:
        body.append(_roof_section(points, result["roofs"], survey["roof"]))
    with open(path, "w", encoding="utf-8") as f:
        key = SURVEY % html.escape(survey["name"]) if "name" in survey else ""
        f.write(PAGE % (key, "\n".join(body)))

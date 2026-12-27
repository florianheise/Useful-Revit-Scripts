"""Writes the page that shows an isolated door over its scan, with the sizes that were measured."""

import base64
import html

import numpy as np

from .preview import _png

PAGE = """<!doctype html><meta charset="utf-8"><title>Door from the scan</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff}
.views{display:flex;flex-wrap:wrap;gap:24px;align-items:flex-end}figure{margin:0}
svg{height:min(62vh,640px);max-width:92vw;border:1px solid #d5dbe1}svg.plan{height:auto;width:min(620px,92vw)}
table{border-collapse:collapse;margin:20px 0}td,th{padding:3px 18px 3px 0;text-align:left}
</style><h1>Check the door</h1>
<p>Orange is what the family will show. Grey is the scan.</p>
<div class="views">%s</div><table>%s</table><ul>%s</ul>"""

PIXEL = 0.005


def _picture(x, y, low, high, weight=None):
    """Points as a picture. Darker is denser, or further back if weight gives the distance."""
    shape = np.ceil((np.array(high) - low) / PIXEL).astype(int)
    keep = (x > low[0]) & (x < high[0]) & (y > low[1]) & (y < high[1])
    i = ((x[keep] - low[0]) / PIXEL).astype(int)
    j = ((y[keep] - low[1]) / PIXEL).astype(int)
    flat = np.minimum(i, shape[0] - 1) * shape[1] + np.minimum(j, shape[1] - 1)
    if weight is None:
        counts = np.bincount(flat, minlength=shape.prod())
        shade = np.minimum(counts / max(1.0, np.percentile(counts[counts > 0], 90) if counts.any() else 1), 1) * 150
    else:
        front = np.full(shape.prod(), np.inf)
        np.minimum.at(front, flat, weight[keep])
        shade = np.where(np.isinf(front), 0, 40 + 170 * np.clip((front + 0.05) / 0.25, 0, 1))
    image = (255 - shade).astype(np.uint8).reshape(shape).T[::-1]
    return "data:image/png;base64," + base64.b64encode(_png(image)).decode(), shape * PIXEL


def _box(x0, y0, x1, y1, extra=""):
    return '<rect x="%.4f" y="%.4f" width="%.4f" height="%.4f" fill="none" stroke="#e0650a" stroke-width=".008" %s/>' % (
        min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0), extra,
    )


def _elevation(p, door, side):
    """View of the door from one side of the wall."""
    place = door["place"]
    out, face = place["out"][side], place["faces"][side]
    pull = side == place["pull"]
    # Someone in front of the wall sees its axis run to the right, or to the left from behind it.
    turn = -out
    x = turn * p[:, 0]
    behind = -out * (p[:, 1] - face)
    left, right = sorted((turn * place["low"], turn * place["high"]))
    low, high = (left - 0.35, -0.08), (right + 0.35, door["height"] + 0.35)
    near = behind > -0.12
    image, size = _picture(x[near], p[near, 2], low, high, behind[near])

    def sx(value):
        return value - low[0]

    def sy(value):
        return high[1] - value

    parts = [_box(sx(left), sy(0), sx(right), sy(door["height"]))]
    trim = door["trim_pull" if pull else "trim_push"]
    if trim:
        w = trim["width"]
        parts.append(_box(sx(left - w), sy(0), sx(right + w), sy(door["height"] + w)))
    if door["leaves"] == 2:
        middle = sx((left + right) / 2)
        parts.append(_box(middle, sy(0), middle, sy(door["height"])))
    glass = door["glass"]
    if glass:
        a, b = (glass["left"], glass["right"]) if pull else (glass["right"], glass["left"])
        parts.append(_box(sx(left + a), sy(glass["sill"]), sx(right - b), sy(glass["head"]), 'stroke-dasharray=".03 .02"'))
    title = "From the side it opens to" if pull else "From the other side"
    return (
        '<figure><figcaption>%s</figcaption><svg viewBox="0 0 %.4f %.4f"><image width="%.4f" height="%.4f" href="%s"/>%s</svg></figure>'
        % (title, *size, *size, image, "".join(parts))
    )


def _plan(p, door):
    """Plan at 1 m above the floor."""
    place = door["place"]
    cut = p[(p[:, 2] > 0.85) & (p[:, 2] < 1.25)]
    out = place["out"][place["pull"]] if place["pull"] < len(place["out"]) else -place["out"][0]
    first = place["faces"][0]
    back = place["faces"][1] if len(place["faces"]) == 2 else first - place["out"][0] * door["wall_thickness"]
    face = first if place["pull"] == 0 else back
    other = back if place["pull"] == 0 else first
    leaf = (place["high"] - place["low"]) / door["leaves"]
    low = (place["low"] - 0.4, min(first, back, face + out * (leaf + 0.1)) - 0.1)
    high = (place["high"] + 0.4, max(first, back, face + out * (leaf + 0.1)) + 0.1)
    image, size = _picture(cut[:, 0], cut[:, 1], low, high)

    def xy(u, v):
        return u - low[0], high[1] - v

    parts = [_box(*xy(place["low"], face), *xy(place["high"], other))]
    hinges = (-1, 1) if door["leaves"] == 2 else (place["hinge"],)
    for hinge in hinges:
        pivot = place["low"] if hinge < 0 else place["high"]
        a, b = xy(pivot, face), xy(pivot, face + out * leaf)
        c = xy(pivot - hinge * leaf, face)
        sweep = int((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0)
        parts.append(
            '<path d="M%.4f,%.4f L%.4f,%.4f A%.4f,%.4f 0 0 %d %.4f,%.4f" fill="none" stroke="#e0650a" stroke-width=".008"/>'
            % (*a, *b, leaf, leaf, sweep, *c)
        )
    return (
        '<figure><figcaption>Plan, 1 m above the floor</figcaption><svg class="plan" viewBox="0 0 %.4f %.4f">'
        '<image width="%.4f" height="%.4f" href="%s"/>%s</svg></figure>' % (*size, *size, image, "".join(parts))
    )


def _rows(door):
    measured = door["measured"]

    def mm(value, sure=True):
        return "%.0f mm%s" % (value * 1000, "" if sure else " (assumed)")

    def trim(value):
        return "%.0f mm wide, stands out %.0f mm" % (value["width"] * 1000, value["projection"] * 1000) if value else "none found"

    rows = [
        ("Width between the frame", mm(door["width"])),
        ("Height from the floor", mm(door["height"])),
        ("Leaves", str(door["leaves"])),
        ("Leaf in the scan", {"open": "open, %.0f degrees" % door["open_angle"], "closed": "closed", "missing": "not found"}[door["leaf"]]),
        ("Leaf thickness", mm(door["leaf_thickness"], measured["leaf_thickness"])),
        ("Hinges, from the side it opens to", "both" if door["leaves"] == 2 else door["hinge"] + ("" if measured["hinge"] else " (assumed)")),
        ("Wall thickness", mm(door["wall_thickness"], measured["wall_thickness"])),
        ("Architrave, side it opens to", trim(door["trim_pull"])),
        ("Architrave, other side", trim(door["trim_push"])),
    ]
    if door["glass"]:
        g = door["glass"]
        size = door["width"] - g["left"] - g["right"], g["head"] - g["sill"]
        rows.append(("Glass", "%.0f x %.0f mm, from %.0f mm above the floor" % (size[0] * 1000, size[1] * 1000, g["sill"] * 1000)))
    return "".join("<tr><th>%s<td>%s" % row for row in rows)


def write_door_preview(path, p, door):
    """p holds the points along the wall, across it and above the floor."""
    views = [_elevation(p, door, side) for side in range(len(door["place"]["faces"]))] + [_plan(p, door)]
    notes = "".join("<li>%s" % html.escape(note) for note in door["notes"])
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % ("".join(views), _rows(door), notes))

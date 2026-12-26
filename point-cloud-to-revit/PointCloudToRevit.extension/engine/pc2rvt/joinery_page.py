"""Writes the pages that show the joinery over the scan, to check before families are made."""

import html

import numpy as np

from .door_preview import _box, _picture
from .preview import _cut, _raster

NAMES = {"base": "Base unit", "tall": "Tall unit", "overhead": "Wall unit", "shelves": "Open shelves", "island": "Island"}
PAGE = """<!doctype html><meta charset="utf-8"><title>Joinery from the scan</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff}
.views{display:flex;flex-wrap:wrap;gap:24px;align-items:flex-end}figure{margin:0}
svg.one{height:min(56vh,560px);max-width:92vw;border:1px solid #d5dbe1}svg.plan{width:100%%;max-height:85vh;border:1px solid #d5dbe1}
table{border-collapse:collapse;margin:20px 0}td,th{padding:3px 18px 3px 0;text-align:left;vertical-align:top}
</style><h1>Check the joinery</h1>%s"""


def _rows(units):
    def mm(value, sure=True):
        return "%.0f%s" % (value * 1000, "" if sure else "*")

    rows = ["<tr><th>No.<th>What<th>Width<th>Depth<th>Height<th>From the floor<th>Parts<th>Confidence"]
    for unit in units:
        sure, parts = unit["measured"], []
        if unit["benchtop"]:
            parts.append("benchtop %s thick, stands out %s" % (mm(unit["benchtop"]["thickness"], sure["benchtop"]), mm(unit["benchtop"]["overhang"])))
        if unit["kick"]:
            parts.append("kickboard %s high, set back %s" % (mm(unit["kick"]["height"], sure["kick"]), mm(unit["kick"]["setback"], sure["kick"])))
        if unit["shelves"]:
            parts.append("shelves at " + ", ".join(mm(z) for z in unit["shelves"]))
        if unit["to_ceiling"]:
            parts.append("reaches the ceiling")
        rows.append(
            "<tr><td>%d<td>%s<td>%s<td>%s<td>%s<td>%s<td>%s<td>%.2f"
            % (
                unit["number"], NAMES[unit["kind"]], mm(unit["width"], sure["ends"]), mm(unit["depth"], sure.get("depth", True)),
                mm(unit["top"] - unit["bottom"]), mm(unit["bottom"]), html.escape("; ".join(parts)) or "&ndash;", unit["confidence"],
            )
        )
    return "<table>%s</table><p>Sizes in mm. * was not seen clearly, so it is assumed or less exact.</p>" % "".join(rows)


def _notes(notes):
    return "<ul>%s</ul>" % "".join("<li>%s" % html.escape(note) for note in notes) if notes else ""


def write_plan_page(path, points, result, units):
    """Numbered units on a plan of each storey."""
    from .joinery import corners_of, notes_on

    body = [
        "<p>The numbers are those of the list in Revit, where you choose which to make. Orange ones are ticked there, "
        "grey dashed ones are less likely and are not. The finder cannot tell built-in units from loose cupboards.</p>", _notes(notes_on(points)),
    ]
    for number, storey in enumerate(result["storeys"], 1):
        mine = [unit for unit in units if unit["storey"] == number]
        band = _cut(points, storey)
        if not mine or not len(band):
            continue
        png, low, size = _raster(band)
        top = low[1] + size[1]
        parts = ['<image width="%.3f" height="%.3f" href="%s"/>' % (*size, png)]
        for unit in mine:
            outline = corners_of(unit)
            x, y = outline.mean(axis=0)
            parts.append(
                '<polygon points="%s" fill="%s" fill-opacity=".25" stroke="%s" stroke-width=".04"%s/>'
                '<text x="%.3f" y="%.3f" font-size=".35" font-weight="bold" text-anchor="middle" dominant-baseline="central">%d</text>'
                % (
                    " ".join("%.3f,%.3f" % (a - low[0], top - b) for a, b in outline),
                    *(("#FC7D13", "#b85200", "") if unit["sure"] else ("#8a949e", "#5b6570", ' stroke-dasharray=".12 .08"')),
                    x - low[0], top - y, unit["number"],
                )
            )
        body.append(
            '<h2>Level at %.2f m</h2><svg class="plan" viewBox="0 0 %.3f %.3f">%s</svg>%s'
            % (storey["elevation"], *size, "".join(parts), _rows(mine))
        )
    if not units:
        body.append("<p>No fixed joinery was found.</p>")
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % "".join(body))


def _front_view(p, unit, units):
    """A unit from the front, with the others that stand in line with it. p is along, out from the back, and up."""
    low, high = (-0.4, -0.08), (unit["width"] + 0.4, max(unit["top"] + 0.4, 1.2))
    near = (p[:, 1] > -0.1) & (p[:, 1] < unit["depth"] + 0.08)
    # Seen from the front, start is on the right.
    x = unit["width"] - p[near, 0]
    image, size = _picture(x, p[near, 2], low, high, (unit["depth"] - p[near, 1]) * 0.5)

    def box(x0, x1, z0, z1, extra=""):
        return _box(x0 - low[0], high[1] - z0, x1 - low[0], high[1] - z1, extra)

    parts = [box(0, unit["width"], unit["bottom"], unit["top"])]
    if unit["benchtop"]:
        z = unit["top"] - unit["benchtop"]["thickness"]
        parts.append(box(0, unit["width"], z, z + 0.001))
    if unit["kick"]:
        parts.append(box(0, unit["width"], unit["kick"]["height"], unit["kick"]["height"] + 0.001))
    parts += [box(0, unit["width"], z, z + 0.001, 'stroke-dasharray=".03 .02"') for z in unit["shelves"]]
    return (
        '<figure><figcaption>%d. %s</figcaption><svg class="one" viewBox="0 0 %.3f %.3f"><image width="%.3f" height="%.3f" href="%s"/>%s</svg></figure>'
        % (unit["number"], NAMES[unit["kind"]], *size, *size, image, "".join(parts))
    )


def write_item_page(path, points, units, floor, notes):
    """The front of every unit in the section box."""
    views = []
    for unit in units:
        start, end, out = (np.array(unit[key]) for key in ("start", "end", "out"))
        offset = points[:, :2] - start
        p = np.column_stack([offset @ ((end - start) / unit["width"]), offset @ out, points[:, 2] - floor])
        views.append(_front_view(p, unit, units))
    body = "<p>Orange is what the families will show. Grey is the scan.</p><div class=\"views\">%s</div>%s%s" % (
        "".join(views), _rows(units), _notes(notes),
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % body)

"""Writes the page that shows a detected handrail over the scan, before anything is created."""

import base64
import html

import numpy as np

from .preview import _png

PAGE = """<!doctype html><meta charset="utf-8"><title>Handrail from the scan</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff;max-width:1100px}
.sections{display:flex;flex-wrap:wrap;gap:20px}figure{margin:0}
svg{border:1px solid #d5dbe1;background:#fff;max-width:100%%;height:auto}
svg text{font:12px "Segoe UI",sans-serif;fill:#1d2733}
table{border-collapse:collapse;margin:12px 0 24px}td,th{padding:4px 18px 4px 0;text-align:left}
</style><h1>%s</h1>
<p>Grey is the scan. Orange is what will be drawn in Revit.</p>
<h2>Profile%s</h2><div class="sections">%s</div>
<h2>Side view</h2>%s
<table><tr><th>Part</th><th>Shape</th><th>Size</th><th>Top above floor</th><th>Off centre</th>
<th>Surface scanned</th></tr>%s</table>%s"""

TITLES = {
    "wall": "Handrail on a wall",
    "balusters": "Balustrade with balusters",
    "panel": "Balustrade with a solid panel",
    "posts": "Balustrade with posts",
    "rail": "Rail without visible posts or wall",
}
SHAPES = {"round": "round", "oval": "oval", "rounded": "rectangle with rounded edges",
          "rectangle": "rectangle", "traced": "traced from the scan"}
ROLES = {"top": "Top rail", "handrail": "Handrail", "rail": "Intermediate rail"}
ORANGE = "#FC7D13"


def _mm(metres):
    return "%d" % round(metres * 1000)


def _seen(part):
    return "size assumed" if part["assumed"] else "%d%%" % round(100 * part["seen"])


def size_text(part, across="width", other="height"):
    if part["shape"] == "round":
        return "%s mm" % _mm(part["width"])
    return "%s x %s mm" % (_mm(part[across]), _mm(part[other]))


def _section(rail, points, zoom=2600):
    """One cross-section with its size, looking along the run."""
    half = max(rail["width"], rail["height"]) / 2 + 0.02
    near = points[(np.abs(points) < half).all(axis=1)]
    near = near[np.linspace(0, len(near) - 1, min(len(near), 2500)).astype(int)] if len(near) else near
    side = 2 * half * zoom

    def place(u, v):
        return "%.1f,%.1f" % ((half - u) * zoom, (half - v) * zoom)

    dots = "".join("M%sh1" % place(u, v).replace(",", " ") for u, v in near)
    outline = " ".join(place(u, v) for u, v in rail["outline"])
    return (
        '<figure><svg width="%d" height="%d" viewBox="0 0 %d %d"><path d="%s" stroke="#8b97a3" '
        'stroke-width="1.6" stroke-linecap="round"/><polygon points="%s" fill="%s" fill-opacity="0.12" '
        'stroke="%s" stroke-width="2.5"/></svg><figcaption>%s, %s</figcaption></figure>'
    ) % (side, side, side, side, dots, outline, ORANGE, ORANGE, ROLES[rail["role"]], size_text(rail))


def _side(result, points):
    """The run from the side, with heights from the floor and the slope taken out."""
    top = max(rail["top"] for rail in result["rails"])
    points = points[(points[:, 1] > -0.15) & (points[:, 1] < top + 0.15)]
    long, high, pixel = max(points[:, 0].max(), 0.5), top + 0.3, 0.005
    shape = int(high / pixel) + 1, int(long / pixel) + 1
    rows = ((top + 0.15 - points[:, 1]) / pixel).astype(int)
    columns = (points[:, 0] / pixel).astype(int)
    counts = np.bincount(rows * shape[1] + columns, minlength=shape[0] * shape[1]).reshape(shape)
    gray = (255 - 150 * np.minimum(counts / 4, 1)).astype(np.uint8)
    picture = base64.b64encode(_png(gray)).decode()
    zoom = min(1000 / long, 450 / high)
    marks = []

    def box(x, y, width, height, name):
        marks.append(
            '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" fill-opacity="0.18" '
            'stroke="%s" stroke-width="1.5"><title>%s</title></rect>'
            % (x * zoom, (top + 0.15 - y - height) * zoom, width * zoom, height * zoom, ORANGE, ORANGE, name)
        )

    for name in ("posts", "balusters"):
        part = result[name]
        if part:
            for place in part["places"]:
                foot = result["low_wall"] if result["low_wall"] else 0 if part["foot"] < 0.09 else part["foot"]
                box(place - part["width"] / 2, foot, part["width"], top - foot, name)
    for rail in result["rails"]:
        box(0, rail["top"] - rail["height"], long, rail["height"], ROLES[rail["role"]])
        for place in rail["supports"]["places"] if rail["supports"] else []:
            box(place - 0.015, rail["top"] - rail["height"] - 0.07, 0.03, 0.07, "bracket")
    marks.append('<line x1="0" x2="%.1f" y1="%.1f" y2="%.1f" stroke="#1d2733"/>'
                 % (long * zoom, (top + 0.15) * zoom, (top + 0.15) * zoom))
    return '<svg width="%d" height="%d"><image href="data:image/png;base64,%s" width="%.1f" height="%.1f" ' \
           'preserveAspectRatio="none"/>%s</svg>' % (
               long * zoom, high * zoom, picture, long * zoom, high * zoom, "".join(marks))


def notes(result):
    """What to check, in plain words."""
    lines = []
    if any(rail["assumed"] for rail in result["rails"]):
        lines.append(
            "The points are %s mm apart. That is too coarse to measure a section, so the size of the rails and posts "
            "is assumed. Heights and spacing are measured. Use the full scan to get the profile."
            % _mm(result["point_spacing"])
        )
    if result["low_wall"]:
        lines.append("It stands on a low wall that ends about %s mm above the floor." % _mm(result["low_wall"]))
    if result["kind"] == "wall" and not result["rails"][0]["supports"]:
        lines.append("No wall brackets were seen in the scan.")
    if not result["floor_found"]:
        lines.append("The floor is not in the section box, so the height is assumed.")
    elif abs(result["slope"]) > 3:
        lines.append("The run rises at %.0f degrees. Heights are measured straight up from the nosings."
                     % abs(result["slope"]))
    unseen = [ROLES[r["role"]].lower() for r in result["rails"]
              if r["shape"] != "round" and not r["assumed"] and not ("bottom" in r["sides"] and "top" in r["sides"])]
    if unseen:
        lines.append("The underside was not scanned, so check the height of the profile of: %s." % ", ".join(unseen))
    if result["kind"] == "panel":
        thickness = result["panel"]["thickness"]
        lines.append("The panel is %s." % (
            "about %s mm thick" % _mm(thickness) if thickness else "seen from one side, so its thickness is unknown"))
    if result["kind"] in ("posts", "rail"):
        lines.append("Clear glass hardly shows in a scan. If there is glass, add its panels in Revit.")
    return lines


def write_page(path, result, pictures):
    rows = []
    for rail in result["rails"]:
        rows.append((ROLES[rail["role"]], SHAPES[rail["shape"]], size_text(rail), _mm(rail["top"]) + " mm",
                     _mm(rail["offset"]) + " mm", _seen(rail)))
        if rail["supports"]:
            spacing = " at %s mm" % _mm(rail["supports"]["spacing"]) if rail["supports"]["spacing"] else ""
            rows.append(("Brackets (%d)%s" % (rail["supports"]["count"], spacing), "", "", "", "", ""))
    for name, title in (("posts", "Posts"), ("balusters", "Balusters")):
        part = result[name]
        if part:
            spacing = " at %s mm" % _mm(part["spacing"]) if part["spacing"] else ""
            rows.append(("%s (%d)%s" % (title, part["count"], spacing), SHAPES[part["shape"]],
                         size_text(part, "width", "depth"), "", _mm(part["offset"]) + " mm",
                         _seen(part)))
    if result["kind"] == "wall":
        rows.append(("Clear gap to the wall", "", _mm(result["rails"][0]["clearance"]) + " mm", "", "", ""))
    table = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % html.escape(cell) for cell in row) for row in rows)
    figures = "".join(_section(r, p) for r, p in zip(result["rails"], pictures["sections"]))
    page = PAGE % (
        TITLES[result["kind"]], "s" if len(result["rails"]) > 1 else "", figures,
        _side(result, pictures["side"]), table,
        "".join("<p>%s</p>" % html.escape(line) for line in notes(result)),
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)

"""Writes the page that shows gutters, barges and flashings over the scan, before anything is created."""

import html

import numpy as np

PAGE = """<!doctype html><meta charset="utf-8"><title>Gutters and flashings</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff;max-width:1100px}
.sections{display:flex;flex-wrap:wrap;gap:20px}figure{margin:0;width:330px}
svg{border:1px solid #d5dbe1;background:#fff;max-width:100%%;height:auto}
svg text{font:12px "Segoe UI",sans-serif;fill:#1d2733}
table{border-collapse:collapse;margin:12px 0 24px}td,th{padding:4px 18px 4px 0;text-align:left;vertical-align:top}
.key span{display:inline-block;width:26px;height:0;border-top:4px solid;vertical-align:middle;margin:0 6px 0 16px}
</style><h1>Gutters and flashings</h1>
<p>%s</p>
<h2>Plan of the roof edges</h2><p class="key">%s</p>%s
<h2>Profiles</h2>
<p>Grey is the scan, seen along one edge. Orange is the profile that will be drawn in Revit. The thin line is the roof in the model.</p>
<div class="sections">%s</div>
<h2>Every edge</h2>
<table><tr><th>No.</th><th>Edge</th><th>Length</th><th>Scanned</th><th>What goes there</th><th>Note</th></tr>%s</table>"""

COLOURS = {"gutter": "#1769aa", "barge": "#FC7D13", "wall flashing": "#b3261e", "ridge or hip capping": "#2e7d32",
           "valley flashing": "#7b4bb3", None: "#aab4be"}
TITLES = {"gutter": "Gutter", "barge": "Barge", "wall flashing": "Wall flashing",
          "ridge or hip capping": "Ridge or hip capping", "valley flashing": "Valley flashing", None: "Nothing"}
KINDS = {"eaves": "Eaves", "rake": "Raked edge", "head": "High edge", "flat": "Edge of a flat roof", "ridge": "Ridge",
         "hip": "Hip", "valley": "Valley"}
ORANGE = "#FC7D13"


def _mm(metres):
    return "%d" % round(metres * 1000)


def note_of(result):
    """What to know about an edge, in plain words."""
    notes = [result["note"]] if result["note"] else []
    if result.get("shift"):
        notes.append("the scan shows it %s mm further %s than the edge of the roof in the model" % (
            _mm(abs(result["shift"])), "out" if result["shift"] > 0 else "in"))
    text = "; ".join(notes)
    return text[:1].upper() + text[1:]


def _plan(edges, results):
    corners = np.array([p[:2] for edge in edges for p in edge.data["points"]])
    low, high = corners.min(axis=0) - 1, corners.max(axis=0) + 1
    zoom = min(1050 / (high - low)[0], 700 / (high - low)[1])
    lines = []
    for number, (edge, result) in enumerate(zip(edges, results), 1):
        spots = [((p[0] - low[0]) * zoom, (high[1] - p[1]) * zoom) for p in edge.data["points"]]
        x, y = spots[len(spots) // 2] if len(spots) > 2 else np.mean(spots, axis=0)
        lines.append(
            '<polyline points="%s" fill="none" stroke="%s" stroke-width="4"%s><title>%d</title></polyline>'
            '<text x="%.1f" y="%.1f">%d</text>' % (
                " ".join("%.1f,%.1f" % s for s in spots), COLOURS[result["trim"]],
                "" if result["source"] != "assumed" else ' stroke-dasharray="9 6"', number, x + 5, y - 5, number))
    return '<svg width="%d" height="%d">%s</svg>' % (*((high - low) * zoom), "".join(lines))


def _section(made, edge, count):
    """The profile over the points of one edge that carries it."""
    zoom, half = 700, 0.23
    outline = np.array(made["outline"])
    middle = (outline.min(axis=0) + outline.max(axis=0)) / 2
    size = 2 * half * zoom

    def place(u, v):
        return (u - middle[0] + half) * zoom, (middle[1] + half - v) * zoom

    uv = edge.uv[(np.abs(edge.uv - middle) < half).all(axis=1)] if made["source"] != "assumed" else edge.uv[:0]
    uv = uv[np.linspace(0, len(uv) - 1, min(len(uv), 4000)).astype(int)] if len(uv) else uv
    dots = "".join("M%.1f %.1fh1" % place(u, v) for u, v in uv)
    roof = [(0.0, 0.0)] + [tuple(way * 0.6) for way in (edge.own, edge.other) if way is not None]
    roof = [roof[1], roof[0]] + roof[2:]
    return (
        '<figure><svg width="%d" height="%d" viewBox="0 0 %d %d"><path d="%s" stroke="#8b97a3" stroke-width="1.6" '
        'stroke-linecap="round"/><polyline points="%s" fill="none" stroke="#1d2733" stroke-width="1"/>'
        '<polygon points="%s" fill="%s" stroke="%s" stroke-width="1.5"/></svg><figcaption>%s, on %d edge%s</figcaption></figure>'
    ) % (size, size, size, size, dots, " ".join("%.1f,%.1f" % place(*p) for p in roof),
         " ".join("%.1f,%.1f" % place(*p) for p in outline), ORANGE, ORANGE, html.escape(made["name"]), count,
         "" if count == 1 else "s")


def write_page(path, edges, result):
    results = result["edges"]
    figures = []
    for number, made in enumerate(result["types"]):
        on = [k for k, r in enumerate(results) if r["type"] == number]
        best = max(on, key=lambda k: (results[k]["source"] == "scan" and not results[k].get("shift"), edges[k].seen * edges[k].length))
        figures.append(_section(made, edges[best], len(on)))
    rows = []
    for number, r in enumerate(results, 1):
        what = "%s, %s" % (TITLES[r["trim"]], {"scan": "from the scan"}.get(r["source"], r["source"])) if r["trim"] else "Nothing"
        rows.append((str(number), KINDS[r["kind"]], "%.2f m" % r["length"], "%d%%" % round(100 * r["seen"]), what, note_of(r)))
    table = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % html.escape(cell) for cell in row) for row in rows)
    key = "".join('<span style="border-color:%s"></span>%s' % (COLOURS[t], TITLES[t]) for t in COLOURS)
    spacings = [edge.spacing for edge in edges if np.isfinite(edge.spacing)]
    text = "A dashed line is assumed from how roofs are usually built, because the scan does not show it."
    if spacings:
        text += " Points on the roof edges are about %s mm apart." % _mm(np.median(spacings))
        if np.median(spacings) >= 0.015:
            text += " That is too coarse to measure profiles, so their sizes are assumed."
    else:
        text += " No points were found at the roof edges, so everything is assumed."
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % (text, key, _plan(edges, results), "".join(figures), table))

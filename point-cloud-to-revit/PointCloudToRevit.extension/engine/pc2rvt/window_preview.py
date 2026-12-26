"""Writes the page that shows an isolated window over its scan, with the sizes that were measured."""

import html

from .door_preview import PAGE, _box, _picture


def _elevation(p, window):
    """The window from the side that it was measured from."""
    place = window["place"]
    out, face = place["out"], place["faces"][0]
    turn = -out  # someone in front of the wall sees its axis run to the right, or to the left
    inside = window["seen_from"] == "inside"
    x, behind = turn * p[:, 0], out * (face - p[:, 1])
    left, right = sorted((turn * place["low"][0], turn * place["high"][0]))
    bottom, top = place["low"][1], place["high"][1]
    low, high = (left - 0.35, bottom - 0.35), (right + 0.35, top + 0.35)
    near = behind > -0.12
    image, size = _picture(x[near], p[near, 2], low, high, behind[near])

    def rectangle(a, b, extra=""):
        # Panes are given as seen from inside.
        x0, x1 = (left + a[0], left + b[0]) if inside else (right - b[0], right - a[0])
        return _box(x0 - low[0], high[1] - bottom - b[1], x1 - low[0], high[1] - bottom - a[1], extra)

    parts = [rectangle((0, 0), (window["width"], window["height"]))]
    parts += [rectangle(pane["low"], pane["high"], 'stroke-dasharray=".03 .02"') for pane in window["panes"]]
    trim = window["trim_" + window["seen_from"]]
    if trim:
        w = trim["width"]
        parts.append(rectangle((-w, -w), (window["width"] + w, window["height"] + w)))
    return (
        '<figure><figcaption>From %s</figcaption><svg viewBox="0 0 %.4f %.4f"><image width="%.4f" height="%.4f" href="%s"/>%s</svg></figure>'
        % (window["seen_from"], *size, *size, image, "".join(parts))
    )


def _plan(p, window):
    """Plan through the middle of the largest pane."""
    place = window["place"]
    pane = max(window["panes"], key=lambda q: (q["high"][0] - q["low"][0]) * (q["high"][1] - q["low"][1]))
    middle = place["low"][1] + (pane["low"][1] + pane["high"][1]) / 2
    cut = p[abs(p[:, 2] - middle) < 0.15]
    faces, out = place["faces"], place["out"]
    inner = faces[0] if window["seen_from"] == "inside" else faces[1]
    way = -out if window["seen_from"] == "inside" else out
    low = (place["low"][0] - 0.35, min(faces) - 0.15)
    high = (place["high"][0] + 0.35, max(faces) + 0.15)
    image, size = _picture(cut[:, 0], cut[:, 1], low, high)

    def box(u0, u1, d0, d1, extra=""):
        if place["mirrored"]:
            u0, u1 = window["width"] - u1, window["width"] - u0
        start = place["low"][0] - low[0]
        return _box(start + u0, high[1] - inner - way * d0, start + u1, high[1] - inner - way * d1, extra)

    parts = [box(0, window["width"], 0, window["wall_thickness"], 'stroke-dasharray=".03 .02"')]
    for q in window["panes"]:
        if q["low"][1] <= middle - place["low"][1] <= q["high"][1]:
            parts.append(box(q["low"][0], q["high"][0], q["glass"] - 0.003, q["glass"] + 0.003))
            parts += [box(a, b, q["front"], q["back"]) for a, b in ((q["low"][0] - 0.03, q["low"][0]), (q["high"][0], q["high"][0] + 0.03))]
    return (
        '<figure><figcaption>Plan through the window</figcaption><svg class="plan" viewBox="0 0 %.4f %.4f">'
        '<image width="%.4f" height="%.4f" href="%s"/>%s</svg></figure>' % (*size, *size, image, "".join(parts))
    )


def _rows(window):
    measured = window["measured"]

    def mm(value, sure=True):
        return "%.0f mm%s" % (value * 1000, "" if sure else " (assumed)")

    def architrave(trim):
        return "%.0f mm wide, stands out %.0f mm" % (trim["width"] * 1000, trim["projection"] * 1000) if trim else "none found"

    rows = [
        ("Width of the opening", mm(window["width"]) + ("" if measured["width"] else " (check)")),
        ("Height of the opening", mm(window["height"]) + ("" if measured["height"] else " (check)")),
        ("Sill above the floor", mm(window["sill"]) if window["sill"] is not None else "not known"),
        ("Panes", "%d%s" % (len(window["panes"]), ", sliding" if window["kind"] == "sliding" else "")),
        ("Wall thickness", mm(window["wall_thickness"], measured["wall_thickness"])),
        ("Architrave inside", architrave(window["trim_inside"])),
        ("Architrave outside", architrave(window["trim_outside"])),
    ]
    for k, pane in enumerate(window["panes"], 1):
        size = [b - a for a, b in zip(pane["low"], pane["high"])]
        rows.append(("Glass of pane %d" % k, "%.0f x %.0f mm, frame %.0f mm behind the inside face" % (size[0] * 1000, size[1] * 1000, pane["front"] * 1000)))
    return "".join("<tr><th>%s<td>%s" % row for row in rows)


def write_window_preview(path, p, window):
    """p holds the points along the wall, across it and their height."""
    views = [_elevation(p, window), _plan(p, window)]
    notes = "".join("<li>%s" % html.escape(note) for note in window["notes"])
    page = PAGE.replace("Door from the scan", "Window from the scan").replace("Check the door", "Check the window")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page % ("".join(views), _rows(window), notes))

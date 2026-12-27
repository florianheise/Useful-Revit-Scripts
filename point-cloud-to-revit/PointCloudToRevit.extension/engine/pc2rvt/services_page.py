"""Pictures of the lights, switches and outlets that were found, and the page that shows them."""

import base64
import html
import struct
import zlib

import numpy as np

AROUND = 0.12  # metres shown round an item
SHOWN = 0.012  # height off the wall that is drawn darkest
COLOURS = {"light": "#d08a00", "switch": "#0a6fc2", "outlet": "#c0392b"}
HEADINGS = {"light": "Lights", "switch": "Switches", "outlet": "Power outlets"}

PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Lights and power from the scan</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff}
svg.plan{width:min(1100px,94vw);height:auto;border:1px solid #d5dbe1;display:block;margin-bottom:12px}
.items{display:flex;flex-wrap:wrap;gap:16px}figure{margin:0;width:250px;border:1px solid #d5dbe1;padding:10px;box-sizing:border-box}
figure.doubt{border-style:dashed}figure div{display:flex;gap:6px;min-height:20px}figure img{width:111px;height:111px;object-fit:contain;background:#eef1f4;image-rendering:pixelated}
figcaption{font-size:13px;line-height:1.4;margin-top:6px}b{font-size:15px}
</style><h1>Check the lights, switches and power outlets</h1>
<p>%s The numbers are the same as in the list in Revit. A dashed frame means doubtful: those are not ticked in the list.
Pictures of an item show the scan in colour, if it has any, and how far things stand off the surface.</p>
%s%s%s"""


def png_bytes(image):
    """Encode a height x width x 3 uint8 array as a PNG."""
    height, width, _ = image.shape
    rows = np.hstack([np.zeros((height, 1), np.uint8), image.reshape(height, -1)]).tobytes()
    out = b"\x89PNG\r\n\x1a\n"
    for kind, data in (
        (b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
        (b"IDAT", zlib.compress(rows, 6)),
        (b"IEND", b""),
    ):
        out += struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return out


def _png(image):
    return "data:image/png;base64," + base64.b64encode(png_bytes(image)).decode()


def crop(relief, middle, half, turn):
    """Pictures around an item: the scan in colour if there is any, and the relief."""
    cell = relief.cell
    size = max(half) + AROUND
    where = tuple(
        slice(max(0, int((m - size) / cell)), max(1, int((m + size) / cell) + 1)) for m in middle
    )
    pictures = []
    if relief.colours:
        colour = np.stack([np.where(relief.seen, c, 235)[where] for c in relief.colours], axis=2)
        pictures.append(colour)
    off = relief.off[where]
    shade = 128 + 127 * np.clip(np.nan_to_num(off, nan=0) / SHOWN, -1, 1)
    grey = np.repeat(np.where(np.isfinite(off), 255 - shade * 0.8, 255)[:, :, None], 3, axis=2)
    pictures.append(grey)
    out = []
    for picture in pictures:
        picture = picture.transpose(1, 0, 2)[::-1]
        out.append(_png((picture[:, ::-1] if turn else picture).astype(np.uint8)))
    return out


def _plan(storey, number, items):
    lines = [(w["start"], w["end"], w["thickness"]) for w in storey["walls"]]
    points = np.array([p for a, b, _ in lines for p in (a, b)] + [i["place"][:2] for i in items], float)
    if not len(points):
        return ""
    low, high = points.min(axis=0) - 0.6, points.max(axis=0) + 0.6
    size = high - low
    text = max(size) / 75
    parts = ['<svg class="plan" viewBox="0 0 %.3f %.3f">' % tuple(size)]
    for a, b, thickness in lines:
        parts.append(
            '<line x1="%.3f" y1="%.3f" x2="%.3f" y2="%.3f" stroke="#c3cad2" stroke-width="%.3f"/>'
            % (a[0] - low[0], high[1] - a[1], b[0] - low[0], high[1] - b[1], thickness)
        )
    for item in items:
        x, y = item["place"][0] - low[0], high[1] - item["place"][1]
        colour = COLOURS[item["kind"]]
        parts.append(
            '<circle cx="%.3f" cy="%.3f" r="%.3f" fill="%s" stroke="%s" stroke-width="%.3f"/>'
            % (x, y, text * 0.35, colour if item["sure"] else "#fff", colour, text * 0.12)
        )
        # The number stands in the room, clear of the wall.
        dx, dy = item["facing"][0], -item["facing"][1]
        if item["kind"] == "light":
            dx, dy = 0.9, 0
        parts.append(
            '<text x="%.3f" y="%.3f" font-size="%.3f" text-anchor="middle" fill="%s">%d</text>'
            % (x + 1.2 * text * dx, y + 1.2 * text * dy + 0.35 * text, text, colour, item["number"])
        )
    return "<h2>Level %d</h2>%s</svg>" % (number, "".join(parts))


def _card(item):
    size = "%.0f mm across" % (item["width"] * 1000) if item["round"] else "%.0f x %.0f mm" % (item["width"] * 1000, item["height"] * 1000)
    pictures = "".join('<img alt="" src="%s">' % p for p in item["picture"] or ())
    return (
        '<figure%s><div>%s</div><figcaption><b style="color:%s">%d %s</b><br>%s, %.0f mm above the floor<br>Confidence %.2f%s</figcaption></figure>'
        % (
            "" if item["sure"] else ' class="doubt"',
            pictures,
            COLOURS[item["kind"]],
            item["number"],
            html.escape(item["name"]),
            size,
            item["above_floor"] * 1000,
            item["confidence"],
            "<br>" + html.escape(item["note"]) if item["note"] else "",
        )
    )


def write_page(path, items, notes, result):
    counts = ["%d %s" % (sum(i["kind"] == kind for i in items), HEADINGS[kind].lower()) for kind in HEADINGS]
    plans = [
        _plan(storey, k + 1, [i for i in items if i["storey"] == k])
        for k, storey in enumerate(result["storeys"])
        if any(i["storey"] == k for i in items)
    ]
    cards = ""
    for kind, heading in HEADINGS.items():
        group = [i for i in items if i["kind"] == kind]
        if group:
            cards += '<h2>%s</h2><div class="items">%s</div>' % (heading, "".join(map(_card, group)))
    remarks = "<ul>%s</ul>" % "".join("<li>%s" % html.escape(note) for note in notes) if notes else ""
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % ("Found %s." % ", ".join(counts), remarks, "".join(plans), cards))

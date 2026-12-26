"""Writes an HTML page with a plan of the ground that was found."""

import base64
import html

import numpy as np
from scipy import ndimage

from .geometry import trace_loops
from .preview import _png

PAGE = """<!doctype html><meta charset="utf-8"><title>Ground preview</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff}
svg{width:100%%;max-height:85vh;border:1px solid #d5dbe1}
.key span{display:inline-block;width:14px;height:14px;margin:0 6px 0 18px;vertical-align:-2px}
.key span:first-child{margin-left:0}
table{border-collapse:collapse;margin:12px 0 32px}td,th{padding:3px 14px 3px 0;text-align:left}
</style><h1>Check the ground before creating it</h1>
<p class="key"><span style="background:linear-gradient(90deg,#4b8f6a,#e8d9a0,#b5713f)"></span>scanned ground, from low to high
<span style="background:#dfe3e7"></span>not scanned, filled in from around it
<span style="background:#9aa7b4"></span>building
<span style="border:2px solid #FC7D13;box-sizing:border-box"></span>edge of the toposolid.<br>
Contours are %s m apart.</p>
%s%s<table><tr><th>Toposolid<th>Area<th>Seen in the scan<th>Lowest<th>Highest<th>Points%s</table>"""

RAMP = np.array([(0x4B, 0x8F, 0x6A), (0xE8, 0xD9, 0xA0), (0xB5, 0x71, 0x3F)], float)
FINER = 2  # contours are drawn from squares cut in this many


def _colours(z, pictures):
    low, high = np.nanpercentile(z[pictures["ground"] & pictures["whole"]], (2, 98))
    share = np.clip((z - low) / max(high - low, 0.3), 0, 1)
    share = np.where(np.isfinite(share), share, 0)
    image = np.stack([np.interp(share, (0, 0.5, 1), RAMP[:, k]) for k in range(3)], axis=-1)
    image[~pictures["ground"]] = (0xDF, 0xE3, 0xE7)
    image[pictures["building"]] = (0x9A, 0xA7, 0xB4)
    image[~pictures["whole"]] = 255
    return image.astype(np.uint8)


def _spacing(z):
    """A usual distance between contours that gives about ten of them."""
    return min((0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0), key=lambda s: abs(np.log(np.ptp(z) / s / 10 + 1e-9)))


def write_ground_preview(path, result, pictures):
    columns, z = pictures["columns"], pictures["z"]
    cell, low = columns.cell, columns.origin
    size = np.array(columns.shape) * cell
    top = low[1] + size[1]

    def xy(p):
        return "%.3f,%.3f" % (p[0] - low[0], top - p[1])

    png = base64.b64encode(_png(_colours(z, pictures).transpose(1, 0, 2)[::-1])).decode()
    parts = [
        '<svg viewBox="0 0 %.3f %.3f"><image width="%.3f" height="%.3f" style="image-rendering:pixelated" '
        'href="data:image/png;base64,%s"/>' % (*size, *size, png)
    ]
    shown = pictures["whole"] & ~pictures["building"]
    spacing = _spacing(z[shown])
    filled = np.where(np.isfinite(z), z, np.nanmin(z))
    fine = ndimage.zoom(ndimage.gaussian_filter(filled, 1), FINER, order=1, grid_mode=True, mode="nearest")
    inner = np.kron(ndimage.binary_erosion(shown), np.ones((FINER, FINER), bool))
    text = max(size) / 70
    lines, numbers = [], []
    for height in np.arange(np.ceil(z[shown].min() / spacing), z[shown].max() / spacing) * spacing:
        for loop in trace_loops(fine > height):
            ij = np.minimum(loop.astype(int), np.array(fine.shape) - 1)
            keep = inner[ij[:, 0], ij[:, 1]]
            smooth = (np.roll(loop, 1, axis=0) + loop + np.roll(loop, -1, axis=0)) / 3 * cell / FINER + low
            runs = np.split(np.arange(len(loop)), np.flatnonzero(np.diff(keep.astype(int))) + 1)
            for run in runs:
                if keep[run[0]] and len(run) * cell / FINER > 2:
                    lines.append("M" + " L".join(xy(p) for p in smooth[run]))
                    if len(run) * cell / FINER > 40 * text:
                        numbers.append((smooth[run[len(run) // 2]], height))
    parts.append('<path d="%s" fill="none" stroke="#1d2733" stroke-opacity=".55" stroke-width="%.3f"/>' % (" ".join(lines), text / 12))
    for place, height in numbers:
        x, y = xy(place).split(",")
        parts.append(
            '<text x="%s" y="%s" font-size="%.2f" text-anchor="middle" stroke="#fff" stroke-width="%.2f" '
            'paint-order="stroke">%.2f</text>' % (x, y, text, text / 4, height)
        )
    rows = []
    for number, area in enumerate(result["areas"], 1):
        outline = np.array(area["outline"])
        parts.append(
            '<polygon points="%s" fill="none" stroke="#FC7D13" stroke-width="%.3f"/>'
            % (" ".join(xy(p) for p in outline), text / 5)
        )
        heights = [p[2] for p in area["outline"] + area["points"]]
        rows.append(
            "<tr><td>%d<td>%.0f m&sup2;<td>%.0f%%<td>%.2f m<td>%.2f m<td>%d"
            % (number, area["area"], 100 * area["scanned"], min(heights), max(heights), len(heights))
        )
    parts.append("</svg>")
    notes = "".join("<p>%s</p>" % html.escape(note) for note in result["notes"])
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % ("%g" % spacing, notes, "".join(parts), "".join(rows)))

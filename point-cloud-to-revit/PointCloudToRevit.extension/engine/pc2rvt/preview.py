"""Writes an HTML page with a plan of each storey over the scanned points."""

import base64
import html
import struct
import zlib

import numpy as np

PAGE = """<!doctype html><meta charset="utf-8"><title>Point cloud preview</title>
<style>
body{font:15px/1.5 "Segoe UI",sans-serif;margin:24px;color:#1d2733;background:#fff}
svg{width:100%%;max-height:85vh;border:1px solid #d5dbe1}
.key span{display:inline-block;width:14px;height:14px;margin:0 6px 0 18px;vertical-align:-2px}
table{border-collapse:collapse;margin:12px 0 32px}td,th{padding:3px 14px 3px 0;text-align:left}
</style><h1>Check before creating</h1>
<p class="key">Walls:<span style="background:#1c7c54"></span>confidence 0.75 or more
<span style="background:#d98200"></span>0.5 to 0.75<span style="background:#c62f2f"></span>below 0.5
<span style="border:2px solid #2f6fd0;box-sizing:border-box"></span>floor outline.
Dashed walls were scanned from one side, so their thickness is assumed. Grey is the scan.</p>
%s"""


def _png(gray):
    """Encode a 2D uint8 array as a PNG."""
    height, width = gray.shape
    rows = np.hstack([np.zeros((height, 1), np.uint8), gray]).tobytes()

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 6))
        + chunk(b"IEND", b"")
    )


def _plan(points, storey):
    low_z = storey["elevation"] + 0.1
    high_z = storey["elevation"] + storey["height"] - 0.1
    band = points[(points[:, 2] > low_z) & (points[:, 2] < high_z), :2]
    if not len(band):
        return ""
    low, high = band.min(axis=0) - 0.5, band.max(axis=0) + 0.5
    size = high - low
    pixel = max(0.03, size.max() / 2000)
    shape = np.ceil(size / pixel).astype(int)
    ij = np.minimum(((band - low) / pixel).astype(int), shape - 1)
    counts = np.bincount(ij[:, 0] * shape[1] + ij[:, 1], minlength=shape[0] * shape[1])
    counts = counts.reshape(shape).T[::-1]
    top = max(1.0, np.percentile(counts[counts > 0], 95))
    image = (255 - 130 * np.sqrt(np.minimum(counts / top, 1))).astype(np.uint8)

    def xy(p):
        return "%.3f,%.3f" % (p[0] - low[0], high[1] - p[1])

    parts = [
        '<svg viewBox="0 0 %.3f %.3f"><image width="%.3f" height="%.3f" href="data:image/png;base64,%s"/>'
        % (size[0], size[1], shape[0] * pixel, shape[1] * pixel, base64.b64encode(_png(image)).decode())
    ]
    for loops in storey["floors"]:
        path = " ".join("M" + " L".join(xy(p) for p in loop) + " Z" for loop in loops)
        parts.append(
            '<path d="%s" fill="#2f6fd0" fill-opacity=".08" fill-rule="evenodd" stroke="#2f6fd0" stroke-width=".04"/>'
            % path
        )
    for number, wall in enumerate(storey["walls"], 1):
        a, b = np.array(wall["start"]), np.array(wall["end"])
        d = (b - a) / max(np.hypot(*(b - a)), 1e-9)
        n = np.array([-d[1], d[0]]) * wall["thickness"] / 2
        c = wall["confidence"]
        colour = "#1c7c54" if c >= 0.75 else "#d98200" if c >= 0.5 else "#c62f2f"
        label = "Wall %d: %.0f mm%s, confidence %.2f" % (
            number,
            wall["thickness"] * 1000,
            "" if wall["thickness_measured"] else " (assumed)",
            c,
        )
        parts.append(
            '<polygon points="%s" fill="%s" fill-opacity=".45" stroke="%s" stroke-width=".03"%s><title>%s</title></polygon>'
            % (
                " ".join(xy(p) for p in (a + n, b + n, b - n, a - n)),
                colour,
                colour,
                "" if wall["thickness_measured"] else ' stroke-dasharray=".15 .1"',
                html.escape(label),
            )
        )
    return "".join(parts) + "</svg>"


def write_preview(path, points, result):
    body = ["<p>%s</p>" % html.escape(w) for w in result["warnings"]]
    for number, storey in enumerate(result["storeys"], 1):
        slab = storey["slab_thickness"]
        body.append(
            "<h2>Level %d</h2>%s<table><tr><th>Elevation<td>%.3f m<tr><th>Floor to ceiling<td>%.3f m"
            "<tr><th>Slab thickness<td>%s<tr><th>Walls<td>%d<tr><th>Floor areas<td>%d</table>"
            % (
                number,
                _plan(points, storey),
                storey["elevation"],
                storey["height"],
                "%.0f mm" % (slab * 1000) if slab else "not measured",
                len(storey["walls"]),
                len(storey["floors"]),
            )
        )
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % "\n".join(body))

"""Makes scan-like points along the edges of roofs, with gutters, barges and flashings of known sizes."""

import numpy as np

from pc2rvt.trim import gutter_line
from pc2rvt_addin.roof_edges import frame_of, sort_edges
from test_roof_edges import face


def strip(rng, edge, line, density=40000, noise=0.002, part=(0.0, 1.0)):
    """Points on a sheet that runs along an edge. line is its section as (out, up)."""
    a, b = (np.array(p, float) for p in (edge["points"][0], edge["points"][-1]))
    a, b = a + part[0] * (b - a), a + part[1] * (b - a)
    _, out, up = (np.array(v) for v in frame_of(tuple(a), tuple(b)))
    parts = []
    for p, q in zip(line, line[1:]):
        p, q = np.array(p, float), np.array(q, float)
        count = rng.poisson(np.linalg.norm(b - a) * np.hypot(*(q - p)) * density)
        s = rng.random((count, 2))
        uv = p + s[:, :1] * (q - p)
        parts.append(a + s[:, 1:] * (b - a) + uv[:, :1] * out + uv[:, 1:] * up)
    points = np.vstack(parts)
    return points + rng.normal(0, noise, points.shape)


def roof_line(edge, side="own", start=0.0, end=0.5):
    """Section of the slope beside an edge."""
    along, out, up = (np.array(v) for v in frame_of(*edge["points"]))
    way = np.cross(edge[side], along)
    way = np.array([way @ out, way @ up])
    way = way / np.hypot(*way) * (1 if (way[0] > 0) == (side == "other") else -1)
    return [tuple(way * start), tuple(way * end)]


def moved(line, u=0.0, v=0.0):
    return [(x + u, y + v) for x, y in line]


def outside_of(shape, width, height, u=0.0, v=0.0):
    """The part of a gutter that is seen from the ground: the bottom and the front."""
    return moved(gutter_line(shape, width, height), u, v)[1:]


def as_job(edge, points, **more):
    return dict(edge, key=None, count=len(points), **more)

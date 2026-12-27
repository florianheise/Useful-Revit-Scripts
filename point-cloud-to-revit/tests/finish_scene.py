"""Scan points of single faces with known finishes: paint, bricks, tiles, boards and corrugated metal."""

import math

import numpy as np

from pc2rvt_addin import finishes_plan as plan

RNG = np.random.default_rng(2)  # boards are found in most scans, but not in all
SIZE = 4.0, 2.7


def _noise(columns, rows, seed):
    """A lasting random number for each brick or board."""
    values = np.random.default_rng(seed).normal(size=(97, 89))
    return values[columns.astype(int) % 97, rows.astype(int) % 89]


def finish(kind, u, v):
    """(colour, height in front of the face) of a finish at points on it."""
    rgb, h = np.zeros((len(u), 3)), np.zeros(len(u))
    if kind == "paint":
        rgb[:] = 214, 208, 196
    elif kind == "blue paint":
        rgb[:] = 120, 150, 180
    elif kind == "brick":
        row = np.floor(v / 0.086)
        along = u / 0.240 + 0.5 * (row % 2)
        joint = (v % 0.086 < 0.010) | (along % 1 < 0.010 / 0.240)
        rgb[:] = [150, 82, 62] + 9 * _noise(np.floor(along) + 40, row, 1)[:, None]
        rgb[joint], h[joint] = [178, 170, 158], -0.004
    elif kind == "tiles":
        joint = (u % 0.303 < 0.003) | (v % 0.603 < 0.003)
        rgb[:] = 205, 214, 212
        rgb[joint] = 120, 120, 118
    elif kind == "boards":  # running up the face, each in its own shade
        board = np.floor(u / 0.130)
        rgb[:] = [156, 112, 72] + 14 * _noise(board, board * 0, 2)[:, None]
        rgb[u % 0.130 < 0.003] = 60, 42, 30
    elif kind == "weatherboard":
        rgb[:] = 190, 200, 190
        h[:] = 0.012 * (0.5 - v % 0.180 / 0.180)
    elif kind == "corrugated":
        rgb[:] = 90, 100, 104
        h[:] = 0.008 * np.sin(2 * math.pi * u / 0.076)
    elif kind == "two":
        tiles = v < 1.0
        rgb[:] = 214, 208, 196
        rgb[tiles] = 70, 110, 130
    return rgb, h


def flat(name, role, normal, corner=(3.0, 2.0, 1.0), holes=(), size=SIZE):
    """A surface whose outline starts at a corner, with holes as (low u, low v, high u, high v)."""
    u, v, n = plan.axes_of(normal, [[(0, 0, 0), (1, 0, 0), (1, 0.5, 0)]])

    def ring(a, b, c, d):
        return [[o + p * i + q * j for o, i, j in zip(corner, u, v)] for p, q in ((a, b), (c, b), (c, d), (a, d))]

    return plan.make_surface(name, role, n, [ring(0, 0, *size)] + [ring(*hole) for hole in holes])


def scan(surface, kind, spacing, noise=0.001, light=0.12, covered=1.0, off=0.0):
    """(points, colours) of a surface. light is how much brighter one end is than the other."""
    low, high = np.array(surface["low"]), np.array(surface["high"])
    p = low + RNG.random((int(np.prod(high - low) / spacing**2 * covered), 2)) * (high - low)
    rgb, h = finish(kind, p[:, 0] - low[0], p[:, 1] - low[1])
    rgb = rgb * (1 + light * ((p[:, 0] - low[0]) / (high[0] - low[0]) - 0.5))[:, None]
    h = h + off + RNG.normal(0, noise, len(p))
    axes, bend = np.array(surface["axes"]), surface["bend"]
    if bend:
        angle = bend["out"] * p[:, 0] / bend["radius"] + math.atan2(axes[2][1], axes[2][0]) + (0 if bend["out"] > 0 else math.pi)
        reach = bend["radius"] + bend["out"] * h
        points = np.stack(
            [bend["centre"][0] + reach * np.cos(angle), bend["centre"][1] + reach * np.sin(angle), surface["origin"][2] + p[:, 1]], 1
        )
    else:
        points = np.array(surface["origin"]) + p @ axes[:2] + h[:, None] * axes[2]
    return points, np.clip(rgb + RNG.normal(0, 5, rgb.shape), 0, 255).astype(np.uint8)

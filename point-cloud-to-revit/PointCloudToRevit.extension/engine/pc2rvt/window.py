"""Measures one window that was isolated in the scan, to make a window family of it.

Usage: python -m pc2rvt.window <job folder>

Reads points.f32 and job.json, see job.py, and writes window.json and window.html.

A window is described as it is seen by someone inside the building. Lengths are metres.
Panes and bars count from the lower left corner of the opening, and depths from the inside
face of the wall towards the outside.
"""

import json
import os
import sys

import numpy as np

from .door_wall import Frame, floor_of, in_wall_frames
from .geometry import surface_density, thin
from .job import load_points
from .window_panes import CELL, Elevation, coverage, groups, grow, surfaces, trim_round
from .window_preview import write_window_preview

SPACING = 0.004
ASSUMED_WALL = 0.20
ASSUMED_FRAME = 0.05  # width of a frame that could not be seen
ASSUMED_PROFILE = 0.06  # how deep the bars are, if only one side of them was scanned
GLASS_BEHIND = 0.02  # usual distance from the front of a bar to its glass
LEVEL = 0.02  # a frame no further back than this is level with the wall
SLIDES = 0.015  # sashes that lie at least this far apart in depth slide past each other
SMALLEST = 0.25
TOO_FEW = (
    "No window could be made out. Set the section box around one window, with at least 100 mm of "
    "wall showing on every side of it, and leave curtains and furniture out if you can."
)


def measure_window(points, frames=None):
    """The measurements of the window in these points, see the module. Raises ValueError without a window.

    frames gives the directions that the wall can have, if they are known. Otherwise they are found.
    """
    if len(points) < 2000:
        raise ValueError(TOO_FEW)
    points = thin(points, SPACING)
    apart = int(np.ceil(surface_density(points) ** -0.5 / CELL)) + 1
    bottom = np.percentile(points[:, 2], 0.05)
    looks = []
    # The search for the direction of the wall leaves out what is close to the floor.
    for frame in frames or in_wall_frames(points, bottom - 0.3, 2):
        frame = _line_up(frame, points)
        p = frame.local(points, 0.0)
        for share, face in _faces(p):
            for out in (1, -1):
                found = _look(p, face, out, apart)
                if found:
                    looks.append(dict(found, share=share, frame=frame, p=p))
        # The second direction is only for when something else in the box is larger than the wall.
        if any(look["ring"] > 0.7 and not look["reversed"] for look in looks):
            break
    if not looks:
        raise ValueError(TOO_FEW)
    # From behind a bar, or seen against another plane, only a part of the window may show.
    largest = max(look["area"] for look in looks)
    best = max(looks, key=lambda look: look["ring"] + look["share"] + look["area"] / largest + 0.3 * look["barred"] - look["reversed"])
    return _describe(best, points)


def _line_up(frame, points):
    """Turn the axes exactly along the largest plane. The frame can stand out by only a few millimetres."""
    for reach in (0.02, 0.008, 0.005):
        p = frame.local(points, 0.0)
        faces = _faces(p, 1)
        if not faces:
            break
        near = p[np.abs(p[:, 1] - faces[0][1]) < reach]
        # One mean per step along the wall, so that dense places do not weigh more.
        step = np.floor((near[:, 0] - near[:, 0].min()) / 0.05).astype(int)
        count = np.bincount(step)
        kept = count > 20
        if kept.sum() < 8:
            break
        u = np.bincount(step, near[:, 0])[kept] / count[kept]
        v = np.array([np.median(near[step == k, 1]) for k in np.flatnonzero(kept)])
        lean = np.arctan(np.polyfit(u, v, 1)[0])
        c, s = np.cos(lean), np.sin(lean)
        a = frame.along
        frame = Frame(np.array([c * a[0] - s * a[1], s * a[0] + c * a[1]]), frame.middle)
    return frame


def _faces(p, count=4):
    """(share of the box that it covers, position) of the planes along the wall, the largest first."""
    u, v, z = p.T
    start = v.min()
    counts = np.bincount(np.floor((v - start) / 0.004).astype(int)).astype(float)
    smooth = np.convolve(counts, np.ones(3), "same")
    low, high = np.percentile(p[:, [0, 2]], 0.3, axis=0), np.percentile(p[:, [0, 2]], 99.7, axis=0)
    planes = []
    for k in np.argsort(-smooth)[:200]:
        at = start + (k + 0.5) * 0.004
        if any(abs(at - other) < 0.007 for _, other in planes):
            continue
        on = np.abs(v - at) < 0.006
        at = float(np.median(v[on]))
        planes.append((coverage(u[on], z[on], low, high), at))
        if len(planes) == 12:
            break
    return [plane for plane in sorted(planes, reverse=True)[:count] if plane[0] > 0.08]


def _look(p, face, out, apart):
    """The largest window seen from one side of a plane, or None. out is the side it is seen from, 1 or -1."""
    u, v, z = p.T
    depth = out * (face - v)
    # What stands further into the room, such as furniture, is left out.
    near = depth > -0.06
    view = Elevation(u[near], z[near], depth[near], apart)
    found = groups(view.holes())
    if not found:
        return None
    window = found[0]
    low, high = np.min([h.low for h in window], axis=0), np.max([h.high for h in window], axis=0)
    if (high - low).min() < SMALLEST:
        return None
    for hole in window:
        view.sharpen(hole)
    low, high = np.min([h.low for h in window], axis=0), np.max([h.high for h in window], axis=0)
    others = [g for g in found[1:] if sum(h.area for h in g) > 0.4 * sum(h.area for h in window)]
    ring = view.ring_seen(low, high, 0.12)
    if np.mean(ring) < 0.4:
        return None
    panes = [pane for hole in window for pane in hole.panes()]
    # What is in the opening lies behind the face. Seen from within the wall it would be in front,
    # and the outer edge of an architrave would look like an opening.
    within = (u > low[0]) & (u < high[0]) & (z > low[1]) & (z < high[1]) & (np.abs(depth) < 0.25) & (np.abs(depth) > 0.005)
    return {
        "reversed": bool(within.any() and depth[within].mean() < 0),
        "view": view, "face": face, "out": out, "low": low, "high": high, "panes": panes, "others": len(others),
        "ring": float(np.mean(ring)),
        "area": float(np.prod(high - low)),
        "barred": len(panes) > 1 or bool(window[0].inner),
    }


def _describe(best, points):
    view, face, out = best["view"], best["face"], best["out"]
    p, low, high, panes = best["p"], best["low"], best["high"], best["panes"]
    u, v, z = p.T
    notes = []
    measured = {"width": True, "height": True}
    fronts = [view.ring_depth(pane.low, pane.high, 0.003, 0.018) for pane in panes]
    trim = trim_round(view, low, high)
    if trim is None and min((front for front in fronts if front is not None), default=1.0) < LEVEL:
        grown_low, grown_high, seen = grow(view, low, high)
        if any(seen):
            low, high = grown_low, grown_high
            if not all(seen):
                notes.append(
                    "The frame is level with the wall, and its end was not seen on every side. Check the width and height."
                )
                measured["width"], measured["height"] = bool(seen[0] and seen[2]), bool(seen[1] and seen[3])
    depth = out * (face - v)

    # The other face of the wall, if it was scanned.
    beyond = (depth > 0.07) & (depth < 0.7)
    margin = 0.03
    beside = ((u < low[0] - margin) | (u > high[0] + margin) | (z < low[1] - margin) | (z > high[1] + margin)) & beyond
    wall = None
    if beside.sum() > 200:
        rows = np.floor(depth[beside] / 0.004).astype(int)
        k = int(np.argmax(np.bincount(rows)))
        near = beside & (np.abs(depth - (k + 0.5) * 0.004) < 0.008)
        around = np.array([u[beside].min(), z[beside].min()]), np.array([u[beside].max(), z[beside].max()])
        if coverage(u[near], z[near], *around) > 0.25:
            wall = float(np.median(depth[near]))
    measured["wall_thickness"] = wall is not None

    other_trim = None
    if wall is not None:
        from_behind = wall - depth
        kept = from_behind > -0.06
        other_trim = trim_round(Elevation(u[kept], z[kept], from_behind[kept], 1), low, high)

    floor, floor_seen = floor_of(points)
    if floor_seen:
        level = np.abs(z - floor) < 0.02
        # A deep sill is level too, but does not reach far from the wall.
        reach = np.abs(depth[level])
        floor_seen = bool(floor < low[1] - 0.05 and (reach > 0.35).mean() > 0.15)
    measured["sill"] = floor_seen

    inside, sure = _is_inside(p, depth, low, high, floor if floor_seen else None, wall)
    measured["inside"] = sure
    if not sure:
        notes.append("Whether this is the inside or the outside of the wall could not be seen.")

    size = high - low
    # Someone in front of a face with out = 1 looks against v, and sees u run to the right to left.
    mirrored = (out > 0) == inside
    thickness = wall or ASSUMED_WALL

    def place(a, b):
        a, b = a - low, b - low
        return ([float(size[0] - b[0]), float(a[1])], [float(size[0] - a[0]), float(b[1])]) if mirrored else (a.tolist(), b.tolist())

    frame_depth = view.ring_depth(low, high, -0.02, -0.004)
    result_panes = []
    bare = len(panes) == 1 and (size - (panes[0].high - panes[0].low)).max() < 0.03
    if bare:
        notes.append(
            "No frame was seen in the opening. A blind or curtain may cover it, or the scan is too coarse. "
            "The family gets a plain frame, 50 mm wide, with one pane."
        )
    for pane, front in zip(panes, fronts):
        a, b = pane.low, pane.high
        if bare:
            a, b = low + ASSUMED_FRAME, high - ASSUMED_FRAME
        back = None
        if wall is not None:
            back = _back_of(u, z, depth, pane.low, pane.high, front)
        glass = _glass(u, z, depth, a, b, front)
        front = float(front if front is not None else frame_depth or 0.0)
        profile = back - front if back else ASSUMED_PROFILE
        lower, upper = place(a, b)
        result_panes.append({
            "low": lower, "high": upper, "front": front, "back": front + profile,
            "glass": float(glass) if glass is not None else front + min(GLASS_BEHIND, profile / 2),
            "measured": {"back": back is not None, "glass": glass is not None},
        })
    for pane in result_panes:
        # A sash that slides behind another leaves room for it.
        behind = [q["front"] for q in result_panes if q["front"] > pane["front"] + SLIDES]
        if behind and not pane["measured"]["back"]:
            pane["back"] = min(pane["back"], min(behind))
            pane["glass"] = min(pane["glass"], pane["back"] - 0.005)
    if not inside:
        # Seen from outside: turn the depths round, so that they count from the inside face.
        for pane in result_panes:
            pane["front"], pane["back"] = thickness - pane["back"], thickness - pane["front"]
            pane["glass"] = thickness - pane["glass"]
        frame_depth = None if frame_depth is None else thickness - frame_depth
    result_panes.sort(key=lambda pane: (round(pane["low"][1], 1), pane["low"][0]))
    kind = _kind(result_panes)
    if wall is None:
        notes.append("Only one side of the wall was scanned, so the depth of the frame is assumed.")
    if not floor_seen:
        notes.append("The floor was not seen, so the sill height is not known.")
    if best["others"]:
        notes.append("There is more than one window in the box. The largest was measured.")
    if kind != "sliding":
        notes.append("Which way the panes open cannot be told from the scan.")
    faces = [float(face), float(face - out * thickness)]
    return {
        "width": float(size[0]),
        "height": float(size[1]),
        "sill": float(low[1] - floor) if floor_seen else None,
        "wall_thickness": float(thickness),
        "kind": kind,
        "panes": result_panes,
        "trim_inside": trim if inside else other_trim,
        "trim_outside": other_trim if inside else trim,
        "seen_from": "inside" if inside else "outside",
        "measured": measured,
        "notes": notes,
        "place": {
            "start": best["frame"].at(low[0], face).tolist(),
            "end": best["frame"].at(high[0], face).tolist(),
            "bottom": float(low[1]),
            "low": low.tolist(),
            "high": high.tolist(),
            "faces": faces,
            "out": int(out),
            "mirrored": bool(mirrored),
        },
        "frame": best["frame"],
    }


def _is_inside(p, depth, low, high, floor, wall):
    """(True if the window was measured from inside, True if that is certain).

    A ceiling is level, lies above the window and starts at the wall. An eave does so too, so
    it only counts together with a floor below.
    """
    u, _, z = p.T

    def level_above(front):
        above = z[front & (z > high[1])]
        if len(above) < 200:
            return False
        counts = np.bincount(np.floor((above - above.min()) / 0.01).astype(int))
        return counts.max() > 0.4 * len(above)

    here = level_above(depth < -0.1)
    there = level_above(depth > (wall or 0.3) + 0.1)
    if here == there:
        return True, False
    return here, floor is not None


def _back_of(u, z, depth, low, high, front):
    """Depth of the far side of the bars round a pane, or None."""
    if front is None:
        return None
    outer = (u > low[0] - 0.018) & (u < high[0] + 0.018) & (z > low[1] - 0.018) & (z < high[1] + 0.018)
    inner = (u > low[0] - 0.003) & (u < high[0] + 0.003) & (z > low[1] - 0.003) & (z < high[1] + 0.003)
    behind = depth[outer & ~inner & (depth > front - 0.01) & (depth < front + 0.16)]
    levels = [level for level in surfaces(behind) if level > front + 0.02] if len(behind) > 60 else []
    return levels[-1] if levels else None


def _glass(u, z, depth, low, high, front):
    """Depth of the glass, if it sent some of the laser back, or None."""
    if front is None:
        return None
    chosen = (u > low[0] + 0.02) & (u < high[0] - 0.02) & (z > low[1] + 0.02) & (z < high[1] - 0.02)
    back = depth[chosen & (depth > front + 0.004) & (depth < front + 0.07)]
    if len(back) < 200 or np.percentile(back, 75) - np.percentile(back, 25) > 0.012:
        return None
    return float(np.median(back))


def _kind(panes):
    """How the panes are arranged: "sliding" if neighbours lie at different depths, or else "fixed"."""
    for a in panes:
        for b in panes:
            level = abs(a["low"][1] - b["low"][1]) < 0.08 and abs(a["high"][1] - b["high"][1]) < 0.08
            stacked = abs(a["low"][0] - b["low"][0]) < 0.08 and abs(a["high"][0] - b["high"][0]) < 0.08
            if (level or stacked) and SLIDES < abs(a["front"] - b["front"]) < 0.10:
                return "sliding"
    return "fixed"


def run(folder, log=print):
    points = load_points(folder)
    log("%d points read" % len(points))
    window = measure_window(points)
    frame = window.pop("frame")
    write_window_preview(os.path.join(folder, "window.html"), frame.local(points, 0.0), window)
    target = os.path.join(folder, "window.json")
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(window, f, indent=1)
    os.replace(target + ".tmp", target)
    return window


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))

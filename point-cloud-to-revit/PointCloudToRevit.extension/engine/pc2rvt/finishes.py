"""Works out the finishes of the faces of a model from the colours of the scan.

Usage: python -m pc2rvt.finishes <job folder>

It runs twice. The first time it finds the colours of each face, and where to look closely. The add-on
then reads those places finely, and the second run finds patterns and sorts the faces into finishes.

finishes.json   written by the add-on: {"stage": "look" or "sort", "transform": 3 rows of 4,
                "swapped": true if blue comes before red, "surfaces": see finishes_plan.py of the add-on,
                with "label" and "painted", the name of the paint on it, or null,
                "materials": names of the materials in the model,
                "patches": each with "surface", "start" and "count" of its points}
patches.bin     their points, see services.py
looked.json     written by the first run: {"looks": [...], "windows": [a rectangle or null for each surface]}
finish-list.json  written by the second run, for the page and the add-on, see finish_page.py
textures/       pictures to repeat, as finish-<n>.png, and as .npy in the colours of the scan
"""

import base64
import json
import os
import sys

import numpy as np

from .colour import apart, name_of, to_lab, to_rgb
from .services import RECORD
from .services_page import png_bytes
from .surface import Detail, Look, local

LEAST_SEEN = 0.08  # share of a face, below which nothing is said about it
LEAST_AREA = 0.25  # square metres
SURE_SHARE, SURE_SEEN = 0.6, 0.2
ALSO = 0.15  # share from which another colour on a face is named
ONE_FINISH = 6.0  # difference between colours of one finish on several faces
SAME_STEP = 0.08  # share by which the steps of one pattern can differ
WIDE = 0.30  # metres. Lines further apart in one direction only are mostly shelves and shadows.
LIVELY = 1.5
CEILING_GRIDS = 0.3, 0.6, 1.2
ROLES = {"wall": "Wall", "column": "Wall", "floor": "Floor", "ceiling": "Ceiling", "roof": "Roof"}


class Points:
    """The points of a job, by surface."""

    def __init__(self, folder, job):
        self.job = job
        self.matrix = np.array(job["transform"], float)
        path = os.path.join(folder, "patches.bin")
        self.data = np.memmap(path, RECORD, "r") if os.path.getsize(path) else np.zeros(0, RECORD)

    def of(self, k):
        """(points as u, v and height, colours) of a surface."""
        parts = [self.data[p["start"] : p["start"] + p["count"]] for p in self.job["patches"] if p["surface"] == k]
        record = np.concatenate(parts) if parts else self.data[:0]
        rgb = record["colour"][:, :3]
        points = record["xyz"].astype(float) @ self.matrix[:, :3].T + self.matrix[:, 3]
        return local(self.job["surfaces"][k], points), rgb[:, ::-1] if self.job["swapped"] else rgb


def look(points, surfaces):
    """What the first run writes. Pictures are PNG files as text."""
    looks, windows = [], []
    for k, surface in enumerate(surfaces):
        found = Look(surface, *points.of(k))
        enough = found.seen >= LEAST_SEEN and found.seen * surface["area"] >= LEAST_AREA and found.colours
        windows.append(found.window() if enough else None)
        looks.append(
            {
                "height": found.height,
                "seen": round(found.seen, 3),
                "colours": [[c.tolist(), round(share, 3)] for c, share in found.colours],
                "picture": "data:image/png;base64," + base64.b64encode(png_bytes(found.picture())).decode(),
            }
            if enough
            else None
        )
    return {"looks": looks, "windows": windows}


def _steps(pattern, role):
    """The pattern, or None if it is one that a face of this kind hardly has."""
    if not pattern:
        return None
    single = not (pattern["rows"] and pattern["columns"])
    if single and role != "ceiling" and (pattern["rows"] or pattern["columns"]) > WIDE:
        return None
    steps = {"stagger": pattern["stagger"]}
    for key in ("rows", "columns"):
        size = pattern[key]
        if size and role == "ceiling":  # its grids come in these sizes
            size = next((g for g in CEILING_GRIDS if abs(size - g) < 0.025 * g), size)
        steps[key] = size and round(size, 3)
    return steps


def _alike(a, b):
    if (a is None) != (b is None):
        return False
    if a is None:
        return True
    return a["stagger"] == b["stagger"] and all(
        (a[k] is None) == (b[k] is None) and (a[k] is None or abs(a[k] - b[k]) < SAME_STEP * a[k]) for k in ("rows", "columns")
    )


def kind_of(role, rgb, pattern, life):
    """(word for the material, why, True if that is more than the usual finish of such a face)."""
    lightness, a, b = to_lab(rgb)
    wooden = 25 < np.degrees(np.arctan2(b, a)) % 360 < 88 and np.hypot(a, b) > 12 and 20 < lightness < 80
    if pattern:
        rows, columns = pattern["rows"], pattern["columns"]
        size = " x ".join("%.0f" % (1000 * s) for s in (columns, rows) if s)
        if pattern["stagger"]:
            if rows > 0.15:
                return "Block", "staggered blocks of %s mm" % size, True
            return "Brick", "staggered bricks of %s mm" % size, True
        if rows and columns:
            if role == "ceiling":
                return "Ceiling Tile", "a grid of %s mm" % size, True
            return "Tile", "a grid of %s mm" % size, True
        if role == "roof":
            if columns:
                return "Corrugated Metal" if columns < 0.1 else "Metal Sheet", "ribs every %s mm" % size, True
            return "Roof Tile", "rows every %s mm" % size, True
        if role == "wall" and columns and 0.07 <= columns <= 0.082:
            return "Corrugated Metal", "ribs every %s mm" % size, True
        if wooden or role == "floor":
            return "Timber", "boards every %s mm" % size, True
        return "Cladding", "lines every %s mm" % size, True
    if role == "floor":
        if wooden:
            return "Timber", "a brown floor without clear joints", False
        return ("Carpet", "a grainy floor without joints", False) if life > LIVELY else ("Floor Finish", "one even colour", False)
    if role == "roof":
        return "Roof Finish", "one even colour", False
    return "Ceiling Paint" if role == "ceiling" else "Paint", "one even colour", False


def sort(points, job, looked, log=print):
    """(finishes, faces, pictures by finish) from the second run."""
    surfaces, looks = job["surfaces"], looked["looks"]
    found = []
    for k, (surface, seen) in enumerate(zip(surfaces, looks)):
        if not seen:
            continue
        detail = None
        if looked["windows"][k]:
            low, high = looked["windows"][k]
            p, rgb = points.of(k)
            on = ((p[:, :2] > low) & (p[:, :2] < high)).all(axis=1)
            if on.any():
                detail = Detail(p[on], rgb[on], seen["height"], low, high)
        pattern = _steps(detail and detail.pattern, surface["role"])
        found.append({"k": k, "role": surface["role"], "lab": np.array(seen["colours"][0][0]), "pattern": pattern, "detail": detail, "weight": surface["area"] * seen["seen"] * seen["colours"][0][1]})
        # Only the pictures of a finish are needed later.
        if detail and detail.image is None:
            found[-1]["detail"] = None
        log("%s of %s" % (len(found), sum(l is not None for l in looks)))

    groups = []
    for face in sorted(found, key=lambda f: -f["weight"]):
        near = [
            (apart(face["lab"], group[0]["lab"]), n)
            for n, group in enumerate(groups)
            if ROLES[group[0]["role"]] == ROLES[face["role"]] and _alike(group[0]["pattern"], face["pattern"])
        ]
        if near and min(near)[0] < ONE_FINISH:
            groups[min(near)[1]].append(face)
        else:
            groups.append([face])

    finishes, faces, pictures, names = [], [], {}, set()
    for n, group in enumerate(groups, 1):
        weights = [face["weight"] for face in group]
        lab = np.average([face["lab"] for face in group], axis=0, weights=weights)
        rgb = [int(round(c)) for c in np.clip(to_rgb(lab), 0, 255)]
        pattern, role = group[0]["pattern"], group[0]["role"]
        detailed = [face for face in group if face["detail"]]
        life = float(np.median([face["detail"].life for face in detailed])) if detailed else 0.0
        kind, why, special = kind_of(role, rgb, pattern, life)
        texture, size = None, None
        for face in detailed[:4]:
            face["detail"].pattern = pattern and dict(pattern)
            made = face["detail"].texture(rgb)
            if made:
                texture, size = "finish-%d.png" % n, [round(s, 4) for s in made[1]]
                pictures[texture] = made[0]
                break
        key = "f%d" % n
        finishes.append(
            {
                "id": key,
                "role": ROLES[role],
                "kind": kind,
                "why": why,
                "name": unused("Existing %s %s" % (kind, name_of(rgb)), names),
                "named": False,  # True once the user has given it a name
                "rgb": rgb,
                "scanned": rgb,
                "pattern": pattern,
                "texture": texture,
                "size": size,
                "picture": bool(texture and (special or role == "floor")),
            }
        )
        for face in group:
            surface, seen = surfaces[face["k"]], looks[face["k"]]
            share = seen["colours"][0][1]
            notes = []
            others = [(to_rgb(np.array(c)), s) for c, s in seen["colours"][1:] if s >= ALSO]
            if others:
                notes.append("Also %s" % ", ".join("%s (%.0f%%)" % (name_of(c), 100 * s) for c, s in others))
            if seen["seen"] < SURE_SEEN:
                notes.append("Only %.0f%% of it was scanned" % (100 * seen["seen"]))
            if surface["painted"]:
                notes.append("Painted with %s now" % surface["painted"])
            faces.append(
                {
                    "id": surface["id"],
                    "label": surface["label"],
                    "role": surface["role"],
                    "area": round(surface["area"], 2),
                    "finish": key,
                    "use": bool(share >= SURE_SHARE and seen["seen"] >= SURE_SEEN and not surface["painted"]),
                    "notes": notes,
                    "look": seen["picture"],
                }
            )
    return finishes, faces, pictures


def unused(name, names):
    number, result = 1, name
    while result.lower() in names:
        number += 1
        result = "%s %d" % (name, number)
    names.add(result.lower())
    return result


def run(folder):
    with open(os.path.join(folder, "finishes.json"), encoding="utf-8") as f:
        job = json.load(f)
    points = Points(folder, job)
    looked_path = os.path.join(folder, "looked.json")
    if job["stage"] == "look":
        with open(looked_path, "w", encoding="utf-8") as f:
            json.dump(look(points, job["surfaces"]), f)
        return
    with open(looked_path, encoding="utf-8") as f:
        looked = json.load(f)
    finishes, faces, pictures = sort(points, job, looked)
    os.makedirs(os.path.join(folder, "textures"), exist_ok=True)
    for name, image in pictures.items():
        with open(os.path.join(folder, "textures", name), "wb") as f:
            f.write(png_bytes(image))
        np.save(os.path.join(folder, "textures", name[:-4] + ".npy"), image)  # the page colours it again from this
    answer = {
        "finishes": finishes,
        "faces": faces,
        "unseen": sum(l is None for l in looked["looks"]),
        "materials": job["materials"],
        "white": None,
    }
    with open(os.path.join(folder, "finish-list.json"), "w", encoding="utf-8") as f:
        json.dump(answer, f, indent=1)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError) as error:
        sys.exit("The finishes could not be worked out: %s" % error)

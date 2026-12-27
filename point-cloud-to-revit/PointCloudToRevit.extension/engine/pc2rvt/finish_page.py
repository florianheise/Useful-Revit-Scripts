"""Shows the page for checking the finishes that were found, before the add-on paints the model.

Usage: python -m pc2rvt.finish_page <job folder>

Reads finish-list.json and writes finish-checked.json, which holds the same list with the corrections:

{"finishes": [{"id", "role", "kind", "why", "name", "named": true if the user gave it the name,
               "rgb", "scanned": the colour in the scan, "pattern": {"rows", "columns", "stagger"} in metres or null,
               "texture": file in textures/ or null, "size": what it covers in metres, "picture": true to use it}],
 "faces": [{"id", "label", "role", "area", "finish": id, "use", "notes", "look": picture}],
 "unseen": number of faces that were not scanned, "materials": names of those in the model,
 "white": id of the finish that the user called white, or null}
"""

import base64
import json
import math
import os
import time

import numpy as np

from .colour import balance, balanced, linear, gamma, name_of
from .finishes import unused
from .markup import LARGEST, _Handler as _PageHandler, _Server as _PageServer, main, read, write
from .services_page import png_bytes

LIST, CHECKED = "finish-list.json", "finish-checked.json"


def check(checked, original):
    """Raise ValueError unless the add-on can use this list."""
    if [face["id"] for face in checked["faces"]] != [face["id"] for face in original["faces"]]:
        raise ValueError("this page belongs to another list")
    known = {finish["id"]: finish for finish in original["finishes"]}
    if [finish["id"] for finish in checked["finishes"]] != list(known):
        raise ValueError("this page belongs to another list")
    if checked["white"] is not None and checked["white"] not in known:
        raise ValueError("the list is damaged")
    used = {face["finish"] for face in checked["faces"]}
    if not used <= set(known):
        raise ValueError("a face has no finish")
    theirs = {name.lower() for name in original["materials"]}
    names = set()
    for finish in checked["finishes"]:
        for key in ("texture", "size", "role", "scanned"):
            if finish[key] != known[finish["id"]][key]:
                raise ValueError("the list is damaged")
        if finish["id"] not in used:
            continue
        name = finish["name"].strip().lower()
        if not name:
            raise ValueError("a finish has no name")
        if name in names and name not in theirs:
            raise ValueError("two finishes are called %s" % finish["name"].strip())
        names.add(name)
        if len(finish["rgb"]) != 3 or not all(isinstance(c, int) and 0 <= c <= 255 for c in finish["rgb"]):
            raise ValueError("a colour is damaged")
        pattern = finish["pattern"]
        if pattern:
            sizes = [pattern[key] for key in ("rows", "columns") if pattern[key] is not None]
            if not sizes or pattern["stagger"] and len(sizes) < 2:
                raise ValueError("the pattern of %s has no size" % finish["name"])
            for size in sizes:
                if isinstance(size, bool) or not isinstance(size, (int, float)) or not math.isfinite(size) or not 0.01 <= size <= 5:
                    raise ValueError("the pattern of %s must be from 10 to 5000 mm" % finish["name"])
    if not all(isinstance(face["use"], bool) for face in checked["faces"]):
        raise ValueError("a face is damaged")


def current(folder):
    """The list with its corrections, if there are any."""
    try:
        return read(folder, CHECKED)
    except FileNotFoundError:
        return read(folder, LIST)


def whiten(listed, white):
    """The list in the light in which one of its finishes is white paint, or as scanned if white is None.

    Colours and names that the user has set stay.
    """
    factors = np.ones(3)
    if white is not None:
        factors = balance(next(f["scanned"] for f in listed["finishes"] if f["id"] == white))
    before = np.ones(3)
    if listed["white"] is not None:
        before = balance(next(f["scanned"] for f in listed["finishes"] if f["id"] == listed["white"]))
    names = {f["name"].lower() for f in listed["finishes"] if f["named"]}
    for finish in listed["finishes"]:
        if finish["rgb"] == _ints(balanced(finish["scanned"], before)):
            finish["rgb"] = _ints(balanced(finish["scanned"], factors))
        if not finish["named"]:
            finish["name"] = unused("Existing %s %s" % (finish["kind"], name_of(finish["rgb"])), names)
    listed["white"] = white
    return listed


def _ints(rgb):
    return [int(round(c)) for c in np.clip(rgb, 0, 255)]


def picture_of(folder, finish, rgb):
    """The picture of a finish as a PNG, in another colour on the whole."""
    image = np.load(os.path.join(folder, "textures", finish["texture"][:-4] + ".npy"))
    factors = linear(rgb) / np.maximum(linear(finish["scanned"]), 1e-3)
    return png_bytes(np.round(gamma(linear(image) * factors)).astype(np.uint8))


def recolour(folder, listed):
    """Write the pictures again in the colours of the list."""
    for finish in listed["finishes"]:
        if finish["texture"] and finish["picture"]:
            path = os.path.join(folder, "textures", finish["texture"])
            with open(path + ".tmp", "wb") as f:
                f.write(picture_of(folder, finish, finish["rgb"]))
            os.replace(path + ".tmp", path)


class _Handler(_PageHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if not self._known(self.headers.get("X-Token") or "") or size > LARGEST:
            return self._answer(403, "Not allowed", "text/plain")
        self.server.seen = time.monotonic()
        body, folder = self.rfile.read(size), self.server.folder
        try:
            if self.path == "/ping":
                answer = {}
            elif self.path == "/data":
                answer = current(folder)
            elif self.path == "/picture":
                asked = json.loads(body)
                finish = next(f for f in read(folder, LIST)["finishes"] if f["id"] == asked["id"])
                image = base64.b64encode(picture_of(folder, finish, asked["rgb"])).decode()
                answer = {"picture": "data:image/png;base64," + image}
            elif self.path == "/white":
                asked = json.loads(body)
                answer = whiten(asked["list"], asked["white"])
            elif self.path == "/save":
                checked = json.loads(body)
                check(checked, read(folder, LIST))
                with self.server.writing:
                    recolour(folder, checked)
                    write(folder, CHECKED, checked)
                answer = {}
            else:
                return self._answer(404, "Not found", "text/plain")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, StopIteration) as error:
            return self._answer(400, str(error), "text/plain")
        self._answer(200, json.dumps(answer), "application/json")


class Server(_PageServer):
    page = "finish_page.html"
    note = "finish-page.json"

    def __init__(self, folder):
        super().__init__(folder)
        self.RequestHandlerClass = _Handler


if __name__ == "__main__":
    main(Server, "finish_page.log", __doc__)

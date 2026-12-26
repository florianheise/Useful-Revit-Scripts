"""Shows the page for checking a list of things found in the scan, before the add-on builds them.

Usage: python -m pc2rvt.checklist <job folder>

Reads checklist.json and writes checked.json, which holds the same list with the corrections:

{"title": ..., "plain": name of the choice to make no family for an item, or null,
 "storeys": [{"name", "elevation", "walls": [{"start", "end", "middle", "thickness"}]}],
 "types": [{"id", "kind", "name", "pattern": id of the item it is made like, or null,
            "sizes": [{"key", "label", "value": metres}]}],
 "items": [{"id", "kind", "name", "storey": number from 1, "at": [x, y], "along": [x, y],
            "ends": [from, to] along the wall, "faces": [from, to] across it,
            "size": [metres, in the order of the sizes of a type], "type": id or null for plain, "use": true or false,
            "facts": [text], "check": [text to look into]}]}

An item can also have "hinge" (-1 or 1, the end it is on) and "opens" (-1 or 1, the side), or
"outside" (-1 or 1). The page then draws a door swing or marks the outside, and lets the user
flip them. closeups/<id>.json holds the pictures of an item under "views": "elevation" is HTML
and "plan" is {"image", "low", "size"} in the axes of the item, see closeup.py.
"""

import json
import math
import time

from .markup import LARGEST, _Handler as _PageHandler, _Server as _PageServer, main, read, write

SMALLEST, WIDEST = 0.05, 10.0  # metres


def check(checked, original):
    """Raise ValueError unless the add-on can build this list."""
    known = {item["id"]: item for item in original["items"]}
    if [item["id"] for item in checked["items"]] != list(known):
        raise ValueError("this page belongs to another list")
    kinds = {}
    names = set()
    for kind in checked["types"]:
        if not isinstance(kind["name"], str) or not kind["name"].strip():
            raise ValueError("a type has no name")
        if kind["name"].strip().lower() in names:
            raise ValueError("two types are called %s" % kind["name"].strip())
        names.add(kind["name"].strip().lower())
        if kind["id"] in kinds or kind["pattern"] is not None and kind["pattern"] not in known:
            raise ValueError("a type is damaged")
        kinds[kind["id"]] = kind["kind"]
        for size in kind["sizes"]:
            value = size["value"]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("a size is not a number")
            if not SMALLEST <= value <= WIDEST:
                raise ValueError("the %s of %s must be from 50 to 10000 mm" % (size["label"].lower(), kind["name"]))
    for item in checked["items"]:
        if not isinstance(item["use"], bool):
            raise ValueError("an item is damaged")
        if item["type"] is None:
            if not original["plain"]:
                raise ValueError("an item has no type")
        elif kinds.get(item["type"]) != known[item["id"]]["kind"]:
            raise ValueError("%s has a type of another kind" % known[item["id"]]["name"])
        for key in ("hinge", "opens", "outside"):
            if key in known[item["id"]] and item[key] not in (-1, 1):
                raise ValueError("an item is damaged")


def current(folder):
    """The list with its corrections, if there are any."""
    try:
        return read(folder, "checked.json")
    except FileNotFoundError:
        return read(folder, "checklist.json")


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
            elif self.path == "/original":
                answer = read(folder, "checklist.json")
            elif self.path == "/views":
                wanted = json.loads(body)["id"]
                if wanted not in [item["id"] for item in read(folder, "checklist.json")["items"]]:
                    raise ValueError("there is no such item")
                answer = read(folder, "closeups/%s.json" % wanted)["views"]
            elif self.path == "/save":
                checked = json.loads(body)
                check(checked, read(folder, "checklist.json"))
                with self.server.writing:
                    write(folder, "checked.json", checked)
                answer = {}
            else:
                return self._answer(404, "Not found", "text/plain")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            return self._answer(400, str(error), "text/plain")
        self._answer(200, json.dumps(answer), "application/json")


class Server(_PageServer):
    page = "checklist.html"
    note = "checklist-page.json"

    def __init__(self, folder):
        super().__init__(folder)
        self.RequestHandlerClass = _Handler


if __name__ == "__main__":
    main(Server, "checklist.log", __doc__)

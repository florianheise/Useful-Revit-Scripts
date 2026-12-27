"""Shows the page for correcting a detection, and saves the corrections.

Usage: python -m pc2rvt.markup <job folder>

The page runs in the user's browser. This small web server hands it the job and writes
edited.json, which Create uses in place of result.json. It only answers this computer,
and only a page that knows its token. It stops when the page has been closed for a while.
"""

import base64
import functools
import json
import math
import os
import secrets
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from .aerial import Picture, arrange
from .curves import line_of
from .job import load_scan
from .rooflines import rebuild, scanned_slopes
from .sketch import paint, parts_of, trace_wall

PATIENCE = 300  # seconds without a sign of the page. Browsers slow down hidden pages.
LARGEST = 50_000_000  # bytes accepted from the page


def read(folder, name):
    with open(os.path.join(folder, name), encoding="utf-8") as f:
        return json.load(f)


def write(folder, name, data):
    target = os.path.join(folder, name)
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, allow_nan=False)
    os.replace(target + ".tmp", target)


def bends(wall):
    """True if the middle of a curved wall makes an arc with its ends."""
    if len(wall["middle"]) != 2 or math.dist(wall["start"], wall["end"]) < 0.01:
        return False
    try:
        return line_of(wall).radius < 1e5
    except ValueError:
        return False


def check(edited, original):
    """Raise ValueError unless Create can use the corrections."""

    def numbers(*values):
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("a size or position is not a number")

    def outline(loop, size=2):
        if len(loop) < 3:
            raise ValueError("an outline has fewer than three corners")
        for point in loop:
            if len(point) != size:
                raise ValueError("an outline is damaged")
            numbers(*point)

    if edited.get("engine") != original["engine"] or len(edited["storeys"]) != len(original["storeys"]):
        raise ValueError("this page belongs to another detection")
    for storey in edited["storeys"]:
        numbers(storey["elevation"], storey["height"])
        for loops in storey["floors"]:
            for loop in loops:
                outline(loop)
        for ceiling in storey["ceilings"]:
            numbers(ceiling["elevation"], ceiling["seen"])
            for loop in ceiling["outline"]:
                outline(loop)
        for wall in storey["walls"]:
            numbers(*wall["start"], *wall["end"], wall["thickness"], wall["base"], wall["height"], wall["confidence"])
            if wall.get("middle"):
                numbers(*wall["middle"])
                if not bends(wall):
                    raise ValueError("a curved wall has a damaged middle")
            if math.dist(wall["start"], wall["end"]) < 0.01 or wall["thickness"] <= 0 or wall["height"] <= 0:
                raise ValueError("a wall has no size")
            if not all(k in range(len(edited["roofs"])) for k in wall["under_roof"]):
                raise ValueError("a wall refers to a roof that is gone")
            for o in wall["openings"]:
                numbers(o["position"], o["width"], o["sill"], o["height"], o["confidence"])
                if o["kind"] not in ("door", "window"):
                    raise ValueError("an opening is neither a door nor a window")
        for c in storey["columns"]:
            numbers(*c["centre"], c["width"], c["depth"], c["angle"], c["height"], c["confidence"])
    for roof in edited["roofs"]:
        outline(roof["outline"], 3)
        numbers(roof["slope"], *(roof["downhill"] or ()))


def picture(folder):
    """The aerial picture that was pasted into the page, or None."""
    try:
        return read(folder, "aerial.json")
    except (OSError, ValueError):
        return None


def keep_picture(folder, aerial):
    """Save the aerial picture and its place on the plan, or remove it if there is none."""
    target = os.path.join(folder, "aerial.json")
    if not aerial:
        if os.path.isfile(target):
            os.remove(target)
        return
    values = [*aerial["turn"], *aerial["at"], aerial["w"], aerial["h"]]
    if len(values) != 6 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError("the place of the picture is damaged")
    if not aerial["image"].startswith(("data:image/jpeg;base64,", "data:image/png;base64,")):
        raise ValueError("this is not a picture")
    write(folder, "aerial.json", {k: aerial[k] for k in ("image", "w", "h", "turn", "at", "lined_up")})


def lay_out(server, storeys, roofs, picture):
    """New roofs in the layout that the aerial picture shows."""
    size = picture["height"], picture["width"], 3
    pixels = np.frombuffer(base64.b64decode(picture["pixels"]), np.uint8)
    if min(size) < 3 or pixels.size != math.prod(size):
        raise ValueError("the picture is damaged")
    seen = Picture(pixels.reshape(size), picture["origin"], picture["cell"])
    slopes = server.slopes()
    with server.looking:
        answer = arrange(slopes, storeys, roofs, seen)
        server.seen = time.monotonic()
    return answer


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    page = "markup.html"
    note = "markup.json"  # holds the address while the page is open

    def __init__(self, folder):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.folder = folder
        self.token = secrets.token_urlsafe(24)
        self.seen = time.monotonic()
        self.writing = threading.Lock()
        self.looking = threading.Lock()
        self._slopes = None

    @functools.cached_property
    def scan(self):
        return load_scan(os.path.join(self.folder, "scan.npz"))

    def slopes(self):
        with self.looking:  # finding them takes seconds, so never do it twice
            if self._slopes is None:
                self._slopes = scanned_slopes(self.scan)
                self.seen = time.monotonic()
            return self._slopes

    @property
    def address(self):
        return "http://127.0.0.1:%d/?%s" % (self.server_address[1], self.token)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _answer(self, status, body, kind):
        body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _known(self, token):
        # The host is checked as well, so that no other site can pose as this one.
        host = "127.0.0.1:%d" % self.server.server_address[1]
        return self.headers.get("Host") == host and secrets.compare_digest(
            token.encode("utf-8"), self.server.token.encode("utf-8")
        )

    def do_GET(self):
        path, _, token = self.path.partition("?")
        if path != "/" or not self._known(token):
            return self._answer(404, "Not found", "text/plain")
        self.server.seen = time.monotonic()
        with open(os.path.join(os.path.dirname(__file__), self.server.page), encoding="utf-8") as f:
            self._answer(200, f.read().replace("__TOKEN__", self.server.token), "text/html")

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if not self._known(self.headers.get("X-Token") or "") or size > LARGEST:
            return self._answer(403, "Not allowed", "text/plain")
        self.server.seen = time.monotonic()
        body, folder = self.rfile.read(size), self.server.folder
        try:
            if self.path == "/ping":
                answer = {}
            elif self.path == "/original":
                answer = read(folder, "result.json")
            elif self.path == "/data":
                edited = os.path.isfile(os.path.join(folder, "edited.json"))
                answer = {
                    "result": read(folder, "edited.json" if edited else "result.json"),
                    "edited": edited,
                    "plans": read(folder, "plans.json"),
                    "thickness": read(folder, "job.json").get("settings", {}).get("default_wall_thickness"),
                    "aerial": picture(folder),
                }
            elif self.path == "/aerial":
                keep_picture(folder, json.loads(body))
                answer = {}
            elif self.path == "/roof":
                answer = rebuild(self.server.slopes(), **json.loads(body))
            elif self.path == "/layout":
                answer = lay_out(self.server, **json.loads(body))
            elif self.path == "/wall":
                answer = trace_wall(self.server.scan, **json.loads(body))
            elif self.path == "/stroke":
                answer = parts_of(**json.loads(body))
            elif self.path == "/paint":
                answer = paint(**json.loads(body))
            elif self.path == "/save":
                edited = json.loads(body)
                check(edited, read(folder, "result.json"))
                with self.server.writing:
                    write(folder, "edited.json", edited)
                answer = {}
            else:
                return self._answer(404, "Not found", "text/plain")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            return self._answer(400, str(error), "text/plain")
        self._answer(200, json.dumps(answer), "application/json")


def already_open(folder, note):
    """Address of a server that still runs for this job, or None."""
    try:
        known = read(folder, note)
        request = urllib.request.Request(
            known["address"].split("?")[0] + "ping", b"{}", {"X-Token": known["address"].split("?")[1]}
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        opener.open(request, timeout=2).close()
        return known["address"]
    except (OSError, ValueError, KeyError, IndexError):
        return None


def serve(folder, open_page=webbrowser.open, patience=PATIENCE, kind=_Server):
    address = already_open(folder, kind.note)
    if address:
        open_page(address)
        return
    server = kind(folder)
    note = os.path.join(folder, kind.note)
    write(folder, kind.note, {"address": server.address})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    open_page(server.address)
    try:
        while time.monotonic() - server.seen < patience or server.looking.locked():
            time.sleep(min(1.0, patience / 4))
    finally:
        server.shutdown()
        server.server_close()
        if os.path.isfile(note):
            os.remove(note)


def main(kind, log_name, usage):
    """Serve the job folder named on the command line."""
    if len(sys.argv) != 2:
        sys.exit(usage)
    try:
        serve(sys.argv[1], kind=kind)
    except Exception:
        # Nobody sees the output of this process, so keep it for the add-on to show.
        with open(os.path.join(sys.argv[1], log_name), "w", encoding="utf-8") as log:
            traceback.print_exc(file=log)
        sys.exit(1)


if __name__ == "__main__":
    main(_Server, "markup.log", __doc__)

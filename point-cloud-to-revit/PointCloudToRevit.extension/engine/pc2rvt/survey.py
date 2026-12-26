"""Uses the lines of a survey drawing that is linked into the model.

The scan always wins. The survey fills in what the scan did not reach: external walls that
stand along a surveyed building outline, and the edges of the roof. First the drawing is
moved by up to MOVE to where its outline lies on the outside of the scanned walls.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .framing import AGREE, _evidence, _open_to_the_sky, frame
from .geometry import inside, polygon_area
from .rooflines import SMALLEST, _faces, _network, _Old, _plain, _replaced, _spots, _usual, _without_ends, rebuild
from .roofs import Plane, Roof
from .walls import Wall, close_corners

MOVE = 1.5  # metres
CLOSE = 0.10  # width of the band around a surveyed line in which its wall face lies
INNER = 0.3  # what the faces of other walls count for in lining up
LONE = 5.0  # metres of a wall that is the only one to show where the drawing lies in one direction
REASON = 0.2  # how much more of the walls must fit before the drawing is moved
FITS = 0.4  # share of the outside walls that must lie on the drawing
BESIDE = 0.35  # metres from a wall within which a surveyed line is that wall
SHORTEST = 0.6  # metres of a wall
MOST = 3000  # lines that are joined up. That takes too long for more.


@dataclass
class Survey:
    name: str
    walls: np.ndarray  # n x 2 x 2, ends on plan
    roof: np.ndarray  # n x 2 x 3
    move: np.ndarray = field(default_factory=lambda: np.zeros(2))
    fits: bool | None = None  # None if the walls could not tell
    notes: list = field(default_factory=list)

    @classmethod
    def read(cls, data, shift, low, high):
        """From survey.json, without what lies away from the scan. shift: what was taken off the points."""

        def pieces(kind):
            pairs = [(a, b) for line in data.get(kind, ()) for a, b in zip(line, line[1:])]
            lines = np.array(pairs, float).reshape(-1, 2, 3) - shift
            near = (lines[..., :2].max(axis=1) > low[:2] - MOVE) & (lines[..., :2].min(axis=1) < high[:2] + MOVE)
            long = np.hypot(*(lines[:, 1, :2] - lines[:, 0, :2]).T) > 0.01
            return lines[near.all(axis=1) & long]

        survey = cls(data["name"], _joined(pieces("walls")[..., :2]), pieces("roof"))
        if not len(survey.walls) and not len(survey.roof):
            survey.fits = False
            survey.notes.append(
                "None of the chosen lines of %s lie near the scan, so the drawing was not used. "
                "Check in Revit that it lies in the right place." % survey.name
            )
        return survey

    def place(self, walls, rooms):
        """Move the drawing onto the outside of the scanned walls."""
        if not len(self.walls):
            return
        faces = _outside(walls, rooms)
        if sum(weight == 1 for *_, weight in faces) < 3:
            return
        found = _best_move(faces, self.walls)
        self.fits = found is not None
        if found is None:
            self.notes.append(
                "The walls in %s do not line up with the scan, so the drawing was not used. It may be "
                "out of place or turned in Revit, or other layers show the building." % self.name
            )
            return
        found, thicker = found
        assumed = [w.thickness for w, *_, weight in faces if weight == 1 and not w.two_sided]
        if assumed and abs(thicker) > 0.03:
            self.notes.append(
                "Going by %s, the outside walls that were scanned from one side are about %.0f mm thick, not %.0f mm. "
                "Run Detect again with that thickness if it is right."
                % (self.name, 10 * round(100 * (np.median(assumed) + thicker)), 1000 * np.median(assumed))
            )
        if np.hypot(*found) > 0.02:
            self.move = found
            self.walls = self.walls + found
            self.roof[..., :2] += found
            self.notes.append(
                "%s was moved %.0f mm in x and %.0f mm in y to fit the scanned walls, for this "
                "detection only." % (self.name, *(found * 1000))
            )

    def missing_walls(self, walls, rooms, thickness):
        """Add external walls that the survey shows and the scan does not. The outline is their outer face."""
        if self.fits is False or not len(self.walls):
            return 0
        count = len(walls)
        for a, b in self.walls:
            long = np.hypot(*(b - a))
            u = (b - a) / long
            n = np.array([-u[1], u[0]])
            t = np.arange(0.025, long, 0.05)
            spots = a + t[:, None] * u
            free = np.ones(len(t), bool)
            for wall in walls:
                along, across = wall.local(spots)
                turned = np.abs(np.sin(wall.heading(along) - np.arctan2(u[1], u[0])))
                free &= ~(
                    (np.abs(across) < wall.thickness / 2 + BESIDE)
                    & (along > -0.1) & (along < wall.length + 0.1) & (turned < 0.35)
                )
            for first, last in _runs(free):
                if t[last] - t[first] < SHORTEST - 0.05:
                    continue
                run = spots[first : last + 1]
                left, right = (
                    [rooms.grid.sample(rooms.covered, run + side * d * n).mean() for d in (0.3, 0.5, 0.8, 1.2)]
                    for side in (1, -1)
                )
                # The scan often stops short of a wall that it did not show.
                if max(left + right) < 0.6 or min(max(left[:2]), max(right[:2])) > 0.35:
                    continue  # away from the rooms, or in the middle of them
                inward = n * (thickness / 2 if sum(left) > sum(right) else -thickness / 2)
                ends = [spots[first] - 0.025 * u + inward, spots[last] + 0.025 * u + inward]
                walls.append(Wall(*ends, thickness, False, confidence=0.5, surveyed=True))
        if len(walls) > count:
            close_corners([wall for wall in walls if not wall.arc])
        return len(walls) - count

    def shape_roofs(self, roofs, scanned, points, axis):
        """The roofs, with those inside surveyed roof lines rebuilt from these.

        scanned: the pitched planes that the scan shows from above.
        """
        if self.fits is False or not len(self.roof):
            return roofs
        nodes, edges = _network(self.roof[..., :2])
        if not edges:
            return roofs
        pairs = np.array(sorted(edges))
        links = coo_matrix((np.ones(len(pairs)), pairs.T), (len(nodes),) * 2)
        label = connected_components(links, directed=False)[1]
        made = kept = 0
        for k in np.unique(label[pairs[:, 0]]):
            own = {(int(a), int(b)) for a, b in pairs[label[pairs[:, 0]] == k]}
            faces = [f for f in _faces(nodes, _without_ends(own)[0]) if polygon_area(nodes[f]) >= SMALLEST]
            spots = [_spots(nodes[f]) for f in faces]
            if not faces or not any(len(s) for s in spots):
                continue
            here = np.vstack(spots)
            over = np.zeros(len(here), bool)
            for roof in roofs:
                over |= inside(roof.outline, here)
            if over.mean() < 0.3:
                continue  # not a roof of this building
            olds = [_Old(_as_drawn(roof)) for roof in roofs]
            if len(faces) > 1:
                result = rebuild(scanned, [(nodes[a], nodes[b]) for a, b in own], [_as_drawn(r) for r in roofs], self.roof.reshape(-1, 3))
                new, gone = [_as_roof(r) for r in result["roofs"]], result["replaced"]
            else:
                new = _hipped(_plain(nodes[faces[0]]), scanned, olds, spots, points, axis)
                gone = _replaced(olds, [_spots(r.outline) for r in new], [(r.plane.a, r.plane.b, r.plane.c) for r in new])
            if not new:
                continue
            rest = [roof for i, roof in enumerate(roofs) if i not in gone]
            if _agreeing(rest + new, scanned, here) < 0.85 * _agreeing(roofs, scanned, here):
                kept += 1
                continue
            roofs = rest + new
            made += len(new)
        if made:
            self.notes.append("%d roof slopes follow the lines in %s, with the heights of the scan." % (made, self.name))
        if kept:
            self.notes.append(
                "The roof lines in %s do not fit the slopes that were scanned in %d place(s), so the "
                "roof there comes from the scan alone. You can trace over them in Mark up." % (self.name, kept)
            )
        return roofs

    def describe(self, shift):
        """For result.json, which the preview and the page for corrections draw."""
        return {
            "name": self.name,
            "used": self.fits is not False,
            "moved": self.move.tolist(),
            "walls": np.round(self.walls + shift[:2], 3).tolist(),
            "roof": np.round(self.roof[..., :2] + shift[:2], 3).tolist(),
        }


def _runs(flags):
    """(first, last) index of every run of true values."""
    edge = np.flatnonzero(np.diff(np.concatenate([[0], flags.astype(int), [0]])))
    return [(int(a), int(b) - 1) for a, b in zip(edge[::2], edge[1::2])]


def _joined(lines):
    """Lines on plan, with pieces of the same straight line joined and repeats dropped."""
    lines = [line for line in lines]
    if len(lines) > MOST:
        return np.array(lines)
    lines.sort(key=lambda line: -np.hypot(*(line[1] - line[0])))
    k = 0
    while k < len(lines):
        a, b = lines[k]
        u = (b - a) / np.hypot(*(b - a))
        rest = np.array(lines[k + 1 :]).reshape(-1, 2, 2)
        off = np.abs((rest - a) @ [-u[1], u[0]]).max(axis=1)
        along = np.sort((rest - a) @ u, axis=1)
        same = (off < 0.03) & (along[:, 0] < (b - a) @ u + 0.05) & (along[:, 1] > -0.05)
        if not same.any():
            k += 1
            continue
        low, high = min(0.0, along[same].min()), max((b - a) @ u, along[same].max())
        lines[k] = np.array([a + low * u, a + high * u])
        lines[k + 1 :] = [line for line, gone in zip(lines[k + 1 :], same) if not gone]
    return np.array(lines).reshape(-1, 2, 2)


def _outside(walls, rooms):
    """(wall, a, b, outward normal, weight) of the faces of straight walls that can lie on the outline.

    That is the outer face of a wall at the edge of the building, with a weight of 1. The faces of
    the others count for less: they can be outside too, under a verandah for example.
    """
    found = []
    for wall in walls:
        if wall.arc or wall.is_sheet or wall.length < 1.0:
            continue
        right, left = rooms.beside(wall, rooms.covered)
        edge = max(left, right) > 0.6 and min(left, right) < 0.35
        for side in ((1 if right > left else -1,) if edge else (1, -1)):
            a, b = (wall.at(t, side * wall.thickness / 2) for t in (0.0, wall.length))
            found.append((wall, a, b, side * wall.normal, 1.0 if edge else INNER))
    return found


def _best_move(faces, lines):
    """(shift, how much thicker the walls with an assumed thickness are) that put most of the faces on a line.

    None if most of them stay off the lines.
    """
    rows = []  # face, normal, distance to go, shared length, 1 if the thickness is assumed
    size = np.hypot(*(lines[:, 1] - lines[:, 0]).T)
    for f, (wall, a, b, n, weight) in enumerate(faces):
        long = np.hypot(*(b - a))
        turned = np.abs((lines[:, 1] - lines[:, 0]) @ n) / size
        away = ((lines - a) @ n).mean(axis=1)
        along = np.sort((lines - a) @ (b - a) / long, axis=1)
        shared = np.minimum(along[:, 1], long) - np.maximum(along[:, 0], 0)
        for k in np.flatnonzero((turned < 0.05) & (np.abs(away) < MOVE) & (shared > 0.4 * long)):
            rows.append((f, *n, -away[k], shared[k], weight == 1 and not wall.two_sided))
    if len({r[0] for r in rows}) < 3:
        return None
    rows = np.array(rows, float)
    face, normal, shared = rows[:, 0].astype(int), rows[:, 1:3], rows[:, 4]
    weight = np.array([w for *_, w in faces])
    edge = weight == 1
    total = sum(np.hypot(*(b - a)) for _, a, b, _, w in faces if w == 1)
    # The longest ones, first those at the edge of the building, give the moves to try.
    first = np.argsort(-shared * weight[face])[:100]
    i, j = (first[values] for values in np.tril_indices(len(first), -1))
    turn = normal[i, 0] * normal[j, 1] - normal[i, 1] * normal[j, 0]
    i, j, turn = (values[np.abs(turn) > 0.5] for values in (i, j, turn))

    # Only walls opposite each other tell a wrong thickness from a drawing that is out of place.
    guessed = normal[rows[:, 5] == 1]
    opposite = len(guessed) > 0 and (guessed @ guessed.T).min() < -0.9

    best, answer = -np.inf, None
    for thicker in np.arange(-5, 9) * 0.02 if opposite else [0.0]:
        go = rows[:, 3] + thicker * rows[:, 5]
        x = (go[i] * normal[j, 1] - go[j] * normal[i, 1]) / turn
        y = (normal[i, 0] * go[j] - normal[j, 0] * go[i]) / turn
        moves = np.vstack([[0.0, 0.0], np.column_stack([x, y])])
        moves = moves[np.hypot(*moves.T) < MOVE]
        near = np.abs(moves @ normal.T - go) < CLOSE / 2
        reach = np.zeros((len(moves), len(faces)))
        for f in np.unique(face):
            reach[:, f] = (near[:, face == f] * shared[face == f]).max(axis=1)
        # Where several fit, a short move and the thickness that was entered are the more likely ones.
        value = reach @ weight / total - 0.1 * np.hypot(*moves.T) - 0.2 * abs(thicker)
        # Whoever placed the drawing in Revit was probably right, so there must be a good reason to move it.
        value[np.hypot(*moves.T) > CLOSE] -= REASON
        k = int(value.argmax())
        if value[k] > best and reach[k, edge].sum() / total >= FITS and (reach[k] > 0).sum() >= 3:
            best, answer = value[k], (moves[k], float(thicker), near[k], go)
    if answer is None:
        return None
    move, thicker, near, go = answer
    # One short wall alone can lie on the wrong line.
    main = normal[near][np.argmax(shared[near] * weight[face[near]])]
    for way in (main, np.array([-main[1], main[0]])):
        shown = near & (np.abs(normal @ way) > 0.7) & edge[face]
        if np.hypot(*move) > CLOSE and len(set(face[shown])) < 2 and shared[shown].sum() < LONE:
            return None
    # Leave out what these faces do not tell, such as the thickness if no two are opposite each other.
    pull = np.sqrt(shared * weight[face])[near]
    left = (go - normal @ move)[near]
    step = np.linalg.lstsq(np.column_stack([normal[near], -rows[near, 5]]) * pull[:, None], left * pull, rcond=0.2)[0]
    return move + step[:2], thicker + float(step[2])


def _as_drawn(roof):
    """A roof in the form of result.json."""
    slope = roof.plane.slope
    flat = slope <= 0.026
    return {
        "outline": np.column_stack([roof.outline, roof.plane.z(roof.outline)]).tolist(),
        "slope": 0.0 if flat else slope,
        "downhill": None if flat else [-roof.plane.a / slope, -roof.plane.b / slope],
        "scanned_face": roof.scanned_face,
        "thickness": roof.thickness,
    }


def _as_roof(roof):
    corners = np.array(roof["outline"])
    a, b = -roof["slope"] * np.array(roof["downhill"] or (0.0, 0.0))
    c = float(np.mean(corners[:, 2] - corners[:, :2] @ [a, b]))
    plane = Plane(float(a), float(b), c, np.zeros((0, 3)))
    return Roof(plane, corners[:, :2], roof["scanned_face"], roof["thickness"], roof["seen"], roof["eaves"])


def _hipped(outline, scanned, olds, spots, points, axis):
    """The roof over a surveyed gutter without ridges drawn inside it."""
    c, s = np.cos(axis), np.sin(axis)
    turn = np.array([[c, s], [-s, c]])
    planes = []
    for plane in scanned:
        a, b = turn @ [plane.a, plane.b]
        xy = plane.points[:, :2] @ turn.T
        planes.append(Plane(float(a), float(b), plane.c, np.column_stack([xy, plane.points[:, 2]])))
    outline = outline @ turn.T
    planes = _evidence(planes, outline)
    pitch, eaves = None, None
    if not planes:
        if not any(o.slope > 0.05 and o.face == "top" and o.covers(xy) for xy in spots[0][::50] for o in olds):
            return []  # as far as anyone can tell, a flat roof
        pitch, eaves = _usual(olds, spots)
    found = [f for f in (frame(outline, planes, pitch, eaves, gables) for gables in (False, True)) if f]
    if not found:
        return []
    faces, _, eaves, _ = max(found, key=lambda f: f[3])
    if _open_to_the_sky(faces, points, points[:, :2] @ turn.T):
        return []
    made = []
    for plane, loop, seen in faces:
        a, b = turn.T @ [plane.a, plane.b]
        made.append(Roof(Plane(float(a), float(b), plane.c, plane.points), loop @ turn, "top", None, seen, eaves))
    return made


def _agreeing(roofs, scanned, here):
    """How many scanned points above an area lie on one of the roofs."""
    if not scanned:
        return 0
    spots = np.vstack([plane.points for plane in scanned])
    cells = np.unique(np.floor(here / 0.1 + 0.01).astype(int), axis=0)
    own = np.floor(spots[:, :2] / 0.1 + 0.01).astype(int)
    low = cells.min(axis=0)
    size = cells.max(axis=0) - low + 1
    raster = np.zeros(size, bool)
    raster[tuple((cells - low).T)] = True
    ok = ((own >= low) & (own < low + size)).all(axis=1)
    ok[ok] = raster[tuple((own[ok] - low).T)]
    spots = spots[ok]
    good = np.zeros(len(spots), bool)
    for roof in roofs:
        good |= inside(roof.outline, spots[:, :2]) & (np.abs(roof.plane.z(spots[:, :2]) - spots[:, 2]) < AGREE)
    return int(good.sum())

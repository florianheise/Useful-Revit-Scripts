"""Finds level surfaces in the scan and links those that lie one step above each other."""

from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

LOWEST_RISE, HIGHEST_RISE = 0.10, 0.23
SMALLEST_TREAD = 0.04  # m2
WIDEST_TREAD = 0.75  # deeper surfaces are landings or floors. Winders are deep at one end.
REACH = 0.32  # between the visible parts of two treads in plan. Seen from above, the back is hidden.
NEIGHBOURS = 8
CHUNK = 200000


@dataclass
class Surface:
    z: float
    area: float
    depth: float  # across its longest direction
    length: float
    points: np.ndarray = field(repr=False)

    @property
    def is_tread(self):
        return self.depth < WIDEST_TREAD


def level_points(points, spacing):
    """Which points lie on a level surface, by the plane through their neighbours."""
    tree = cKDTree(points)
    flat = np.zeros(len(points), bool)
    for start in range(0, len(points), CHUNK):
        part = points[start : start + CHUNK]
        reach, near = tree.query(part, NEIGHBOURS, workers=-1)
        around = points[np.minimum(near, len(points) - 1)]
        offset = around - around.mean(axis=1, keepdims=True)
        values, vectors = np.linalg.eigh(np.einsum("nki,nkj->nij", offset, offset) / NEIGHBOURS)
        upright = np.abs(vectors[:, 2, 0]) > 0.94
        flat[start : start + CHUNK] = (
            upright & (values[:, 0] < 0.12 * values[:, 1]) & (reach[:, -1] < 5 * spacing)
        )
    return flat


def level_surfaces(points, spacing):
    """Connected level surfaces, whether a tread, a landing, a floor or a table."""
    flat = points[level_points(points, spacing)]
    if not len(flat):
        return []
    cell = np.array([1.5 * spacing, 1.5 * spacing, 0.02])
    index = np.floor((flat - flat.min(axis=0)) / cell).astype(np.int64) + 1
    dims = index.max(axis=0) + 2
    keys = (index[:, 0] * dims[1] + index[:, 1]) * dims[2] + index[:, 2]
    cells, member = np.unique(keys, return_inverse=True)
    pairs = []
    for dx in (0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                shift = (dx * dims[1] + dy) * dims[2] + dz
                if shift <= 0:
                    continue
                place = np.minimum(np.searchsorted(cells, cells + shift), len(cells) - 1)
                met = np.flatnonzero(cells[place] == cells + shift)
                pairs.append(np.column_stack([met, place[met]]))
    pairs = np.vstack(pairs)
    graph = coo_matrix((np.ones(len(pairs), bool), tuple(pairs.T)), (len(cells), len(cells)))
    count, group = connected_components(graph, directed=False)
    group = group[member]
    order = np.argsort(group, kind="stable")
    found = []
    for part in np.split(order, np.flatnonzero(np.diff(group[order])) + 1):
        if len(part) * spacing**2 >= SMALLEST_TREAD / 2:
            surface = make_surface(flat[part], spacing)
            if surface.area >= SMALLEST_TREAD:
                found.append(surface)
    return found


def make_surface(points, spacing):
    cells = np.unique(np.floor(points[:, :2] / (1.5 * spacing)).astype(int), axis=0)
    area = len(cells) * (1.5 * spacing) ** 2
    depth, length = narrowest_box(cells * 1.5 * spacing)
    return Surface(float(np.median(points[:, 2])), area, depth + spacing, length + spacing, points)


def narrowest_box(xy):
    """Sides of the narrowest rectangle round the points, the short one first."""
    if len(xy) > 4000:
        xy = xy[:: len(xy) // 4000]
    angles = np.radians(np.arange(0, 180, 3))
    across = xy @ np.stack([np.cos(angles), np.sin(angles)])
    sizes = np.ptp(across, axis=0)
    k = int(sizes.argmin())
    return float(sizes[k]), float(sizes[(k + 30) % 60])


def _contact(low, high, reach):
    """Points of the higher surface that are next to the lower one in plan, and how much overlaps."""
    small, large = (low, high) if len(low.points) < len(high.points) else (high, low)
    box = small.points[:, :2].min(axis=0) - reach, small.points[:, :2].max(axis=0) + reach
    other = large.points[((large.points[:, :2] > box[0]) & (large.points[:, :2] < box[1])).all(axis=1)]
    if not len(other):
        return None, 0.0
    ends = {id(small): small.points, id(large): other}
    lower, upper = ends[id(low)], ends[id(high)]
    away = cKDTree(lower[:, :2]).query(upper[:, :2], distance_upper_bound=reach)[0]
    beside = upper[np.isfinite(away)]
    gap = cKDTree(other[:, :2]).query(small.points[:, :2])[0]
    return beside, float((gap < 0.04).mean())


def link_steps(surfaces, spacing):
    """{(lower, higher): length of the edge they share}, for surfaces one step apart."""
    treads = [k for k, s in enumerate(surfaces) if s.is_tread]
    heights = np.array([s.z for s in surfaces])
    lows = np.array([s.points[:, :2].min(axis=0) for s in surfaces])
    highs = np.array([s.points[:, :2].max(axis=0) for s in surfaces])
    reach = REACH
    links = {}
    for k in treads:
        step = np.abs(heights - heights[k])
        near = (step >= LOWEST_RISE) & (step <= HIGHEST_RISE)
        near &= ((lows - reach < highs[k]) & (highs + reach > lows[k])).all(axis=1)
        for other in np.flatnonzero(near):
            pair = (k, int(other)) if heights[k] < heights[other] else (int(other), k)
            if pair in links:
                continue
            beside, overlap = _contact(surfaces[pair[0]], surfaces[pair[1]], reach)
            # Shelves lie above each other. Treads overlap by no more than their nosing.
            if beside is None or len(beside) < 4 or overlap > 0.45:
                continue
            shared = narrowest_box(beside[:, :2])[1]
            if shared > 0.3:
                links[pair] = shared
    return links


def _join_pieces(surfaces, links, spacing):
    """Puts treads together that something on them, or a shadow, has cut in pieces."""
    treads = [k for k, s in enumerate(surfaces) if s.is_tread]
    beside = {k: set() for k in treads}
    for a, b in links:
        for one, other in ((a, b), (b, a)):
            if one in beside and surfaces[other].is_tread:
                beside[one].add(other)
    parent = list(range(len(surfaces)))

    def root(k):
        while parent[k] != k:
            k = parent[k]
        return k

    joined = False
    for i, a in enumerate(treads):
        for b in treads[i + 1 :]:
            if abs(surfaces[a].z - surfaces[b].z) < 0.015 and beside[a] & beside[b]:
                together = np.vstack([surfaces[a].points, surfaces[b].points])
                if narrowest_box(together[:, :2])[0] < 0.45 and root(a) != root(b):
                    parent[root(b)] = root(a)
                    joined = True
    if not joined:
        return surfaces, links
    groups = {}
    for k in range(len(surfaces)):
        groups.setdefault(root(k), []).append(k)
    surfaces = [
        surfaces[g[0]] if len(g) == 1 else make_surface(np.vstack([surfaces[k].points for k in g]), spacing)
        for g in groups.values()
    ]
    return surfaces, link_steps(surfaces, spacing)


def _paths(surfaces, links):
    """Lists of surfaces, from the bottom up. Each tread is in one of them."""
    up, down = {}, {}
    for (a, b), shared in sorted(links.items(), key=lambda item: -item[1]):
        # A floor or landing can carry several flights, a tread only one.
        if (surfaces[a].is_tread and a in up) or (surfaces[b].is_tread and b in down):
            continue
        if surfaces[a].is_tread:
            up[a] = b
        if surfaces[b].is_tread:
            down[b] = a
    paths = []
    for k, surface in enumerate(surfaces):
        if not surface.is_tread or (k in down and surfaces[down[k]].is_tread):
            continue
        path = ([down[k]] if k in down else []) + [k]
        while path[-1] in up and surfaces[path[-1]].is_tread:
            path.append(up[path[-1]])
        paths.append(path)
    return paths


def find_chains(points, spacing):
    """(surfaces, chains). A chain is a list of surface numbers, each one step above the last.

    Its first and last can be a floor or landing. Chains can still be broken where a tread was not seen.
    """
    surfaces = level_surfaces(points, spacing)
    links = link_steps(surfaces, spacing)
    surfaces, links = _join_pieces(surfaces, links, spacing)
    chains = [path for path in _paths(surfaces, links) if len(path) >= 3]
    return surfaces, sorted(chains, key=lambda path: -len(path))

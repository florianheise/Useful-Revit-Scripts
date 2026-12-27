"""Faces of the model seen square on in the scan: their colours, and patterns such as bricks and tiles.

Rasters are indexed [u, v] in cells. See finishes_plan.py of the add-on for what a surface is.
"""

import numpy as np
from scipy import ndimage

from .colour import apart, to_lab, to_rgb
from .geometry import inside
from .relief import Relief

CELL = 0.04  # metres, of the raster for colours
THICK = 0.015  # points this far off the scanned face still belong to it
SAME = 9.0  # colours this far apart are one finish under other light
WINDOW = 1.5  # metres, side of the part that is read finely
LONGEST = 0.65  # metres between two lines of a pattern
LEAST, LEAST_OF_FEW = 0.4, 0.6  # how well a pattern has to match itself one step on, and one with under four steps
FOREIGN = 6.0  # what differs this much from the rest, such as a picture on the wall, is not the finish


def local(surface, points):
    """Points in model metres as (u, v, height in front of the face)."""
    d = points - np.array(surface["origin"])
    u, v, n = np.array(surface["axes"])
    bend = surface["bend"]
    if not bend:
        return np.stack([d @ u, d @ v, d @ n], axis=1)
    p, o = points[:, :2] - bend["centre"], np.subtract(surface["origin"][:2], bend["centre"])
    angle = np.arctan2(o[0] * p[:, 1] - o[1] * p[:, 0], p @ o)
    away = np.hypot(*p.T) - bend["radius"]
    return np.stack([bend["out"] * angle * bend["radius"], d[:, 2], bend["out"] * away], axis=1)


def _height_of(h):
    """Where most points lie, in front of the face."""
    counts, edges = np.histogram(h, np.arange(-0.06, 0.0601, 0.003))
    k = int(np.argmax(ndimage.uniform_filter1d(counts.astype(float), 3)))
    return (edges[k] + edges[k + 1]) / 2


def _sums(mask):
    return np.pad(mask.astype(float), ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)


def _cleanest(sums, a, b):
    """(share, i, j) of the a x b cells that hold the least of a mask, given its running sums."""
    held = sums[a:, b:] - sums[:-a, b:] - sums[a:, :-b] + sums[:-a, :-b]
    i, j = np.unravel_index(np.argmin(held), held.shape)
    return held[i, j] / (a * b), i, j


class Look:
    """The colours of a surface. seen is the share of it that was scanned."""

    def __init__(self, surface, p, rgb):
        low, high = np.array(surface["low"]), np.array(surface["high"])
        self.low, self.cell = low, CELL
        self.shape = shape = tuple(np.maximum(1, np.ceil((high - low) / CELL).astype(int)))
        middles = np.stack(np.meshgrid(*[(np.arange(s) + 0.5) * CELL for s in shape], indexing="ij"), axis=-1) + low
        self.face = np.zeros(shape, bool)
        for loop in surface["loops"]:
            self.face ^= inside(np.array(loop), middles.reshape(-1, 2)).reshape(shape)
        self.height = _height_of(p[:, 2]) if len(p) else 0.0
        on = np.abs(p[:, 2] - self.height) < THICK
        k = np.floor((p[on, :2] - low) / CELL).astype(int)
        fits = ((k >= 0) & (k < shape)).all(axis=1)
        flat = k[fits, 0] * shape[1] + k[fits, 1]
        total = shape[0] * shape[1]
        n = np.bincount(flat, minlength=total).reshape(shape)
        self.scanned = (n > 0) & self.face
        self.rgb = np.stack(
            [np.bincount(flat, rgb[on][fits, c].astype(float), total).reshape(shape) / np.maximum(n, 1) for c in range(3)],
            axis=-1,
        )
        self.seen = float(self.scanned.sum() / max(1, self.face.sum()))
        self.colours = []  # [(colour in Lab, share of what was scanned)], the largest first
        self.main = np.zeros(shape, bool)
        if self.scanned.any():
            self._split()

    def _split(self):
        lab = to_lab(self.rgb[self.scanned])
        left = np.ones(len(lab), bool)
        first = None
        while left.sum() > 0.12 * len(lab) and len(self.colours) < 4:
            rest = lab[left]
            bins = np.round(rest / [8, 4, 4]).astype(int)
            kinds, counts = np.unique(bins, axis=0, return_counts=True)
            middle = kinds[np.argmax(counts)] * [8.0, 4.0, 4.0]
            for _ in range(8):
                near = apart(rest, middle) < SAME
                if not near.any():
                    break
                middle = np.median(rest[near], axis=0)
            near = left & (apart(lab, middle) < SAME)
            if not near.any():
                break
            self.colours.append((middle, float(near.mean())))
            if first is None or near.sum() > first.sum():
                first = near
            left &= ~near
        self.colours.sort(key=lambda c: -c[1])
        self.main[self.scanned] = first

    def window(self):
        """(low, high) of the square that shows most of the main colour, or None."""
        size = [max(1, min(s, int(WINDOW / CELL))) for s in self.shape]
        share, i, j = _cleanest(_sums(~self.main), *size)
        if share > 0.65:
            return None
        low = self.low + np.array([i, j]) * CELL
        return low.tolist(), (low + np.array(size) * CELL).tolist()

    def picture(self, largest=260):
        """The surface as it was scanned, as rows from the top. What is no face is white, and what was not seen grey."""
        step = max(1, int(np.ceil(max(self.shape) / largest)))
        image = np.where(self.scanned[..., None], self.rgb, 222)
        image = np.where(self.face[..., None], image, 255)[::step, ::step]
        return image.transpose(1, 0, 2)[::-1].astype(np.uint8)


# Patterns


def _matching(a, valid):
    """How well a raster matches itself, for every shift up to half its size: [shift + half] from -1 to 1."""
    shape = [2 * s for s in a.shape]
    a = np.where(valid, a - a[valid].mean(), 0.0)
    f, m, s = (np.fft.rfft2(x, shape) for x in (a, valid.astype(float), a * a))
    both = np.fft.irfft2(np.conj(f) * f, shape)
    count = np.fft.irfft2(np.conj(m) * m, shape)
    left, right = np.fft.irfft2(np.conj(s) * m, shape), np.fft.irfft2(np.conj(m) * s, shape)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = both / np.sqrt(np.maximum(left * right, 1e-12))
    r[count < 0.15 * valid.sum()] = 0
    return np.fft.fftshift(r)


def _lines(a, valid, axis, cell):
    """The _period across a raster, if its lines run through both halves of it. A shelf or a shadow does not."""
    found = _period(*_profile(a, valid, axis), cell)
    if not found:
        return None
    middle = a.shape[axis] // 2
    halves = []
    for part in (slice(None, middle), slice(middle, None)):
        where = tuple(part if k == axis else slice(None) for k in (0, 1))
        p, _ = _profile(a[where], valid[where], axis)
        halves.append(p - ndimage.gaussian_filter1d(np.where(np.isfinite(p), p, 0), 0.1 / cell, mode="nearest"))
    both = np.isfinite(halves[0]) & np.isfinite(halves[1])
    if both.mean() < 0.5 or np.corrcoef(halves[0][both], halves[1][both])[0, 1] < 0.4:
        return None
    return found


def _profile(a, valid, axis):
    """Mean of a raster across one axis, and how far noise alone would move it."""
    n = np.maximum(valid.sum(axis=axis), 1)
    mean = np.where(valid, a, 0).sum(axis=axis) / n
    spread = a[valid].std() / np.sqrt(np.median(n))
    return np.where(valid.sum(axis=axis) > 0.2 * a.shape[axis], mean, np.nan), spread


def _period(profile, spread, cell):
    """(metres between lines, strength from 0 to 1) of the lines across a profile, or None."""
    known = np.isfinite(profile)
    n = len(profile)
    if known.mean() < 0.8 or n * cell < 0.25:
        return None
    raw = np.interp(np.arange(n), np.flatnonzero(known), profile[known])
    bent = raw - ndimage.gaussian_filter1d(raw, 0.15 / cell, mode="nearest")
    # Boards and tiles can each have a shade of their own, so look at thin lines alone too.
    wide = max(5, int(0.03 / cell) | 1)
    lines = ndimage.gaussian_filter1d(2 * raw - ndimage.grey_closing(raw, wide) - ndimage.grey_opening(raw, wide), 1.0)
    # Ends bend up or down with the light, and would look like lines.
    whole = _repeat(np.clip(bent, *np.percentile(bent, [1, 99])), spread, cell)
    thin = _repeat(lines, spread, cell)
    if not whole or not thin:
        return whole or thin
    # A few boards can happen to repeat their shades. The joints between them then tell the real step.
    many = whole[0] / thin[0]
    if round(many) >= 2 and abs(many - round(many)) < 0.1:
        return thin
    return max(whole, thin, key=lambda f: f[1])


def _likeness(p, k):
    """How well a profile matches itself k cells further on."""
    a, b = p[: len(p) - k], p[k:]
    a, b = a - a.mean(), b - b.mean()
    return (a @ b) / max(1e-12, np.sqrt((a @ a) * (b @ b)))


def _repeat(p, spread, cell):
    n = len(p)
    if p.std() < 2.0 * spread:
        return None
    most = min(int(LONGEST / cell), int(n / 2.1))
    r = np.array([_likeness(p, k) for k in range(most + 2)])
    peaks = [k for k in range(max(2, int(0.045 / cell)), most + 1) if r[k] >= r[k - 1] and r[k] >= r[k + 1] and r[k] > (LEAST if 4 * k <= n else LEAST_OF_FEW)]
    if not peaks:
        return None
    best = max(r[k] for k in peaks)
    k = next(k for k in peaks if r[k] > 0.8 * best)
    # Measure over as many lines as there are.
    lag = float(k)
    for many in range(1, 12):
        reach = max(1, int(0.25 * k / many + 1))
        low, high = max(1, int(lag * many) - reach), int(lag * many) + reach + 2
        if high >= n - n // 3:
            break
        near = [_likeness(p, j) for j in range(low, high)]
        j = int(np.argmax(near))
        if near[j] < 0.2:
            break
        shift = 0.0
        if 0 < j < len(near) - 1:
            bend = near[j - 1] - 2 * near[j] + near[j + 1]
            shift = 0.5 * (near[j - 1] - near[j + 1]) / bend if bend else 0.0
        lag = (low + j + shift) / many
    return float(lag * cell), float(best)


def _stagger(a, valid, rows, cell):
    """Length of the bricks if each row is half a brick off the one below, or None."""
    up = int(round(rows / cell))
    profile = np.where(valid, a, 0).sum(axis=0, keepdims=True) / np.maximum(valid.sum(axis=0, keepdims=True), 1)
    r = _matching(a - profile, valid)
    zero = [s // 2 for s in r.shape]
    below = r[zero[0] :, zero[1] + up - 1 : zero[1] + up + 2].mean(axis=1)
    same = r[zero[0] :, zero[1] + 2 * up - 1 : zero[1] + 2 * up + 2].mean(axis=1)
    low, high = int(0.09 / cell), min(int(0.33 / cell), len(below) // 3)
    if high <= low + 2:
        return None
    k = low + int(np.argmax(below[low:high]))
    noise = np.std(below[low:high])
    if k in (low, high - 1) or below[k] < 0.05 or below[k] < below[0] + 0.05 or noise == 0:
        return None
    twice = same[2 * k - 2 : 2 * k + 3]
    if not len(twice) or max(twice.max(), below[3 * k - 2 : 3 * k + 3].max(initial=0)) < 0.04:
        return None
    # The middle of the peak one whole brick on, between the cells.
    j = 2 * k - 2 + int(np.argmax(twice)) if len(twice) else 2 * k
    around = np.maximum(same[max(0, j - 2) : j + 3], 0)
    return float((around @ np.arange(max(0, j - 2), max(0, j - 2) + len(around))) / max(1e-9, around.sum()) * cell) if around.sum() else 2 * k * cell


def find_pattern(relief, valid):
    """{"rows", "columns", "stagger", "strength"} in metres from the colours and the relief of a surface, or None."""
    best = None
    fields = [relief.off] + ([relief.brighter] if relief.contrast is not None else [])
    for field in fields:
        a = np.nan_to_num(field)
        limit = 4 * 1.4826 * np.median(np.abs(a[valid] - np.median(a[valid]))) + 1e-9
        a = np.clip(a, -limit, limit)
        rows = _lines(a, valid, 0, relief.cell)
        columns = _lines(a, valid, 1, relief.cell)
        found = {"rows": None, "columns": None, "stagger": False, "strength": 0.0}
        if rows:
            found.update(rows=rows[0], strength=rows[1])
            length = _stagger(a, valid, rows[0], relief.cell) if 0.05 <= rows[0] <= 0.42 else None
            if length and length > 1.3 * rows[0]:
                found.update(columns=length, stagger=True, strength=max(rows[1], 0.6))
        if columns and not found["stagger"]:
            found.update(columns=columns[0], strength=max(found["strength"], columns[1]))
        if (rows or columns) and (best is None or (found["stagger"], found["strength"]) > (best["stagger"], best["strength"])):
            best = found
    return best


class Detail:
    """A window of a surface read finely: its pattern, how lively it is, and a picture to repeat."""

    def __init__(self, p, rgb, height, low, high):
        self.pattern, self.life, self.image = None, 0.0, None
        size = high[0] - low[0], high[1] - low[1]
        relief = Relief(p[:, 0] - low[0], p[:, 1] - low[1], p[:, 2] - height, rgb, size, (-THICK, THICK))
        if relief.count < 2000 or not np.isfinite(relief.spacing) or relief.dense.mean() < 0.3:
            return
        self.cell = cell = relief.cell
        colour = np.stack(relief.colours, axis=-1)
        gaps = ~relief.seen
        if gaps.any():
            colour = colour[tuple(ndimage.distance_transform_edt(gaps, return_distances=False, return_indices=True))]
        broad = to_lab(ndimage.gaussian_filter(colour, (0.04 / cell, 0.04 / cell, 0), mode="nearest"))
        foreign = apart(broad, np.median(broad[relief.dense], axis=0)) > FOREIGN
        self.bad = ndimage.binary_dilation(foreign, iterations=max(1, int(0.02 / cell))) | ~relief.valid
        good = ~self.bad
        if good.mean() < 0.3:
            return
        self.pattern = find_pattern(relief, good)
        # Life is what is left of the colours when single points are evened out and light and shadow taken away.
        lab = to_lab(ndimage.gaussian_filter(colour, (1.2, 1.2, 0)))
        lab = lab - ndimage.gaussian_filter(lab, (0.12 / cell, 0.12 / cell, 0))
        self.life = float(np.sqrt((lab[good & relief.dense] ** 2).sum(axis=1).mean()))
        self.image = colour

    def _piece(self, steps):
        """(corner, cells, metres, overlap) of the largest clean part that can be repeated, or None."""
        cell, shape = self.cell, self.image.shape[:2]
        choices = []
        for n, step in zip(shape, steps):
            if step:
                metres = [k * step for k in range(1, int(0.95 * n * cell / step) + 1)]
            else:
                metres = [share * n * cell for share in (0.85, 0.65, 0.45)]
            choices.append([(m, int(round(m / cell)), max(2, int((0.02 if step else 0.15 * m) / cell))) for m in metres])
        sums = _sums(self.bad)
        for most in (0.04, 0.3):  # mending much of it shows, so rather take a smaller piece
            best = None
            for a in choices[0]:
                for b in choices[1]:
                    wide, high = a[1] + a[2], b[1] + b[2]
                    if wide > shape[0] or high > shape[1] or best and a[0] * b[0] <= best[0]:
                        continue
                    share, i, j = _cleanest(sums, wide, high)
                    if share < most:
                        best = a[0] * b[0], (i, j), (a[1], b[1]), (a[0], b[0]), (a[2], b[2])
            if best:
                return best[1:]
        return None

    def _mended(self, image, steps):
        """The picture with what does not belong to the finish covered from other places in it."""
        bad, shape = self.bad.copy(), image.shape[:2]
        rng = np.random.default_rng(1)
        image = image.copy()
        for _ in range(40):
            if not bad.any():
                break
            shift = []
            for n, step in zip(shape, steps):
                far = rng.integers(-n // 2, n // 2 + 1)
                shift.append(int(round(round(far * self.cell / step) * step / self.cell)) if step else int(far))
            i, j = np.nonzero(bad)
            x, y = i + shift[0], j + shift[1]
            fits = (x >= 0) & (x < shape[0]) & (y >= 0) & (y < shape[1])
            i, j, x, y = i[fits], j[fits], x[fits], y[fits]
            fits = ~self.bad[x, y]
            image[i[fits], j[fits]] = image[x[fits], y[fits]]
            bad[i[fits], j[fits]] = False
        return image

    def texture(self, target):
        """(picture as rows from the top, (width, height) in metres) that repeats without seams, or None.

        target is the colour that it gets on the whole.
        """
        pattern = self.pattern or {"rows": None, "columns": None, "stagger": False}
        steps = pattern["columns"], pattern["rows"] and pattern["rows"] * (2 if pattern["stagger"] else 1)
        piece = self._piece(steps)
        if piece is None:
            return None
        corner, cells, metres, overlaps = piece
        # Light and shadow would show as stripes when the picture is repeated.
        reach = (0.25 if self.pattern else 0.12) / self.cell
        good = ~self.bad[..., None]
        weight = ndimage.gaussian_filter(good.astype(float), (reach, reach, 0), mode="nearest")
        broad = ndimage.gaussian_filter(self.image * good, (reach, reach, 0), mode="nearest") / np.maximum(weight, 1e-3)
        image = np.clip(self.image / np.maximum(broad, 1) * np.asarray(target), 0, 255)
        image = self._mended(image, steps)
        for axis, (start, keep, over) in enumerate(zip(corner, cells, overlaps)):
            image = np.moveaxis(image, axis, 0)[start:]
            fade = np.linspace(0, 1, over + 2)[1:-1].reshape(-1, 1, 1)
            out = image[:keep].copy()
            # The start fades in from what follows the end, so that the end runs on into it.
            out[:over] = fade * image[:over] + (1 - fade) * image[keep : keep + over]
            image = np.moveaxis(out, 0, axis)
        return image.transpose(1, 0, 2)[::-1].astype(np.uint8), metres


def main_rgb(look):
    return np.clip(to_rgb(look.colours[0][0]), 0, 255)

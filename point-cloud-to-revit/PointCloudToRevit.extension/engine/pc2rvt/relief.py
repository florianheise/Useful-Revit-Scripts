"""Pictures of a flat surface seen square on: how far things stand off it, and their colour.

Rasters are indexed [u, v] in cells. Things a few millimetres deep show up because many points are
averaged, and because slow bends of the surface are taken away.
"""

import numpy as np
from scipy import ndimage

FINEST, COARSEST = 0.004, 0.012  # metres, sizes of a cell
BLOCK = 0.04  # the surface behind is worked out from the medians of blocks of this size,
WINDOW = 9  # and the median of this many of them each way, which has to be twice as wide as what is looked for


class Relief:
    """A surface as rasters. off is the height off the surface, NaN where nothing was scanned."""

    def __init__(self, u, v, height, rgb, size, reach, finest=FINEST, block=BLOCK):
        """height counts from about the surface, and points further than reach = (low, high) are left out."""
        near = (height > reach[0]) & (height < reach[1])
        u, v, height = u[near], v[near], height[near]
        rgb = None if rgb is None else rgb[near]
        self.count = len(u)
        self.spacing = _spacing(u, v)
        self.cell = c = float(np.clip(1.5 * self.spacing, finest, COARSEST))
        self.shape = shape = tuple(int(np.ceil(s / c)) + 1 for s in size)
        flat = np.clip((u / c).astype(int), 0, shape[0] - 1) * shape[1] + np.clip((v / c).astype(int), 0, shape[1] - 1)
        total = shape[0] * shape[1]
        n = np.bincount(flat, minlength=total).reshape(shape).astype(np.float32)

        def mean(values):
            return np.bincount(flat, values, total).reshape(shape).astype(np.float32) / np.maximum(n, 1)

        self.seen = n > 0
        weight = ndimage.gaussian_filter(self.seen.astype(np.float32), 1.0)
        # Scan lines far apart leave gaps that look like things.
        self.dense = ndimage.uniform_filter(self.seen.astype(np.float32), 3) > 0.5
        self.valid = weight > 0.2

        def smooth(raster):
            return ndimage.gaussian_filter((raster * self.seen).astype(np.float32), 1.0) / np.maximum(weight, 1e-6)

        flatness = mean(height)
        self.off = smooth(flatness - _behind(flatness, self.seen, c, block))
        self.noise = _spread(self.off[self.valid])
        self.colours = [] if rgb is None else [mean(rgb[:, k].astype(float)) for k in range(3)]
        self.contrast = None
        if rgb is not None:
            differences = [smooth(raster - _behind(raster, self.seen, c, block)) for raster in self.colours]
            self.contrast = np.max(np.abs(differences), axis=0)
            self.brighter = np.mean(differences, axis=0)
            self.stain = _spread(self.contrast[self.valid])
        self.off[~self.valid] = np.nan


def _spacing(u, v):
    """Typical distance between points, from how many fall in the squares that hold any."""
    if len(u) < 100:
        return np.inf
    keys = (u / 0.05).astype(np.int64) * 1000003 + (v / 0.05).astype(np.int64)
    counts = np.unique(keys, return_counts=True)[1]
    return 0.05 / np.sqrt(np.median(counts))


def _spread(values):
    if not len(values):
        return np.inf
    return float(1.4826 * np.median(np.abs(values - np.median(values))))


def _behind(raster, seen, cell, block):
    """The raster without anything small on it, from a running median."""
    step = max(1, int(round(block / cell)))
    shape = [-(-s // step) for s in raster.shape]
    padded = np.full([s * step for s in shape], np.nan)
    padded[: raster.shape[0], : raster.shape[1]] = np.where(seen, raster, np.nan)
    blocks = padded.reshape(shape[0], step, shape[1], step).transpose(0, 2, 1, 3).reshape(*shape, -1)
    known = np.isfinite(blocks).any(axis=2)
    if not known.any():
        return np.zeros(raster.shape)
    coarse = np.zeros(shape)
    coarse[known] = np.nanmedian(blocks[known], axis=1)
    if not known.all():
        coarse = coarse[tuple(ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True))]
    coarse = ndimage.gaussian_filter(ndimage.median_filter(coarse, WINDOW, mode="nearest"), 1.0, mode="nearest")
    at = np.meshgrid(*[(np.arange(s) + 0.5) / step - 0.5 for s in raster.shape], indexing="ij")
    return ndimage.map_coordinates(coarse, at, order=1, mode="nearest", output=np.float32)


def square(size):
    return np.ones((size, size), bool)


def pieces(mask, cell, open_by=0.012, close_by=0.024):
    """(slices, mask of one piece) of the connected parts, cleaned of specks and holes."""

    def cells(metres):
        return max(3, int(round(metres / cell)) | 1)

    mask = ndimage.binary_opening(mask, square(cells(open_by)))
    margin = cells(close_by)
    padded = ndimage.binary_closing(np.pad(mask, margin), square(margin))[margin:-margin, margin:-margin]
    labels, _ = ndimage.label(ndimage.binary_fill_holes(padded | mask))
    for number, where in enumerate(ndimage.find_objects(labels), 1):
        yield where, labels[where] == number

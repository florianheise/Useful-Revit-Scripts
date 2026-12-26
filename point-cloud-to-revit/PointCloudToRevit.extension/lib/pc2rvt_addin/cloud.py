"""Reads points out of a Revit point cloud and into a job folder."""
from __future__ import division

import os

from Autodesk.Revit import DB
from Autodesk.Revit.DB.PointClouds import PointCloudFilterFactory
from System import Array, Buffer, Byte, Single
from System.Collections.Generic import List
from System.IO import File

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import fraction_inside
from pc2rvt_addin.tiles import make_tiles, read_tile

# Revit 2027 rejects 1,000,000 although its documentation allows it, so stay well below.
LIMIT = 500000
TILE = 5.0 / FEET
SMALLEST_TILE = 0.25 / FEET


def region_of(view, cloud):
    """(low, high, transform, is_section_box) of the volume to read, in feet."""
    if isinstance(view, DB.View3D) and view.IsSectionBoxActive:
        box, cropped = view.GetSectionBox(), True
    else:
        box, cropped = cloud.get_BoundingBox(None), False
    low, high = box.Min, box.Max
    return (low.X, low.Y, low.Z), (high.X, high.Y, high.Z), box.Transform, cropped


def height_range(low, high, frame):
    """Lowest and highest point of the region, in feet."""
    heights = [
        frame.OfPoint(DB.XYZ(x, y, z)).Z
        for x in (low[0], high[0])
        for y in (low[1], high[1])
        for z in (low[2], high[2])
    ]
    return min(heights), max(heights)


def _filter(low, high, frame):
    """Box filter in model coordinates. Plane normals point into the box."""
    planes = List[DB.Plane]()
    for axis, basis in enumerate((frame.BasisX, frame.BasisY, frame.BasisZ)):
        for corner, normal in ((low, basis), (high, basis.Negate())):
            planes.Add(DB.Plane.CreateByNormalAndOrigin(normal, frame.OfPoint(DB.XYZ(*corner))))
    return PointCloudFilterFactory.CreateMultiPlaneFilter(planes)


def _sample(points, count):
    out = []
    for point in points:
        out.append(DB.XYZ(point.X, point.Y, point.Z))
        if len(out) >= count:
            break
    return out


def _cloud_transform(cloud, points, low, high, frame):
    """Transform from raw point coordinates to model coordinates.

    Points come back in the cloud's own coordinates. That is confirmed on real
    points here, because a wrong guess would put every wall in the wrong place.
    """
    sample = _sample(points, 500)
    back = frame.Inverse
    for transform in (cloud.GetTotalTransform(), DB.Transform.Identity):
        placed = [back.OfPoint(transform.OfPoint(p)) for p in sample]
        if fraction_inside([(p.X, p.Y, p.Z) for p in placed], low, high, 0.1) > 0.9:
            return transform
    raise ValueError("The points do not line up with the chosen region in Revit.")


def _write(stream, points, count):
    values = Array.CreateInstance(Single, count * 3)
    n = 0
    for point in points:
        if n >= count * 3:
            break
        values[n] = point.X
        values[n + 1] = point.Y
        values[n + 2] = point.Z
        n += 3
    data = Array.CreateInstance(Byte, n * 4)
    Buffer.BlockCopy(values, 0, data, 0, n * 4)
    stream.Write(data, 0, n * 4)
    return n // 3


def extract(cloud, region, folder, spacing, progress):
    """Write points.f32 and return (point count, transform rows in metres).

    progress(done, total) returns False to cancel, which returns None.
    """
    low, high, frame = region

    def read(tile_low, tile_high):
        points = cloud.GetPoints(_filter(tile_low, tile_high, frame), spacing / FEET, LIMIT)
        return points.Count, points

    tiles = make_tiles(low, high, TILE)
    transform, total = None, 0
    stream = File.Create(os.path.join(folder, "points.f32"))
    try:
        for done, (tile_low, tile_high) in enumerate(tiles):
            if not progress(done, len(tiles)):
                return None
            for part_low, part_high, count, points in read_tile(
                tile_low, tile_high, read, LIMIT, SMALLEST_TILE
            ):
                if transform is None:
                    transform = _cloud_transform(cloud, points, part_low, part_high, frame)
                total += _write(stream, points, count)
    finally:
        stream.Close()
    if not total:
        raise ValueError("No points were found in the chosen region.")

    x, y, z, origin = transform.BasisX, transform.BasisY, transform.BasisZ, transform.Origin
    rows = [[getattr(v, axis) * FEET for v in (x, y, z, origin)] for axis in ("X", "Y", "Z")]
    return total, rows

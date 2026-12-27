"""Reads small parts of a point cloud closely, with colour, for fittings and finishes."""
from __future__ import division

import os

from Autodesk.Revit import DB
from Autodesk.Revit.DB.PointClouds import PointCloudColorEncoding
from System import Array, BitConverter, Byte
from System.IO import File
from System.Runtime.InteropServices import Marshal

from pc2rvt_addin import FEET
from pc2rvt_addin.cloud import LIMIT, SMALLEST_TILE, TILE, _cloud_transform, _filter
from pc2rvt_addin.tiles import make_tiles, read_tile

RECORD = 16  # bytes of a point: X, Y, Z as float32 and the colour


def section_box(view):
    """A test for points in metres that lie in the section box of a 3D view, or None without one."""
    if not isinstance(view, DB.View3D) or not view.IsSectionBoxActive:
        return None
    box = view.GetSectionBox()
    low, high, back = box.Min, box.Max, box.Transform.Inverse

    def contains(x, y, z):
        p = back.OfPoint(DB.XYZ(x / FEET, y / FEET, z / FEET))
        return low.X <= p.X <= high.X and low.Y <= p.Y <= high.Y and low.Z <= p.Z <= high.Z

    return contains


def _frame(patch):
    frame = DB.Transform.Identity
    x, y, z = patch["origin"]
    frame.Origin = DB.XYZ(x / FEET, y / FEET, z / FEET)
    if "axes" in patch:  # a face that can slope
        frame.BasisX, frame.BasisY, frame.BasisZ = [DB.XYZ(*axis) for axis in patch["axes"]]
        return frame
    frame.BasisX = DB.XYZ(patch["along"][0], patch["along"][1], 0)
    frame.BasisY = DB.XYZ(patch["across"][0], patch["across"][1], 0)
    frame.BasisZ = DB.XYZ.BasisZ
    return frame


def _bytes(points, count):
    """The points as bytes. Revit keeps them like that already, so they are copied in one go if that proves right."""
    data = Array.CreateInstance(Byte, count * RECORD)
    first = next(iter(points))
    try:
        Marshal.Copy(points.GetPointBufferPointer(), data, 0, count * RECORD)
        start = [BitConverter.ToSingle(data, k) for k in (0, 4, 8)]
        if start == [first.X, first.Y, first.Z] and BitConverter.ToInt32(data, 12) == first.Color:
            return data, count
    except Exception:  # .NET raises several unrelated types here
        pass
    n = 0
    for point in points:
        if n >= count:
            break
        for k, value in enumerate((point.X, point.Y, point.Z, point.Color)):
            BitConverter.GetBytes(value).CopyTo(data, n * RECORD + 4 * k)
        n += 1
    return data, n


def read_patches(cloud, patches, folder, progress):
    """Write patches.bin and give each patch its "start" and "count". Returns the transform as rows in metres.

    progress(done, total) returns False to cancel, which returns None.
    """
    tiles = []
    for patch in patches:
        frame = _frame(patch)
        low, high = [[v / FEET for v in patch[end]] for end in ("low", "high")]
        tiles.append((patch, frame, make_tiles(low, high, TILE)))
    total = sum(len(parts) for _, _, parts in tiles)
    transform, written, done = None, 0, 0
    stream = File.Create(os.path.join(folder, "patches.bin"))
    try:
        for patch, frame, parts in tiles:
            patch["start"] = written

            def read(low, high):
                points = cloud.GetPoints(_filter(low, high, frame), patch["spacing"] / FEET, LIMIT)
                return points.Count, points

            for tile_low, tile_high in parts:
                if not progress(done, total):
                    return None
                done += 1
                for low, high, count, points in read_tile(tile_low, tile_high, read, LIMIT, SMALLEST_TILE):
                    if transform is None:
                        transform = _cloud_transform(cloud, points, low, high, frame)
                    data, count = _bytes(points, count)
                    stream.Write(data, 0, count * RECORD)
                    written += count
            patch["count"] = written - patch["start"]
    finally:
        stream.Close()
    if not written:
        raise ValueError("No points were found along the walls, floors and ceilings.")
    x, y, z, origin = transform.BasisX, transform.BasisY, transform.BasisZ, transform.Origin
    return [[getattr(v, axis) * FEET for v in (x, y, z, origin)] for axis in ("X", "Y", "Z")]


def colours_of(doc, cloud):
    """(True if the scan has colour, True if blue comes before red)."""
    encoding = doc.GetElement(cloud.GetTypeId()).ColorEncoding
    return bool(cloud.HasColor()), encoding == PointCloudColorEncoding.ARGB

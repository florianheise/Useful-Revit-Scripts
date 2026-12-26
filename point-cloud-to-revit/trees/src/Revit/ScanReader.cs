using System;
using System.Collections.Generic;
using System.Linq;
using Autodesk.Revit.DB;
using Autodesk.Revit.DB.PointClouds;
using TreeID.Scanning;

namespace TreeID.Revit;

/// <summary>
/// Reads a linked point cloud in metres, measured from <see cref="Origin"/>. Boxes are in the same metres.
/// </summary>
internal sealed class ScanReader
{
    /// <summary>How many points to ask for at once. Revit 2027 rejects 1,000,000, although its documentation allows it.</summary>
    public const int Limit = 500_000;

    private readonly PointCloudInstance _cloud;
    private readonly Transform[] _candidates;
    private Transform? _toModel;

    /// <param name="within">Reads only this part of the model, or the whole scan when null.</param>
    public ScanReader(PointCloudInstance cloud, BoundingBoxXYZ? within)
    {
        _cloud = cloud;
        var box = cloud.get_BoundingBox(null) ?? throw new InvalidOperationException("Revit can't open this point cloud. Check its link under Manage Links.");
        var (min, max) = Extent(box);
        if (within != null)
        {
            var (a, b) = Extent(within);
            min = new XYZ(Math.Max(min.X, a.X), Math.Max(min.Y, a.Y), Math.Max(min.Z, a.Z));
            max = new XYZ(Math.Min(max.X, b.X), Math.Min(max.Y, b.Y), Math.Min(max.Z, b.Z));
            if (min.X >= max.X || min.Y >= max.Y || min.Z >= max.Z)
                throw new InvalidOperationException("The section box doesn't overlap the point cloud.");
        }
        Origin = new XYZ((min.X + max.X) / 2, (min.Y + max.Y) / 2, 0);
        Area = new Box(-(max.X - min.X).ToMetres() / 2, -(max.Y - min.Y).ToMetres() / 2, min.Z.ToMetres(),
            (max.X - min.X).ToMetres() / 2, (max.Y - min.Y).ToMetres() / 2, max.Z.ToMetres());

        // Revit's documentation doesn't settle whether the points come in the cloud's own coordinates or the model's.
        // The filter is in the model's, so the right choice is the one that puts the points inside the box asked for.
        _candidates = new[] { cloud.GetTotalTransform(), cloud.GetTransform(), Transform.Identity };
    }

    public XYZ Origin { get; }
    public Box Area { get; }

    public XYZ ToModel(double x, double y, double z) => new(Origin.X + x.ToFeet(), Origin.Y + y.ToFeet(), z.ToFeet());

    /// <param name="spacing">About how far apart the points should be, in metres.</param>
    public List<(double X, double Y, double Z)> Read(Box box, double spacing)
    {
        XYZ min = ToModel(box.MinX, box.MinY, box.MinZ), max = ToModel(box.MaxX, box.MaxY, box.MaxZ);
        // Points pass when they are on the side each plane faces.
        var filter = PointCloudFilterFactory.CreateMultiPlaneFilter(new List<Plane>
        {
            Plane.CreateByNormalAndOrigin(XYZ.BasisX, min),
            Plane.CreateByNormalAndOrigin(-XYZ.BasisX, max),
            Plane.CreateByNormalAndOrigin(XYZ.BasisY, min),
            Plane.CreateByNormalAndOrigin(-XYZ.BasisY, max),
            Plane.CreateByNormalAndOrigin(XYZ.BasisZ, min),
            Plane.CreateByNormalAndOrigin(-XYZ.BasisZ, max),
        });
        var raw = new List<XYZ>();
        using (var points = _cloud.GetPoints(filter, spacing.ToFeet(), Limit))
            foreach (var p in points) raw.Add(new XYZ(p.X, p.Y, p.Z));
        if (raw.Count == 0) return new List<(double, double, double)>();

        _toModel ??= Choose(raw, min, max);
        var result = new List<(double, double, double)>(raw.Count);
        foreach (var p in raw)
        {
            var q = _toModel.OfPoint(p);
            result.Add(((q.X - Origin.X).ToMetres(), (q.Y - Origin.Y).ToMetres(), q.Z.ToMetres()));
        }
        return result;
    }

    private Transform Choose(List<XYZ> raw, XYZ min, XYZ max)
    {
        var sample = raw.Where((_, i) => i % (1 + raw.Count / 500) == 0).ToList();
        const double slack = 0.05;
        double Inside(Transform t) => sample.Count(p =>
        {
            var q = t.OfPoint(p);
            return q.X > min.X - slack && q.X < max.X + slack && q.Y > min.Y - slack && q.Y < max.Y + slack
                   && q.Z > min.Z - slack && q.Z < max.Z + slack;
        }) / (double)sample.Count;

        var best = _candidates.OrderByDescending(Inside).First();
        return Inside(best) > 0.9
            ? best
            : throw new InvalidOperationException("The scan's points don't line up with where Revit shows the scan, so no trees were placed.");
    }

    /// <summary>The upright box around a box that may be turned.</summary>
    private static (XYZ Min, XYZ Max) Extent(BoundingBoxXYZ box)
    {
        var corners = Enumerable.Range(0, 8).Select(i => box.Transform.OfPoint(new XYZ(
            (i & 1) == 0 ? box.Min.X : box.Max.X, (i & 2) == 0 ? box.Min.Y : box.Max.Y, (i & 4) == 0 ? box.Min.Z : box.Max.Z))).ToList();
        return (new XYZ(corners.Min(c => c.X), corners.Min(c => c.Y), corners.Min(c => c.Z)),
            new XYZ(corners.Max(c => c.X), corners.Max(c => c.Y), corners.Max(c => c.Z)));
    }
}

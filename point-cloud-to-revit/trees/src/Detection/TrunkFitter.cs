using System;
using System.Collections.Generic;

namespace TreeID.Detection;

/// <summary>Measures a trunk by fitting circles to thin slices of the raw scan.</summary>
public static class TrunkFitter
{
    /// <summary>Metres above ground where Australian arborists measure trunk diameter (AS 4970).</summary>
    public const double BreastHeight = 1.4;
    /// <summary>The part of the trunk to read from the scan, as heights above ground.</summary>
    public const double From = 1.1, To = 1.7;
    /// <summary>How far around the trunk to read, in metres.</summary>
    public const double Reach = 1.2;

    private const double SliceHeight = 0.1;

    /// <param name="points">Raw points around the trunk between <see cref="From"/> and <see cref="To"/> above ground.</param>
    /// <returns>The diameter in metres, or null when the slices don't agree on a round trunk.</returns>
    public static double? Measure(IReadOnlyList<(double X, double Y, double Z)> points, double x, double y, double groundZ)
    {
        var slices = new List<(double X, double Y)>[(int)Math.Round((To - From) / SliceHeight)];
        for (var s = 0; s < slices.Length; s++) slices[s] = new List<(double, double)>();
        foreach (var p in points)
        {
            var s = (int)Math.Floor((p.Z - groundZ - From) / SliceHeight);
            if (s < 0 || s >= slices.Length) continue;
            if ((p.X - x) * (p.X - x) + (p.Y - y) * (p.Y - y) <= Reach * Reach) slices[s].Add((p.X, p.Y));
        }

        var fits = new List<(double X, double Y, double R)>();
        foreach (var slice in slices)
            if (FitCircle(slice, x, y) is { } fit) fits.Add(fit);
        if (fits.Count < 3) return null;

        fits.Sort((a, b) => a.R.CompareTo(b.R));
        var middle = fits[fits.Count / 2];
        var agree = 0;
        foreach (var f in fits)
        {
            var apart = Math.Sqrt((f.X - middle.X) * (f.X - middle.X) + (f.Y - middle.Y) * (f.Y - middle.Y));
            if (Math.Abs(f.R - middle.R) < 0.2 * middle.R + 0.01 && apart < 0.5 * middle.R + 0.05) agree++;
        }
        return agree >= 3 && agree * 2 > fits.Count ? 2 * middle.R : null;
    }

    private static (double X, double Y, double R)? FitCircle(List<(double X, double Y)> points, double nearX, double nearY)
    {
        if (points.Count < 12) return null;
        // The same scan must always give the same answer, so the random draws start from a fixed number.
        var random = new Random(1);
        (double X, double Y, double R) best = default;
        double bestScore = 0;
        for (var attempt = 0; attempt < 400; attempt++)
        {
            var a = points[random.Next(points.Count)];
            var b = points[random.Next(points.Count)];
            var c = points[random.Next(points.Count)];
            if (Through(a, b, c) is not { } circle || circle.R < 0.03 || circle.R > 1) continue;
            var off = Math.Sqrt((circle.X - nearX) * (circle.X - nearX) + (circle.Y - nearY) * (circle.Y - nearY));
            if (off > circle.R + 0.4) continue;
            var score = Score(points, circle, out _);
            if (score <= bestScore) continue;
            bestScore = score;
            best = circle;
        }
        if (bestScore <= 0) return null;
        for (var i = 0; i < 3; i++) best = Refine(points, best);
        // A scan sees at least a third of the way round a real trunk, and few points fall inside it.
        return Score(points, best, out var around) > 0 && around >= 0.33 && best.R is >= 0.03 and <= 1 ? best : null;
    }

    private static double Tolerance(double r) => Math.Min(0.025, 0.008 + 0.05 * r);

    /// <summary>Points on the circle, less those inside it, weighted by how much of the way round they cover.</summary>
    private static double Score(List<(double X, double Y)> points, (double X, double Y, double R) c, out double around)
    {
        int on = 0, inside = 0, sectors = 0;
        var tolerance = Tolerance(c.R);
        foreach (var p in points)
        {
            double dx = p.X - c.X, dy = p.Y - c.Y;
            var d = Math.Sqrt(dx * dx + dy * dy) - c.R;
            if (Math.Abs(d) <= tolerance)
            {
                on++;
                sectors |= 1 << (int)((Math.Atan2(dy, dx) + Math.PI) / (2 * Math.PI) * 23.999);
            }
            else if (d < 0) inside++;
        }
        var covered = 0;
        for (; sectors != 0; sectors &= sectors - 1) covered++;
        around = covered / 24.0;
        return (on - 2 * inside) * around;
    }

    private static (double X, double Y, double R)? Through((double X, double Y) a, (double X, double Y) b, (double X, double Y) c)
    {
        double bx = b.X - a.X, by = b.Y - a.Y, cx = c.X - a.X, cy = c.Y - a.Y;
        var d = 2 * (bx * cy - by * cx);
        if (Math.Abs(d) < 1e-7) return null;
        double bb = bx * bx + by * by, cc = cx * cx + cy * cy;
        double ux = (cy * bb - by * cc) / d, uy = (bx * cc - cx * bb) / d;
        return (a.X + ux, a.Y + uy, Math.Sqrt(ux * ux + uy * uy));
    }

    /// <summary>Least squares over the points that lie on the circle.</summary>
    private static (double X, double Y, double R) Refine(List<(double X, double Y)> points, (double X, double Y, double R) c)
    {
        double a = 0, b = 0, e = 0, u = 0, v = 0, w = 0, bu = 0, bv = 0, bw = 0;
        var tolerance = Tolerance(c.R);
        foreach (var p in points)
        {
            double dx = p.X - c.X, dy = p.Y - c.Y;
            var d = Math.Sqrt(dx * dx + dy * dy);
            if (d < 1e-9 || Math.Abs(d - c.R) > tolerance) continue;
            double ex = dx / d, ey = dy / d, off = d - c.R;
            a += ex * ex; b += ex * ey; u += ex;
            e += ey * ey; v += ey; w += 1;
            bu += ex * off; bv += ey * off; bw += off;
        }
        // Solve for the shift of the centre and the change of radius.
        var det = a * (e * w - v * v) - b * (b * w - v * u) + u * (b * v - e * u);
        if (Math.Abs(det) < 1e-9) return c;
        var x = (bu * (e * w - v * v) - b * (bv * w - v * bw) + u * (bv * v - e * bw)) / det;
        var y = (a * (bv * w - v * bw) - bu * (b * w - v * u) + u * (b * bw - bv * u)) / det;
        var r = (a * (e * bw - bv * v) - b * (b * bw - bv * u) + bu * (b * v - e * u)) / det;
        return (c.X + x, c.Y + y, c.R + r);
    }
}

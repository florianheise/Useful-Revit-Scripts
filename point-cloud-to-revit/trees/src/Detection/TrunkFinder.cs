using System;
using System.Collections.Generic;
using System.Linq;

namespace TreeID.Detection;

/// <summary>Something narrow, upright and close to the ground: a trunk, or a post until its top says otherwise.</summary>
internal sealed class Trunk
{
    public List<(double X, double Y, double Height, double Width)> Slices { get; } = new();

    /// <summary>Stems that rise from the same foot are one tree. This is the place in the list of the one that stands for them all.</summary>
    public int Main { get; set; }

    /// <summary>Where the line through the slices is at a height above ground.</summary>
    public (double X, double Y) At(double height)
    {
        double n = Slices.Count, mh = Slices.Average(s => s.Height), mx = Slices.Average(s => s.X), my = Slices.Average(s => s.Y);
        double hh = 0, hx = 0, hy = 0;
        foreach (var s in Slices)
        {
            hh += (s.Height - mh) * (s.Height - mh);
            hx += (s.Height - mh) * (s.X - mx);
            hy += (s.Height - mh) * (s.Y - my);
        }
        return hh > 0 && n > 1 ? (mx + hx / hh * (height - mh), my + hy / hh * (height - mh)) : (mx, my);
    }
}

/// <summary>
/// Cuts the scan into flat slices above the ground, finds the small separate shapes in each,
/// and keeps those that line up from one slice to the next.
/// </summary>
internal static class TrunkFinder
{
    private const double Bottom = 0.5, Thickness = 0.4;
    private const int SliceCount = 12, MinSlices = 4;
    private const double MaxWidth = 1.6, MaxShift = 0.3;
    /// <summary>Bushes can hide the foot of a trunk, but a stem that starts higher than this is a branch.</summary>
    private const double MaxStart = 2.2;
    /// <summary>A trunk clear of leaves shows up in at least this many slices.</summary>
    private const int CleanSlices = 8;
    /// <summary>Stems whose feet are this close are one tree, in metres.</summary>
    private const double SameFoot = 1.5, TouchingTrunks = 0.4;

    public static List<Trunk> Find(VoxelGrid grid, float[] height, bool[] structure)
    {
        var slices = new Dictionary<long, (double X, double Y, int N)>[SliceCount];
        for (var s = 0; s < SliceCount; s++) slices[s] = new Dictionary<long, (double, double, int)>();
        for (var i = 0; i < grid.Count; i++)
        {
            if (structure[i] || height[i] < Bottom) continue;
            var s = (int)((height[i] - Bottom) / Thickness);
            if (s >= SliceCount) continue;
            var column = grid.KeyAt(i) >> 21;
            slices[s].TryGetValue(column, out var c);
            slices[s][column] = (c.X + grid.X(i), c.Y + grid.Y(i), c.N + 1);
        }

        var growing = new List<(Trunk Trunk, int Last)>();
        for (var s = 0; s < SliceCount; s++)
        {
            var h = Bottom + (s + 0.5) * Thickness;
            var shapes = Shapes(slices[s]);
            var pairs = new List<(double Distance, int Trunk, int Shape)>();
            for (var t = 0; t < growing.Count; t++)
            {
                if (growing[t].Last < s - 2) continue;
                var last = growing[t].Trunk.Slices[growing[t].Trunk.Slices.Count - 1];
                for (var k = 0; k < shapes.Count; k++)
                {
                    double dx = shapes[k].X - last.X, dy = shapes[k].Y - last.Y;
                    var distance = Math.Sqrt(dx * dx + dy * dy);
                    if (distance <= MaxShift * (s - growing[t].Last)) pairs.Add((distance, t, k));
                }
            }
            var usedTrunks = new HashSet<int>();
            var usedShapes = new HashSet<int>();
            foreach (var (_, t, k) in pairs.OrderBy(p => p.Distance))
            {
                if (usedTrunks.Contains(t) || usedShapes.Contains(k)) continue;
                usedTrunks.Add(t);
                usedShapes.Add(k);
                growing[t].Trunk.Slices.Add((shapes[k].X, shapes[k].Y, h, shapes[k].Width));
                growing[t] = (growing[t].Trunk, s);
            }
            if (h > MaxStart) continue;
            for (var k = 0; k < shapes.Count; k++)
            {
                if (usedShapes.Contains(k)) continue;
                var trunk = new Trunk();
                trunk.Slices.Add((shapes[k].X, shapes[k].Y, h, shapes[k].Width));
                growing.Add((trunk, s));
            }
        }
        var trunks = growing.Select(g => g.Trunk).Where(t => t.Slices.Count >= MinSlices && Lean(t) < 0.6)
            .OrderByDescending(t => t.Slices.Count).ThenByDescending(t => t.Slices.Average(s => s.Width)).ToList();
        JoinStems(trunks);
        return trunks;
    }

    /// <param name="trunks">The most complete first, so that they stand for the rest.</param>
    private static void JoinStems(List<Trunk> trunks)
    {
        var feet = trunks.Select(t => t.At(0.3)).ToList();
        var main = Enumerable.Range(0, trunks.Count).ToArray();
        int Root(int i) => main[i] == i ? i : main[i] = Root(main[i]);

        var order = Enumerable.Range(0, trunks.Count).OrderBy(i => feet[i].X).ToList();
        for (var a = 0; a < order.Count; a++)
        for (var b = a + 1; b < order.Count && feet[order[b]].X - feet[order[a]].X < SameFoot; b++)
        {
            int i = order[a], j = order[b];
            double dx = feet[i].X - feet[j].X, dy = feet[i].Y - feet[j].Y;
            // Two clean trunks can stand close together. Short or broken ones are more likely stems of one shrubby tree.
            var clean = trunks[i].Slices.Count >= CleanSlices && trunks[j].Slices.Count >= CleanSlices;
            var limit = clean ? TouchingTrunks : SameFoot;
            if (dx * dx + dy * dy > limit * limit) continue;
            int p = Root(i), q = Root(j);
            main[Math.Max(p, q)] = Math.Min(p, q);
        }
        for (var i = 0; i < trunks.Count; i++) trunks[i].Main = Root(i);
    }

    /// <summary>Sideways travel for each metre of height.</summary>
    private static double Lean(Trunk t)
    {
        var (x0, y0) = t.At(0);
        var (x1, y1) = t.At(1);
        return Math.Sqrt((x1 - x0) * (x1 - x0) + (y1 - y0) * (y1 - y0));
    }

    private static List<(double X, double Y, double Width)> Shapes(Dictionary<long, (double X, double Y, int N)> columns)
    {
        var shapes = new List<(double, double, double)>();
        var seen = new HashSet<long>();
        var shape = new List<long>();
        foreach (var start in columns.Keys)
        {
            if (!seen.Add(start)) continue;
            shape.Clear();
            shape.Add(start);
            double x = 0, y = 0, minX = double.MaxValue, minY = double.MaxValue, maxX = double.MinValue, maxY = double.MinValue;
            var n = 0;
            for (var at = 0; at < shape.Count; at++)
            {
                var c = columns[shape[at]];
                double cx = c.X / c.N, cy = c.Y / c.N;
                x += c.X;
                y += c.Y;
                n += c.N;
                minX = Math.Min(minX, cx);
                maxX = Math.Max(maxX, cx);
                minY = Math.Min(minY, cy);
                maxY = Math.Max(maxY, cy);
                for (var dx = -1; dx <= 1; dx++)
                for (var dy = -1; dy <= 1; dy++)
                {
                    var next = shape[at] + ((long)dx << 21) + dy;
                    if (columns.ContainsKey(next) && seen.Add(next)) shape.Add(next);
                }
            }
            var width = Math.Max(maxX - minX, maxY - minY);
            if (n >= 3 && width <= MaxWidth) shapes.Add((x / n, y / n, width));
        }
        return shapes;
    }
}

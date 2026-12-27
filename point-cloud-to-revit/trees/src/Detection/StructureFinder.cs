using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;

namespace TreeID.Detection;

/// <summary>Tells built surfaces from plants. Walls and roofs are flat over several square metres, and foliage never is.</summary>
internal static class StructureFinder
{
    /// <summary>Square metres of one flat surface that make it a structure. A thick trunk seen from one side stays under this.</summary>
    private const double MinArea = 2.5;
    private const double SameDirection = 0.95;

    /// <param name="height">Height of each cube above ground.</param>
    /// <param name="flatness">Set to 1 for a flat patch, 0 for foliage.</param>
    public static bool[] Find(VoxelGrid grid, float[] height, out float[] flatness, CancellationToken cancel)
    {
        var count = grid.Count;
        var normals = new float[count * 3];
        var flat = new float[count];
        Parallel.For(0, (count + 4095) / 4096, new ParallelOptions { CancellationToken = cancel }, block =>
        {
            for (var i = block * 4096; i < Math.Min(count, (block + 1) * 4096); i++)
                if (height[i] > 0.3) Fit(grid, i, normals, flat);
        });

        var structure = new bool[count];
        var seen = new bool[count];
        var region = new List<int>();
        var needed = MinArea / (grid.Size * grid.Size);
        for (var seed = 0; seed < count; seed++)
        {
            if (seen[seed] || flat[seed] < 0.6) continue;
            cancel.ThrowIfCancellationRequested();
            region.Clear();
            region.Add(seed);
            seen[seed] = true;
            double nx = normals[3 * seed], ny = normals[3 * seed + 1], nz = normals[3 * seed + 2];
            for (var at = 0; at < region.Count; at++)
            {
                var length = Math.Sqrt(nx * nx + ny * ny + nz * nz);
                for (var d = 0; d < 27; d++)
                {
                    var j = grid.Find(VoxelGrid.Step(grid.KeyAt(region[at]), d / 9 - 1, d / 3 % 3 - 1, d % 3 - 1));
                    if (j < 0 || seen[j] || flat[j] < 0.5) continue;
                    var dot = nx * normals[3 * j] + ny * normals[3 * j + 1] + nz * normals[3 * j + 2];
                    if (Math.Abs(dot) < SameDirection * length) continue;
                    seen[j] = true;
                    region.Add(j);
                    var sign = Math.Sign(dot);
                    nx += sign * normals[3 * j];
                    ny += sign * normals[3 * j + 1];
                    nz += sign * normals[3 * j + 2];
                }
            }
            if (region.Count < needed) continue;
            foreach (var i in region) structure[i] = true;
        }

        // Take in the edges, frames and gutters that touch a flat surface.
        var edges = new List<int>();
        for (var i = 0; i < count; i++)
        {
            if (structure[i] || height[i] <= 0.3) continue;
            var touching = 0;
            for (var d = 0; d < 27; d++)
            {
                var j = grid.Find(VoxelGrid.Step(grid.KeyAt(i), d / 9 - 1, d / 3 % 3 - 1, d % 3 - 1));
                if (j >= 0 && structure[j]) touching++;
            }
            if (touching >= 3) edges.Add(i);
        }
        foreach (var i in edges) structure[i] = true;
        flatness = flat;
        return structure;
    }

    private static void Fit(VoxelGrid grid, int i, float[] normals, float[] flat)
    {
        double sx = 0, sy = 0, sz = 0, xx = 0, xy = 0, xz = 0, yy = 0, yz = 0, zz = 0;
        double ox = grid.X(i), oy = grid.Y(i), oz = grid.Z(i);
        var n = 0;
        for (var dx = -2; dx <= 2; dx++)
        for (var dy = -2; dy <= 2; dy++)
        for (var dz = -2; dz <= 2; dz++)
        {
            var j = grid.Find(VoxelGrid.Step(grid.KeyAt(i), dx, dy, dz));
            if (j < 0) continue;
            double x = grid.X(j) - ox, y = grid.Y(j) - oy, z = grid.Z(j) - oz;
            sx += x; sy += y; sz += z;
            xx += x * x; xy += x * y; xz += x * z; yy += y * y; yz += y * z; zz += z * z;
            n++;
        }
        if (n < 6) return;
        sx /= n; sy /= n; sz /= n;
        SymmetricMatrix.Eigen(xx / n - sx * sx, xy / n - sx * sy, xz / n - sx * sz, yy / n - sy * sy, yz / n - sy * sz,
            zz / n - sz * sz, out var small, out var middle, out var large, out var nx, out var ny, out var nz);
        if (large <= 0) return;
        flat[i] = (float)(Math.Max(0, 1 - 8 * small / Math.Max(1e-9, middle)) * Math.Min(1, 3 * middle / large));
        normals[3 * i] = (float)nx;
        normals[3 * i + 1] = (float)ny;
        normals[3 * i + 2] = (float)nz;
    }
}

using System.Collections.Generic;
using System.Linq;

namespace TreeID.Detection;

/// <summary>How built, rather than grown, each part of the scan looks.</summary>
internal sealed class Surfaces
{
    private readonly float[] _flat;
    private readonly int[] _count;
    private readonly bool[] _nearWall;

    /// <param name="fine">The cubes that <paramref name="structure"/> and <paramref name="flat"/> describe.</param>
    /// <param name="coarse">The larger cubes that trees are made of.</param>
    public Surfaces(VoxelGrid fine, bool[] structure, float[] flat, VoxelGrid coarse)
    {
        _flat = new float[coarse.Count];
        _count = new int[coarse.Count];
        _nearWall = new bool[coarse.Count];
        var walls = new VoxelGrid(coarse.Size);
        for (var i = 0; i < fine.Count; i++)
        {
            if (structure[i])
            {
                walls.Add(fine.X(i), fine.Y(i), fine.Z(i));
                continue;
            }
            var j = coarse.FindAt(fine.X(i), fine.Y(i), fine.Z(i));
            if (j < 0) continue;
            _flat[j] += flat[i];
            _count[j]++;
        }
        // Mark everything within three cubes of a wall.
        for (var w = 0; w < walls.Count; w++)
        for (var dx = -3; dx <= 3; dx++)
        for (var dy = -3; dy <= 3; dy++)
        for (var dz = -3; dz <= 3; dz++)
        {
            var j = coarse.Find(VoxelGrid.Step(walls.KeyAt(w), dx, dy, dz));
            if (j >= 0) _nearWall[j] = true;
        }
    }

    public double Flatness(List<int> cubes) => cubes.Sum(i => _flat[i]) / cubes.Sum(i => _count[i]);

    public double NearWall(List<int> cubes) => cubes.Count(i => _nearWall[i]) / (double)cubes.Count;
}

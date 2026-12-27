using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;

namespace TreeID.Detection;

/// <summary>
/// Finds trees in a scan. Add every point, then call <see cref="Detect"/>. Afterwards, measure each trunk with
/// <see cref="TrunkFitter"/> from the raw points around it, which are finer than the thinned scan kept here.
/// </summary>
public sealed class TreeDetector
{
    private const double CrownCube = 0.2;

    private readonly VoxelGrid _fine = new(0.1);
    private readonly DetectionOptions _options;

    public TreeDetector(DetectionOptions options) => _options = options;

    /// <summary>Closest useful spacing of the points added, in metres. Finer points only take longer.</summary>
    public const double Spacing = 0.04;

    public void Add(double x, double y, double z) => _fine.Add(x, y, z);

    public List<DetectedTree> Detect(IProgress<string>? progress = null, CancellationToken cancel = default) =>
        Detect(progress, cancel, out _);

    /// <param name="owner">For testing: gives the tree, by its place in the list, that a point went to, or -1.</param>
    internal List<DetectedTree> Detect(IProgress<string>? progress, CancellationToken cancel, out Func<double, double, double, int> owner)
    {
        owner = (_, _, _) => -1;
        if (_fine.Count < 100) return new List<DetectedTree>();

        progress?.Report("Finding the ground");
        var ground = new GroundModel(_fine);
        var height = new float[_fine.Count];
        for (var i = 0; i < height.Length; i++) height[i] = (float)(_fine.Z(i) - ground.At(_fine.X(i), _fine.Y(i)));
        cancel.ThrowIfCancellationRequested();

        progress?.Report("Setting buildings aside");
        var structure = StructureFinder.Find(_fine, height, out var flat, cancel);

        progress?.Report("Finding trunks");
        var trunks = TrunkFinder.Find(_fine, height, structure);
        cancel.ThrowIfCancellationRequested();

        progress?.Report("Separating the crowns");
        var grid = new VoxelGrid(CrownCube);
        for (var i = 0; i < height.Length; i++)
            if (!structure[i] && height[i] > 0.3) grid.Add(_fine.X(i), _fine.Y(i), _fine.Z(i));
        var above = new float[grid.Count];
        for (var i = 0; i < above.Length; i++) above[i] = (float)(grid.Z(i) - ground.At(grid.X(i), grid.Y(i)));

        var surfaces = new Surfaces(_fine, structure, flat, grid);

        var grower = new CrownGrower(grid);
        SeedTrunks(grid, above, trunks, grower);
        grower.Grow();
        cancel.ThrowIfCancellationRequested();

        var seeds = trunks.Count + SeedTreetops(grid, above, grower, trunks.Count);
        grower.Grow();
        cancel.ThrowIfCancellationRequested();

        progress?.Report("Measuring");
        var cubes = new List<int>[seeds];
        var main = Enumerable.Range(0, seeds).Select(s => s < trunks.Count ? trunks[s].Main : s).ToArray();
        for (var i = 0; i < grid.Count; i++)
            if (grower.Owner[i] >= 0) (cubes[main[grower.Owner[i]]] ??= new List<int>()).Add(i);

        var trees = new List<DetectedTree>();
        var place = new int[seeds];
        for (var s = 0; s < seeds; s++)
        {
            place[s] = -1;
            if (cubes[s] is null || Measure(grid, above, ground, surfaces, cubes[s], s < trunks.Count ? trunks[s] : null) is not { } tree) continue;
            place[s] = trees.Count;
            trees.Add(tree);
        }
        owner = (x, y, z) =>
        {
            var i = grid.FindAt(x, y, z);
            return i < 0 || grower.Owner[i] < 0 ? -1 : place[main[grower.Owner[i]]];
        };
        return trees;
    }

    private static void SeedTrunks(VoxelGrid grid, float[] above, List<Trunk> trunks, CrownGrower grower)
    {
        var squares = new Dictionary<(int, int), List<int>>();
        for (var t = 0; t < trunks.Count; t++)
        {
            var (x, y) = trunks[t].At(TrunkFitter.BreastHeight);
            for (var dx = -1; dx <= 1; dx++)
            for (var dy = -1; dy <= 1; dy++)
            {
                var square = ((int)Math.Floor(x / 2) + dx, (int)Math.Floor(y / 2) + dy);
                if (!squares.TryGetValue(square, out var list)) squares[square] = list = new List<int>();
                list.Add(t);
            }
        }
        for (var i = 0; i < above.Length; i++)
        {
            if (!squares.TryGetValue(((int)Math.Floor(grid.X(i) / 2), (int)Math.Floor(grid.Y(i) / 2)), out var near)) continue;
            foreach (var t in near)
            {
                var slices = trunks[t].Slices;
                if (above[i] > slices[slices.Count - 1].Height + 0.2 || above[i] < slices[0].Height - 0.2) continue;
                var s = slices.OrderBy(k => Math.Abs(k.Height - above[i])).First();
                double dx = grid.X(i) - s.X, dy = grid.Y(i) - s.Y, r = s.Width / 2 + 0.1;
                if (dx * dx + dy * dy > r * r) continue;
                grower.Seed(i, t);
                break;
            }
        }
    }

    /// <summary>Scans from the air, or through thick shrubs, show crowns but no trunks. Those start from their highest points.</summary>
    private int SeedTreetops(VoxelGrid grid, float[] above, CrownGrower grower, int first)
    {
        const double cell = 0.4;
        var tops = new Dictionary<(int C, int R), int>();
        for (var i = 0; i < above.Length; i++)
        {
            if (grower.Owner[i] >= 0) continue;
            var at = ((int)Math.Floor(grid.X(i) / cell), (int)Math.Floor(grid.Y(i) / cell));
            if (!tops.TryGetValue(at, out var top) || above[i] > above[top]) tops[at] = i;
        }
        var count = 0;
        foreach (var pair in tops)
        {
            var h = above[pair.Value];
            if (h < _options.MinHeight) continue;
            // Taller trees have wider crowns, so they claim more space around their highest point.
            var reach = (int)Math.Ceiling((0.8 + 0.13 * h) / cell);
            var highest = true;
            for (var dc = -reach; dc <= reach && highest; dc++)
            for (var dr = -reach; dr <= reach && highest; dr++)
            {
                if (dc * dc + dr * dr > reach * reach || !tops.TryGetValue((pair.Key.C + dc, pair.Key.R + dr), out var other)) continue;
                highest = above[other] < h || (above[other] == h && other >= pair.Value);
            }
            if (!highest) continue;
            grower.Seed(pair.Value, first + count);
            count++;
        }
        return count;
    }

    private DetectedTree? Measure(VoxelGrid grid, float[] above, GroundModel ground, Surfaces surfaces, List<int> cubes, Trunk? trunk)
    {
        if (cubes.Count < 30) return null;
        cubes.Sort((a, b) => above[b].CompareTo(above[a]));
        // Skip the few highest cubes, which can be birds or wires.
        var height = (double)above[cubes[Math.Min(3, cubes.Count / 50)]];

        var crown = cubes.Where(i => above[i] > Math.Max(1.5, 0.3 * height)).ToList();
        if (trunk != null)
            crown = crown.Where(i =>
            {
                var (tx, ty) = trunk.At(above[i]);
                return Math.Abs(grid.X(i) - tx) > 0.4 || Math.Abs(grid.Y(i) - ty) > 0.4;
            }).ToList();
        if (crown.Count < 30) return null;

        double crownX = crown.Average(i => grid.X(i)), crownY = crown.Average(i => grid.Y(i));
        var (x, y) = trunk?.At(0) ?? (crownX, crownY);
        var tree = new DetectedTree
        {
            X = x,
            Y = y,
            GroundZ = ground.At(x, y),
            Height = height,
            CrownX = crownX,
            CrownY = crownY,
            CrownWidth = Width(grid, crown),
            CrownBase = above[crown[crown.Count - 1 - crown.Count / 20]],
            TrunkSeen = trunk != null,
        };
        if (tree.Height < _options.MinHeight || tree.CrownWidth < _options.MinCrownWidth) return null;

        // Building fronts, awnings and scaffolds are flat in places or sit against a wall. Foliage is neither.
        double flat = surfaces.Flatness(crown), nearWall = surfaces.NearWall(crown);
        // How many of the cubes in the space around the crown hold points. Stray bits joined by accident fill little of it.
        var filled = crown.Count / (tree.CrownWidth * tree.CrownWidth * Math.Max(1, tree.Height - tree.CrownBase));
        if (flat > 0.12 || nearWall > 0.4 || filled < 3.5) return null;

        var clear = flat < 0.06 && nearWall < 0.2 && crown.Count >= 400 && filled >= 6;
        tree.Confidence = !clear ? Confidence.Low : trunk != null && height >= 4 ? Confidence.High : Confidence.Medium;
        return tree;
    }

    /// <summary>The average width of the crown seen from eight directions, ignoring the outermost twigs.</summary>
    private static double Width(VoxelGrid grid, List<int> crown)
    {
        double total = 0;
        var across = new double[crown.Count];
        for (var d = 0; d < 8; d++)
        {
            double c = Math.Cos(d * Math.PI / 8), s = Math.Sin(d * Math.PI / 8);
            for (var i = 0; i < across.Length; i++) across[i] = c * grid.X(crown[i]) + s * grid.Y(crown[i]);
            Array.Sort(across);
            var skip = across.Length / 400;
            total += across[across.Length - 1 - skip] - across[skip];
        }
        return total / 8;
    }
}

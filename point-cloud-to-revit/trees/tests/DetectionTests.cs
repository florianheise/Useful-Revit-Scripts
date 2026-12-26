using TreeID.Detection;

namespace TreeID.Tests;

public class DetectionTests
{
    private static double Hill(double x, double y) => 40 + 0.15 * x + 0.05 * y;

    private static List<DetectedTree> Detect(Scene scene)
    {
        var detector = new TreeDetector(new DetectionOptions());
        foreach (var (x, y, z) in scene.Points) detector.Add(x, y, z);
        return detector.Detect().OrderBy(t => t.X).ToList();
    }

    [Fact]
    public void Finds_and_measures_trees_beside_a_building_on_a_slope()
    {
        var scene = new Scene(Hill).Ground(40).Building(20, 20, 12, 10, 7).LampPost(5, 30, 8)
            .Tree(8, 8, height: 9, trunk: 0.35, crown: 6)
            .Tree(16, 26, height: 6, trunk: 0.2, crown: 4)
            .Tree(30, 8, height: 14, trunk: 0.7, crown: 9);

        var trees = Detect(scene);

        Assert.Equal(3, trees.Count);
        var expected = new[] { (8, 8, 9.0, 0.35, 6.0), (16, 26, 6.0, 0.2, 4.0), (30, 8, 14.0, 0.7, 9.0) };
        foreach (var (tree, (x, y, height, trunk, crown)) in trees.Zip(expected))
        {
            Assert.InRange(tree.X, x - 0.3, x + 0.3);
            Assert.InRange(tree.Y, y - 0.3, y + 0.3);
            Assert.InRange(tree.GroundZ, Hill(x, y) - 0.2, Hill(x, y) + 0.2);
            Assert.InRange(tree.Height, height - 0.5, height + 0.5);
            Assert.InRange(tree.CrownWidth, crown - 1, crown + 0.5);
            Assert.True(tree.TrunkSeen);
            Assert.Equal(Confidence.High, tree.Confidence);

            var measured = TrunkFitter.Measure(scene.Points, tree.X, tree.Y, tree.GroundZ);
            Assert.NotNull(measured);
            Assert.InRange(measured.Value, trunk - 0.03, trunk + 0.03);
        }
    }

    [Fact]
    public void Splits_crowns_that_touch()
    {
        var trees = Detect(new Scene(Hill).Ground(25).Tree(9, 12, 10, 0.4, 7).Tree(15, 12, 10, 0.4, 7));

        Assert.Equal(2, trees.Count);
        Assert.InRange(trees[0].CrownX, 8, 10);
        Assert.InRange(trees[1].CrownX, 14, 16);
    }

    [Fact]
    public void Finds_crowns_from_the_air_without_a_trunk_and_is_less_sure()
    {
        var tree = Assert.Single(Detect(new Scene(Hill).Ground(25).Tree(12, 12, 10, 0.4, 7, trunkSeen: false)));

        Assert.False(tree.TrunkSeen);
        Assert.InRange(tree.X, 11.5, 12.5);
        Assert.InRange(tree.Height, 9.5, 10.5);
        Assert.NotEqual(Confidence.High, tree.Confidence);
    }

    [Fact]
    public void Leaves_out_buildings_posts_and_low_shrubs()
    {
        Assert.Empty(Detect(new Scene(Hill).Ground(40).Building(5, 5, 15, 12, 6).LampPost(30, 10, 9).Tree(30, 30, 2, 0.1, 2)));
    }

    [Fact]
    public void Gives_no_trunk_size_when_the_points_are_not_round()
    {
        var wall = new List<(double, double, double)>();
        for (var a = -1.0; a < 1; a += 0.01)
        for (var h = 1.0; h < 1.8; h += 0.01)
            wall.Add((a, 0.1, h));

        Assert.Null(TrunkFitter.Measure(wall, 0, 0, 0));
        Assert.Null(TrunkFitter.Measure([], 0, 0, 0));
    }

    [Fact]
    public void Copes_with_an_empty_scan() => Assert.Empty(new TreeDetector(new DetectionOptions()).Detect());

    [Fact]
    public void Stops_when_cancelled()
    {
        var detector = new TreeDetector(new DetectionOptions());
        foreach (var (x, y, z) in new Scene(Hill).Ground(10).Points) detector.Add(x, y, z);
        Assert.ThrowsAny<OperationCanceledException>(() => detector.Detect(null, new CancellationToken(true)));
    }
}

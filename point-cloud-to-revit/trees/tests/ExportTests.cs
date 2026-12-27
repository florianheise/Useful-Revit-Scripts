using System.Text.Json;
using TreeID.Export;
using TreeID.Scanning;

namespace TreeID.Tests;

public class ExportTests
{
    [Theory]
    // The southern-hemisphere worked example in the ICSM GDA2020 Technical Manual: Flinders Peak and Buninyong, zone 55.
    [InlineData(-37.951033417, 144.424867889, 273741.297, 5796489.777)]
    [InlineData(-37.652821139, 143.926495528, 228854.052, 5828259.038)]
    public void Matches_the_published_map_grid_examples(double latitude, double longitude, double easting, double northing)
    {
        var (lat, lng) = MapGrid.ToLatLong(easting, northing, 55);
        Assert.Equal(latitude, lat, 7);
        Assert.Equal(longitude, lng, 7);
        var (e, n) = MapGrid.FromLatLong(latitude, longitude, 55);
        Assert.Equal(easting, e, 2);
        Assert.Equal(northing, n, 2);
    }

    [Fact]
    public void Knows_a_map_grid_from_site_distances()
    {
        Assert.Equal(56, MapGrid.ZoneFor(153.03));
        Assert.True(MapGrid.LooksLikeGrid(502000, 6961000));
        Assert.False(MapGrid.LooksLikeGrid(120, 45));
    }

    [Fact]
    public void Writes_a_file_that_TreeID_can_restore()
    {
        var found = new DateTime(2026, 12, 26, 1, 2, 3, DateTimeKind.Utc);
        var json = TreeIdFile.Write("site-1", "12 \"High\" St\n", @"C:\x", [
            new SiteTree { Id = "a", Tag = 1, Latitude = -27.4698, Longitude = 153.0251, Accuracy = 2, Height = 12.34, CrownWidth = 8.06, TrunkDiameter = 0.4204, Confidence = "High", Found = found },
            new SiteTree { Id = "b", Tag = 2, Latitude = -27.4699, Longitude = 153.0252, Height = 5, CrownWidth = 3, Confidence = "Low", Found = found },
        ]);

        var root = JsonDocument.Parse(json).RootElement;
        Assert.Equal("treeid-backup", root.GetProperty("format").GetString());
        Assert.Equal(1, root.GetProperty("version").GetInt32());
        Assert.Equal("12 \"High\" St\n", root.GetProperty("site").GetProperty("name").GetString());
        var first = root.GetProperty("plants")[0];
        Assert.Equal("site-1", first.GetProperty("siteId").GetString());
        Assert.Equal(-27.4698, first.GetProperty("point").GetProperty("lat").GetDouble());
        Assert.Equal(12.3, first.GetProperty("heightM").GetDouble());
        Assert.Equal(420, first.GetProperty("trunkMm").GetInt32());
        Assert.Equal("2026-12-26T01:02:03.000Z", first.GetProperty("updatedAt").GetString());
        Assert.Equal(JsonValueKind.Null, root.GetProperty("plants")[1].GetProperty("trunkMm").ValueKind);
        Assert.Equal(JsonValueKind.Null, root.GetProperty("plants")[1].GetProperty("point").GetProperty("accuracy").ValueKind);
        Assert.Equal(0, root.GetProperty("photos").GetArrayLength());
    }

    [Fact]
    public void Splits_a_crowded_tile_and_reads_every_point_once()
    {
        var random = new Random(3);
        var all = Enumerable.Range(0, 5000).Select(_ => (X: random.NextDouble() * 23, Y: random.NextDouble() * 12, Z: random.NextDouble() * 5)).ToList();
        var got = new List<(double, double, double)>();
        foreach (var tile in TiledReader.Tiles(new Box(0, 0, 0, 23, 12, 5)))
            TiledReader.Read(tile, 300, b => all.Where(p => b.Contains(p.X, p.Y, p.Z)).Take(300).ToList(), (x, y, z) => got.Add((x, y, z)));

        Assert.Equal(all.Order(), got.Order());
    }
}

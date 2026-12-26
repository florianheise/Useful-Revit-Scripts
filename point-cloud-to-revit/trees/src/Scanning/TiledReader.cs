using System;
using System.Collections.Generic;

namespace TreeID.Scanning;

/// <summary>An upright box, in metres.</summary>
public readonly record struct Box(double MinX, double MinY, double MinZ, double MaxX, double MaxY, double MaxZ)
{
    public bool Contains(double x, double y, double z) =>
        x >= MinX && x < MaxX && y >= MinY && y < MaxY && z >= MinZ && z <= MaxZ;
}

/// <summary>Reads a scan one square at a time, because Revit limits the points it gives out for each request.</summary>
public static class TiledReader
{
    private const double TileSize = 10, SmallestTile = 0.6;

    public static List<Box> Tiles(Box area)
    {
        var tiles = new List<Box>();
        int columns = Math.Max(1, (int)Math.Ceiling((area.MaxX - area.MinX) / TileSize));
        int rows = Math.Max(1, (int)Math.Ceiling((area.MaxY - area.MinY) / TileSize));
        for (var r = 0; r < rows; r++)
        for (var c = 0; c < columns; c++)
            tiles.Add(area with
            {
                MinX = area.MinX + c * TileSize,
                MaxX = Math.Min(area.MaxX, area.MinX + (c + 1) * TileSize),
                MinY = area.MinY + r * TileSize,
                MaxY = Math.Min(area.MaxY, area.MinY + (r + 1) * TileSize),
            });
        return tiles;
    }

    /// <param name="read">Returns the points in a box, and never more than <paramref name="limit"/>.</param>
    /// <param name="add">Gets each point once.</param>
    public static void Read(Box tile, int limit, Func<Box, List<(double X, double Y, double Z)>> read, Action<double, double, double> add)
    {
        var points = read(tile);
        double width = tile.MaxX - tile.MinX, depth = tile.MaxY - tile.MinY;
        if (points.Count >= limit && Math.Max(width, depth) > SmallestTile)
        {
            // A full answer means some points were left out, so ask again for each quarter.
            double midX = tile.MinX + width / 2, midY = tile.MinY + depth / 2;
            Read(tile with { MaxX = midX, MaxY = midY }, limit, read, add);
            Read(tile with { MinX = midX, MaxY = midY }, limit, read, add);
            Read(tile with { MaxX = midX, MinY = midY }, limit, read, add);
            Read(tile with { MinX = midX, MinY = midY }, limit, read, add);
            return;
        }
        foreach (var (x, y, z) in points)
            if (tile.Contains(x, y, z)) add(x, y, z);
    }
}

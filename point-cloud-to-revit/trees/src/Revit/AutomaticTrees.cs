using System;
using System.Linq;
using Autodesk.Revit.DB;
using TreeID.Detection;
using TreeID.Scanning;

namespace TreeID.Revit;

/// <summary>Finds the trees and places them without a window, for the Automatic button.</summary>
public static class AutomaticTrees
{
    /// <param name="section">Searches only inside this box, or the whole scan when null.</param>
    /// <param name="doubtful">Places the trees of low confidence as well.</param>
    /// <param name="progress">Gets the parts done and their total, and returns false to stop.</param>
    /// <returns>
    /// How many trees were placed, how many were in the model already, and how many of those found are doubtful. Null when stopped.
    /// </returns>
    public static int[]? Run(Document document, PointCloudInstance cloud, BoundingBoxXYZ? section, bool doubtful, Func<int, int, bool> progress)
    {
        var scan = new ScanReader(cloud, section);
        var detector = new TreeDetector(new DetectionOptions());
        var tiles = TiledReader.Tiles(scan.Area);
        for (var i = 0; i < tiles.Count; i++)
        {
            if (!progress(i, tiles.Count)) return null;
            TiledReader.Read(tiles[i], ScanReader.Limit, box => scan.Read(box, TreeDetector.Spacing), detector.Add);
        }
        var trees = detector.Detect();
        var chosen = trees.Where(t => doubtful || t.Confidence != Confidence.Low).ToList();
        for (var i = 0; i < chosen.Count; i++)
        {
            if (!progress(i, chosen.Count)) return null;
            FindTreesWindow.MeasureTrunk(scan, chosen[i]);
        }
        var (placed, known) = chosen.Count == 0 ? (0, 0) : PlacedTrees.Place(document, chosen, scan);
        return new[] { placed, known, trees.Count(t => t.Confidence == Confidence.Low) };
    }
}

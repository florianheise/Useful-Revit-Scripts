using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using TreeID.Export;

namespace TreeID.Revit;

/// <summary>The Send to TreeID button.</summary>
public static class ExportCommand
{
    public static void Run(UIApplication application)
    {
        var document = application.ActiveUIDocument.Document;
        var trees = PlacedTrees.Read(document);
        var siteId = Notes.Read(document.ProjectInformation) is { } notes && notes.TryGetValue("SiteId", out var id) ? id : null;
        if (trees.Count == 0 || siteId == null)
        {
            TaskDialog.Show("TreeID", "There are no trees from TreeID in this model yet. Use Find trees first.");
            return;
        }

        var site = document.SiteLocation;
        double siteLatitude = site.Latitude * 180 / Math.PI, siteLongitude = site.Longitude * 180 / Math.PI;
        var location = document.ActiveProjectLocation;
        (double East, double North) Shared(XYZ p)
        {
            var position = location.GetProjectPosition(p);
            return (position.EastWest.ToMetres(), position.NorthSouth.ToMetres());
        }

        var onGrid = trees.All(t => MapGrid.LooksLikeGrid(Shared(t.Foot).East, Shared(t.Foot).North));
        // The grid repeats in every zone, so the zone has to come from the project's address.
        var zone = MapGrid.ZoneFor(siteLongitude);
        if (onGrid && zone is < 49 or > 56)
        {
            TaskDialog.Show("TreeID", "The model uses map grid coordinates, but its address isn't in Australia, so the grid zone isn't known. "
                                      + "Set the address with Manage > Location, then try again.");
            return;
        }
        var ask = new TaskDialog("TreeID")
        {
            MainInstruction = $"Send {trees.Count} {(trees.Count == 1 ? "tree" : "trees")} to TreeID",
            MainContent = onGrid
                ? $"Positions come from the model's shared coordinates, read as MGA zone {zone}."
                : string.Format(CultureInfo.CurrentCulture, "This model isn't on map grid coordinates, so positions are measured from its survey point, taken to be at the project address "
                    + "({0:0.0000}, {1:0.0000}). If that is only the suburb or city, the trees will keep their layout but sit in the wrong place on the map. "
                    + "Set the exact spot with Manage > Location first if you need it.", siteLatitude, siteLongitude),
            CommonButtons = TaskDialogCommonButtons.Ok | TaskDialogCommonButtons.Cancel,
            DefaultButton = TaskDialogResult.Ok,
        };
        if (ask.Show() != TaskDialogResult.Ok) return;

        (double Latitude, double Longitude) Place(XYZ p)
        {
            var (east, north) = Shared(p);
            if (onGrid) return MapGrid.ToLatLong(east, north, zone);
            var (originEast, originNorth) = Shared(BasePoint.GetSurveyPoint(document).Position);
            const double metresPerDegree = 111_320;
            return (siteLatitude + (north - originNorth) / metresPerDegree,
                siteLongitude + (east - originEast) / (metresPerDegree * Math.Cos(site.Latitude)));
        }

        var info = document.ProjectInformation;
        var name = string.IsNullOrWhiteSpace(info.Name) ? document.Title : info.Name;
        var save = new Microsoft.Win32.SaveFileDialog
        {
            Title = "Save trees for TreeID",
            Filter = "TreeID backup (*.json)|*.json",
            FileName = string.Concat($"{name} trees".Split(Path.GetInvalidFileNameChars())) + ".json",
        };
        if (save.ShowDialog() != true) return;

        var file = TreeIdFile.Write(siteId, name, info.Address ?? "", trees.Select(t =>
        {
            var (latitude, longitude) = Place(t.Foot);
            return new SiteTree
            {
                Id = t.Id, Tag = t.Tag, Latitude = latitude, Longitude = longitude, Accuracy = onGrid ? 2 : null,
                Height = t.Height, CrownWidth = t.CrownWidth, TrunkDiameter = t.TrunkDiameter, Confidence = t.Confidence, Found = t.Found,
            };
        }));
        try
        {
            File.WriteAllText(save.FileName, file, new UTF8Encoding(false));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            TaskDialog.Show("TreeID", $"The file could not be saved. {e.Message}");
            return;
        }
        TaskDialog.Show("TreeID", $"Saved {Path.GetFileName(save.FileName)}. Open TreeID on your phone or computer, choose Open a backup file, and pick this one. "
                                  + "Each tree is then on the map, ready to photograph and identify.");
    }
}

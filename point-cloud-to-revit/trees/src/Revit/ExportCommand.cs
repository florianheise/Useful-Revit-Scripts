using System;
using System.Diagnostics;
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
        var siteId = PlacedTrees.SiteNote(document, "SiteId");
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
            CommonButtons = TaskDialogCommonButtons.Cancel,
        };
        ask.AddCommandLink(TaskDialogCommandLinkId.CommandLink1, "Send directly",
            "Stores the trees, with the project's name and address, on your TreeID server. Anyone with the site's link can open them.");
        ask.AddCommandLink(TaskDialogCommandLinkId.CommandLink2, "Save as a file", "Open it in TreeID with Open a backup file. Names can't come back to the model this way.");
        ask.DefaultButton = TaskDialogResult.CommandLink1;
        var choice = ask.Show();
        if (choice is not (TaskDialogResult.CommandLink1 or TaskDialogResult.CommandLink2)) return;
        var direct = choice == TaskDialogResult.CommandLink1;

        var key = PlacedTrees.SiteNote(document, "Link");
        using (var transaction = new Transaction(document, "Prepare trees for TreeID"))
        {
            transaction.Start();
            PlacedTrees.TellCopiesApart(document);
            if (direct && key == null) PlacedTrees.SetSiteNote(document, "Link", key = TreeIdServer.NewKey());
            if (transaction.Commit() != TransactionStatus.Committed) return;
        }
        trees = PlacedTrees.Read(document);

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
        var file = TreeIdFile.Write(siteId, name, info.Address ?? "", trees.Select(t =>
        {
            var (latitude, longitude) = Place(t.Foot);
            return new SiteTree
            {
                Id = t.Id, Tag = t.Tag, Latitude = latitude, Longitude = longitude, Accuracy = onGrid ? 2 : null,
                Height = t.Height, CrownWidth = t.CrownWidth, TrunkDiameter = t.TrunkDiameter, Confidence = t.Confidence, Found = t.Found,
            };
        }));
        if (direct) Send(application, document, key!, file);
        else Save(name, file);
    }

    private static void Send(UIApplication application, Document document, string key, string file)
    {
        try
        {
            string? link = null;
            if (Connection.Use(application, server =>
                {
                    link = server.LinkTo(key);
                    return server.Send(key, file);
                }) is not { } site) return;
            var done = new TaskDialog("TreeID")
            {
                MainInstruction = "The trees are in TreeID",
                MainContent = UpdateCommand.Apply(document, site) + "\n\nIdentify them on site, then click Update from TreeID to bring the names into the model.",
                CommonButtons = TaskDialogCommonButtons.Close,
            };
            done.AddCommandLink(TaskDialogCommandLinkId.CommandLink1, "Open the site in TreeID", "It shows a code to open the site on your phone, under Open on another device.");
            if (done.Show() == TaskDialogResult.CommandLink1) Process.Start(new ProcessStartInfo(link!) { UseShellExecute = true });
        }
        catch (TreeIdException e)
        {
            TaskDialog.Show("TreeID", e.Message);
        }
    }

    private static void Save(string name, string file)
    {
        var save = new Microsoft.Win32.SaveFileDialog
        {
            Title = "Save trees for TreeID",
            Filter = "TreeID backup (*.json)|*.json",
            FileName = string.Concat($"{name} trees".Split(Path.GetInvalidFileNameChars())) + ".json",
        };
        if (save.ShowDialog() != true) return;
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

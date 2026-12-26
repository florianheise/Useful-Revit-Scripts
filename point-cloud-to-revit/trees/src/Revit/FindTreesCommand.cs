using System;
using System.Linq;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace TreeID.Revit;

/// <summary>The Find trees button.</summary>
public static class FindTreesCommand
{
    public static void Run(UIApplication application)
    {
        var view = application.ActiveUIDocument;
        var document = view.Document;
        var clouds = new FilteredElementCollector(document).OfClass(typeof(PointCloudInstance)).Cast<PointCloudInstance>().ToList();
        if (clouds.Count == 0)
        {
            TaskDialog.Show("TreeID", "This model has no point cloud. Link the scan first, with Insert > Point Cloud. "
                                      + "Revit takes .rcp and .rcs files, which ReCap makes from other scan formats.");
            return;
        }
        // Start from the scan that is selected, when there is one.
        var selected = view.Selection.GetElementIds();
        clouds = clouds.OrderByDescending(c => selected.Contains(c.Id)).ToList();
        var section = document.ActiveView is View3D { IsSectionBoxActive: true } v ? v.GetSectionBox() : null;

        var window = new FindTreesWindow(document, clouds, section);
        new System.Windows.Interop.WindowInteropHelper(window).Owner = application.MainWindowHandle;
        window.ShowDialog();
    }
}

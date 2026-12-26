using System.Collections.Generic;
using System.Linq;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using TreeID.Export;

namespace TreeID.Revit;

/// <summary>The Update from TreeID button.</summary>
public static class UpdateCommand
{
    public static void Run(UIApplication application)
    {
        var document = application.ActiveUIDocument.Document;
        if (PlacedTrees.Read(document).Count == 0 || PlacedTrees.SiteNote(document, "Link") is not { } key)
        {
            TaskDialog.Show("TreeID", "The trees in this model haven't been sent to TreeID yet. Use Send to TreeID first.");
            return;
        }
        try
        {
            if (Connection.Use(application, server => server.Fetch(key)) is not { } site) return;
            TaskDialog.Show("TreeID", Apply(document, site));
        }
        catch (TreeIdException e)
        {
            TaskDialog.Show("TreeID", e.NotShared ? "This site isn't shared with TreeID any more, so there is nothing to update from. Use Send to TreeID to share it again." : e.Message);
        }
    }

    /// <summary>Writes TreeID's names into the model's trees.</summary>
    /// <returns>What happened, to show.</returns>
    internal static string Apply(Document document, SharedSite site)
    {
        var known = site.Trees.ToDictionary(t => t.Id);
        var placed = PlacedTrees.Read(document);
        var matched = placed.Where(p => known.ContainsKey(p.Id)).Select(p => ((Element)p.Element, Tree: known[p.Id])).ToList();

        int changed;
        using (var transaction = new Transaction(document, "Update trees from TreeID"))
        {
            transaction.Start();
            changed = TreeFields.Write(document, matched);
            if (transaction.Commit() != TransactionStatus.Committed) return "Revit didn't accept the changes, so the trees were not updated.";
        }

        var ids = placed.Select(p => p.Id).ToHashSet();
        var deleted = placed.Where(p => site.Deleted.Contains(p.Id)).Select(p => $"T{p.Tag}").ToList();
        var extra = site.Trees.Count(t => !ids.Contains(t.Id));
        var lines = new List<string>
        {
            $"TreeID has names for {matched.Count(m => m.Tree.Named)} of the {placed.Count} {(placed.Count == 1 ? "tree" : "trees")} in this model. {(changed == 0 ? "The model was already up to date." : $"Updated {changed} {(changed == 1 ? "tree" : "trees")}.")}",
        };
        if (deleted.Count > 0) lines.Add($"Deleted in TreeID but still in the model: {string.Join(", ", deleted)}.");
        if (extra > 0) lines.Add($"TreeID also has {extra} {(extra == 1 ? "plant that isn't" : "plants that aren't")} in this model.");
        return string.Join("\n\n", lines);
    }
}

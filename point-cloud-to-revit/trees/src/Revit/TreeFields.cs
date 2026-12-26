using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Autodesk.Revit.DB;
using TreeID.Export;

namespace TreeID.Revit;

/// <summary>The fields that hold a tree's identification, shown under Identity Data and usable in schedules and tags.</summary>
internal static class TreeFields
{
    // Shared parameters are known by these ids, so they must never change.
    private static readonly (string Name, Guid Id, Func<Identification, string> Value)[] Fields =
    {
        ("Tree common name", new("6c0c2a5e-0f0b-4c39-9f0c-2d1b8f3f7a01"), t => t.CommonName),
        ("Tree scientific name", new("6c0c2a5e-0f0b-4c39-9f0c-2d1b8f3f7a02"), t => t.ScientificName),
        ("Tree plant family", new("6c0c2a5e-0f0b-4c39-9f0c-2d1b8f3f7a03"), t => t.PlantFamily),
        ("Tree origin", new("6c0c2a5e-0f0b-4c39-9f0c-2d1b8f3f7a04"), t => t.Origin),
        ("Tree identified by", new("6c0c2a5e-0f0b-4c39-9f0c-2d1b8f3f7a05"), t => t.IdentifiedBy),
        ("Tree verified by specialist", new("6c0c2a5e-0f0b-4c39-9f0c-2d1b8f3f7a06"), t => !t.Named ? "" : t.Verified ? "Yes" : "No"),
        ("Tree notes", new("6c0c2a5e-0f0b-4c39-9f0c-2d1b8f3f7a07"), t => t.Notes),
    };

    /// <summary>Writes what TreeID knows into the trees. Needs an open transaction.</summary>
    /// <returns>How many trees changed.</returns>
    public static int Write(Document document, IReadOnlyList<(Element Element, Identification Tree)> trees)
    {
        if (trees.Count == 0) return 0;
        Prepare(document, trees.Select(t => t.Element).ToList());
        var changed = 0;
        foreach (var (element, tree) in trees)
        {
            var different = false;
            foreach (var (_, id, value) in Fields)
            {
                var parameter = element.get_Parameter(id);
                if (parameter == null || parameter.IsReadOnly || (parameter.AsString() ?? "") == value(tree)) continue;
                parameter.Set(value(tree));
                different = true;
            }
            if (different) changed++;
        }
        return changed;
    }

    /// <summary>Adds the fields to the model's planting, unless it has them.</summary>
    private static void Prepare(Document document, List<Element> trees)
    {
        var missing = Fields.Where(f => trees.Any(t => t.get_Parameter(f.Id) == null)).ToList();
        if (missing.Count == 0) return;

        var application = document.Application;
        var categories = application.Create.NewCategorySet();
        foreach (var tree in trees)
            if (tree.Category != null) categories.Insert(tree.Category);

        // Revit only makes shared parameters from a file, so lend it an empty one and put the user's own back.
        var usual = application.SharedParametersFilename;
        var file = Path.GetTempFileName();
        try
        {
            application.SharedParametersFilename = file;
            var group = application.OpenSharedParameterFile().Groups.Create("TreeID");
            foreach (var (name, id, _) in missing)
            {
                Definition definition = SharedParameterElement.Lookup(document, id)?.GetDefinition()
                                        ?? group.Definitions.Create(new ExternalDefinitionCreationOptions(name, SpecTypeId.String.Text) { GUID = id });
                var bindings = document.ParameterBindings;
                // Someone may have given the field to other categories as well. Those keep it.
                if (bindings.Contains(definition) && bindings.get_Item(definition) is ElementBinding current)
                    foreach (Category category in current.Categories) categories.Insert(category);
                var binding = application.Create.NewInstanceBinding(categories);
                if (!bindings.Insert(definition, binding, GroupTypeId.IdentityData)) bindings.ReInsert(definition, binding, GroupTypeId.IdentityData);
            }
        }
        finally
        {
            application.SharedParametersFilename = usual;
            File.Delete(file);
        }
        document.Regenerate();
    }
}

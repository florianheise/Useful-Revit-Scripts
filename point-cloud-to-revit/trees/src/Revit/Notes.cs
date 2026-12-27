using System;
using System.Collections.Generic;
using System.Linq;
using Autodesk.Revit.DB;
using Autodesk.Revit.DB.ExtensibleStorage;

namespace TreeID.Revit;

/// <summary>Keeps TreeID's own details on Revit elements, as names and values saved inside the model.</summary>
internal static class Notes
{
    // Revit remembers this for good. Changing the fields needs a new number.
    private static readonly Guid SchemaId = new("0b3f0a52-5d0e-4a0c-9a53-6d1c6e6f4b27");

    public static void Write(Element element, Dictionary<string, string> values)
    {
        var entity = new Entity(GetSchema());
        entity.Set<IDictionary<string, string>>("Values", values);
        element.SetEntity(entity);
    }

    public static IDictionary<string, string>? Read(Element element)
    {
        var entity = element.GetEntity(GetSchema());
        return entity.IsValid() ? entity.Get<IDictionary<string, string>>("Values") : null;
    }

    private static Schema GetSchema()
    {
        if (Schema.Lookup(SchemaId) is { } known) return known;
        var builder = new SchemaBuilder(SchemaId);
        builder.SetSchemaName("TreeID");
        builder.SetReadAccessLevel(AccessLevel.Public);
        builder.SetWriteAccessLevel(AccessLevel.Public);
        builder.AddMapField("Values", typeof(string), typeof(string));
        return builder.Finish();
    }
}

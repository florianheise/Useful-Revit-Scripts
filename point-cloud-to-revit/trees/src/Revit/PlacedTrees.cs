using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Autodesk.Revit.DB;
using TreeID.Detection;

namespace TreeID.Revit;

/// <summary>A tree in the model, as TreeID placed it. Lengths are in metres, and the foot is in Revit's own feet.</summary>
internal sealed record PlacedTree(DirectShape Element, string Id, int Tag, XYZ Foot, double Height, double CrownWidth, double? TrunkDiameter, string Confidence, DateTime Found);

/// <summary>Draws trees in the model as simple solids of the measured size, and reads them back.</summary>
internal static class PlacedTrees
{
    private const string ApplicationId = "TreeID";
    /// <summary>Two trees closer than this are the same one found again, in metres.</summary>
    private const double SameTree = 1;

    /// <returns>How many were placed, and how many were left out because they are in the model already.</returns>
    public static (int Placed, int Known) Place(Document document, IEnumerable<DetectedTree> trees, ScanReader scan)
    {
        var known = Read(document);
        var tag = known.Select(t => t.Tag).DefaultIfEmpty(0).Max();
        var skipped = 0;
        var drawn = new List<(DirectShape Shape, XYZ Foot, Dictionary<string, string> Notes)>();

        using var transaction = new Transaction(document, "Place trees from scan");
        transaction.Start();
        if (SiteNote(document, "SiteId") == null) SetSiteNote(document, "SiteId", Guid.NewGuid().ToString());
        var crownMaterial = Material(document, "TreeID Crown", new Color(0x4C, 0x9A, 0x5F), 50);
        var trunkMaterial = Material(document, "TreeID Trunk", new Color(0x7A, 0x55, 0x36), 0);
        var planting = new ElementId(BuiltInCategory.OST_Planting);
        if (!DirectShape.IsValidCategoryId(planting, document)) planting = new ElementId(BuiltInCategory.OST_GenericModel);

        foreach (var tree in trees)
        {
            var foot = scan.ToModel(tree.X, tree.Y, tree.GroundZ);
            if (known.Any(k => Flat(k.Foot - foot).GetLength().ToMetres() < SameTree))
            {
                skipped++;
                continue;
            }
            tag++;
            var id = Guid.NewGuid().ToString();
            var shape = DirectShape.CreateElement(document, planting);
            shape.ApplicationId = ApplicationId;
            shape.ApplicationDataId = id;
            shape.SetShape(Solids(tree, foot, scan, crownMaterial, trunkMaterial));
            shape.Name = $"TreeID T{tag}";
            shape.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)?.Set($"T{tag}");
            shape.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)?.Set(Describe(tree));
            drawn.Add((shape, foot, new Dictionary<string, string>
            {
                ["Id"] = id,
                ["Tag"] = tag.ToString(CultureInfo.InvariantCulture),
                ["Height"] = Text(tree.Height),
                ["Crown"] = Text(tree.CrownWidth),
                ["Trunk"] = tree.TrunkDiameter is { } d ? Text(d) : "",
                ["Confidence"] = tree.Confidence.ToString(),
                ["Found"] = DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture),
            }));
        }

        // Revit works out where each shape is only when it regenerates, which is slow, so do it once for them all.
        document.Regenerate();
        foreach (var (shape, foot, notes) in drawn)
        {
            // From the middle of the drawn tree to its foot, so that moving the tree in Revit moves the foot with it.
            var toFoot = foot - Centre(shape);
            notes["FootX"] = Text(toFoot.X);
            notes["FootY"] = Text(toFoot.Y);
            notes["FootZ"] = Text(toFoot.Z);
            Notes.Write(shape, notes);
        }
        if (transaction.Commit() != TransactionStatus.Committed) throw new InvalidOperationException("Revit didn't accept the trees, so none were placed.");
        return (drawn.Count, skipped);
    }

    public static List<PlacedTree> Read(Document document)
    {
        var trees = new List<PlacedTree>();
        foreach (var shape in new FilteredElementCollector(document).OfClass(typeof(DirectShape)).Cast<DirectShape>())
        {
            if (shape.ApplicationId != ApplicationId || Notes.Read(shape) is not { } notes) continue;
            var foot = Centre(shape) + new XYZ(Number(notes["FootX"]), Number(notes["FootY"]), Number(notes["FootZ"]));
            trees.Add(new PlacedTree(shape, notes["Id"], int.Parse(notes["Tag"], CultureInfo.InvariantCulture), foot, Number(notes["Height"]),
                Number(notes["Crown"]), notes["Trunk"] == "" ? null : Number(notes["Trunk"]), notes["Confidence"],
                DateTime.Parse(notes["Found"], CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind)));
        }
        return trees.OrderBy(t => t.Tag).ThenBy(t => t.Element.Id.Value).ToList();
    }

    /// <summary>A tree copied in Revit carries the first one's id and number along. This gives each copy its own. Needs an open transaction.</summary>
    public static void TellCopiesApart(Document document)
    {
        var trees = Read(document);
        var used = new HashSet<string>();
        var highest = trees.Select(t => t.Tag).DefaultIfEmpty(0).Max();
        foreach (var tree in trees)
        {
            if (used.Add(tree.Id)) continue;
            var notes = new Dictionary<string, string>(Notes.Read(tree.Element)!)
            {
                ["Id"] = Guid.NewGuid().ToString(),
                ["Tag"] = (++highest).ToString(CultureInfo.InvariantCulture),
            };
            Notes.Write(tree.Element, notes);
            tree.Element.ApplicationDataId = notes["Id"];
            tree.Element.Name = $"TreeID T{highest}";
            tree.Element.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)?.Set($"T{highest}");
        }
    }

    /// <summary>A detail about the whole site, saved in the model, or null.</summary>
    public static string? SiteNote(Document document, string name) =>
        Notes.Read(document.ProjectInformation) is { } notes && notes.TryGetValue(name, out var value) ? value : null;

    /// <summary>Saves a detail about the whole site. Needs an open transaction.</summary>
    public static void SetSiteNote(Document document, string name, string value) =>
        Notes.Write(document.ProjectInformation, new Dictionary<string, string>(Notes.Read(document.ProjectInformation) ?? new Dictionary<string, string>()) { [name] = value });

    private static string Describe(DetectedTree tree) => string.Format(CultureInfo.InvariantCulture,
        "Height {0:0.0} m, crown {1:0.0} m, {2}. {3} confidence.", tree.Height, tree.CrownWidth,
        tree.TrunkDiameter is { } d ? $"trunk {d * 1000:0} mm at {TrunkFitter.BreastHeight:0.0} m" : "trunk not measured", tree.Confidence);

    private static XYZ Centre(Element element)
    {
        var box = element.get_BoundingBox(null);
        return (box.Min + box.Max) / 2;
    }

    private static XYZ Flat(XYZ v) => new(v.X, v.Y, 0);

    private static string Text(double value) => value.ToString("R", CultureInfo.InvariantCulture);

    private static double Number(string text) => double.Parse(text, CultureInfo.InvariantCulture);

    private static ElementId Material(Document document, string name, Color color, int transparency)
    {
        var existing = new FilteredElementCollector(document).OfClass(typeof(Material)).FirstOrDefault(m => m.Name == name);
        if (existing != null) return existing.Id;
        var id = Autodesk.Revit.DB.Material.Create(document, name);
        var material = (Material)document.GetElement(id);
        material.Color = color;
        material.Transparency = transparency;
        return id;
    }

    private static List<GeometryObject> Solids(DetectedTree tree, XYZ foot, ScanReader scan, ElementId crownMaterial, ElementId trunkMaterial)
    {
        var top = foot.Z + tree.Height.ToFeet();
        // Branches can start almost at the ground, but leave some trunk to see.
        var bottom = foot.Z + Math.Max(0.15 * tree.Height, Math.Min(tree.CrownBase, 0.7 * tree.Height)).ToFeet();
        var middle = new XYZ(scan.Origin.X + tree.CrownX.ToFeet(), scan.Origin.Y + tree.CrownY.ToFeet(), (top + bottom) / 2);
        var trunkRadius = ((tree.TrunkDiameter ?? Math.Max(0.1, tree.Height * 0.02)) / 2).ToFeet();
        return new List<GeometryObject>
        {
            Trunk(foot, middle, trunkRadius, trunkMaterial),
            Crown(middle, (tree.CrownWidth / 2).ToFeet(), (top - bottom) / 2, crownMaterial),
        };
    }

    /// <summary>A round trunk from the foot to the middle of the crown, leaning if it has to.</summary>
    private static Solid Trunk(XYZ foot, XYZ to, double radius, ElementId material)
    {
        var up = (to - foot).Normalize();
        var side = up.CrossProduct(Math.Abs(up.X) < 0.9 ? XYZ.BasisX : XYZ.BasisY).Normalize();
        var other = up.CrossProduct(side);
        var circle = CurveLoop.Create(new List<Curve>
        {
            Arc.Create(foot, radius, 0, Math.PI, side, other),
            Arc.Create(foot, radius, Math.PI, 2 * Math.PI, side, other),
        });
        return GeometryCreationUtilities.CreateExtrusionGeometry(new[] { circle }, up, foot.DistanceTo(to), new SolidOptions(material, ElementId.InvalidElementId));
    }

    /// <summary>An egg shape, drawn by spinning half of its outline around the upright axis.</summary>
    private static Solid Crown(XYZ middle, double radius, double halfHeight, ElementId material)
    {
        const int steps = 8;
        var outline = Enumerable.Range(0, steps + 1).Select(i =>
        {
            var angle = Math.PI * i / steps - Math.PI / 2;
            var outward = i is 0 or steps ? 0 : radius * Math.Cos(angle);
            return middle + new XYZ(outward, 0, halfHeight * Math.Sin(angle));
        }).ToList();
        var loop = new CurveLoop();
        for (var i = 0; i < steps; i++) loop.Append(Line.CreateBound(outline[i], outline[i + 1]));
        loop.Append(Line.CreateBound(outline[steps], outline[0]));
        return GeometryCreationUtilities.CreateRevolvedGeometry(new Frame(middle, XYZ.BasisX, XYZ.BasisY, XYZ.BasisZ), new[] { loop }, 0, 2 * Math.PI,
            new SolidOptions(material, ElementId.InvalidElementId));
    }
}

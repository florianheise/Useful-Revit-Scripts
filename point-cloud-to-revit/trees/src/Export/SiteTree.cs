using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace TreeID.Export;

/// <summary>A tree placed in the model, ready to leave it. Lengths are in metres.</summary>
public sealed class SiteTree
{
    public string Id { get; set; } = "";
    public int Tag { get; set; }
    public double Latitude { get; set; }
    public double Longitude { get; set; }
    /// <summary>How far off the position may be, in metres, or null when that isn't known.</summary>
    public double? Accuracy { get; set; }
    public double Height { get; set; }
    public double CrownWidth { get; set; }
    public double? TrunkDiameter { get; set; }
    public string Confidence { get; set; } = "";
    public DateTime Found { get; set; }
}

/// <summary>Writes the backup file that the TreeID web app restores.</summary>
public static class TreeIdFile
{
    public static string Write(string siteId, string siteName, string address, IEnumerable<SiteTree> trees)
    {
        var json = new StringBuilder("{\"format\":\"treeid-backup\",\"version\":1,\"site\":{");
        json.Append("\"id\":").Append(Text(siteId)).Append(",\"name\":").Append(Text(siteName))
            .Append(",\"address\":").Append(Text(address)).Append(",\"createdAt\":").Append(Time(DateTime.UtcNow)).Append("},\"plants\":[");
        var first = true;
        foreach (var t in trees)
        {
            if (!first) json.Append(',');
            first = false;
            json.Append("{\"id\":").Append(Text(t.Id)).Append(",\"siteId\":").Append(Text(siteId))
                .Append(",\"tag\":").Append(t.Tag)
                .Append(",\"species\":null,\"verified\":false,\"form\":\"tree\",\"origin\":\"unknown\"")
                .Append(",\"point\":{\"lat\":").Append(Number(t.Latitude, 7)).Append(",\"lng\":").Append(Number(t.Longitude, 7))
                .Append(",\"accuracy\":").Append(t.Accuracy is { } a ? Number(a, 0) : "null").Append('}')
                .Append(",\"heightM\":").Append(Number(t.Height, 1))
                .Append(",\"trunkMm\":").Append(t.TrunkDiameter is { } d ? Number(d * 1000, 0) : "null")
                .Append(",\"notes\":").Append(Text($"Found in a point cloud scan. Crown about {Number(t.CrownWidth, 1)} m wide. Detection confidence: {t.Confidence.ToLowerInvariant()}."))
                .Append(",\"createdAt\":").Append(Time(t.Found))
                // TreeID keeps whichever copy was edited last. The time the tree was found never changes,
                // so sending the same trees again can't undo a species someone has added since.
                .Append(",\"updatedAt\":").Append(Time(t.Found)).Append('}');
        }
        return json.Append("],\"photos\":[]}").ToString();
    }

    private static string Number(double value, int places) => Math.Round(value, places).ToString("0.#######", CultureInfo.InvariantCulture);

    private static string Time(DateTime t) =>
        Text(t.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture));

    private static string Text(string s)
    {
        var quoted = new StringBuilder("\"");
        foreach (var c in s)
        {
            if (c is '"' or '\\') quoted.Append('\\').Append(c);
            else if (c < ' ') quoted.Append("\\u").Append(((int)c).ToString("x4"));
            else quoted.Append(c);
        }
        return quoted.Append('"').ToString();
    }
}

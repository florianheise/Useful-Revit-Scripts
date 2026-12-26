using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;

namespace TreeID.Export;

/// <summary>What TreeID knows about one tree.</summary>
public sealed record Identification(string Id, string CommonName, string ScientificName, string PlantFamily, string Origin, string IdentifiedBy, bool Verified, string Notes)
{
    public bool Named => ScientificName != "";
}

/// <summary>Everything on a shared site: its trees, and the ids of those someone deleted in TreeID.</summary>
public sealed record SharedSite(List<Identification> Trees, HashSet<string> Deleted);

/// <summary>A refusal from TreeID, with a message fit to show.</summary>
public sealed class TreeIdException(string code, string message) : Exception(message)
{
    /// <summary>The access code is missing or wrong.</summary>
    public bool NeedsCode => code == "access_code";
    /// <summary>The site was never sent, or someone stopped sharing it.</summary>
    public bool NotShared => code == "not_shared";
}

/// <summary>Exchanges trees with the TreeID app's server. Each shared site has a secret key, which is what gives access to it.</summary>
public sealed class TreeIdServer(string address, string accessCode)
{
    private static readonly HttpClient Client = new() { Timeout = TimeSpan.FromSeconds(60) };

    public static string NewKey() => RandomNumberGenerator.GetHexString(32, lowercase: true);

    /// <summary>The app's address without anything after the host, or null when it isn't a safe web address.</summary>
    public static string? CleanAddress(string text)
    {
        text = text.Trim();
        if (text != "" && !text.Contains("://")) text = "https://" + text;
        return Uri.TryCreate(text, UriKind.Absolute, out var uri) && (uri.Scheme == "https" || (uri.Scheme == "http" && uri.IsLoopback))
            ? uri.GetLeftPart(UriPartial.Authority)
            : null;
    }

    public string LinkTo(string key) => $"{address}/#/link/{key}";

    /// <param name="file">What <see cref="TreeIdFile.Write"/> made. Shares the site if it isn't yet.</param>
    public SharedSite Send(string key, string file) => Exchange(key, file, create: true);

    /// <summary>Asks for the site without changing it.</summary>
    public SharedSite Fetch(string key) => Exchange(key, "{}", create: false);

    private SharedSite Exchange(string key, string body, bool create)
    {
        var request = new HttpRequestMessage(HttpMethod.Post, address + "/api/site") { Content = new StringContent(body, Encoding.UTF8, "application/json") };
        request.Headers.Add("X-Site-Key", key);
        if (create)
        {
            request.Headers.Add("X-Create", "1");
            // Headers only carry plain letters, and no access code can have any others.
            if (accessCode != "") request.Headers.TryAddWithoutValidation("X-Access-Code", accessCode);
        }
        string answer;
        bool ok;
        try
        {
            // On another thread, because Revit's own would wait for itself.
            (ok, answer) = Task.Run(async () =>
            {
                using var response = await Client.SendAsync(request);
                return (response.IsSuccessStatusCode, await response.Content.ReadAsStringAsync());
            }).GetAwaiter().GetResult();
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException)
        {
            throw new TreeIdException("offline", $"TreeID could not be reached at {address}. Check the internet connection and try again.");
        }
        return Read(ok, answer);
    }

    public static SharedSite Read(bool ok, string answer)
    {
        try
        {
            using var json = JsonDocument.Parse(answer);
            var root = json.RootElement;
            if (!ok)
            {
                var error = root.GetProperty("error");
                var code = Text(error, "code");
                throw new TreeIdException(code, code == "not_found"
                    ? "The TreeID app at this address is an older version that can't receive trees. Save them as a file instead, or update the app."
                    : Text(error, "message"));
            }
            return new SharedSite(root.GetProperty("plants").EnumerateArray().Select(Tree).ToList(),
                root.GetProperty("deleted").EnumerateArray().Select(d => Text(d, "id")).ToHashSet());
        }
        catch (Exception e) when (e is JsonException or KeyNotFoundException or InvalidOperationException)
        {
            throw new TreeIdException("unknown", "TreeID sent an answer that could not be read. Check that the address is the TreeID app's.");
        }
    }

    private static Identification Tree(JsonElement plant)
    {
        var species = plant.GetProperty("species");
        var known = species.ValueKind == JsonValueKind.Object;
        var by = "";
        if (known)
            by = species.TryGetProperty("score", out var score) && score.ValueKind == JsonValueKind.Number
                ? string.Format(CultureInfo.InvariantCulture, "{0}, {1:0}%",
                    species.TryGetProperty("offline", out var offline) && offline.ValueKind == JsonValueKind.True ? "Offline database" : "Pl@ntNet", score.GetDouble() * 100)
                : "Entered by hand";
        var origin = Text(plant, "origin");
        return new Identification(Text(plant, "id"), known ? Text(species, "commonName") : "", known ? Text(species, "scientificName") : "",
            known ? Text(species, "family") : "", origin is "" or "unknown" ? "" : char.ToUpperInvariant(origin[0]) + origin[1..], by,
            plant.TryGetProperty("verified", out var verified) && verified.ValueKind == JsonValueKind.True, Text(plant, "notes"));
    }

    private static string Text(JsonElement parent, string name) =>
        parent.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString()! : "";
}

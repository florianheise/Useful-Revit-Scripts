using System;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using Autodesk.Revit.UI;
using TreeID.Export;
using TextBox = System.Windows.Controls.TextBox;

namespace TreeID.Revit;

/// <summary>Where the TreeID app is, kept for this Windows user and not in the model.</summary>
internal sealed record Connection(string Address, string AccessCode)
{
    private static string PathToFile => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PointCloudToRevit", "treeid.json");

    public TreeIdServer Open() => new(Address, AccessCode);

    private static Connection? Saved()
    {
        try
        {
            return JsonSerializer.Deserialize<Connection>(File.ReadAllText(PathToFile)) is { Address: { } address } saved
                   && TreeIdServer.CleanAddress(address) is { } clean
                ? new Connection(clean, saved.AccessCode ?? "")
                : null;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException)
        {
            return null;
        }
    }

    /// <summary>Talks to TreeID, asking for the address or the access code when it has to.</summary>
    /// <returns>Null when the user gave up.</returns>
    public static T? Use<T>(UIApplication application, Func<TreeIdServer, T> talk) where T : class
    {
        var connection = Saved() ?? Ask(application, null, "");
        while (connection != null)
        {
            try
            {
                return talk(connection.Open());
            }
            catch (TreeIdException e) when (e.NeedsCode)
            {
                connection = Ask(application, connection, connection.AccessCode == "" ? "This TreeID app needs its access code." : "That access code was not accepted.");
            }
        }
        return null;
    }

    private static Connection? Ask(UIApplication application, Connection? now, string message)
    {
        var address = new TextBox { Text = now?.Address ?? "", Padding = new Thickness(3), Margin = new Thickness(0, 0, 0, 12) };
        var code = new TextBox { Text = now?.AccessCode ?? "", Padding = new Thickness(3) };
        var body = new StackPanel();
        if (message != "") body.Children.Add(Look.Text(message));
        body.Children.Add(Look.Text("Address of your TreeID app", strong: true));
        body.Children.Add(address);
        body.Children.Add(Look.Text("Access code, if it has one", strong: true));
        body.Children.Add(code);

        var window = new Window { Title = "Connect to TreeID", Width = 460, SizeToContent = SizeToContent.Height, ResizeMode = ResizeMode.NoResize };
        Connection? result = null;
        var connect = Look.Button("Connect", main: true);
        connect.Click += (_, _) =>
        {
            if (TreeIdServer.CleanAddress(address.Text) is not { } clean)
            {
                MessageBox.Show(window, "Enter the address you open TreeID at, starting with https://.", "TreeID");
                address.Focus();
                return;
            }
            result = new Connection(clean, code.Text.Trim());
            window.Close();
        };
        var cancel = Look.Button("Cancel");
        cancel.IsCancel = true;
        Look.Arrange(window, body, connect, cancel);
        new WindowInteropHelper(window).Owner = application.MainWindowHandle;
        window.ShowDialog();
        if (result == null) return null;
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(PathToFile)!);
            File.WriteAllText(PathToFile, JsonSerializer.Serialize(result));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // It still works this time, and asks again the next.
        }
        return result;
    }
}

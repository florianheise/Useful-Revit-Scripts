using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace TreeID.Revit;

/// <summary>The few pieces the add-on's windows are made of.</summary>
internal static class Look
{
    public static TextBlock Text(string text, bool strong = false) => new()
    {
        Text = text,
        TextWrapping = TextWrapping.Wrap,
        FontWeight = strong ? FontWeights.SemiBold : FontWeights.Normal,
        Margin = new Thickness(0, 0, 0, 6),
    };

    public static Button Button(string text, bool main = false) => new()
    {
        Content = text,
        MinWidth = 96,
        Padding = new Thickness(12, 5, 12, 5),
        Margin = new Thickness(8, 0, 0, 0),
        IsDefault = main,
        FontWeight = main ? FontWeights.SemiBold : FontWeights.Normal,
    };

    /// <summary>A window with its buttons in a row at the bottom.</summary>
    public static void Arrange(Window window, UIElement body, params Button[] buttons)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 14, 0, 0) };
        foreach (var button in buttons) row.Children.Add(button);
        var dock = new DockPanel { Margin = new Thickness(16) };
        DockPanel.SetDock(row, Dock.Bottom);
        dock.Children.Add(row);
        dock.Children.Add(body);
        window.Content = dock;
        window.Background = SystemColors.WindowBrush;
        window.WindowStartupLocation = WindowStartupLocation.CenterOwner;
        window.ShowInTaskbar = false;
        TextOptions.SetTextFormattingMode(window, TextFormattingMode.Display);
    }
}

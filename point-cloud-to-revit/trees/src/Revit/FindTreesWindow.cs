using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Threading;
using Autodesk.Revit.DB;
using TreeID.Detection;
using TreeID.Scanning;
using Binding = System.Windows.Data.Binding;
using Grid = System.Windows.Controls.Grid;

namespace TreeID.Revit;

/// <summary>Asks what to search, shows progress, then lists the trees to place.</summary>
/// <remarks>
/// Revit only answers on its own thread, and only while the command runs. The scan is therefore read here a square at a
/// time, giving the window a turn in between, and the searching runs on another thread.
/// </remarks>
internal sealed class FindTreesWindow : Window
{
    private readonly Document _document;
    private readonly ComboBox _scan;
    private readonly CheckBox _inSection;
    private readonly TextBox _minHeight;
    private readonly BoundingBoxXYZ? _section;
    private CancellationTokenSource? _work;

    public FindTreesWindow(Document document, List<PointCloudInstance> clouds, BoundingBoxXYZ? section)
    {
        _document = document;
        _section = section;
        Title = "Find trees in a point cloud";
        Width = 460;
        SizeToContent = SizeToContent.Height;
        ResizeMode = ResizeMode.NoResize;

        _scan = new ComboBox { Margin = new Thickness(0, 0, 0, 12), ItemsSource = clouds, DisplayMemberPath = nameof(Element.Name), SelectedIndex = 0 };
        _inSection = new CheckBox
        {
            Content = "Search only inside this view's section box",
            IsChecked = section != null,
            IsEnabled = section != null,
            Margin = new Thickness(0, 0, 0, 4),
        };
        _minHeight = new TextBox { Text = new DetectionOptions().MinHeight.ToString(CultureInfo.CurrentCulture), Width = 56, Padding = new Thickness(3) };
        var height = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 10, 0, 0) };
        height.Children.Add(new TextBlock { Text = "Leave out plants shorter than", VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0) });
        height.Children.Add(_minHeight);
        height.Children.Add(new TextBlock { Text = "metres", VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(8, 0, 0, 0) });

        var body = new StackPanel();
        body.Children.Add(Look.Text("Point cloud", strong: true));
        body.Children.Add(_scan);
        body.Children.Add(_inSection);
        if (section == null) body.Children.Add(Look.Text("To search part of a large scan, open a 3D view, turn on its section box and start again."));
        body.Children.Add(height);

        var find = Look.Button("Find trees", main: true);
        find.Click += async (_, _) => await Find();
        var cancel = Look.Button("Cancel");
        cancel.IsCancel = true;
        Look.Arrange(this, body, find, cancel);
        Closing += OnClosing;
    }

    private void OnClosing(object? sender, CancelEventArgs e)
    {
        if (_work == null) return;
        // Let the work stop first. It closes the window once it has.
        e.Cancel = true;
        _work.Cancel();
    }

    private async Task Find()
    {
        if (!double.TryParse(_minHeight.Text, NumberStyles.Float, CultureInfo.CurrentCulture, out var minHeight) || minHeight is < 1 or > 50)
        {
            MessageBox.Show(this, "Enter a height from 1 to 50 metres.", "TreeID");
            _minHeight.Focus();
            return;
        }
        var cloud = (PointCloudInstance)_scan.SelectedItem;
        var section = _inSection.IsChecked == true ? _section : null;

        var status = Look.Text("Reading the scan");
        var bar = new ProgressBar { Height = 14, Minimum = 0, Maximum = 1 };
        var panel = new StackPanel();
        panel.Children.Add(status);
        panel.Children.Add(bar);
        var stop = Look.Button("Cancel");
        stop.IsCancel = true;
        Look.Arrange(this, panel, stop);

        _work = new CancellationTokenSource();
        var cancel = _work.Token;
        ScanReader? scan = null;
        List<DetectedTree>? trees = null;
        try
        {
            scan = new ScanReader(cloud, section);
            var detector = new TreeDetector(new DetectionOptions { MinHeight = minHeight });
            var tiles = TiledReader.Tiles(scan.Area);
            for (var i = 0; i < tiles.Count; i++)
            {
                bar.Value = (double)i / tiles.Count;
                await Dispatcher.Yield(DispatcherPriority.Background);
                cancel.ThrowIfCancellationRequested();
                TiledReader.Read(tiles[i], ScanReader.Limit, box => scan.Read(box, TreeDetector.Spacing), detector.Add);
            }

            bar.IsIndeterminate = true;
            var progress = new Progress<string>(text => status.Text = text);
            trees = await Task.Run(() => detector.Detect(progress, cancel), cancel);

            bar.IsIndeterminate = false;
            for (var i = 0; i < trees.Count; i++)
            {
                status.Text = $"Measuring trunk {i + 1} of {trees.Count}";
                bar.Value = (double)i / trees.Count;
                await Dispatcher.Yield(DispatcherPriority.Background);
                cancel.ThrowIfCancellationRequested();
                MeasureTrunk(scan, trees[i]);
            }
        }
        catch (OperationCanceledException)
        {
            trees = null;
        }
        catch (Exception e)
        {
            trees = null;
            MessageBox.Show(this, e.Message, "TreeID", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
        _work.Dispose();
        _work = null;
        if (scan == null || trees == null) Close();
        else ShowTrees(scan, trees);
    }

    internal static void MeasureTrunk(ScanReader scan, DetectedTree tree)
    {
        if (!tree.TrunkSeen) return;
        var box = new Box(tree.X - TrunkFitter.Reach, tree.Y - TrunkFitter.Reach, tree.GroundZ + TrunkFitter.From,
            tree.X + TrunkFitter.Reach, tree.Y + TrunkFitter.Reach, tree.GroundZ + TrunkFitter.To);
        tree.TrunkDiameter = TrunkFitter.Measure(scan.Read(box, 0.005), tree.X, tree.Y, tree.GroundZ);
    }

    private void ShowTrees(ScanReader scan, List<DetectedTree> trees)
    {
        if (trees.Count == 0)
        {
            var close = Look.Button("Close", main: true);
            close.IsCancel = true;
            Look.Arrange(this, Look.Text("No trees were found. Check that the scan covers the ground around the trees as well as the trees themselves."), close);
            return;
        }

        var rows = trees.OrderByDescending(t => t.Confidence).ThenByDescending(t => t.Height).Select(t => new Row(t)).ToList();
        var table = new DataGrid
        {
            ItemsSource = rows,
            AutoGenerateColumns = false,
            CanUserAddRows = false,
            CanUserDeleteRows = false,
            HeadersVisibility = DataGridHeadersVisibility.Column,
            GridLinesVisibility = DataGridGridLinesVisibility.Horizontal,
            HorizontalGridLinesBrush = SystemColors.ControlLightBrush,
            Background = SystemColors.WindowBrush,
        };
        // One click on the box is enough. A normal checkbox column needs a first click to select the row.
        var box = new FrameworkElementFactory(typeof(CheckBox));
        box.SetBinding(System.Windows.Controls.Primitives.ToggleButton.IsCheckedProperty,
            new Binding(nameof(Row.Place)) { Mode = BindingMode.TwoWay, UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged });
        box.SetValue(HorizontalAlignmentProperty, HorizontalAlignment.Center);
        table.Columns.Add(new DataGridTemplateColumn { Header = "Place", CellTemplate = new DataTemplate { VisualTree = box } });
        void Column(string header, string path, string? format = null) => table.Columns.Add(new DataGridTextColumn
        {
            Header = header,
            Binding = new Binding(path) { StringFormat = format, TargetNullValue = "not measured" },
            IsReadOnly = true,
            Width = new DataGridLength(1, DataGridLengthUnitType.Star),
        });
        Column("Confidence", nameof(Row.Confidence));
        Column("Height (m)", nameof(Row.Height), "0.0");
        Column("Crown (m)", nameof(Row.Crown), "0.0");
        Column("Trunk (mm)", nameof(Row.Trunk), "0");

        var body = new DockPanel();
        var intro = Look.Text($"{rows.Count} possible {(rows.Count == 1 ? "tree" : "trees")} found. Low-confidence ones start unticked, because walls, signs and shrubs can look like trees. "
                              + "After placing, check the trees against the scan in a 3D view, and delete any that are wrong.");
        DockPanel.SetDock(intro, Dock.Top);
        body.Children.Add(intro);
        body.Children.Add(table);

        var place = Look.Button("Place ticked trees", main: true);
        place.Click += (_, _) => Place(scan, rows.Where(r => r.Place).Select(r => r.Tree).ToList());
        var cancel = Look.Button("Cancel");
        cancel.IsCancel = true;
        SizeToContent = SizeToContent.Manual;
        ResizeMode = ResizeMode.CanResize;
        Width = 560;
        Height = 520;
        Look.Arrange(this, body, place, cancel);
    }

    private void Place(ScanReader scan, List<DetectedTree> trees)
    {
        if (trees.Count == 0)
        {
            MessageBox.Show(this, "Tick at least one tree to place.", "TreeID");
            return;
        }
        try
        {
            var (placed, known) = PlacedTrees.Place(_document, trees, scan);
            MessageBox.Show(this, $"{placed} {(placed == 1 ? "tree" : "trees")} placed."
                                  + (known > 0 ? $" {known} left out because the model already has a tree there." : "")
                                  + (placed > 0 ? " Use Send to TreeID when you are ready to identify them on site." : ""), "TreeID");
        }
        catch (Exception e)
        {
            MessageBox.Show(this, e.Message, "TreeID", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
        Close();
    }

    private sealed class Row
    {
        public Row(DetectedTree tree)
        {
            Tree = tree;
            Place = tree.Confidence != Detection.Confidence.Low;
        }

        public DetectedTree Tree { get; }
        public bool Place { get; set; }
        public Confidence Confidence => Tree.Confidence;
        public double Height => Tree.Height;
        public double Crown => Tree.CrownWidth;
        public double? Trunk => Tree.TrunkDiameter * 1000;
    }
}

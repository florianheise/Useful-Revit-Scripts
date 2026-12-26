namespace TreeID.Tests;

/// <summary>Makes scans of simple sites whose trees have known sizes.</summary>
internal sealed class Scene(Func<double, double, double> ground)
{
    private readonly Random _random = new(7);

    public List<(double X, double Y, double Z)> Points { get; } = [];

    public Scene Ground(double size)
    {
        for (var x = 0.0; x < size; x += 0.08)
        for (var y = 0.0; y < size; y += 0.08)
            Add(x, y, ground(x, y));
        return this;
    }

    public Scene Tree(double x, double y, double height, double trunk, double crown, bool trunkSeen = true)
    {
        var z = ground(x, y);
        var half = height * 0.3;
        if (trunkSeen)
            for (var h = 0.0; h < height - half; h += 0.02)
            for (var a = 0.0; a < 2 * Math.PI; a += 0.12)
                Add(x + trunk / 2 * Math.Cos(a), y + trunk / 2 * Math.Sin(a), z + h);
        for (var i = 0; i < 1500 * crown * crown / 4 * half / 2; i++)
        {
            // Leaves fill an ellipsoid whose top is the top of the tree.
            double u = Between(-1, 1), v = Between(-1, 1), w = Between(-1, 1);
            if (u * u + v * v + w * w <= 1) Add(x + u * crown / 2, y + v * crown / 2, z + height - half + w * half);
        }
        return this;
    }

    public Scene Building(double x, double y, double width, double depth, double height)
    {
        var z = ground(x, y);
        for (var h = 0.0; h < height; h += 0.05)
        {
            for (var a = 0.0; a < width; a += 0.05)
            {
                Add(x + a, y, z + h);
                Add(x + a, y + depth, z + h);
            }
            for (var a = 0.0; a < depth; a += 0.05)
            {
                Add(x, y + a, z + h);
                Add(x + width, y + a, z + h);
            }
        }
        for (var a = 0.0; a < width; a += 0.05)
        for (var b = 0.0; b < depth; b += 0.05)
            Add(x + a, y + b, z + height);
        return this;
    }

    public Scene LampPost(double x, double y, double height)
    {
        var z = ground(x, y);
        for (var h = 0.0; h < height; h += 0.02)
        for (var a = 0.0; a < 2 * Math.PI; a += 0.5)
            Add(x + 0.08 * Math.Cos(a), y + 0.08 * Math.Sin(a), z + h);
        for (var a = 0.0; a < 1.5; a += 0.02) Add(x + a, y, z + height);
        return this;
    }

    private void Add(double x, double y, double z) =>
        Points.Add((x + Between(-0.004, 0.004), y + Between(-0.004, 0.004), z + Between(-0.004, 0.004)));

    private double Between(double low, double high) => low + _random.NextDouble() * (high - low);
}

using System;

namespace TreeID.Detection;

internal static class SymmetricMatrix
{
    /// <summary>The three spreads of a 3 by 3 covariance, smallest first, and the direction of the smallest.</summary>
    public static void Eigen(double a, double b, double c, double d, double e, double f,
        out double small, out double middle, out double large, out double x, out double y, out double z)
    {
        var mean = (a + d + f) / 3;
        double p = a - mean, q = d - mean, r = f - mean;
        var scale = Math.Sqrt((p * p + q * q + r * r + 2 * (b * b + c * c + e * e)) / 6);
        if (scale < 1e-12)
        {
            small = middle = large = mean;
            x = y = 0;
            z = 1;
            return;
        }
        var det = p * (q * r - e * e) - b * (b * r - e * c) + c * (b * e - q * c);
        var angle = Math.Acos(Math.Max(-1, Math.Min(1, det / (2 * scale * scale * scale)))) / 3;
        large = mean + 2 * scale * Math.Cos(angle);
        small = mean + 2 * scale * Math.Cos(angle + 2 * Math.PI / 3);
        middle = 3 * mean - large - small;

        // The direction is at right angles to every row of (matrix - small), so cross the pair that is least parallel.
        double[] rows = { a - small, b, c, b, d - small, e, c, e, f - small };
        double best = -1;
        x = y = 0;
        z = 1;
        for (var i = 0; i < 3; i++)
        {
            int u = 3 * i, v = 3 * ((i + 1) % 3);
            var cx = rows[u + 1] * rows[v + 2] - rows[u + 2] * rows[v + 1];
            var cy = rows[u + 2] * rows[v] - rows[u] * rows[v + 2];
            var cz = rows[u] * rows[v + 1] - rows[u + 1] * rows[v];
            var length = cx * cx + cy * cy + cz * cz;
            if (length <= best) continue;
            best = length;
            if (length < 1e-24) continue;
            length = Math.Sqrt(length);
            x = cx / length;
            y = cy / length;
            z = cz / length;
        }
    }
}

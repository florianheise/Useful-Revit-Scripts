using System;

namespace TreeID.Detection;

/// <summary>
/// The bare ground under the scan. It takes the lowest point in each half-metre square, removes whatever stands up
/// from its surroundings (buildings, cars, bushes), and fills the holes that leaves.
/// </summary>
public sealed class GroundModel
{
    private const double Cell = 0.5;
    /// <summary>Half-widths of the shapes removed, in cells. The last one clears roofs up to 40 m across.</summary>
    private static readonly int[] Windows = { 1, 2, 4, 8, 16, 28, 40 };
    private const double Slope = 0.2;

    private readonly double _minX, _minY;
    private readonly int _columns, _rows;
    private readonly float[] _z;

    public GroundModel(VoxelGrid grid)
    {
        double maxX = double.MinValue, maxY = double.MinValue;
        _minX = _minY = double.MaxValue;
        for (var i = 0; i < grid.Count; i++)
        {
            _minX = Math.Min(_minX, grid.X(i));
            _minY = Math.Min(_minY, grid.Y(i));
            maxX = Math.Max(maxX, grid.X(i));
            maxY = Math.Max(maxY, grid.Y(i));
        }
        _columns = (int)((maxX - _minX) / Cell) + 1;
        _rows = (int)((maxY - _minY) / Cell) + 1;
        if ((long)_columns * _rows > 100_000_000)
            throw new InvalidOperationException("The scan covers too large an area to search at once. Search part of it.");

        _z = new float[_columns * _rows];
        Clear(_z);
        for (var i = 0; i < grid.Count; i++)
        {
            var c = CellAt(grid.X(i), grid.Y(i));
            var z = (float)grid.Z(i);
            if (float.IsNaN(_z[c]) || z < _z[c]) _z[c] = z;
        }
        DropStrayLows();
        var surface = (float[])_z.Clone();
        Fill(surface, _columns, _rows);

        foreach (var w in Windows)
        {
            var opened = Slide(Slide(surface, w, lowest: true), w, lowest: false);
            for (var c = 0; c < _z.Length; c++)
                if (surface[c] - opened[c] > Slope * w * Cell + 0.1) _z[c] = float.NaN;
            surface = opened;
        }
        Fill(_z, _columns, _rows);
    }

    public double At(double x, double y)
    {
        var u = Math.Max(0, Math.Min(_columns - 1.001, (x - _minX) / Cell - 0.5));
        var v = Math.Max(0, Math.Min(_rows - 1.001, (y - _minY) / Cell - 0.5));
        int c = (int)u, r = (int)v;
        int c1 = Math.Min(c + 1, _columns - 1), r1 = Math.Min(r + 1, _rows - 1);
        double fu = u - c, fv = v - r;
        return (_z[r * _columns + c] * (1 - fu) + _z[r * _columns + c1] * fu) * (1 - fv)
             + (_z[r1 * _columns + c] * (1 - fu) + _z[r1 * _columns + c1] * fu) * fv;
    }

    private int CellAt(double x, double y) =>
        Math.Min(_rows - 1, (int)((y - _minY) / Cell)) * _columns + Math.Min(_columns - 1, (int)((x - _minX) / Cell));

    private static void Clear(float[] a)
    {
        for (var i = 0; i < a.Length; i++) a[i] = float.NaN;
    }

    /// <summary>Reflections off glass and wet ground leave a few points well below the real surface.</summary>
    private void DropStrayLows()
    {
        var before = (float[])_z.Clone();
        var near = new float[25];
        for (var r = 0; r < _rows; r++)
        for (var c = 0; c < _columns; c++)
        {
            var z = before[r * _columns + c];
            if (float.IsNaN(z)) continue;
            var n = 0;
            for (var dr = -2; dr <= 2; dr++)
            for (var dc = -2; dc <= 2; dc++)
            {
                int rr = r + dr, cc = c + dc;
                if (rr < 0 || cc < 0 || rr >= _rows || cc >= _columns) continue;
                var other = before[rr * _columns + cc];
                if (!float.IsNaN(other)) near[n++] = other;
            }
            Array.Sort(near, 0, n);
            // On a slope the surroundings go down as well as up, so compare with the low side and not the middle.
            if (n >= 5 && z < near[n / 5] - 0.7) _z[r * _columns + c] = float.NaN;
        }
    }

    /// <summary>Fills holes from a stack of ever coarser averages, which keeps slopes running across them.</summary>
    private static void Fill(float[] z, int columns, int rows)
    {
        if (columns == 1 && rows == 1) return;
        int halfC = (columns + 1) / 2, halfR = (rows + 1) / 2;
        var coarse = new float[halfC * halfR];
        var holes = false;
        for (var r = 0; r < halfR; r++)
        for (var c = 0; c < halfC; c++)
        {
            float sum = 0;
            var n = 0;
            for (var k = 0; k < 4; k++)
            {
                int rr = 2 * r + k / 2, cc = 2 * c + k % 2;
                if (rr >= rows || cc >= columns) continue;
                var v = z[rr * columns + cc];
                if (float.IsNaN(v)) holes = true;
                else
                {
                    sum += v;
                    n++;
                }
            }
            coarse[r * halfC + c] = n > 0 ? sum / n : float.NaN;
        }
        if (!holes) return;
        Fill(coarse, halfC, halfR);
        for (var r = 0; r < rows; r++)
        for (var c = 0; c < columns; c++)
        {
            if (!float.IsNaN(z[r * columns + c])) continue;
            // Blend the four nearest coarse cells, three parts to one.
            int r0 = r / 2, c0 = c / 2;
            var r1 = Math.Max(0, Math.Min(halfR - 1, r0 + (r % 2 == 0 ? -1 : 1)));
            var c1 = Math.Max(0, Math.Min(halfC - 1, c0 + (c % 2 == 0 ? -1 : 1)));
            z[r * columns + c] = (9 * coarse[r0 * halfC + c0] + 3 * coarse[r0 * halfC + c1]
                                  + 3 * coarse[r1 * halfC + c0] + coarse[r1 * halfC + c1]) / 16;
        }
    }

    private float[] Slide(float[] a, int w, bool lowest)
    {
        var across = new float[a.Length];
        var result = new float[a.Length];
        for (var r = 0; r < _rows; r++) SlideLine(a, across, r * _columns, 1, _columns, w, lowest);
        for (var c = 0; c < _columns; c++) SlideLine(across, result, c, _columns, _rows, w, lowest);
        return result;
    }

    /// <summary>The lowest or highest value within w cells, using a queue so that wide windows cost no more.</summary>
    private static void SlideLine(float[] a, float[] result, int start, int step, int n, int w, bool lowest)
    {
        var queue = new int[n];
        int head = 0, tail = 0, next = 0;
        for (var i = 0; i < n; i++)
        {
            for (; next < n && next <= i + w; next++)
            {
                var v = a[start + next * step];
                while (tail > head && (lowest ? a[start + queue[tail - 1] * step] >= v : a[start + queue[tail - 1] * step] <= v)) tail--;
                queue[tail++] = next;
            }
            while (queue[head] < i - w) head++;
            result[start + i * step] = a[start + queue[head] * step];
        }
    }
}

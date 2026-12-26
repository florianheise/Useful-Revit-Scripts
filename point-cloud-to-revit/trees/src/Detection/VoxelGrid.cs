using System;

namespace TreeID.Detection;

/// <summary>
/// Thins a scan to one averaged point for each small cube of space, so that dense and sparse areas count equally.
/// Points can be added a block at a time, so the whole scan is never held in memory.
/// </summary>
public sealed class VoxelGrid
{
    private const int Offset = 1 << 20;
    private const long Mask = (1L << 21) - 1;

    private long[] _slots = new long[1 << 16];
    private int[] _slotIndex = new int[1 << 16];
    private long[] _keys = new long[1 << 15];
    private double[] _x = new double[1 << 15];
    private double[] _y = new double[1 << 15];
    private double[] _z = new double[1 << 15];
    private int[] _n = new int[1 << 15];

    public VoxelGrid(double size) => Size = size;

    public double Size { get; }
    public int Count { get; private set; }

    public double X(int i) => _x[i] / _n[i];
    public double Y(int i) => _y[i] / _n[i];
    public double Z(int i) => _z[i] / _n[i];
    public long KeyAt(int i) => _keys[i];

    /// <summary>The key of the cube a given number of cubes away.</summary>
    public static long Step(long key, int dx, int dy, int dz) => key + ((long)dx << 42) + ((long)dy << 21) + dz;

    public static int Column(long key) => (int)(key >> 42) - Offset;
    public static int Row(long key) => (int)((key >> 21) & Mask) - Offset;
    public static int Layer(long key) => (int)(key & Mask) - Offset;

    public void Add(double x, double y, double z)
    {
        var i = IndexOrNew(KeyFor(x, y, z));
        _x[i] += x;
        _y[i] += y;
        _z[i] += z;
        _n[i]++;
    }

    /// <summary>The index of the cube around a point, or -1 when it holds no points.</summary>
    public int FindAt(double x, double y, double z) => Find(KeyFor(x, y, z));

    /// <summary>The index of a cube, or -1 when it holds no points.</summary>
    public int Find(long key)
    {
        var mask = _slots.Length - 1;
        for (var s = Hash(key) & mask; ; s = (s + 1) & mask)
        {
            if (_slotIndex[s] == 0) return -1;
            if (_slots[s] == key) return _slotIndex[s] - 1;
        }
    }

    private long KeyFor(double x, double y, double z)
    {
        var cx = (long)Math.Floor(x / Size) + Offset;
        var cy = (long)Math.Floor(y / Size) + Offset;
        var cz = (long)Math.Floor(z / Size) + Offset;
        if ((cx | cy | cz) < 0 || cx > Mask || cy > Mask || cz > Mask)
            throw new ArgumentOutOfRangeException(nameof(x), "The point is too far from the origin of the scan.");
        return (cx << 42) | (cy << 21) | cz;
    }

    private int IndexOrNew(long key)
    {
        var mask = _slots.Length - 1;
        var s = Hash(key) & mask;
        for (; _slotIndex[s] != 0; s = (s + 1) & mask)
            if (_slots[s] == key) return _slotIndex[s] - 1;

        if (Count == _keys.Length)
        {
            var size = Count * 2;
            Array.Resize(ref _keys, size);
            Array.Resize(ref _x, size);
            Array.Resize(ref _y, size);
            Array.Resize(ref _z, size);
            Array.Resize(ref _n, size);
        }
        _keys[Count] = key;
        _slots[s] = key;
        _slotIndex[s] = ++Count;
        if (Count * 2 > _slots.Length) Rehash();
        return Count - 1;
    }

    private void Rehash()
    {
        _slots = new long[_slots.Length * 2];
        _slotIndex = new int[_slots.Length];
        var mask = _slots.Length - 1;
        for (var i = 0; i < Count; i++)
        {
            var s = Hash(_keys[i]) & mask;
            while (_slotIndex[s] != 0) s = (s + 1) & mask;
            _slots[s] = _keys[i];
            _slotIndex[s] = i + 1;
        }
    }

    private static int Hash(long key)
    {
        unchecked
        {
            var h = (ulong)key * 0x9E3779B97F4A7C15UL;
            return (int)((h ^ (h >> 32)) & 0x7FFFFFFF);
        }
    }
}

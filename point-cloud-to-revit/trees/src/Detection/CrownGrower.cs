using System;
using System.Collections.Generic;

namespace TreeID.Detection;

/// <summary>
/// Shares the scan out between trees. Each cube goes to the tree it can be reached from by the shortest path through
/// solid parts of the scan, so touching crowns split where their branches meet.
/// </summary>
internal sealed class CrownGrower
{
    private readonly VoxelGrid _grid;
    private readonly float[] _cost;
    private readonly List<(float Cost, int Cube)> _heap = new();

    public CrownGrower(VoxelGrid grid)
    {
        _grid = grid;
        _cost = new float[grid.Count];
        Owner = new int[grid.Count];
        for (var i = 0; i < grid.Count; i++)
        {
            _cost[i] = float.MaxValue;
            Owner[i] = -1;
        }
    }

    /// <summary>Which tree each cube belongs to, or -1.</summary>
    public int[] Owner { get; }

    public void Seed(int cube, int tree)
    {
        _cost[cube] = 0;
        Owner[cube] = tree;
        Push(0, cube);
    }

    public void Grow()
    {
        while (_heap.Count > 0)
        {
            var (cost, i) = Pop();
            if (cost > _cost[i]) continue;
            var key = _grid.KeyAt(i);
            for (var dx = -2; dx <= 2; dx++)
            for (var dy = -2; dy <= 2; dy++)
            for (var dz = -2; dz <= 2; dz++)
            {
                var j = _grid.Find(VoxelGrid.Step(key, dx, dy, dz));
                if (j < 0) continue;
                // Squared, so that a path prefers many small steps along a branch to one jump across a gap.
                var next = cost + dx * dx + dy * dy + dz * dz;
                if (next >= _cost[j]) continue;
                _cost[j] = next;
                Owner[j] = Owner[i];
                Push(next, j);
            }
        }
    }

    private void Push(float cost, int cube)
    {
        _heap.Add((cost, cube));
        var i = _heap.Count - 1;
        while (i > 0 && _heap[(i - 1) / 2].Cost > cost)
        {
            _heap[i] = _heap[(i - 1) / 2];
            i = (i - 1) / 2;
        }
        _heap[i] = (cost, cube);
    }

    private (float Cost, int Cube) Pop()
    {
        var top = _heap[0];
        var last = _heap[_heap.Count - 1];
        _heap.RemoveAt(_heap.Count - 1);
        if (_heap.Count == 0) return top;
        var i = 0;
        while (true)
        {
            var child = 2 * i + 1;
            if (child >= _heap.Count) break;
            if (child + 1 < _heap.Count && _heap[child + 1].Cost < _heap[child].Cost) child++;
            if (_heap[child].Cost >= last.Cost) break;
            _heap[i] = _heap[child];
            i = child;
        }
        _heap[i] = last;
        return top;
    }
}

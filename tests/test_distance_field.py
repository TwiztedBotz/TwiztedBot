"""distance_field (d2r_nav): the boxed, in-place wavefront gives exactly what
the full-grid version did (kept here as the reference)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                                   # noqa
from bot.memory.d2r_nav import _N8, _shift, distance_field, erode    # noqa


def reference(walk, start, limit=4000):
    h, w = walk.shape
    dist = np.full((h, w), -1, dtype=np.int32)
    sx, sy = start
    if not (0 <= sx < w and 0 <= sy < h):
        return dist
    passable = walk.copy()
    passable[sy, sx] = True
    frontier = np.zeros((h, w), dtype=bool)
    frontier[sy, sx] = True
    dist[sy, sx] = 0
    reached = frontier.copy()
    d = 0
    while frontier.any() and d < limit:
        d += 1
        grown = np.zeros_like(frontier)
        for dy, dx in _N8:
            grown |= _shift(frontier, dy, dx, False)
        new = grown & passable & ~reached
        if not new.any():
            break
        dist[new] = d
        reached |= new
        frontier = new
    return dist


def test_same_as_the_full_grid_version():
    rng = np.random.default_rng(3)
    for trial in range(30):
        h, w = rng.integers(5, 90, 2)
        walk = rng.random((h, w)) > rng.uniform(0.1, 0.6)
        if trial % 3 == 0:
            walk = erode(walk) | (rng.random((h, w)) > 0.7)
        start = (int(rng.integers(-2, w + 2)), int(rng.integers(-2, h + 2)))
        if 0 <= start[0] < w and 0 <= start[1] < h:
            walk[start[1], start[0]] = bool(trial % 2)   # start on a wall too
        limit = int(rng.choice([3, 15, 4000]))
        a = reference(walk, start, limit)
        b = distance_field(walk, start, limit)
        assert np.array_equal(a, b), (trial, start, limit)


def test_a_corridor_maze():
    size = 120
    maze = np.zeros((size, size), bool)
    for i in range(4, size - 4, 8):
        maze[i, 4:size - 4] = True
        j = 6 if (i // 8) % 2 else size - 7
        maze[i:i + 9, j] = True
    assert np.array_equal(reference(maze, (6, 4)), distance_field(maze, (6, 4)))


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))

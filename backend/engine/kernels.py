"""Numba hot loops. Plain functions on arrays, so they also run (slowly) with NUMBA_DISABLE_JIT=1."""
import heapq

import numpy as np
from numba import njit

DIRS = np.array([(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)], dtype=np.int64)


@njit(cache=True)
def dijkstra(walk, cost, src_y, src_x, cell):
    """Distance in cost-metres from every cell to the nearest source. 8-connected, no corner cutting."""
    ny, nx = walk.shape
    dist = np.full((ny, nx), np.inf)
    heap = [(0.0, 0)]
    heap.pop()
    for k in range(len(src_y)):
        if walk[src_y[k], src_x[k]]:
            dist[src_y[k], src_x[k]] = 0.0
            heapq.heappush(heap, (0.0, int(src_y[k] * nx + src_x[k])))
    while len(heap) > 0:
        d, idx = heapq.heappop(heap)
        y, x = idx // nx, idx % nx
        if d > dist[y, x]:
            continue
        for k in range(8):
            dx, dy = DIRS[k, 0], DIRS[k, 1]
            xx, yy = x + dx, y + dy
            if xx < 0 or yy < 0 or xx >= nx or yy >= ny or not walk[yy, xx]:
                continue
            step = cell
            if dx != 0 and dy != 0:
                if not (walk[y, xx] and walk[yy, x]):
                    continue
                step = cell * 1.4142135623730951
            nd = d + step * 0.5 * (cost[y, x] + cost[yy, xx])
            if nd < dist[yy, xx] - 1e-12:
                dist[yy, xx] = nd
                heapq.heappush(heap, (nd, int(yy * nx + xx)))
    return dist


@njit(cache=True)
def descent(walk, dist):
    """Unit direction of steepest descent per cell, blended over the downhill neighbours."""
    ny, nx = walk.shape
    out = np.zeros((2, ny, nx), dtype=np.float32)
    for y in range(ny):
        for x in range(nx):
            if not walk[y, x] or not np.isfinite(dist[y, x]):
                continue
            gx = gy = 0.0
            for k in range(8):
                dx, dy = DIRS[k, 0], DIRS[k, 1]
                xx, yy = x + dx, y + dy
                if xx < 0 or yy < 0 or xx >= nx or yy >= ny or not walk[yy, xx]:
                    continue
                inv = 1.0
                if dx != 0 and dy != 0:
                    if not (walk[y, xx] and walk[yy, x]):
                        continue
                    inv = 0.7071067811865476
                drop = (dist[y, x] - dist[yy, xx]) * inv
                if drop > 0:
                    gx += drop * drop * dx * inv
                    gy += drop * drop * dy * inv
            n = np.sqrt(gx * gx + gy * gy)
            if n > 0:
                out[0, y, x] = gx / n
                out[1, y, x] = gy / n
    return out


@njit(cache=True)
def _cell_list(x, y, cols, rows):
    """People sorted by 1 m cell: those in cell c are order[start[c]:start[c + 1]]."""
    n = len(x)
    start = np.zeros(cols * rows + 1, dtype=np.int64)
    cell = np.empty(n, dtype=np.int64)
    for i in range(n):
        cell[i] = int(y[i]) * cols + int(x[i])
        start[cell[i] + 1] += 1
    for c in range(cols * rows):
        start[c + 1] += start[c]
    fill = start.copy()
    order = np.empty(n, dtype=np.int64)
    for i in range(n):
        order[fill[cell[i]]] = i
        fill[cell[i]] += 1
    return start, order


@njit(cache=True)
def neighbours(x, y, r, hx, hy, speed, spacing, w, h):
    """Uniform 1 m cell list over the given people.

    Returns the number of people within 1 m (self included), the number in the half-disc ahead, the
    number heading the opposite way, a separation push in metres, and contact with someone directly
    ahead: 0 none, 1 walking the same way, 2 standing still or coming the other way. For contact 1,
    pace is the speed of the slowest such person.
    """
    n = len(x)
    cols, rows = int(w) + 2, int(h) + 2
    start, order = _cell_list(x, y, cols, rows)
    total = np.ones(n)
    ahead = np.full(n, 0.5)
    opposed = np.zeros(n)
    px, py = np.zeros(n), np.zeros(n)
    contact = np.zeros(n, dtype=np.int8)
    pace = np.full(n, np.inf)
    for i in range(n):
        cx, cy = int(x[i]), int(y[i])
        for yy in range(max(cy - 1, 0), min(cy + 2, rows)):
            for xx in range(max(cx - 1, 0), min(cx + 2, cols)):
                c = yy * cols + xx
                for k in range(start[c], start[c + 1]):
                    j = order[k]
                    if j == i:
                        continue
                    dx, dy = x[i] - x[j], y[i] - y[j]
                    d2 = dx * dx + dy * dy
                    if d2 > 1.0:
                        continue
                    total[i] += 1
                    if dx * hx[i] + dy * hy[i] < 0:
                        ahead[i] += 1
                    if hx[i] * hx[j] + hy[i] * hy[j] < -0.5:
                        opposed[i] += 1
                    gap = (r[i] + r[j]) * spacing
                    if d2 < gap * gap:
                        d = np.sqrt(d2)
                        if d < 1e-6:  # same spot: split along a fixed, index-based direction
                            dx, dy, d = (1e-6 if i < j else -1e-6), 0.0, 1e-6
                        if -(dx * hx[i] + dy * hy[i]) > 0.7 * d:
                            same = hx[i] * hx[j] + hy[i] * hy[j] > 0.3
                            contact[i] = max(contact[i], 1 if same else 2)
                            if same:
                                pace[i] = min(pace[i], speed[j])
                        push = 0.5 * (gap - d) / d
                        px[i] += dx * push
                        py[i] += dy * push
    return total, ahead, opposed, px, py, contact, pace


@njit(cache=True)
def move(x, y, mx, my, walk, cell):
    """Apply displacements. A move into a wall slides along it; nobody can cross a blocked cell."""
    ny, nx = walk.shape
    for i in range(len(x)):
        parts = int(max(abs(mx[i]), abs(my[i])) / (cell * 0.45)) + 1
        for _ in range(parts):
            cx, cy = int(x[i] / cell), int(y[i] / cell)
            tx, ty = x[i] + mx[i] / parts, y[i] + my[i] / parts
            ox = 0 <= tx and int(tx / cell) < nx and walk[cy, int(tx / cell)]
            oy = 0 <= ty and int(ty / cell) < ny and walk[int(ty / cell), cx]
            if ox and oy and walk[int(ty / cell), int(tx / cell)]:
                x[i] = tx
                y[i] = ty
            elif ox:
                x[i] = tx
            elif oy:
                y[i] = ty


@njit(cache=True)
def open_fraction(walk, cell):
    """Share of the 1 m disc around each cell that is walkable (wall correction for local density)."""
    ny, nx = walk.shape
    out = np.ones((ny, nx))
    reach = int(1.0 / cell)
    for y in range(ny):
        for x in range(nx):
            tot = ok = 0
            for dy in range(-reach, reach + 1):
                for dx in range(-reach, reach + 1):
                    if (dx * dx + dy * dy) * cell * cell <= 1.0:
                        tot += 1
                        if 0 <= y + dy < ny and 0 <= x + dx < nx and walk[y + dy, x + dx]:
                            ok += 1
            out[y, x] = max(ok / tot, 0.25)
    return out

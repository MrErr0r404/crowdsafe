"""Zone graph: nodes are zones, junctions (shared openings) and exits."""
from __future__ import annotations

import networkx as nx
import numpy as np
from scipy import ndimage

from ..config import CONFIG
from ..kernels import dijkstra
from ..models import Venue
from .grid import CELL, Grid


def _middle(cells) -> int:
    """Index of the cell nearest the mean position."""
    y, x = cells
    return int(np.argmin((y - y.mean()) ** 2 + (x - x.mean()) ** 2))


def build_graph(v: Venue, g: Grid, avoid: np.ndarray | None = None) -> nx.Graph:
    """avoid: cells removed from the graph (hazards, reserved corridors)."""
    walk = g.walk if avoid is None else g.walk & ~avoid
    zone = np.where(walk, g.zone, -1)
    zones = {z.id: z for z in v.zones}
    portal_flow = CONFIG["plan"]["portalFlowPerMPerMin"]
    out = nx.Graph()
    doors: dict[int, list[tuple]] = {i: [] for i in range(len(g.zone_ids))}  # (node, cells, width, capacity)

    # Openings between neighbouring zones: adjacent cells with different zone ids.
    pairs: dict[tuple[int, int], np.ndarray] = {}
    for dy, dx in ((0, 1), (1, 0)):
        a, b = zone[:g.ny - dy, :g.nx - dx], zone[dy:, dx:]
        for y, x in zip(*np.nonzero((a != b) & (a >= 0) & (b >= 0))):
            p, q = int(a[y, x]), int(b[y, x])
            m = pairs.setdefault((min(p, q), max(p, q)), np.zeros((g.ny, g.nx), bool))
            m[y, x] = m[y + dy, x + dx] = True
    for (p, q), m in sorted(pairs.items()):
        labels, n = ndimage.label(m, np.ones((3, 3)))
        for k in range(1, n + 1):
            sides = [np.nonzero((labels == k) & (zone == s)) for s in (p, q)]
            if not (len(sides[0][0]) and len(sides[1][0])):
                continue
            y, x = sides[0]
            width = float(max(np.ptp(y), np.ptp(x)) * CELL + CELL)
            name = f"j:{g.zone_ids[p]}:{g.zone_ids[q]}:{k}"
            mid = _middle(sides[0])
            out.add_node(name, kind="junction", pos=((x[mid] + .5) * CELL, (y[mid] + .5) * CELL), widthM=width)
            for s, cells in zip((p, q), sides):
                doors[s].append((name, cells, width, width * portal_flow))
    for e in v.exits:
        ys, xs = g.exit_cells[e.id]
        out.add_node(e.id, kind="exit", pos=tuple(np.mean(e.segmentM, axis=0)), widthM=e.widthM)
        for s in np.unique(zone[ys, xs]) if len(ys) else []:
            if s >= 0:
                on = zone[ys, xs] == s
                doors[int(s)].append((e.id, (ys[on], xs[on]), e.widthM, e.capacityPerMin))

    ones = np.ones((g.ny, g.nx))
    for i, zid in enumerate(g.zone_ids):
        z = zones[zid]
        cells = np.nonzero(zone == i)
        out.add_node(zid, kind="zone", pos=tuple(np.mean(z.polygonM, axis=0)), widthM=0.0)
        if not len(cells[0]):
            continue
        # Work in the zone's bounding box: distances never leave the zone.
        y0, x0 = cells[0].min(), cells[1].min()
        box = (slice(y0, cells[0].max() + 1), slice(x0, cells[1].max() + 1))
        local, c1 = zone[box] == i, ones[box]
        ry, rx = cells[0] - y0, cells[1] - x0
        fields = [(d, dijkstra(local, c1, d[1][0] - y0, d[1][1] - x0, CELL)) for d in doors[i]]
        # Representative point: the most connected cell nearest the zone's centre.
        cut = sum(((~np.isfinite(f[ry, rx])).astype(float) for _, f in fields), np.zeros(len(ry)))
        rep = int(np.argmin(cut * 1e6 + (ry - ry.mean()) ** 2 + (rx - rx.mean()) ** 2))
        out.nodes[zid]["pos"] = ((cells[1][rep] + .5) * CELL, (cells[0][rep] + .5) * CELL)
        steps = z.type == "stairs" or not z.stepFree

        def link(a, b, length, width, cap):
            if np.isfinite(length) and (not out.has_edge(a, b) or out[a][b]["lengthM"] > length):
                out.add_edge(a, b, lengthM=max(float(length), CELL), widthM=width, capacityPerMin=cap,
                             zoneId=zid, slope=z.slopePct, steps=steps, stepFree=not steps)

        for k, (d, f) in enumerate(fields):
            link(zid, d[0], f[ry[rep], rx[rep]], d[2], d[3])
            for d2, _ in fields[k + 1:]:
                mid = _middle(d2[1])
                link(d[0], d2[0], f[d2[1][0][mid] - y0, d2[1][1][mid] - x0], min(d[2], d2[2]), min(d[3], d2[3]))
    return out

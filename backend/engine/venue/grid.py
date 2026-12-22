"""Rasterise a venue into 0.5 m cells."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

from ..kernels import dijkstra
from ..models import Entrance, Exit, Obstacle, Venue

CELL = 0.5
NON_WALKABLE = {"stage", "restricted"}
STAIR_SPEED = 0.6  # assumption: share of level walking speed on stairs


def calibrate(p1, p2, distance_m: float) -> float:
    """Metres per pixel from two clicked points and their real distance."""
    px = float(np.hypot(p2[0] - p1[0], p2[1] - p1[1]))
    if px < 1 or distance_m <= 0:
        raise ValueError("calibration needs two distinct points and a positive distance")
    return distance_m / px


def shape_of(o: Obstacle):
    # 0.36 m half-width covers every cell the line touches, so thin walls never leak.
    if len(o.polygonM) == 2:
        return LineString(o.polygonM).buffer(max(o.thicknessM / 2, 0.36), cap_style="flat")
    return Polygon(o.polygonM)


@dataclass
class Grid:
    nx: int
    ny: int
    walk: np.ndarray       # bool[ny, nx]
    surface: np.ndarray    # walking speed factor
    steps: np.ndarray      # true on stairs or any zone that is not step-free
    zone: np.ndarray       # int16 index into zone_ids, -1 outside
    zone_ids: list[str]
    zone_area: np.ndarray
    exit_cells: dict[str, tuple[np.ndarray, np.ndarray]]
    entrance_cells: dict[str, tuple[np.ndarray, np.ndarray]]
    stage_cells: tuple[np.ndarray, np.ndarray]

    def mask(self, geom) -> np.ndarray:
        gx, gy = np.meshgrid((np.arange(self.nx) + 0.5) * CELL, (np.arange(self.ny) + 0.5) * CELL)
        return shapely.intersects_xy(geom, gx, gy)

    def cell_of(self, x, y):
        return (np.clip((np.asarray(y) / CELL).astype(int), 0, self.ny - 1),
                np.clip((np.asarray(x) / CELL).astype(int), 0, self.nx - 1))

    def distance_from(self, cells, walk=None) -> np.ndarray:
        w = self.walk if walk is None else walk
        return dijkstra(w, np.ones(w.shape), cells[0], cells[1], CELL)


def build_grid(v: Venue) -> Grid:
    nx, ny = int(np.ceil(v.widthM / CELL)), int(np.ceil(v.heightM / CELL))
    walkable = [z for z in v.zones if z.type not in NON_WALKABLE]
    none = np.array([], int)
    g = Grid(nx, ny, np.zeros((ny, nx), bool), np.ones((ny, nx)), np.zeros((ny, nx), bool),
             np.full((ny, nx), -1, np.int16), [z.id for z in walkable], np.zeros(len(walkable)), {}, {}, (none, none))
    for i, z in enumerate(walkable):
        m = g.mask(Polygon(z.polygonM)) & (g.zone < 0)
        g.zone[m] = i
        g.surface[m] = (STAIR_SPEED if z.type == "stairs" else 1.0) * max(0.5, 1 - z.slopePct / 100)
        g.steps[m] = z.type == "stairs" or not z.stepFree
    g.walk = g.zone >= 0
    for z in v.zones:
        if z.type in NON_WALKABLE:
            g.walk &= ~g.mask(Polygon(z.polygonM))
    for o in v.obstacles:
        g.walk &= ~g.mask(shape_of(o))
    g.zone[~g.walk] = -1
    g.zone_area = np.array([(g.zone == i).sum() * CELL * CELL for i in range(len(walkable))], float)
    for group, out in ((v.exits, g.exit_cells), (v.entrances, g.entrance_cells)):
        for e in group:
            out[e.id] = _door_cells(g, e)
    stage = np.zeros((ny, nx), bool)
    for z in v.zones:
        if z.type == "stage":
            stage |= g.mask(Polygon(z.polygonM).buffer(1.5))
    g.stage_cells = np.nonzero(stage & g.walk)
    return g


def _door_cells(g: Grid, e: Exit | Entrance):
    """Walkable cells within 1 m of the door line."""
    if e.segmentM[0] == e.segmentM[1]:
        return np.array([], int), np.array([], int)
    return np.nonzero(g.mask(LineString(e.segmentM).buffer(1.0, cap_style="flat")) & g.walk)

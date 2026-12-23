from __future__ import annotations

from collections.abc import Callable
from itertools import combinations

import networkx as nx
import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.validation import explain_validity

from ..models import Exit, Finding, Scenario, ValidationResult, Venue, Zone
from .graph import build_graph, step_free_part
from .grid import CELL, NON_WALKABLE, Grid, build_grid


def refresh_derived(v: Venue) -> Venue:
    """Areas are computed, never trusted from the client. Exit capacity is computed by its model."""
    for z in v.zones:
        z.venueId, z.areaM2 = v.id, round(Polygon(z.polygonM).area, 2)
    for e in v.exits:
        e.venueId = v.id
    return v


Add = Callable[..., None]  # (severity, code, message, *ids of the objects at fault)


def validate(v: Venue, scenario: Scenario | None = None) -> ValidationResult:
    out: list[Finding] = []

    def add(sev, code, msg, *ids):
        out.append(Finding(severity=sev, code=code, message=msg, objectIds=list(ids)))

    if v.metresPerPixel is None:
        add("error", "SCALE_MISSING", "Set the scale: click two points and enter the real distance.")
    _check_drawing(v, add)
    # The floor can only be worked out from a drawing without errors. A missing scale does not matter for that.
    if not any(f.severity == "error" and f.code != "SCALE_MISSING" for f in out):
        _check_floor(v, add)
        if scenario:
            _check_scenario(v, scenario, add)
    return ValidationResult(ok=not any(f.severity == "error" for f in out), findings=out,
                            totalExitCapacityPerMin=sum(e.capacityPerMin for e in v.exits if e.status in ("open", "restricted")))


def _check_drawing(v: Venue, add: Add):
    ids = [o.id for o in [*v.zones, *v.exits, *v.entrances, *v.obstacles]]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        add("error", "DUPLICATE_ID", f"The id '{dup}' is used more than once.", dup)
    _check_shapes(v, add)
    if not _walk_zones(v):
        add("error", "NO_ZONES", "Draw at least one walkable zone.")
    if not v.exits:
        add("error", "NO_EXITS", "Add at least one exit.")
    for e in v.exits:
        drawn = LineString(e.segmentM).length
        if e.widthM <= 0 or drawn <= 0:
            add("error", "EXIT_ZERO_WIDTH", f"{e.name} has zero width.", e.id)
        elif e.widthM > drawn + 0.5:
            add("warning", "EXIT_WIDTH_MISMATCH",
                f"{e.name} is set to {e.widthM:g} m clear width but drawn {drawn:.1f} m wide.", e.id)


def _check_shapes(v: Venue, add: Add):
    polys = {}
    for z in v.zones:
        p = Polygon(z.polygonM)
        if not p.is_valid or p.area <= 0:
            add("error", "ZONE_SHAPE", f"{z.name} has an invalid outline: {explain_validity(p)}.", z.id)
        else:
            polys[z.id] = p
        x0, y0, x1, y1 = p.bounds
        if x0 < -0.01 or y0 < -0.01 or x1 > v.widthM + 0.01 or y1 > v.heightM + 0.01:
            add("error", "OUT_OF_BOUNDS", f"{z.name} extends beyond the venue.", z.id)
    for o in v.obstacles:
        if len(o.polygonM) > 2 and not Polygon(o.polygonM).is_valid:
            add("error", "OBSTACLE_SHAPE", f"{o.name or o.id} has an invalid outline.", o.id)
    for a, b in combinations([z for z in v.zones if z.id in polys], 2):
        area = polys[a.id].intersection(polys[b.id]).area
        if area > 0.5:
            add("error", "ZONE_OVERLAP", f"{a.name} and {b.name} overlap by {area:.1f} m².", a.id, b.id)


def _walk_zones(v: Venue) -> list[Zone]:
    return [z for z in v.zones if z.type not in NON_WALKABLE]


def _check_floor(v: Venue, add: Add):
    g = build_grid(v)
    for kind, group, cells in (("EXIT", v.exits, g.exit_cells), ("ENTRANCE", v.entrances, g.entrance_cells)):
        for e in group:
            if len(cells[e.id][0]) == 0:
                add("error", f"{kind}_UNREACHABLE", f"{e.name} does not touch a walkable zone.", e.id)
    usable = [e for e in v.exits if e.status in ("open", "restricted") and len(g.exit_cells[e.id][0])]
    if usable:
        _check_reach(v, g, usable, add)
    else:
        add("error", "NO_OPEN_EXIT", "No open exit is connected to the venue.")
    _check_ways_out(v, build_graph(v, g), usable, add)
    if not any(z.type == "assistance" for z in v.zones):
        add("warning", "NO_ASSISTANCE_POINT", "No assistance point is marked.")
    if v.fallbackPlan is None:
        add("warning", "NO_FALLBACK_PLAN", "No approved fallback plan. A supervisor can approve one in Safety audit.")


def _check_reach(v: Venue, g: Grid, usable: list[Exit], add: Add):
    sources = tuple(np.concatenate([g.exit_cells[e.id][k] for e in usable]) for k in (0, 1))
    reach = np.isfinite(g.distance_from(sources))
    for i, z in enumerate(_walk_zones(v)):
        m = g.zone == i
        if not m.any():
            add("error", "ZONE_NO_FLOOR", f"{z.name} has no walkable floor left.", z.id)
        elif not (reach & m).any():
            add("error", "ZONE_NO_ROUTE", f"{z.name} has no route to any open exit.", z.id)
        elif (cut := (m & ~reach).sum() * CELL * CELL) > 2:
            add("warning", "AREA_CUT_OFF", f"{cut:.0f} m² of {z.name} cannot reach an exit.", z.id)


def _check_ways_out(v: Venue, graph: nx.Graph, usable: list[Exit], add: Add):
    step_free = step_free_part(graph)
    sf_exits = [e.id for e in usable if e.stepFree and e.id in step_free]
    exits = {e.id: e for e in v.exits}
    for z in _walk_zones(v):
        if z.id not in step_free or not any(nx.has_path(step_free, z.id, x) for x in sf_exits):
            add("warning", "NO_STEP_FREE_ROUTE", f"{z.name} has no step-free route to an exit.", z.id)
        doors = list(graph[z.id])
        if len(doors) == 1:
            add("warning", "DEAD_END", f"{z.name} has only one way out.", z.id)
        if z.type == "corridor":
            feeds = sum(graph[z.id][n]["widthM"] for n in doors if n not in exits)
            for x in (exits[n] for n in doors if n in exits):
                if 0 < feeds < x.widthM:
                    add("warning", "CORRIDOR_NARROW",
                        f"{z.name} is {feeds:.1f} m wide but feeds {x.name} ({x.widthM:g} m).", z.id, x.id)


def _check_scenario(v: Venue, scenario: Scenario, add: Add):
    index = {z.id: z for z in _walk_zones(v)}
    for d in [*scenario.distribution, *scenario.arrivals.destinations]:
        if d.zoneId not in index and d.share > 0:
            add("error", "SPAWN_INVALID", f"The crowd is placed in '{d.zoneId}', which is not walkable.", d.zoneId)
    gates = {e.id for e in v.entrances}
    for d in scenario.arrivals.entrances:
        if d.entranceId not in gates:
            add("error", "ENTRANCE_UNKNOWN", f"People arrive at '{d.entranceId}', which is not an entrance.", d.entranceId)
    for d in scenario.distribution:
        z, n = index.get(d.zoneId), d.share * scenario.crowdSize
        if z and z.capacity and n > z.capacity:
            add("warning", "OVER_CAPACITY", f"{z.name} starts with {n:.0f} people; its capacity is {z.capacity}.", z.id)

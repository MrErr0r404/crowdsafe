"""Capacity-aware evacuation planner.

Uses only what a real control room would have: zone counts, exit states and the venue graph.
It never looks at individual simulated people.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import networkx as nx
import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import Polygon

from ..config import CONFIG
from ..kernels import dijkstra
from ..models import Assignment, ExitLoad, FallbackPlan, Venue
from ..sim.common import HAZARD_COST, simplify, weidmann
from ..venue.graph import build_graph
from ..venue.grid import CELL, Grid, build_grid

CFG = CONFIG["plan"]
WALK, WALK_RM = 1.34, 0.7
# Rerouted people lose the approval delay plus a slow (95th-percentile) reaction before they turn.
NOTICE = CFG["approvalDelaySec"] + CFG["reactionMedianPrior"] * math.exp(1.645 * 0.6)
SLOW = WALK / (WALK - 1.645 * 0.26)  # 5th-percentile walker: an exit is clear only when they have arrived
Shares = dict[str, dict[str, float]]


class PlanTimeout(Exception):
    pass


@dataclass
class PlanContext:
    venue: Venue
    grid: Grid
    graph: nx.Graph
    counts: dict[str, int]
    density: dict[str, float]
    capacity: dict[str, float]           # people/min now; 0 when closed or unsafe
    hazard_m: dict[str, float] = field(default_factory=dict)
    avoid: np.ndarray | None = None
    critical: dict[str, float] = field(default_factory=dict)
    levels: dict[str, str] = field(default_factory=dict)
    compliance: float = CFG["compliancePrior"]
    rm_share: float = 0.05
    surface: np.ndarray | None = None
    deadline: float | None = None
    notes: list[str] = field(default_factory=list)
    relaxed: bool = False
    previous: Shares = field(default_factory=dict)  # the active plan: moving people off it costs them time
    queued: dict[str, int] = field(default_factory=dict)  # already at an open exit: not part of counts

    def __post_init__(self):
        self.step_free = {e.id: e.stepFree for e in self.venue.exits}
        self.names = {o.id: o.name for o in [*self.venue.zones, *self.venue.exits]}
        self._cache: dict = {}

    @property
    def open(self) -> list[str]:
        return [e for e, c in self.capacity.items() if c > 0]

    def check_time(self):
        if self.deadline is not None and time.perf_counter() > self.deadline:
            raise PlanTimeout


@dataclass
class Evaluation:
    eta: float
    wait: float                    # mean seconds per person spent queueing: proxy for time in dense queues
    loads: dict[str, int]
    finish: dict[str, float]
    peak_queue: dict[str, int]
    stranded: int = 0

    @property
    def objective(self) -> float:
        return self.eta + CFG["waitPenalty"] * self.wait + self.stranded * 1e4


@dataclass
class PlanDraft:
    shares: Shares
    assignments: list[Assignment]
    evaluation: Evaluation
    eta_range: tuple[float, float]
    loads: list[ExitLoad]
    release_order: list[str]
    valid: bool
    violations: list[str]
    limitations: list[str]


# ---------- travel ----------
def _travel(ctx: PlanContext, exit_id: str, rm: bool, queue: dict[str, float] | None = None, speed_factor=1.0):
    """Walking seconds from every node to one exit, plus the paths. Never routes through another exit."""
    key = (exit_id, rm, speed_factor)
    if queue is None and key in ctx._cache:
        return ctx._cache[key]
    v = (WALK_RM if rm else WALK) * speed_factor
    g = ctx.graph

    def weight(a, b, d):
        if rm and not d["stepFree"]:
            return None
        if any(g.nodes[n]["kind"] == "exit" and n != exit_id for n in (a, b)):
            return None
        near = ctx.hazard_m.get(d["zoneId"], math.inf)
        hazard_factor = 1 + max(0.0, 1 - near / 15)
        pace = v * max(float(weidmann(ctx.density.get(d["zoneId"], 0))), 0.1) * (0.6 if d["steps"] else 1)
        # Half a junction's queue on each of the two edges that pass through it.
        wait = sum(queue.get(n, 0) for n in (a, b)) / 2 if queue else 0
        return d["lengthM"] / pace * hazard_factor + wait

    if exit_id not in g or (rm and not ctx.step_free[exit_id]):
        result = ({}, {})
    else:
        result = nx.single_source_dijkstra(g, exit_id, weight=weight)
    if queue is None:
        ctx._cache[key] = result
    return result


def walk_paths(ctx: PlanContext, exit_id: str) -> dict[str, list[str]]:
    """The nodes passed on the way to one exit, from every node."""
    return _travel(ctx, exit_id, False)[1]


def _unguided(ctx, zone, rm, speed=1.0) -> list[tuple[str | None, float, float]]:
    """What people do without guidance: (exit, seconds, share of the zone).

    Each part of the floor heads for its own nearest exit. If that exit is closed, people find out on
    arrival and walk on to the next one.
    """
    split = ctx._cache.get(("split", rm))
    if split is None:
        g = ctx.grid
        walk = g.walk & ~g.steps if rm else g.walk
        known = [e for e in ctx.venue.exits if e.status != "reserve" and (e.stepFree or not rm)]
        split = {}
        if known:
            d = np.stack([dijkstra(walk, np.ones(walk.shape), *g.exit_cells[e.id], CELL) for e in known])
            pick = np.where(np.isfinite(d.min(0)), d.argmin(0), -1)
            for i, z in enumerate(g.zone_ids):
                n = np.bincount(pick[(g.zone == i) & (pick >= 0)], minlength=len(known))
                if n.sum():
                    split[z] = {known[k].id: n[k] / n.sum() for k in np.nonzero(n)[0]}
        ctx._cache["split", rm] = split
    out = []
    for e, share in split.get(zone, {}).items():
        if ctx.capacity.get(e, 0) > 0:
            out.append((e, _travel(ctx, e, rm, speed_factor=speed)[0].get(zone, math.inf), share))
        else:
            out.append((*_detour(ctx, zone, e, rm, speed), share))
    return out or [(None, math.inf, 1.0)]


def _detour(ctx, zone, closed, rm, speed):
    """Walk to a closed exit, find out, then go to the nearest open one."""
    to_closed = _travel(ctx, closed, rm, speed_factor=speed)[0].get(zone, math.inf)
    here = next((n for n in ctx.graph[closed] if ctx.graph.nodes[n]["kind"] == "zone"), zone) if closed in ctx.graph else zone
    best = min(((_travel(ctx, e, rm, speed_factor=speed)[0].get(here, math.inf), e) for e in ctx.open),
               default=(math.inf, None))
    if math.isinf(to_closed):  # exit not reachable at all: people turn straight to the next one
        to_closed = 0
    return best[1], to_closed + best[0]


# ---------- evaluation ----------
def evaluate(ctx: PlanContext, shares: Shares | None, compliance: float | None = None, flow=1.0, speed=1.0,
             release: dict[tuple[str, str], float] | None = None) -> Evaluation:
    """Queue every cohort at its exit, first come first served. shares=None means no guidance."""
    comp = 0.0 if shares is None else ctx.compliance if compliance is None else compliance
    arrivals: dict[str, list] = {e: [] for e in ctx.open}
    stranded = 0.0
    last_walker = dict.fromkeys(ctx.open, 0.0)
    for z, n in ctx.counts.items():
        for rm, people in ((False, n * (1 - ctx.rm_share)), (True, n * ctx.rm_share)):
            if people <= 0:
                continue
            guided = (shares or {}).get(z, {})
            loose = people * (1 - comp) if guided else people
            parts = [(e, t, loose * sh) for e, t, sh in _unguided(ctx, z, rm, speed)] if loose > 1e-6 else []
            for e, sh in guided.items():
                if ctx.capacity.get(e, 0) > 0:
                    t = _travel(ctx, e, rm, speed_factor=speed)[0].get(z, math.inf)
                else:
                    e, t = _detour(ctx, z, e, rm, speed)
                if math.isinf(t):  # e.g. the exit has steps: these people use their own nearest exit
                    parts += [(e2, t2, people * comp * sh * s2) for e2, t2, s2 in _unguided(ctx, z, rm, speed)]
                else:
                    t += (release or {}).get((z, e), 0)
                    moved = max(0.0, sh - ctx.previous[z].get(e, 0)) if z in ctx.previous else 0.0
                    parts.append((e, t, people * comp * (sh - moved)))
                    parts.append((e, t + NOTICE, people * comp * moved))
            for e, tt, size in parts:
                if size < 1e-6:
                    continue
                if e is None or math.isinf(tt):
                    stranded += size
                    continue
                last_walker[e] = max(last_walker[e], tt * (1 if rm else SLOW))
                # A zone empties over time: split into cohorts spread over the walk.
                k = max(1, math.ceil(size / CFG["cohortSize"]))
                for i in range(k):
                    arrivals[e].append((tt * (0.5 + (i + 0.5) / k), size / k))
    eta, waited, total = 0.0, 0.0, 0.0  # seconds, person-seconds, people
    loads, finish, peak = {}, {}, {}
    for e, n in ctx.queued.items():
        if e in arrivals and n:
            arrivals[e].append((0.0, n))
    for e, items in arrivals.items():
        per_s = ctx.capacity[e] * flow / 60
        t, queue_max = 0.0, 0.0
        for arr, size in sorted(items):
            start = max(t, arr)
            queue_max = max(queue_max, (start - arr) * per_s + size)
            waited += (start - arr) * size
            t = start + size / per_s
            total += size
        t = max(t, last_walker[e])
        loads[e], finish[e], peak[e] = round(sum(s for _, s in items)), round(float(t), 1), round(queue_max)
        eta = max(eta, t)
    return Evaluation(round(float(eta), 1), float(waited) / total if total else 0, loads, finish, peak, round(stranded))


# ---------- planning ----------
def _assign(ctx: PlanContext, queue: dict[str, float]):
    """One pass of the Section 10 heuristic over cohorts of about 50 people."""
    cohorts = []
    tt = {(e, rm): _travel(ctx, e, rm, queue) for e in ctx.open for rm in (False, True)}
    free = {e: ctx.queued.get(e, 0) / (ctx.capacity[e] / 60) for e in ctx.open}
    for z, n in ctx.counts.items():
        for rm, people in ((False, n * (1 - ctx.rm_share)), (True, n * ctx.rm_share)):
            loose = people * (1 - ctx.compliance)
            for e, _, share in _unguided(ctx, z, rm) if loose else []:
                if e in free:
                    free[e] += loose * share / (ctx.capacity[e] / 60)  # people who will not follow guidance
            guided = people - loose
            k = math.ceil(guided / CFG["cohortSize"])
            options = {e: tt[e, rm][0][z] for e in ctx.open if z in tt[e, rm][0]}
            if options:
                cohorts += [(min(options.values()), z, i, rm, guided / k, options) for i in range(k)]
    cohorts.sort(key=lambda c: (-c[0], c[1], c[3], c[2]))
    chosen = []
    for _, _, _, _, size, options in cohorts:
        ctx.check_time()
        done = {e: max(t, free[e]) + size / (ctx.capacity[e] / 60) for e, t in options.items()}
        best = min(done, key=lambda e: (done[e], e))
        free[best] = done[best]
        chosen.append(best)
    # The pass above balances exits but sends every zone everywhere. Keep each exit's load and swap
    # cohorts so that total walking time is as small as possible: crowds then cross far less.
    for rm in (False, True):
        rows = [i for i, c in enumerate(cohorts) if c[3] == rm]
        if rows:
            slots = [chosen[i] for i in rows]
            walk = np.array([[min(cohorts[i][5].get(e, 1e6), 1e6) for e in slots] for i in rows])
            for r, c in zip(*linear_sum_assignment(walk), strict=True):
                chosen[rows[r]] = slots[c]
    tally: dict[str, dict[str, float]] = {}
    load: dict[str, float] = {}
    for (_, z, _, rm, size, _), e in zip(cohorts, chosen, strict=True):
        tally.setdefault(z, {})[e] = tally.get(z, {}).get(e, 0) + size
        for node in tt[e, rm][1][z]:
            if ctx.graph.nodes[node]["kind"] == "junction":
                load[node] = load.get(node, 0) + size
    return tally, load


def _round_shares(tally: dict[str, dict[str, float]]) -> Shares:
    """Stewards cannot direct 37.3% of a zone: use steps of 5% that still total 100%."""
    out = {}
    for z, parts in tally.items():
        total = sum(parts.values())
        raw = {e: v / total * 20 for e, v in sorted(parts.items())}
        units = {e: math.floor(v) for e, v in raw.items()}
        for e in sorted(raw, key=lambda e: units[e] - raw[e])[:20 - sum(units.values())]:
            units[e] += 1
        out[z] = {e: u / 20 for e, u in units.items() if u}
    return out


def make_plan(ctx: PlanContext, phased: bool = False) -> PlanDraft | None:
    """None when no exit can be used at all."""
    if not ctx.open:
        return None
    best: tuple[Evaluation, Shares] | None = None
    queue: dict[str, float] = {}
    for _ in range(CFG["maxIterations"]):
        ctx.check_time()
        tally, load = _assign(ctx, queue)
        shares = _round_shares(tally)
        ev = evaluate(ctx, shares)
        improved = best is None or ev.objective < best[0].objective * (1 - CFG["convergence"])
        if best is None or ev.objective < best[0].objective:
            best = (ev, shares)
        if not improved:
            break
        queue = {n: 0.5 * v / (ctx.graph.nodes[n]["widthM"] * CFG["portalFlowPerMPerMin"] / 60) for n, v in load.items()}
    return finish_plan(ctx, best[1], phased)


def finish_plan(ctx: PlanContext, shares: Shares, phased: bool = False) -> PlanDraft:
    """Evaluate, check and describe a set of shares, whether computed here or edited by an operator."""
    release = _release_times(ctx, shares) if phased else {}
    ev = evaluate(ctx, shares, release=release)
    low = evaluate(ctx, shares, compliance=1.0, release=release).eta
    high = evaluate(ctx, shares, compliance=ctx.compliance * 0.75, flow=CFG["upperRangeFlowFactor"], speed=0.8,
                    release=release).eta
    violations, limits = [], list(ctx.notes)
    names = ctx.names
    for z, n in ctx.counts.items():
        if n and z not in shares and z in ctx.graph:
            violations.append(f"{names[z]} has no safe route to an open exit.")
    for parts in shares.values():
        for e in parts:
            if ctx.capacity.get(e, 0) <= 0:
                violations.append(f"{names[e]} is not available.")
    if ctx.relaxed:
        violations.append("At least one route passes a hazard area because no other route exists.")
    for z in ctx.grid.zone_ids:
        doors = [n for n in ctx.graph[z] if n in ev.peak_queue] if z in ctx.graph else []
        area = float(ctx.grid.zone_area[ctx.grid.zone_ids.index(z)])
        crowd = sum(ev.peak_queue[e] for e in doors)
        limit = ctx.critical.get(z, CONFIG["thresholds"]["moving"]["critical"])
        if doors and area and crowd / area >= limit and ctx.levels.get(z) != "critical":
            violations.append(f"{names[z]} is predicted to become critical ({crowd / area:.1f} people/m² on average).")
    if ev.stranded:
        limits.append(f"About {ev.stranded} people have no usable route in this model.")
    if not any(ctx.step_free[e] for e in ctx.open):
        limits.append("No step-free exit is open. Reduced-mobility visitors need assisted evacuation.")
    limits += ["Estimates assume exits flow at their computed capacity.",
               f"Assumes {ctx.compliance:.0%} of people follow guidance."]
    assignments = []
    dist = {}
    for z, parts in sorted(shares.items()):
        for e, s in sorted(parts.items()):
            if e not in dist:
                dist[e] = _route_field(ctx, e)
            path = _trace(ctx.grid, dist[e], ctx.graph.nodes[z]["pos"])
            assignments.append(Assignment(zoneId=z, exitId=e, share=s, pathM=path, releaseAtSec=release.get((z, e), 0)))
    soonest = {z: min((ev.finish.get(e, 0) for e in p), default=0) for z, p in shares.items()}
    order = sorted((z for z in shares if ctx.counts.get(z)), key=lambda z: (
        round(min(ctx.hazard_m.get(z, math.inf), 1e6)), release.get((z, next(iter(shares[z]))), 0), soonest[z], z))
    return PlanDraft(shares, assignments, ev, (min(low, ev.eta), max(high, ev.eta)),
                     [ExitLoad(exitId=e, people=n, finishSec=ev.finish[e], capacityPerMin=ctx.capacity[e])
                      for e, n in ev.loads.items()], order, not violations, violations, limits)


def _release_times(ctx, shares) -> dict[tuple[str, str], float]:
    """Phased evacuation: hold a zone until its exit is nearly free. Zones near a hazard never wait."""
    out, free = {}, {e: ctx.queued.get(e, 0) / (ctx.capacity[e] / 60) for e in ctx.open}
    jobs = []
    for z, parts in shares.items():
        for e, s in parts.items():
            if e in free:
                jobs.append((min(ctx.hazard_m.get(z, math.inf), 1e6), _travel(ctx, e, False)[0].get(z, 0), z, e, s))
    for hazard, tt, z, e, s in sorted(jobs):
        start = max(free[e], tt)
        out[z, e] = 0.0 if hazard <= CONFIG["risk"]["hazardNearM"] else 5.0 * round(max(0, free[e] - tt - 20) / 5)
        free[e] = start + ctx.counts.get(z, 0) * s / (ctx.capacity[e] / 60)
    return out


def _route_field(ctx, exit_id):
    cost = np.ones(ctx.grid.walk.shape) if ctx.surface is None else 1 / ctx.surface
    if ctx.avoid is not None:
        cost = np.where(ctx.avoid, cost * HAZARD_COST, cost)
    return dijkstra(ctx.grid.walk, cost, *ctx.grid.exit_cells[exit_id], CELL)


def _trace(g: Grid, dist, pos):
    cy, cx = (int(c) for c in g.cell_of(*pos))
    pts = [pos]
    while np.isfinite(dist[cy, cx]) and dist[cy, cx] > 0 and len(pts) < 4000:
        y0, x0 = max(cy - 1, 0), max(cx - 1, 0)
        win = dist[y0:cy + 2, x0:cx + 2]
        yy, xx = np.unravel_index(int(np.argmin(win)), win.shape)
        if win[yy, xx] >= dist[cy, cx]:
            break
        cy, cx = int(yy) + y0, int(xx) + x0
        pts.append(((cx + .5) * CELL, (cy + .5) * CELL))
    return simplify(pts)


# ---------- context helpers ----------
def graph_avoiding(venue: Venue, grid: Grid, hazard: np.ndarray, reserved: np.ndarray, counts, capacity):
    """Remove hazards and reserved strips from the graph. Give way only where a zone would lose every route."""
    def cut_off(graph):
        ok = set()
        for e, c in capacity.items():
            if c > 0 and e in graph:
                ok |= nx.node_connected_component(graph, e)
        return [z for z, n in counts.items() if n and z not in ok]

    if not hazard.any() and not reserved.any():
        return build_graph(venue, grid), False, []
    graph = build_graph(venue, grid, hazard | reserved)
    if not cut_off(graph):
        return graph, False, []
    notes = ["The responder route has to be crossed."] if reserved.any() else []
    graph = build_graph(venue, grid, hazard)
    if not cut_off(graph):
        return graph, False, notes
    return build_graph(venue, grid), True, notes


def hazard_distances(venue: Venue, polygons: list) -> dict[str, float]:
    shapes = [Polygon(p) for p in polygons if len(p) >= 3]
    return {z.id: min(Polygon(z.polygonM).distance(s) for s in shapes) for z in venue.zones} if shapes else {}


def make_fallback(venue: Venue, by: str, at: str) -> FallbackPlan:
    """Static plan for a full venue with every exit working."""
    grid = build_grid(venue)
    counts = {z.id: z.capacity or int(z.areaM2) for z in venue.zones if z.id in grid.zone_ids}
    ctx = PlanContext(venue, grid, build_graph(venue, grid), counts, {},
                      {e.id: e.capacityPerMin for e in venue.exits if e.status in ("open", "restricted")}, compliance=1.0)
    draft = make_plan(ctx)
    if draft is None or ctx.relaxed or not draft.assignments:
        raise ValueError("no usable exit: a fallback plan cannot be made")
    return FallbackPlan(assignments=draft.assignments, approvedBy=by, approvedAt=at)


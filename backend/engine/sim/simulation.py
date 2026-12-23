"""Agent-based crowd simulation.

Simplifications (full list in docs/assumptions.md): people are discs, speed follows the Weidmann
relation on local density, separation is geometric. The model does NOT calculate physical crush forces.
"""
from __future__ import annotations

from collections import deque

import numpy as np
from scipy import ndimage
from shapely.geometry import LineString, Point, Polygon

from ..config import CONFIG
from ..kernels import descent, dijkstra, move, neighbours, open_fraction
from ..models import CrowdState, ExitState, Incident, Metrics, Obstacle, Scenario, Venue, ZoneState
from ..venue.grid import CELL, Grid, build_grid

DT = 0.1
DWELL, MOVING, OUT, ARRIVING, SURGE, PENDING = range(6)
RHO_MAX = 5.4
MIN_SPEED = 0.05
DISCOVER_M = 10.0
ARRIVING_M = 25.0  # this close to an open exit, nobody is turned around
REFRESH_STEPS = 20
HAZARD_COST, RESERVED_COST = 30.0, 8.0


def weidmann(rho):
    """Speed factor from density. Zero density is full speed; at 5.4/m2 and above it is zero."""
    rho = np.asarray(rho, float)
    with np.errstate(divide="ignore"):
        f = 1 - np.exp(-1.913 * (1 / np.maximum(rho, 1e-9) - 1 / RHO_MAX))
    return np.clip(np.where(rho <= 0, 1.0, f), 0, 1)


def simplify(points, tol=0.75):
    if len(points) < 2:
        return [(round(float(x), 2), round(float(y), 2)) for x, y in points]
    return [(round(x, 2), round(y, 2)) for x, y in LineString(points).simplify(tol).coords]


class Simulation:
    def __init__(self, venue: Venue, scenario: Scenario, seed: int | None = None):
        self.base_venue = venue
        self.venue = venue.model_copy(deep=True)
        self.sc = scenario
        self.seed = scenario.seed if seed is None else seed
        self.rng = np.random.default_rng(self.seed)
        self.tick = 0
        self.phase = "event"
        self.egress_at: float | None = None
        self.incidents: list[Incident] = []
        self._events = sorted(scenario.events, key=lambda e: e.timeSec)
        self._next_incident = 1
        self.exits = self.venue.exits
        ne = len(self.exits)
        self.exit_index = {e.id: i for i, e in enumerate(self.exits)}
        self.exit_status = [e.status for e in self.exits]
        self.exit_factor = np.ones(ne)
        self.tokens = np.zeros(ne)
        self.exited_by = np.zeros(ne, int)
        self.entr_factor = np.ones(len(venue.entrances))
        self.entr_tokens = np.zeros(len(venue.entrances))
        self.responder_corridor = None
        self._set_grid(build_grid(self.venue))
        self._spawn_crowd()
        self.metrics = Metrics(total=int((self.state != PENDING).sum()))
        self._history: deque = deque(maxlen=11)
        self.zone_in = np.zeros(len(self.grid.zone_ids), int)
        self.zone_out = np.zeros(len(self.grid.zone_ids), int)
        self._zone_prev = self._zones_now()
        self._dirty = True

    # ---------- time ----------
    @property
    def t(self) -> float:
        return self.tick * DT

    @property
    def inside(self) -> np.ndarray:
        return (self.state != OUT) & (self.state != PENDING)

    # ---------- setup ----------
    def _set_grid(self, g: Grid):
        self.grid = g
        self.frac = open_fraction(g.walk, CELL)
        self.surface = g.surface.copy()
        self.hazard = np.zeros_like(g.walk)
        self.reserved = np.zeros_like(g.walk)
        self.exit_at = np.full((g.ny, g.nx), -1, np.int16)
        for i, e in enumerate(self.exits):
            self.exit_at[g.exit_cells[e.id]] = i
        self.has_steps = bool(g.steps.any()) or any(not e.stepFree for e in self.exits)

    def _spawn_crowd(self):
        sc, rng, g = self.sc, self.rng, self.grid
        n0, n1 = sc.crowdSize, sc.arrivals.count
        n = n0 + n1
        index = {z: i for i, z in enumerate(g.zone_ids)}

        # Groups first, so members share a start area, speed, guidance and reaction.
        sizes: list[int] = []
        initial_groups = 0
        for part, total in enumerate((n0, n1)):
            left, grouped = total, int(round(total * sc.groupShare))
            while grouped >= 2:
                s = min(int(rng.integers(2, 6)), grouped)
                sizes.append(s)
                grouped -= s
                left -= s
            sizes += [1] * left
            if part == 0:
                initial_groups = len(sizes)
            else:  # arrival times follow this order, so groups and people on their own must be mixed
                sizes[initial_groups:] = rng.permutation(sizes[initial_groups:]).tolist() if total else []
        sizes_a = np.array(sizes)
        ng = len(sizes_a)
        self.group = np.repeat(np.arange(ng), sizes_a)
        self.leader = np.repeat(np.cumsum(sizes_a) - sizes_a, sizes_a)
        self.group_size = sizes_a

        def pick_zones(dist, count):
            if not dist:
                w = g.zone_area / g.zone_area.sum()
            else:
                w = np.zeros(len(g.zone_ids))
                for d in dist:
                    w[index[d.zoneId]] += d.share
                w /= w.sum()
            return rng.choice(len(w), size=count, p=w)

        g_zone = np.concatenate([pick_zones(sc.distribution, initial_groups),
                                 pick_zones(sc.arrivals.destinations or sc.distribution, ng - initial_groups)])
        self.x, self.y = np.zeros(n), np.zeros(n)
        gx, gy = np.zeros(ng), np.zeros(ng)
        for z in range(len(g.zone_ids)):
            members = np.nonzero(g_zone[:initial_groups] == z)[0]
            if len(members):
                cy, cx = np.nonzero(g.zone == z)
                k = rng.integers(0, len(cy), len(members))
                gx[members], gy[members] = cx[k], cy[k]
        ix = np.arange(n0)
        self.x[ix] = (gx[self.group[ix]] + rng.random(n0)) * CELL
        self.y[ix] = (gy[self.group[ix]] + rng.random(n0)) * CELL

        v0 = np.clip(rng.normal(sc.desiredSpeedMean, sc.desiredSpeedSd, n), 0.3, 2.0)
        self.rm = rng.random(n) < sc.reducedMobilityShare
        v0[self.rm] = np.clip(rng.normal(sc.reducedMobilitySpeed, 0.1, int(self.rm.sum())), 0.3, 2.0)
        slow = np.full(ng, np.inf)
        np.minimum.at(slow, self.group, v0)
        self.v0 = np.minimum(slow[self.group] * (1 + 0.3 * sc.urgency), 2.6)
        # Companions stay with a reduced-mobility member, so the whole group needs step-free routes.
        self.step_free = np.zeros(ng, bool)
        self.step_free[self.group[self.rm]] = True
        self.step_free = self.step_free[self.group]
        self.r = rng.uniform(0.20, 0.25, n)
        self.compliant = (rng.random(ng) < sc.compliance)[self.group]
        react = np.zeros(ng) if sc.reactionMedianSec == 0 else \
            np.minimum(rng.lognormal(np.log(sc.reactionMedianSec), 0.6, ng), 120)
        self.reaction = react[self.group]
        self.stop_at = rng.random(n)
        self.dest = g_zone[self.group]
        arrive = np.zeros(ng)
        when = np.sort(rng.random(ng - initial_groups))
        if profile := sc.arrivals.profile:
            done = np.cumsum([0, *profile]) / sum(profile)
            when = np.interp(when, done, np.linspace(0, 1, len(done)))
        arrive[initial_groups:] = when * sc.arrivals.durationSec
        self.arrive_at = arrive[self.group]
        nent = max(len(self.venue.entrances), 1)
        gate = np.arange(ng) % nent
        if sc.arrivals.entrances:
            share = {e.entranceId: e.share for e in sc.arrivals.entrances}
            upto = np.cumsum([share.get(e.id, 0) for e in self.venue.entrances])
            # Golden-ratio steps mix the gates evenly over time without using the random stream.
            gate = np.searchsorted(upto / upto[-1], np.arange(ng) * 0.6180339887 % 1, side="right")
        self.entrance = gate[self.group]
        self.state = np.full(n, DWELL, np.int8)
        self.state[n0:] = PENDING
        self.resume = self.state.copy()
        self.surge_until = np.zeros(n)
        self.start_at = np.full(n, np.inf)
        self.target = np.full(n, -1, np.int16)
        self.assigned = np.full(n, -1, np.int16)
        self.assigned_at = np.full(n, np.inf)
        self.known = np.zeros(n, np.int64)          # bitmask of exits this person believes are closed
        self.known_next = np.zeros(n, np.int64)     # the same, as announced with the pending guidance
        self.hx, self.hy = np.zeros(n), np.zeros(n)
        self.rho, self.speed = np.zeros(n), np.zeros(n)
        self.opposed = np.zeros(n)
        self.exit_time = np.full(n, np.nan)

    # ---------- fields ----------
    def _cost(self, congested: bool):
        c = 1 / self.surface
        if congested:
            i = np.nonzero(self.inside)[0]
            cy, cx = self.grid.cell_of(self.x[i], self.y[i])
            counts = np.bincount(cy * self.grid.nx + cx, minlength=self.grid.nx * self.grid.ny)
            # People judge crowding over several metres, not per cell. Less smoothing makes them zigzag.
            def blur(a):
                return ndimage.gaussian_filter(a.astype(float), 3 / CELL, truncate=2)
            rho = blur(counts.reshape(self.grid.walk.shape)) / CELL**2 / np.maximum(blur(self.grid.walk), 0.05)
            c = c / np.maximum(weidmann(rho), 0.15)
        c = np.where(self.reserved, c * RESERVED_COST, c)
        return np.where(self.hazard, c * HAZARD_COST, c)

    def _refresh_static(self):
        """Uncongested distances: used to decide which exit is nearest."""
        g, cost = self.grid, self._cost(False)
        ne = len(self.exits)
        self.near = np.empty((2, ne, g.ny, g.nx))
        flat = g.walk & ~g.steps
        for i, e in enumerate(self.exits):
            self.near[0, i] = dijkstra(g.walk, cost, *g.exit_cells[e.id], CELL)
            if not self.has_steps:
                self.near[1, i] = self.near[0, i]
            elif e.stepFree:
                self.near[1, i] = dijkstra(flat, cost, *g.exit_cells[e.id], CELL)
            else:
                self.near[1, i] = np.inf

    def _refresh_flow(self):
        """Congestion-aware walking directions, one flow field per destination."""
        g, cost = self.grid, self._cost(True)
        ne, nz = len(self.exits), len(g.zone_ids)
        if not hasattr(self, "flow") or self.flow.shape[2:] != g.walk.shape:
            self.flow = np.zeros((2 * ne + 1 + nz, 2, g.ny, g.nx), np.float32)
            self.goal_dist = np.full((1 + nz, g.ny, g.nx), np.inf, np.float32)
        flat = g.walk & ~g.steps
        used = {(int(s and self.has_steps), int(t)) for s, t in zip(self.step_free[self.inside], self.target[self.inside]) if t >= 0}
        for sf, i in sorted(used):
            e, walk = self.exits[i], flat if sf else g.walk
            f = descent(walk, dijkstra(walk, cost, *g.exit_cells[e.id], CELL))
            # Inside the doorway, walk to the door line itself.
            cy, cx = g.exit_cells[e.id]
            (ax, ay), (bx, by) = e.segmentM
            qx, qy = (cx + .5) * CELL, (cy + .5) * CELL
            s = np.clip(((qx - ax) * (bx - ax) + (qy - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2), 0, 1)
            vx, vy = ax + s * (bx - ax) - qx, ay + s * (by - ay) - qy
            norm = np.maximum(np.hypot(vx, vy), 1e-9)
            f[0, cy, cx], f[1, cy, cx] = vx / norm, vy / norm
            self.flow[sf * ne + i] = f
        goals = []
        if (self.state == SURGE).any() and len(g.stage_cells[0]):
            goals.append((0, g.stage_cells))
        for z in np.unique(self.dest[self.state == ARRIVING]):
            cy, cx = np.nonzero(g.zone == z)
            d = (cy - cy.mean()) ** 2 + (cx - cx.mean()) ** 2
            near = d <= np.quantile(d, 0.02)
            goals.append((1 + int(z), (cy[near], cx[near])))
        for k, cells in goals:
            d = dijkstra(g.walk, cost, *cells, CELL)
            self.goal_dist[k] = d
            self.flow[2 * ne + k] = descent(g.walk, d)

    # ---------- exits ----------
    def exit_closed(self) -> np.ndarray:
        out = np.zeros(len(self.exits), bool)
        for i, e in enumerate(self.exits):
            cells = self.grid.exit_cells[e.id]
            out[i] = self.exit_status[i] in ("blocked", "reserve") or self.exit_unsafe(i, cells)
        return out

    def exit_unsafe(self, i, cells=None) -> bool:
        cells = cells or self.grid.exit_cells[self.exits[i].id]
        return len(cells[0]) == 0 or bool(self.hazard[cells].mean() > 0.5)

    def exit_capacity(self) -> np.ndarray:
        cap = np.array([e.capacityPerMin for e in self.exits], float) * self.exit_factor
        return np.where(self.exit_closed(), 0, cap)

    # ---------- people's choices ----------
    def _decide(self):
        t = self.t
        self.state[(self.state == DWELL) & (self.start_at <= t)] = MOVING
        back = (self.state == SURGE) & (self.surge_until <= t)
        self.state[back] = self.resume[back]
        m = np.nonzero(self.state == MOVING)[0]
        if not len(m):
            return
        closed = self._closed
        closed_bits = int((closed << np.arange(len(closed))).sum())
        # Guidance arrives after each person's own reaction delay.
        told = m[(self.assigned_at[m] <= t) & (self.assigned[m] >= 0)]
        fresh = told[np.isfinite(self.assigned_at[told])]
        self.known[fresh] = self.known_next[fresh]
        self.assigned_at[fresh] = -np.inf
        # Guidance lands after the reaction delay. Whoever has nearly reached an open exit by then keeps going.
        arrived = (self._near_exit() & ~closed[self.target])[fresh]
        self.assigned[fresh[arrived]] = self.target[fresh[arrived]]
        self.target[fresh] = self.assigned[fresh]
        # People learn that an exit is closed on coming within 10 m of it.
        tg = self.target[m]
        has = tg >= 0
        mid = np.array([np.mean(e.segmentM, axis=0) for e in self.exits])
        d = np.hypot(self.x[m] - mid[tg, 0], self.y[m] - mid[tg, 1])
        found = m[has & closed[tg] & (d <= DISCOVER_M)]
        self.known[found] |= closed_bits
        lost = m[~has]
        self.known[lost] = closed_bits  # nowhere left to go: look around again
        wrong = (self.target[m] < 0) | ((self.known[m] >> np.maximum(self.target[m], 0)) & 1).astype(bool)
        c = m[wrong]
        if len(c):
            cy, cx = self.grid.cell_of(self.x[c], self.y[c])
            dist = self.near[self.step_free[c].astype(int), :, cy, cx].copy()
            dist[((self.known[c, None] >> np.arange(len(self.exits))) & 1).astype(bool)] = np.inf
            best = np.argmin(dist, axis=1)
            self.target[c] = np.where(np.isfinite(dist[np.arange(len(c)), best]), best, -1)
        # Groups stay together: follow the leader while the leader is still walking.
        lead = self.leader[m]
        with_leader = self.state[lead] == MOVING
        self.target[m[with_leader]] = self.target[lead[with_leader]]

    def start_egress(self):
        if self.egress_at is None:
            self.phase, self.egress_at = "egress", self.t
            i = self.inside
            self.start_at[i] = np.minimum(self.start_at[i], self.t + self.reaction[i])
            self.state[self.state == ARRIVING] = DWELL
            self.arrive_at[self.state == PENDING] = np.inf

    def apply_plan(self, assignments, extra_delay: float = 0.0):
        """Give approved guidance to people who follow it. Only the operator-approval path calls this."""
        g, t = self.grid, self.t
        zone = self._zones_now()
        closed = self._closed = self.exit_closed()
        # Keep going: people close to an open exit, and slower groups that were already guided to one.
        settled = (self._near_exit() | (self.step_free & (self.assigned >= 0) & (self.assigned == self.target))) & \
            ~closed[self.target]
        bits = int((closed << np.arange(len(closed))).sum())
        by_zone: dict[str, list] = {}
        for a in assignments:
            if a.share > 0:
                by_zone.setdefault(a.zoneId, []).append(a)
        for zid, parts in by_zone.items():
            z = g.zone_ids.index(zid)
            # A group is guided where its first member still inside the zone stands.
            members = np.nonzero((zone == z) & self.compliant & self.inside & ~settled)[0]
            if not len(members):
                continue
            uniq, first, back = np.unique(self.group[members], return_index=True, return_inverse=True)
            heads = members[first]
            size = np.bincount(back)
            ex = np.array([self.exit_index[a.exitId] for a in parts])
            cy, cx = g.cell_of(self.x[heads], self.y[heads])
            d = self.near[self.step_free[heads].astype(int)[:, None], ex[None, :], cy[:, None], cx[:, None]].copy()
            d[:, closed[ex]] = np.inf
            d[self.target[heads][:, None] == ex[None, :]] -= 10  # prefer not to turn people around
            quota = np.array([a.share for a in parts]) * len(members)
            s = np.sort(np.where(np.isfinite(d), d, 1e6), axis=1)
            regret = s[:, 1] - s[:, 0] if len(ex) > 1 else s[:, 0]
            choice = np.full(len(heads), -1)
            # Slower walkers choose first, so they get the shortest of the assigned routes.
            for h in np.lexsort((-regret, ~self.step_free[heads])):
                opts = [k for k in np.argsort(d[h], kind="stable") if np.isfinite(d[h, k])]
                if opts:
                    k = next((k for k in opts if quota[k] >= size[h] * 0.5), max(opts, key=lambda k: quota[k]))
                    quota[k] -= size[h]
                    choice[h] = k
            pick = choice[back]
            ok = pick >= 0
            who = members[ok]
            self.assigned[who] = ex[pick[ok]]
            self.assigned_at[who] = t + extra_delay + self.reaction[who]
            self.known_next[who] = bits
            release = np.array([a.releaseAtSec for a in parts])[pick[ok]]
            wait = (self.state[who] == DWELL) & (release > 0)
            self.start_at[who[wait]] = np.maximum(self.start_at[who[wait]], t + release[wait])

    def _near_exit(self) -> np.ndarray:
        """People walking to an exit who are already close to it."""
        mid = np.array([np.mean(e.segmentM, axis=0) for e in self.exits])
        return (self.state == MOVING) & (self.target >= 0) & (
            np.hypot(self.x - mid[self.target, 0], self.y - mid[self.target, 1]) < ARRIVING_M)

    # ---------- incidents ----------
    def add_incident(self, type_: str, target: str = "", params: dict | None = None) -> Incident:
        p = dict(params or {})
        self._check_incident(type_, target, p)
        inc = Incident(id=f"i{self._next_incident}", type=type_, targetId=target, params=p, startMs=self.ms)
        self._next_incident += 1
        if type_ == "egress_start":
            self.start_egress()
            inc.active, inc.endMs = False, self.ms
        elif type_ == "stage_surge":
            self._surge(p)
        self.incidents.append(inc)
        self._rebuild()
        if type_ == "medical":
            self._reserve_route(inc)
        return inc

    def _check_incident(self, type_, target, p):
        if type_ in ("exit_blocked", "exit_restricted", "exit_open") and target not in self.exit_index:
            raise ValueError(f"unknown exit '{target}'")
        if type_ == "exit_restricted" and not 0 < float(p.get("factor", 0.5)) <= 1:
            raise ValueError("factor must be between 0 and 1")
        if type_ in ("fire", "medical"):
            if not (0 <= float(p.get("x", -1)) <= self.venue.widthM and 0 <= float(p.get("y", -1)) <= self.venue.heightM):
                raise ValueError("the incident needs a position inside the venue")
            if not 0 < float(p.get("radiusM", 3)) <= 200 or not 0 <= float(p.get("growthMPerS", 0)) <= 5:
                raise ValueError("radiusM or growthMPerS is out of range")
        if type_ == "barrier_failure" and target not in {o.id for o in self.venue.obstacles} and \
                len(p.get("segmentM", [])) != 2:
            raise ValueError("choose a barrier that failed, or give the newly blocked segmentM")
        if type_ == "severe_weather":
            if not 0.2 <= float(p.get("surfaceFactor", 0.8)) <= 1:
                raise ValueError("surfaceFactor must be between 0.2 and 1")
            if set(p.get("zoneIds", [])) - set(self.grid.zone_ids):
                raise ValueError("unknown zone in zoneIds")
        if type_ == "stage_surge":
            if not 0 < float(p.get("share", 0.5)) <= 1 or not 0 < float(p.get("durationSec", 60)) <= 3600:
                raise ValueError("share or durationSec is out of range")
            if not len(self.grid.stage_cells[0]):
                raise ValueError("this venue has no stage")

    def clear_incident(self, iid: str) -> Incident:
        inc = next((i for i in self.incidents if i.id == iid), None)
        if inc is None:
            raise KeyError(iid)
        if inc.active:
            inc.active, inc.endMs = False, self.ms
            if inc.type == "stage_surge":
                self.surge_until[:] = np.minimum(self.surge_until, self.t)
            self._rebuild()
        return inc

    def update_incident(self, iid: str, params: dict) -> Incident:
        inc = next((i for i in self.incidents if i.id == iid and i.active), None)
        if inc is None:
            raise KeyError(iid)
        merged = {**inc.params, **params}
        self._check_incident(inc.type, inc.targetId, merged)
        inc.params = merged
        self._rebuild()
        return inc

    def _surge(self, p):
        g = self.grid
        d = g.distance_from(g.stage_cells)
        cy, cx = g.cell_of(self.x, self.y)
        heads = np.nonzero(self.inside & (self.leader == np.arange(len(self.x))) & (self.state != SURGE)
                           & (d[cy, cx] <= float(p.get("radiusM", 40))))[0]
        chosen = heads[self.rng.random(len(heads)) < float(p.get("share", 0.5))]
        who = np.nonzero(np.isin(self.leader, chosen) & self.inside)[0]
        self.resume[who] = np.where(self.state[who] == MOVING, MOVING, DWELL)
        self.state[who] = SURGE
        self.surge_until[who] = self.t + float(p.get("durationSec", 60))

    def _rebuild(self):
        """Re-derive everything incidents affect from the list of active incidents."""
        active = [i for i in self.incidents if i.active]
        for k, e in enumerate(self.exits):
            self.exit_status[k], self.exit_factor[k] = e.status, 1.0
        for i in active:
            if i.type in ("exit_blocked", "exit_restricted", "exit_open"):
                k = self.exit_index[i.targetId]
                self.exit_status[k] = i.type.removeprefix("exit_")
                self.exit_factor[k] = float(i.params.get("factor", 0.5)) if i.type == "exit_restricted" else 1.0
        broken = [i for i in active if i.type == "barrier_failure"]
        key = [i.id for i in broken]
        if key != getattr(self, "_broken", []):
            self._broken = key
            gone = {i.targetId for i in broken}
            self.venue.obstacles = [o for o in self.base_venue.obstacles if o.id not in gone] + [
                Obstacle(id=f"debris-{i.id}", kind="barrier", polygonM=i.params["segmentM"])
                for i in broken if len(i.params.get("segmentM", [])) == 2]
            self._set_grid(build_grid(self.venue))
            self._unstick()
        self.surface = self.grid.surface.copy()
        for i in active:
            if i.type == "severe_weather":
                zones = i.params.get("zoneIds") or self.grid.zone_ids
                hit = np.isin(self.grid.zone, [self.grid.zone_ids.index(z) for z in zones])
                self.surface[hit] *= float(i.params.get("surfaceFactor", 0.8))
        self._update_hazard()
        self._dirty = True

    def _unstick(self):
        """Anyone standing where a wall just appeared moves to the nearest free cell."""
        g = self.grid
        cy, cx = g.cell_of(self.x, self.y)
        bad = np.nonzero(self.inside & ~g.walk[cy, cx])[0]
        if len(bad):
            _, (iy, ix) = ndimage.distance_transform_edt(~g.walk, return_indices=True)
            self.x[bad] = (ix[cy[bad], cx[bad]] + .5) * CELL
            self.y[bad] = (iy[cy[bad], cx[bad]] + .5) * CELL

    def _update_hazard(self):
        """Fires expand. Returns with self.hazard covering every active hazard polygon."""
        new = np.zeros_like(self.grid.walk)
        for i in self.incidents:
            if i.active and i.type in ("fire", "medical"):
                r = float(i.params.get("radiusM", 3)) + float(i.params.get("growthMPerS", 0)) * (self.ms - i.startMs) / 1000
                poly = Point(i.params["x"], i.params["y"]).buffer(r, 6)
                i.polygonM = [(round(a, 2), round(b, 2)) for a, b in poly.exterior.coords[:-1]]
                new |= self.grid.mask(poly)
        if not np.array_equal(new, self.hazard):
            self.hazard = new
            self._dirty = True
        burning = np.zeros_like(new)
        for i in self.incidents:
            if i.active and i.type == "fire":
                burning |= self.grid.mask(Polygon(i.polygonM).buffer(5))
        self.smoke = np.where(burning, 0.6, 1.0)
        corridor = np.zeros_like(new)
        if self.responder_corridor:
            corridor |= self.grid.mask(LineString(self.responder_corridor).buffer(CONFIG["corridor"]["widthM"] / 2))
        for i in self.incidents:
            if i.active and len(i.responderPathM) > 1:
                corridor |= self.grid.mask(LineString(i.responderPathM).buffer(CONFIG["corridor"]["widthM"] / 2))
        if not np.array_equal(corridor, self.reserved):
            self.reserved = corridor
            self._dirty = True

    def _reserve_route(self, inc: Incident):
        """Responders enter by the nearest door; the crowd is routed around that strip."""
        g = self.grid
        d = g.distance_from(tuple(np.atleast_1d(c) for c in g.cell_of(inc.params["x"], inc.params["y"])))
        doors = list(g.entrance_cells.values()) + list(g.exit_cells.values())
        best = min((c for c in doors if len(c[0])), key=lambda c: d[c].min(), default=None)
        if best is not None and np.isfinite(d[best].min()):
            k = int(np.argmin(d[best]))
            inc.responderPathM = self.trace(d, (best[1][k] + .5) * CELL, (best[0][k] + .5) * CELL)
            self._update_hazard()

    def trace(self, dist, x, y, limit=2000):
        """Follow a distance field downhill from a point; used to draw routes."""
        g = self.grid
        cy, cx = (int(c) for c in g.cell_of(x, y))
        pts = [(x, y)]
        for _ in range(limit):
            if not np.isfinite(dist[cy, cx]) or dist[cy, cx] == 0:
                break
            best = (dist[cy, cx], cy, cx)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    yy, xx = cy + dy, cx + dx
                    if 0 <= yy < g.ny and 0 <= xx < g.nx and g.walk[yy, cx] and g.walk[cy, xx]:
                        best = min(best, (dist[yy, xx], yy, xx))
            if (best[1], best[2]) == (cy, cx):
                break
            _, cy, cx = best
            pts.append(((cx + .5) * CELL, (cy + .5) * CELL))
        return simplify(pts)

    # ---------- main loop ----------
    def step(self) -> list[Incident]:
        """Advance 0.1 s. Returns incidents that started in this step."""
        t = self.t
        started = []
        if self.sc.egressStartSec is not None and self.egress_at is None and t >= self.sc.egressStartSec:
            self.start_egress()
        while self._events and self._events[0].timeSec <= t:
            e = self._events.pop(0)
            started.append(self.add_incident(e.type, e.targetId, e.params))
        if self.tick % 10 == 0:
            self._update_hazard()
        if self._dirty:
            self._refresh_static()
        if self._dirty or self.tick % 5 == 0:
            self._closed = self.exit_closed()
            self._decide()
        if self._dirty or self.tick % REFRESH_STEPS == 0:
            self._refresh_flow()
        self._dirty = False
        if self.sc.arrivals.count:
            self._admit()
        self._walk()
        self._leave()
        self.tick += 1
        if self.tick % 10 == 0:
            self._record()
        return started

    def _walk(self):
        idx = np.nonzero(self.inside)[0]
        if not len(idx):
            return
        g, ne = self.grid, len(self.exits)
        x, y = self.x[idx], self.y[idx]
        cy, cx = (y / CELL).astype(int), (x / CELL).astype(int)
        st, tg = self.state[idx], self.target[idx]
        k = np.full(len(idx), -1)
        go = (st == MOVING) & (tg >= 0)
        k[go] = (self.step_free[idx][go] & self.has_steps) * ne + tg[go]
        if (st == SURGE).any():
            s = (st == SURGE) & (self.goal_dist[0, cy, cx] > 0.6)
            k[s] = 2 * ne
        arr = st == ARRIVING
        if arr.any():
            # Each person settles at a random depth of the destination zone, so it fills evenly.
            z = self.dest[idx]
            here = g.zone[cy, cx] == z
            reach = np.sqrt(g.zone_area[z] / np.pi)
            settled = arr & here & (self.goal_dist[1 + z, cy, cx] <= reach * np.sqrt(self.stop_at[idx]))
            self.state[idx[settled]] = DWELL
            m = arr & ~settled
            k[m] = 2 * ne + 1 + z[m]
        hx, hy = np.zeros(len(idx)), np.zeros(len(idx))
        w = k >= 0
        hx[w], hy[w] = self.flow[k[w], 0, cy[w], cx[w]], self.flow[k[w], 1, cy[w], cx[w]]

        # Standing people spread out to a comfortable spacing; walkers accept body contact.
        r = np.where(st == DWELL, self.r[idx] * 1.25, self.r[idx])
        total, _, opposed, px, py, contact, pace = neighbours(x, y, r, hx, hy, self.speed[idx], 1 - 0.15 * self.sc.urgency,
                                                   self.venue.widthM, self.venue.heightM)
        rho = total / (np.pi * self.frac[cy, cx])
        self.rho[idx] = rho
        self.opposed[idx] = opposed / np.maximum(total - 1, 1)
        v = np.maximum(self.v0[idx] * weidmann(rho), MIN_SPEED) * self.surface[cy, cx] * self.smoke[cy, cx]
        v = np.minimum(v, 0.9 * pace)     # touching the person ahead: walk just below their pace
        pass_by = contact == 2            # head-on: squeeze forward slowly and step to the right
        v = np.where(pass_by, np.minimum(v, MIN_SPEED), v)

        # Loose groups drift back together.
        ng = len(self.group_size)
        gi = self.group[idx]
        cnt = np.maximum(np.bincount(gi, minlength=ng), 1)
        dx = np.bincount(gi, x, ng)[gi] / cnt[gi] - x
        dy = np.bincount(gi, y, ng)[gi] / cnt[gi] - y
        far = np.hypot(dx, dy)
        pull = np.where((far > 2) & (far < 10) & w, 0.3 / np.maximum(far, 1e-9), 0)
        noise = self.rng.normal(0, 0.1, (2, len(idx)))
        wx, wy = hx + (dx * pull + noise[0]) * w, hy + (dy * pull + noise[1]) * w
        norm = np.maximum(np.hypot(wx, wy), 1e-9)
        mx, my = wx / norm * v * DT * w, wy / norm * v * DT * w
        cap = 0.06 / np.maximum(np.hypot(px, py), 0.06)  # separation moves people at most 0.6 m/s
        side = np.where(pass_by, 0.3 * DT, 0)
        mx += px * cap - hy * side
        my += py * cap + hx * side
        nx_, ny_ = x.copy(), y.copy()
        move(nx_, ny_, mx, my, g.walk, CELL)
        along = np.maximum((nx_ - x) * hx + (ny_ - y) * hy, 0) / DT
        self.speed[idx] += 0.1 * (np.where(w, along, 0) - self.speed[idx])
        self.x[idx], self.y[idx], self.hx[idx], self.hy[idx] = nx_, ny_, hx, hy

    def _leave(self):
        cap = self.exit_capacity_now = np.where(
            self._closed, 0, np.array([e.capacityPerMin for e in self.exits]) * self.exit_factor)
        per_s = cap / 60
        # An idle exit saves up less than two people, so a short burst cannot beat its capacity.
        self.tokens = np.where(cap > 0, np.minimum(self.tokens + per_s * DT, 1 + per_s * DT), 0)
        ready = np.nonzero((self.state == MOVING) & (self.target >= 0))[0]
        if not len(ready):
            return
        cy, cx = self.grid.cell_of(self.x[ready], self.y[ready])
        ready = ready[self.exit_at[cy, cx] == self.target[ready]]
        for i in np.unique(self.target[ready]):
            k = int(self.tokens[i] + 1e-9)
            if k < 1:
                continue
            q = ready[self.target[ready] == i]
            (ax, ay), (bx, by) = self.exits[i].segmentM
            n = np.hypot(bx - ax, by - ay)
            d = np.abs((bx - ax) * (self.y[q] - ay) - (by - ay) * (self.x[q] - ax)) / n
            out = q[np.argsort(d, kind="stable")[:k]]
            self.state[out] = OUT
            self.exit_time[out] = self.t + DT
            self.exited_by[i] += len(out)
            self.tokens[i] -= len(out)

    def _admit(self):
        for i, e in enumerate(self.venue.entrances):
            rate = e.ratePerMin * self.entr_factor[i] / 60
            self.entr_tokens[i] = min(self.entr_tokens[i] + rate * DT, max(rate, 1)) if rate else 0
            k = int(self.entr_tokens[i] + 1e-9)
            if k < 1 or self.phase != "event":
                continue
            cy, cx = self.grid.entrance_cells[e.id]
            waiting = np.nonzero((self.state == PENDING) & (self.entrance == i) & (self.arrive_at <= self.t))[0][:k]
            if not len(waiting) or not len(cy):
                continue
            c = self.rng.integers(0, len(cy), len(waiting))
            self.x[waiting] = (cx[c] + self.rng.random(len(waiting))) * CELL
            self.y[waiting] = (cy[c] + self.rng.random(len(waiting))) * CELL
            self.state[waiting] = ARRIVING
            self.entr_tokens[i] -= len(waiting)
            self.metrics.total += len(waiting)
            self._dirty = self._dirty or not self.goal_dist[1 + self.dest[waiting[0]]].min() == 0

    def outside_queue(self) -> int:
        return int(((self.state == PENDING) & (self.arrive_at <= self.t)).sum())

    # ---------- measurement ----------
    realtime = False

    @property
    def ms(self) -> int:
        return int(round(self.t * 1000))

    def _zones_now(self):
        cy, cx = self.grid.cell_of(self.x, self.y)
        return np.where(self.inside, self.grid.zone[cy, cx], -1)

    def _record(self):
        nz = len(self.grid.zone_ids)
        z = self._zones_now()
        if len(self._zone_prev) == len(z):
            ch = z != self._zone_prev
            self.zone_in += np.bincount(z[ch & (z >= 0)], minlength=nz)
            self.zone_out += np.bincount(self._zone_prev[ch & (self._zone_prev >= 0)], minlength=nz)
        self._zone_prev = z
        self._history.append((self.t, self.zone_in.copy(), self.zone_out.copy(), self.exited_by.copy()))
        rho = self.rho[self.inside]
        m = self.metrics
        red, crit = CONFIG["thresholds"]["moving"]["red"], CONFIG["thresholds"]["moving"]["critical"]
        m.personSecRed += float((rho >= red).sum())
        m.personSecCritical += float((rho >= crit).sum())
        n = CONFIG["risk"]["hotspotMinPeople"]
        if len(rho) >= n:
            m.peakLocalDensity = max(m.peakLocalDensity, float(np.partition(rho, -n)[-n]))

    def get_state(self, run_id: str = "") -> CrowdState:
        g = self.grid
        zone = self._zones_now()
        t0, in0, out0, ex0 = self._history[0] if self._history else (self.t, self.zone_in, self.zone_out, self.exited_by)
        span = max(self.t - t0, 1.0)
        rate = 60 / span
        least = CONFIG["risk"]["hotspotMinPeople"]
        zones = []
        for i, zid in enumerate(g.zone_ids):
            a = np.nonzero(zone == i)[0]
            rho, mv = self.rho[a], a[np.isin(self.state[a], (MOVING, SURGE, ARRIVING)) &
                                     ((self.hx[a] != 0) | (self.hy[a] != 0))]
            p95 = float(np.percentile(rho, 95)) if len(a) else 0.0
            local, spot = p95, None
            if len(a) >= least:
                order = np.argpartition(rho, -least)[-least:]
                local = max(p95, float(rho[order].min()))
                top = a[order[np.argmax(rho[order])]]
                spot = (round(float(self.x[top]), 1), round(float(self.y[top]), 1))
            speed = float(self.speed[mv].mean()) if len(mv) else 0.0
            zones.append(ZoneState(
                zoneId=zid, count=len(a), densityAvg=round(len(a) / max(g.zone_area[i], 1e-9), 3),
                densityP95=round(p95, 3), densityLocal=round(local, 3), hotspotM=spot, avgSpeed=round(speed, 3),
                slowdown=round(float(np.clip(1 - speed / self.v0[mv].mean(), 0, 1)), 3) if len(mv) else 0.0,
                movingShare=round(len(mv) / len(a), 3) if len(a) else 0.0,
                counterflowShare=round(float((self.opposed[mv] > 0.25).mean()), 3) if len(mv) else 0.0,
                inflowPerMin=round(float(self.zone_in[i] - in0[i]) * rate, 1),
                outflowPerMin=round(float(self.zone_out[i] - out0[i]) * rate, 1),
                queueLength=int(((self.speed[mv] < 0.3) & (self.rho[mv] > 2)).sum())))
        cap = self.exit_capacity()
        exits = []
        walking, near = self.inside & (self.state == MOVING), self._near_exit()
        for i, e in enumerate(self.exits):
            here = near & walking & (self.target == i)
            q = int((here & (self.speed < 0.4)).sum())
            by_zone = np.bincount(zone[here & (zone >= 0)], minlength=len(g.zone_ids))
            flow = float(self.exited_by[i] - ex0[i]) * rate
            status = self.exit_status[i]
            if status in ("open", "restricted") and self.exit_unsafe(i):
                status = "unsafe"
            exits.append(ExitState(exitId=e.id, status=status, capacityPerMin=round(float(cap[i]), 1),
                                   flowPerMin=round(flow, 1), queueLength=q,
                                   arriving={g.zone_ids[k]: int(by_zone[k]) for k in np.nonzero(by_zone)[0]}, exited=int(self.exited_by[i]),
                                   loadRatio=round(flow / cap[i], 3) if cap[i] else 0))
        return CrowdState(runId=run_id, simTimeMs=self.ms, zones=zones, exits=exits,
                          remaining=int(self.inside.sum()), exited=int((self.state == OUT).sum()))

    def finished(self) -> bool:
        if self.t >= self.sc.timeLimitSec:
            return True
        return self.egress_at is not None and not self.inside.any()

    def final_metrics(self) -> Metrics:
        m = self.metrics.model_copy(deep=True)
        done = np.isfinite(self.exit_time)
        m.evacuated, m.notEvacuated = int(done.sum()), int(self.inside.sum())
        m.exitUse = {e.id: int(n) for e, n in zip(self.exits, self.exited_by)}
        if self.egress_at is not None and done.any():
            times = np.sort(self.exit_time[done]) - self.egress_at
            need = int(np.ceil(0.95 * m.total))
            if m.notEvacuated == 0:
                m.evacuationTimeSec = round(float(times[-1]), 1)
            if len(times) >= need:
                m.t95Sec = round(float(times[need - 1]), 1)
            rm = self.rm & (self.inside | done)
            if rm.any() and not (rm & self.inside).any():
                m.reducedMobilityClearanceSec = round(float(self.exit_time[rm].max() - self.egress_at), 1)
        for k in ("peakLocalDensity", "personSecRed", "personSecCritical"):
            setattr(m, k, round(getattr(m, k), 2))
        return m

    def frame(self) -> tuple[np.ndarray, np.ndarray]:
        """Anonymous positions in centimetres and a quantised local density (x10)."""
        i = self.inside
        xy = np.empty((int(i.sum()), 2), "<u2")
        xy[:, 0], xy[:, 1] = self.x[i] * 100, self.y[i] * 100
        return xy, np.clip(self.rho[i] * 10, 0, 255).astype(np.uint8)

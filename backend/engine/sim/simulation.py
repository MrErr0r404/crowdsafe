"""Agent-based crowd simulation.

Simplifications (full list in docs/assumptions.md): people are discs, speed follows the Weidmann
relation on local density, separation is geometric. The model does NOT calculate physical crush forces.
"""
from __future__ import annotations

from collections import deque

import numpy as np
from scipy import ndimage

from ..kernels import descent, dijkstra, move, neighbours, open_fraction
from ..models import Incident, Metrics, Scenario, Venue
from ..venue.grid import CELL, Grid, build_grid
from .common import (ARRIVING, ARRIVING_M, DISCOVER_M, DT, DWELL, HAZARD_COST, MIN_SPEED, MOVING, OUT, PENDING, REFRESH_STEPS,
                     RESERVED_COST, SURGE, weidmann)
from .crowd import CrowdSetup
from .incidents import Incidents
from .measure import Measurement


class Simulation(CrowdSetup, Incidents, Measurement):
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
        used = {(int(s and self.has_steps), int(t))
                for s, t in zip(self.step_free[self.inside], self.target[self.inside], strict=True) if t >= 0}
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

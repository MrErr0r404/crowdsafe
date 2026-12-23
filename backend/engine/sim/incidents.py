"""Blocked exits, fires, surges and other events, and how they change the floor."""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from shapely.geometry import LineString, Point, Polygon

from ..config import CONFIG
from ..models import Incident, Obstacle
from ..venue.grid import CELL, build_grid
from .common import DWELL, MOVING, SURGE, simplify


class Incidents:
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

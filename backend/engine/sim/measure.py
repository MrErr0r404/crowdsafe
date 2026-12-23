"""What the simulation reports: zone and exit states, final results and anonymous positions."""
from __future__ import annotations

import numpy as np

from ..config import CONFIG
from ..models import CrowdState, ExitState, Metrics, ZoneState
from .common import ARRIVING, MOVING, OUT, SURGE


class Measurement:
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
        m.exitUse = {e.id: int(n) for e, n in zip(self.exits, self.exited_by, strict=True)}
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

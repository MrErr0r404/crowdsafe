"""Two transparent short-horizon forecasts per zone: robust trend and flow balance."""
from __future__ import annotations

from collections import deque
from itertools import pairwise

import numpy as np

from ..config import CONFIG
from ..models import CrowdState, HorizonForecast, LevelBands, ZoneForecast
from ..risk.levels import density_level

CFG = CONFIG["predict"]


def theil_sen(t, v) -> float:
    """Median of all pairwise slopes: one odd sample cannot swing it."""
    t, v = np.asarray(t, float), np.asarray(v, float)
    i, j = np.triu_indices(len(t), 1)
    return float(np.median((v[j] - v[i]) / (t[j] - t[i]))) if len(i) else 0.0


class Predictor:
    def __init__(self, neighbours: dict[str, set[str]], exits_of: dict[str, list[str]],
                 samples: int = CFG["windowSec"], min_samples: int = 5):
        self.neighbours, self.exits_of = neighbours, exits_of
        self.samples, self.min_samples = samples, min_samples
        self.history: dict[str, deque] = {}

    def update(self, state: CrowdState, bands: dict[str, LevelBands], outside: int = 0) -> dict[str, ZoneForecast]:
        t = state.simTimeMs / 1000
        counts = {z.zoneId: z.count for z in state.zones}
        exits = {e.exitId: e for e in state.exits}
        out = {}
        for z in state.zones:
            h = self.history.setdefault(z.zoneId, deque(maxlen=self.samples + 1))
            seen = t - z.dataAgeSec  # an old count seen again is not new evidence
            if z.confidence and (not h or seen > h[-1][0]):
                h.append((seen, z.densityLocal))
            slope = theil_sen(*zip(*h, strict=True)) if len(h) >= self.min_samples else 0.0
            # A door that has just closed stops counting towards the expected outflow.
            lost = sum(max(0.0, exits[e].flowPerMin - exits[e].capacityPerMin)
                       for e in self.exits_of.get(z.zoneId, []) if e in exits)
            outflow = max(0.0, z.outflowPerMin - lost)
            upstream = sum(counts.get(n, 0) for n in self.neighbours.get(z.zoneId, ())) + outside
            red = bands[z.zoneId].red
            horizons, warn = [], [(0.0, z.densityLocal)]
            worst_gap = 0.0
            for hs in CFG["horizonsSec"]:
                trend = min(max(z.densityLocal + slope * (z.dataAgeSec + hs), 0), CFG["densityCap"])
                arriving = min(z.inflowPerMin / 60 * hs, upstream)
                leaving = min(outflow / 60 * hs, z.count + arriving)
                # The hotspot is assumed to scale with the zone's head count.
                flow = z.densityLocal * (z.count + arriving - leaving) / z.count if z.count else 0.0
                flow = min(max(flow, 0), CFG["densityCap"])
                gap = abs(trend - flow)
                if hs <= 60 and "flow" not in z.notMeasured:  # no second opinion is not a disagreement
                    worst_gap = max(worst_gap, gap)
                high = max(trend, flow)
                warn.append((hs, high))
                horizons.append(HorizonForecast(
                    horizonSec=hs, trend=round(trend, 2), flowBalance=round(flow, 2),
                    low=round(max(min(trend, flow) - 0.25 * gap, 0), 2),
                    high=round(min(high + 0.25 * gap, CFG["densityCap"]), 2), level=density_level(high, bands[z.zoneId])))
            eta = None
            for (t0, d0), (t1, d1) in pairwise(warn):
                if d0 >= red:
                    eta = t0
                    break
                if d1 >= red:
                    eta = t0 + (red - d0) / (d1 - d0) * (t1 - t0)
                    break
            fill = min(1.0, 0.3 + 0.7 * len(h) / self.samples)
            conf = z.confidence * fill * (1 - 0.6 * min(worst_gap / red, 1))
            blocked = any(exits[e].status in ("blocked", "unsafe") for e in self.exits_of.get(z.zoneId, []) if e in exits)
            h60 = horizons[1] if len(horizons) > 1 else horizons[0]
            cause = None
            if max(h60.trend, h60.flowBalance) > z.densityLocal + 0.2 or eta is not None:
                cause = "EXIT_BLOCKED" if blocked else \
                    "DENSITY_RISING" if h60.trend >= h60.flowBalance else "INFLOW_EXCEEDS_OUTFLOW"
            out[z.zoneId] = ZoneForecast(zoneId=z.zoneId, simTimeMs=state.simTimeMs, horizons=horizons,
                                         timeToRedSec=None if eta is None else round(eta, 1),
                                         confidence=round(conf, 2), changePerMin=round(slope * 60, 2), mainCause=cause)
        return out

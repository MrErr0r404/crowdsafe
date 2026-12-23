"""Zone risk: score, level, hysteresis and reason codes."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import CONFIG
from ..models import (LEVELS, CrowdState, LevelBands, Reason, RiskEvent, Thresholds, Venue, ZoneForecast, ZoneState)
from .levels import density_level, rank

CFG = CONFIG["risk"]


@dataclass
class _Memory:
    level: int = 0
    raise_since: float | None = None
    raise_to: int = 0
    lower_since: float | None = None
    lower_to: int = 0
    red_since: float | None = None
    queue: list = field(default_factory=list)


class RiskEngine:
    def __init__(self, venue: Venue, thresholds: Thresholds, exits_of: dict[str, list[str]],
                 max_age: float = CFG["maxDataAgeSec"]):
        self.venue, self.thresholds, self.exits_of = venue, thresholds, exits_of
        self.max_age = max_age
        self.zones = {z.id: z for z in venue.zones}
        self.exit_names = {e.id: e.name for e in venue.exits}
        self.mem: dict[str, _Memory] = {}
        self.profiles: dict[str, str] = {}

    def profile(self, z: ZoneState) -> str:
        """Standing or moving thresholds, from how the zone is being used right now."""
        if z.movingShare >= 0.5:
            p = "moving"
        elif z.movingShare <= 0.2:
            p = self.zones[z.zoneId].densityProfile
        else:
            p = self.profiles.get(z.zoneId, "moving")
        self.profiles[z.zoneId] = p
        return p

    def bands(self, state: CrowdState) -> dict[str, LevelBands]:
        out = {}
        for z in state.zones:
            p = self.profile(z)
            over = self.thresholds.zoneOverrides.get(f"{self.venue.id}/{z.zoneId}", {})
            out[z.zoneId] = over.get(p) or getattr(self.thresholds, p)
        return out

    def update(self, state: CrowdState, bands: dict[str, LevelBands], forecasts: dict[str, ZoneForecast],
               hazard_m: dict[str, float] | None = None) -> list[RiskEvent]:
        return [self._zone(state, z, bands[z.zoneId], forecasts.get(z.zoneId), (hazard_m or {}).get(z.zoneId))
                for z in state.zones]

    def _zone(self, state, z: ZoneState, b: LevelBands, fc: ZoneForecast | None, hazard: float | None) -> RiskEvent:
        t = state.simTimeMs / 1000
        m = self.mem.setdefault(z.zoneId, _Memory())
        base = dict(id=f"{state.runId}:{z.zoneId}:{state.simTimeMs}", runId=state.runId, simTimeMs=state.simTimeMs,
                    zoneId=z.zoneId, profile=self.profiles.get(z.zoneId, "moving"), confidence=z.confidence)
        reasons: list[Reason] = []

        def why(code, text, value=None, threshold=None):
            reasons.append(Reason(code=code, text=text, threshold=threshold,
                                  value=None if value is None else round(float(value), 2)))

        if z.dataAgeSec > self.max_age or z.confidence < CFG["minConfidence"]:
            if z.dataAgeSec > self.max_age:
                why("DATA_STALE", f"Data is {z.dataAgeSec:.0f} s old.", z.dataAgeSec, self.max_age)
            if z.confidence < CFG["minConfidence"]:
                why("LOW_CONFIDENCE", f"Data confidence is {z.confidence:.0%}." if z.confidence else "There is no usable data.", z.confidence, CFG["minConfidence"])
            m.raise_since = m.lower_since = m.red_since = None
            return RiskEvent(**base, level="unknown", score=0, reasonCodes=[r.code for r in reasons], reasons=reasons)

        local = z.densityLocal
        rise = 0.0
        if fc:
            h60 = next(h for h in fc.horizons if h.horizonSec == 60)
            rise = max(h60.trend, h60.flowBalance) - local
        terms = {
            "density": min(local / b.red, 1),
            "slowdown": min(max(z.slowdown, 0), 1) if z.movingShare > 0.1 else 0.0,
            "flow": min(max((z.inflowPerMin - z.outflowPerMin) / max(z.inflowPerMin, 1), 0), 1),
            "trend": min(max(rise / b.red, 0), 1),
        }
        score = 100 * sum(CFG["weights"][k] * v for k, v in terms.items())

        def level_at(f):
            s = next((lv for lv in reversed(LEVELS[1:]) if score >= CFG["scoreBands"][lv] * f), "green")
            return max(rank(s), rank(density_level(local, b, f)))

        now, hold = level_at(1.0), level_at(CFG["lowerFactor"])
        if now > m.level:
            m.raise_to = now if m.raise_since is None else min(m.raise_to, now)
            m.raise_since = t if m.raise_since is None else m.raise_since
            if t - m.raise_since >= CFG["raiseAfterSec"]:
                m.level, m.raise_since = m.raise_to, None
        else:
            m.raise_since = None
        if hold < m.level:
            m.lower_to = hold if m.lower_since is None else max(m.lower_to, hold)
            m.lower_since = t if m.lower_since is None else m.lower_since
            if t - m.lower_since >= CFG["lowerAfterSec"]:
                m.level, m.lower_since = m.lower_to, None
        else:
            m.lower_since = None
        level = LEVELS[m.level]
        m.red_since = (m.red_since if m.red_since is not None else t) if local >= b.red else None
        m.queue = (m.queue + [z.queueLength])[-21:]

        exits = [e for e in state.exits if e.exitId in self.exits_of.get(z.zoneId, [])]
        for e in exits:
            if e.status in ("blocked", "unsafe"):
                why("EXIT_BLOCKED", f"{self.exit_names[e.exitId]} is {e.status}.", 0)
            elif e.capacityPerMin and e.queueLength / e.capacityPerMin > 1:
                why("EXIT_OVERLOADED", f"{e.queueLength} people queue at {self.exit_names[e.exitId]}: "
                                       f"about {e.queueLength / e.capacityPerMin:.1f} min to clear.",
                    e.queueLength / e.capacityPerMin, 1)
        if hazard is not None and hazard <= CFG["hazardNearM"]:
            why("HAZARD_NEAR", f"A hazard is {hazard:.0f} m away.", hazard, CFG["hazardNearM"])
        if local >= b.yellow:
            why("DENSITY_HIGH", f"Local density is {local:.1f} people/m² (high risk from {b.red:g}).", local, b.red)
        if terms["trend"] > 0.1:
            why("DENSITY_RISING", f"Density may rise by {rise:.1f} people/m² within 60 s.", rise)
        if terms["slowdown"] > 0.5:
            why("SPEED_DROP", f"People walk {z.slowdown:.0%} slower than they want to.", z.slowdown, 0.5)
        if terms["flow"] > 0.3 and z.inflowPerMin >= 30:
            why("INFLOW_EXCEEDS_OUTFLOW", f"{z.inflowPerMin:.0f}/min enter and {z.outflowPerMin:.0f}/min leave.",
                z.inflowPerMin, z.outflowPerMin)
        if z.counterflowShare > CFG["counterflowShare"]:
            why("COUNTERFLOW", f"{z.counterflowShare:.0%} of walkers meet people coming the other way.",
                z.counterflowShare, CFG["counterflowShare"])
        if len(m.queue) > 10 and m.queue[-1] >= 30 and m.queue[-1] > m.queue[0] * 1.2:
            why("QUEUE_GROWING", f"The queue grew from {m.queue[0]} to {m.queue[-1]} people.", m.queue[-1], m.queue[0])
        return RiskEvent(**base, level=level, score=round(score, 1), terms={k: round(v, 3) for k, v in terms.items()},
                         reasonCodes=[r.code for r in reasons], reasons=reasons,
                         timeToRedSec=fc.timeToRedSec if fc else None,
                         timeAboveRedSec=round(t - m.red_since, 1) if m.red_since is not None else 0)

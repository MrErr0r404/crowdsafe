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

    def settle(self, t: float, now: int, hold: int):
        """Raise the level after a short delay and lower it after a longer one, so it does not flicker."""
        if now > self.level:
            self.raise_to = now if self.raise_since is None else min(self.raise_to, now)
            self.raise_since = t if self.raise_since is None else self.raise_since
            if t - self.raise_since >= CFG["raiseAfterSec"]:
                self.level, self.raise_since = self.raise_to, None
        else:
            self.raise_since = None
        if hold < self.level:
            self.lower_to = hold if self.lower_since is None else max(self.lower_to, hold)
            self.lower_since = t if self.lower_since is None else self.lower_since
            if t - self.lower_since >= CFG["lowerAfterSec"]:
                self.level, self.lower_since = self.lower_to, None
        else:
            self.lower_since = None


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
        if reasons := self._distrust(z):
            m.raise_since = m.lower_since = m.red_since = None
            return RiskEvent(**base, level="unknown", score=0, reasonCodes=[r.code for r in reasons], reasons=reasons)

        rise = _rise(z, fc)
        terms = {
            "density": min(z.densityLocal / b.red, 1),
            "slowdown": min(max(z.slowdown, 0), 1) if z.movingShare > 0.1 else 0.0,
            "flow": min(max((z.inflowPerMin - z.outflowPerMin) / max(z.inflowPerMin, 1), 0), 1),
            "trend": min(max(rise / b.red, 0), 1),
        }
        score = 100 * sum(CFG["weights"][k] * v for k, v in terms.items())
        m.settle(t, _level(score, z.densityLocal, b, 1.0), _level(score, z.densityLocal, b, CFG["lowerFactor"]))
        m.red_since = (m.red_since if m.red_since is not None else t) if z.densityLocal >= b.red else None
        m.queue = (m.queue + [z.queueLength])[-21:]

        reasons = [*self._exit_reasons(state, z), *_zone_reasons(z, b, terms, rise, hazard, m.queue)]
        return RiskEvent(**base, level=LEVELS[m.level], score=round(score, 1), terms={k: round(v, 3) for k, v in terms.items()},
                         reasonCodes=[r.code for r in reasons], reasons=reasons,
                         timeToRedSec=fc.timeToRedSec if fc else None,
                         timeAboveRedSec=round(t - m.red_since, 1) if m.red_since is not None else 0)

    def _distrust(self, z: ZoneState) -> list[Reason]:
        """Why this zone's data cannot be used. Empty if it can."""
        out = []
        if z.dataAgeSec > self.max_age:
            out.append(_why("DATA_STALE", f"Data is {z.dataAgeSec:.0f} s old.", z.dataAgeSec, self.max_age))
        if z.confidence < CFG["minConfidence"]:
            text = f"Data confidence is {z.confidence:.0%}." if z.confidence else "There is no usable data."
            out.append(_why("LOW_CONFIDENCE", text, z.confidence, CFG["minConfidence"]))
        return out

    def _exit_reasons(self, state: CrowdState, z: ZoneState) -> list[Reason]:
        out = []
        for e in state.exits:
            if e.exitId not in self.exits_of.get(z.zoneId, []):
                continue
            name = self.exit_names[e.exitId]
            if e.status in ("blocked", "unsafe"):
                out.append(_why("EXIT_BLOCKED", f"{name} is {e.status}.", 0))
            elif e.capacityPerMin and (wait := e.queueLength / e.capacityPerMin) > 1:
                out.append(_why("EXIT_OVERLOADED", f"{e.queueLength} people queue at {name}: about {wait:.1f} min to clear.", wait, 1))
        return out


def _why(code: str, text: str, value: float | None = None, threshold: float | None = None) -> Reason:
    return Reason(code=code, text=text, threshold=threshold, value=None if value is None else round(float(value), 2))


def _rise(z: ZoneState, fc: ZoneForecast | None) -> float:
    """How much denser the zone may be in 60 s."""
    if not fc:
        return 0.0
    h60 = next(h for h in fc.horizons if h.horizonSec == 60)
    return max(h60.trend, h60.flowBalance) - z.densityLocal


def _level(score: float, local: float, b: LevelBands, factor: float) -> int:
    """The higher of the score's level and the density's level."""
    by_score = next((lv for lv in reversed(LEVELS[1:]) if score >= CFG["scoreBands"][lv] * factor), "green")
    return max(rank(by_score), rank(density_level(local, b, factor)))


def _zone_reasons(z: ZoneState, b: LevelBands, terms: dict[str, float], rise: float, hazard: float | None, queue: list[int]) -> list[Reason]:
    local, limit = z.densityLocal, CFG["counterflowShare"]
    out = []
    if hazard is not None and hazard <= CFG["hazardNearM"]:
        out.append(_why("HAZARD_NEAR", f"A hazard is {hazard:.0f} m away.", hazard, CFG["hazardNearM"]))
    if local >= b.yellow:
        out.append(_why("DENSITY_HIGH", f"Local density is {local:.1f} people/m² (high risk from {b.red:g}).", local, b.red))
    if terms["trend"] > 0.1:
        out.append(_why("DENSITY_RISING", f"Density may rise by {rise:.1f} people/m² within 60 s.", rise))
    if terms["slowdown"] > 0.5:
        out.append(_why("SPEED_DROP", f"People walk {z.slowdown:.0%} slower than they want to.", z.slowdown, 0.5))
    if terms["flow"] > 0.3 and z.inflowPerMin >= 30:
        out.append(_why("INFLOW_EXCEEDS_OUTFLOW", f"{z.inflowPerMin:.0f}/min enter and {z.outflowPerMin:.0f}/min leave.",
                        z.inflowPerMin, z.outflowPerMin))
    if z.counterflowShare > limit:
        out.append(_why("COUNTERFLOW", f"{z.counterflowShare:.0%} of walkers meet people coming the other way.", z.counterflowShare, limit))
    if len(queue) > 10 and queue[-1] >= 30 and queue[-1] > queue[0] * 1.2:
        out.append(_why("QUEUE_GROWING", f"The queue grew from {queue[0]} to {queue[-1]} people.", queue[-1], queue[0]))
    return out

"""What is known about the crowd at one moment, and what is expected next."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .base import Level, Model, Point, ReasonCode, Share, Stored


class Run(Stored):
    id: str
    scenarioId: str
    venueId: str = ""
    strategy: Literal["baseline", "optimized"] = "optimized"
    mode: Literal["simulation", "sandbox", "live"] = "simulation"
    status: Literal["created", "running", "paused", "completed", "failed"] = "created"
    seed: int = 42
    engineVersion: str = ""
    thresholdVersion: int = 1
    autoApprove: bool = False
    source: Literal["simulation", "manual", "csv"] = "simulation"


class ZoneState(Model):
    zoneId: str
    count: int
    densityAvg: float
    densityP95: float
    densityLocal: float = Field(description="max(P95, density that at least 10 people experience)")
    hotspotM: Point | None = None
    avgSpeed: float
    slowdown: float = 0
    movingShare: float = 0
    counterflowShare: float = 0
    inflowPerMin: float
    outflowPerMin: float
    queueLength: int = 0
    confidence: float = 1.0
    dataAgeSec: float = 0
    notMeasured: list[Literal["count", "hotspot", "speed", "flow", "queue"]] = Field(
        default=[], description="What this source cannot tell. Those numbers are 0, or the average for the hotspot")


class ExitState(Model):
    exitId: str
    status: Literal["open", "restricted", "blocked", "reserve", "unsafe"]
    capacityPerMin: float
    flowPerMin: float = 0
    queueLength: int = 0
    arriving: dict[str, int] = Field(default={}, description="People per zone within 25 m and heading here")
    exited: int = 0
    loadRatio: float = 0


class CrowdState(Model):
    runId: str
    simTimeMs: int
    source: Literal["simulation", "video", "manual", "csv", "sensor"] = "simulation"
    zones: list[ZoneState]
    exits: list[ExitState] = []
    remaining: int = 0
    exited: int = 0


class ZoneCount(Model):
    """One count of one zone by a person, a file or, later, a sensor. Totals only."""
    zoneId: str = Field(max_length=64)
    count: int = Field(ge=0, le=100_000)
    densest: float | None = Field(default=None, ge=0, le=12, description="People per m2 in the tightest spot")
    inPerMin: float | None = Field(default=None, ge=0, le=100_000)
    outPerMin: float | None = Field(default=None, ge=0, le=100_000)

    @model_validator(mode="after")
    def _both_ways(self):
        if (self.inPerMin is None) != (self.outPerMin is None):
            raise ValueError("give both the people entering and leaving per minute, or neither")
        return self


class VideoArea(Model):
    """A rectangle of floor seen by a camera, marked on the picture and measured on the ground."""
    zoneId: str
    corners: list[tuple[Share, Share]] = Field(min_length=4, max_length=4, description="In order around the area; 0 to 1 across the picture")
    sideAM: float = Field(ge=1, le=200, description="Metres from corner 1 to corner 2")
    sideBM: float = Field(ge=1, le=200, description="Metres from corner 2 to corner 3")

    @model_validator(mode="after")
    def _convex(self):
        c = self.corners
        turn = [(c[(i + 1) % 4][0] - c[i][0]) * (c[(i + 2) % 4][1] - c[(i + 1) % 4][1]) -
                (c[(i + 1) % 4][1] - c[i][1]) * (c[(i + 2) % 4][0] - c[(i + 1) % 4][0]) for i in range(4)]
        if not (all(t > 1e-5 for t in turn) or all(t < -1e-5 for t in turn)):
            raise ValueError("mark the four corners in order around the area, without crossing lines")
        return self


class Reason(Model):
    code: ReasonCode
    value: float | None = None
    threshold: float | None = None
    text: str


class RiskEvent(Model):
    id: str
    runId: str
    simTimeMs: int
    zoneId: str
    level: Level
    score: float
    terms: dict[str, float] = {}
    profile: Literal["moving", "standing"] = "moving"
    reasonCodes: list[ReasonCode] = []
    reasons: list[Reason] = []
    timeToRedSec: float | None = None
    timeAboveRedSec: float = 0
    confidence: float = 1.0


class HorizonForecast(Model):
    horizonSec: int
    trend: float
    flowBalance: float
    low: float
    high: float
    level: Level


class ZoneForecast(Model):
    zoneId: str
    simTimeMs: int
    horizons: list[HorizonForecast]
    timeToRedSec: float | None = None
    changePerMin: float = Field(default=0, description="Trend of the local density, people/m2 per minute")
    confidence: float
    mainCause: ReasonCode | None = None

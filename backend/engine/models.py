"""Domain models. Single source of truth: frontend types are generated from these.

Units are metres, seconds, people and people/m2 everywhere. Pixels exist only in the UI.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Point = tuple[float, float]
Share = Annotated[float, Field(ge=0, le=1)]
Level = Literal["unknown", "green", "yellow", "red", "critical"]
LEVELS: list[str] = ["green", "yellow", "red", "critical"]
PlanStatus = Literal["proposed", "approved", "modified", "rejected", "expired", "active", "completed"]
ReasonCode = Literal[
    "DENSITY_HIGH", "DENSITY_RISING", "SPEED_DROP", "INFLOW_EXCEEDS_OUTFLOW", "EXIT_BLOCKED",
    "EXIT_OVERLOADED", "COUNTERFLOW", "HAZARD_NEAR", "QUEUE_GROWING", "DATA_STALE", "LOW_CONFIDENCE",
]
IncidentType = Literal[
    "exit_blocked", "exit_restricted", "exit_open", "fire", "stage_surge", "medical",
    "barrier_failure", "severe_weather", "egress_start",
]


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Stored(Model):
    schemaVersion: int = 1
    createdAt: str = Field(default_factory=utcnow)
    updatedAt: str = Field(default_factory=utcnow)


# ---------- venue ----------
class Zone(Model):
    id: str = Field(min_length=1, max_length=64)
    venueId: str = ""
    name: str = Field(max_length=80)
    polygonM: list[Point] = Field(min_length=3, max_length=200)
    type: Literal["walkable", "stage", "restricted", "corridor", "stairs", "assembly", "assistance"] = "walkable"
    areaM2: float = 0
    capacity: int = Field(default=0, ge=0)
    densityProfile: Literal["moving", "standing"] = "moving"
    stepFree: bool = True
    slopePct: float = Field(default=0, ge=0, le=30)


class Exit(Model):
    id: str = Field(min_length=1, max_length=64)
    venueId: str = ""
    name: str = Field(max_length=80)
    segmentM: tuple[Point, Point]
    widthM: float = Field(ge=0, le=100)
    flowRatePerMPerMin: float = Field(default=60, gt=0, le=82)
    conditionFactor: Share = 1.0
    capacityPerMin: float = 0
    capacityOverridePerMin: float | None = Field(default=None, ge=0)
    overrideReason: str = ""
    status: Literal["open", "restricted", "blocked", "reserve"] = "open"
    stepFree: bool = True

    @model_validator(mode="after")
    def _capacity(self):
        # Green Guide maximum on steps is 66/m/min; 82 applies to level ground only.
        if not self.stepFree and self.flowRatePerMPerMin > 66:
            raise ValueError("stepped exits are limited to 66 people/m/min")
        if self.capacityOverridePerMin is not None:
            if not self.overrideReason.strip():
                raise ValueError("a capacity override needs a reason")
            self.capacityPerMin = self.capacityOverridePerMin
        else:
            self.capacityPerMin = self.widthM * self.flowRatePerMPerMin * self.conditionFactor
        return self


class Entrance(Model):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=80)
    segmentM: tuple[Point, Point]
    ratePerMin: float = Field(default=120, ge=0, le=5000)


class Obstacle(Model):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=80)
    kind: Literal["wall", "obstacle", "barrier"] = "obstacle"
    polygonM: list[Point] = Field(min_length=2, max_length=200, description="Two points make a line")
    thicknessM: float = Field(default=0.3, ge=0, le=5)


class Assignment(Model):
    zoneId: str
    exitId: str
    share: Share
    pathM: list[Point] = []
    releaseAtSec: float = Field(default=0, ge=0, description="Seconds after the plan becomes active")


class FallbackPlan(Model):
    id: str = "p0"
    assignments: list[Assignment]
    approvedBy: str
    approvedAt: str


class Venue(Stored):
    id: str = ""
    name: str = Field(min_length=1, max_length=120)
    blueprintUrl: str = ""
    metresPerPixel: float | None = Field(default=None, gt=0, le=10)
    widthM: float = Field(gt=0, le=600)
    heightM: float = Field(gt=0, le=600)
    fallbackPlanId: str = ""
    fallbackPlan: FallbackPlan | None = None
    zones: list[Zone] = Field(default=[], max_length=100)
    exits: list[Exit] = Field(default=[], max_length=30)
    entrances: list[Entrance] = Field(default=[], max_length=30)
    obstacles: list[Obstacle] = Field(default=[], max_length=500)


class Finding(Model):
    severity: Literal["error", "warning"]
    code: str
    message: str
    objectIds: list[str] = []


class ValidationResult(Model):
    ok: bool
    findings: list[Finding]
    totalExitCapacityPerMin: float = 0


# ---------- scenario ----------
class ZoneShare(Model):
    zoneId: str
    share: Share


class ScenarioEvent(Model):
    timeSec: float = Field(ge=0, le=14400)
    type: IncidentType
    targetId: str = ""
    params: dict[str, Any] = {}


class EntranceShare(Model):
    entranceId: str
    share: Share


class Arrivals(Model):
    """People who enter during the run, on top of those already inside."""
    count: int = Field(default=0, ge=0, le=20000)
    durationSec: float = Field(default=600, gt=0)
    destinations: list[ZoneShare] = []
    profile: list[Annotated[float, Field(ge=0)]] = Field(
        default=[], max_length=48, description="Relative arrivals in equal parts of the period. Empty: even")
    entrances: list[EntranceShare] = Field(default=[], description="Empty: split evenly")

    @model_validator(mode="after")
    def _some_arrive(self):
        if self.profile and not sum(self.profile):
            raise ValueError("someone must arrive in at least one part of the period")
        return self


class EntryGate(Model):
    entranceId: str
    lanes: int = Field(ge=0, le=100, description="0: closed")
    share: Share = Field(description="Part of the crowd that comes to this gate")
    spaceM2: float = Field(default=0, ge=0, le=100_000, description="Safe queuing space outside. 0: not known")


class EntryPlan(Model):
    """What the entry planner needs to know about an event."""
    people: int = Field(ge=1, le=200_000)
    durationMin: float = Field(ge=5, le=720, description="From gates open to event start")
    profile: list[Annotated[float, Field(ge=0)]] = Field(default=[1], min_length=1, max_length=48)
    lanePerMin: float = Field(gt=0, le=60, description="People one lane checks per minute")
    maxWaitMin: float = Field(ge=0, le=240)
    gates: list[EntryGate] = Field(min_length=1, max_length=30)
    destinations: list[ZoneShare] = Field(default=[], max_length=100, description="Empty: in proportion to capacity")

    @model_validator(mode="after")
    def _totals(self):
        if not sum(self.profile):
            raise ValueError("someone must arrive in at least one part of the period")
        if abs(sum(g.share for g in self.gates) - 1) > 1e-3:
            raise ValueError("gate shares must total 100%")
        if self.destinations and abs(sum(d.share for d in self.destinations) - 1) > 1e-3:
            raise ValueError("zone shares must total 100%")
        if not any(g.lanes and g.share for g in self.gates):
            raise ValueError("open at least one lane at a gate people come to")
        return self


class Scenario(Stored):
    id: str = ""
    venueId: str
    name: str = Field(default="Scenario", max_length=120)
    description: str = ""
    expectedObservations: list[str] = []
    crowdSize: int = Field(default=5000, ge=0, le=20000, description="People inside at the start")
    seed: int = 42
    distribution: list[ZoneShare] = []
    desiredSpeedMean: float = Field(default=1.34, ge=0.3, le=2.0)
    desiredSpeedSd: float = Field(default=0.26, ge=0, le=1)
    reducedMobilityShare: float = Field(default=0.05, ge=0, le=0.3)
    reducedMobilitySpeed: float = Field(default=0.7, ge=0.3, le=2.0)
    groupShare: float = Field(default=0.5, ge=0, le=0.9)
    compliance: Share = 0.8
    reactionMedianSec: float = Field(default=15, ge=0, le=120)
    urgency: Share = 0.2
    egressStartSec: float | None = Field(default=0, ge=0, description="None: evacuation only on demand")
    timeLimitSec: float = Field(default=1800, gt=0, le=14400)
    arrivals: Arrivals = Arrivals()
    events: list[ScenarioEvent] = Field(default=[], max_length=100)

    @model_validator(mode="after")
    def _shares(self):
        if self.crowdSize + self.arrivals.count < 100:
            raise ValueError("a scenario needs at least 100 people")
        for part in (self.distribution, self.arrivals.destinations, self.arrivals.entrances):
            if part and abs(sum(d.share for d in part) - 1) > 1e-3:
                raise ValueError("crowd shares must total 1")
        return self


# ---------- run state ----------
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


class PlanChange(Model):
    zoneId: str
    exitId: str
    fromShare: float
    toShare: float
    why: str = ""


class ExitLoad(Model):
    exitId: str
    people: int
    finishSec: float
    capacityPerMin: float


class InflowLimit(Model):
    entranceId: str
    factor: Share
    maxPerMin: float
    reopenWhen: str


class EvacuationPlan(Model):
    id: str
    runId: str
    kind: Literal["evacuation", "inflow"] = "evacuation"
    scope: Literal["routine", "full"] = "routine"
    version: int
    status: PlanStatus
    createdMs: int = 0
    expiresMs: int = 0
    activatedMs: int | None = None
    assignments: list[Assignment] = []
    inflow: list[InflowLimit] = []
    etaSec: float = 0
    etaRangeSec: tuple[float, float] = (0, 0)
    noActionEtaSec: float | None = None
    exitLoads: list[ExitLoad] = []
    releaseOrder: list[str] = []
    action: str = ""
    urgency: Literal["low", "medium", "high"] = "medium"
    rationale: str = ""
    expectedEffect: str = ""
    riskOfInaction: str = ""
    limitations: list[str] = []
    confidence: float = 0.5
    confidenceLabel: Literal["low", "medium", "high"] = "medium"
    valid: bool = True
    violations: list[str] = []
    diffFrom: str = ""
    diff: list[PlanChange] = []
    trigger: str = ""
    decidedBy: str = ""
    decisionReason: str = ""

    @model_validator(mode="after")
    def _shares_total_one(self):
        check_shares(self.assignments)
        return self


def check_shares(assignments: list[Assignment]) -> None:
    totals: dict[str, float] = {}
    for a in assignments:
        totals[a.zoneId] = totals.get(a.zoneId, 0) + a.share
    bad = {z: round(t, 3) for z, t in totals.items() if abs(t - 1) > 1e-3}
    if bad:
        raise ValueError(f"zone shares must total 1: {bad}")


class Alert(Model):
    id: str
    runId: str
    zoneId: str = ""
    zoneName: str = ""
    level: Level
    cause: str
    title: str
    reasons: list[Reason] = []
    predicted: bool = False
    timeToRedSec: float | None = None
    confidence: float = 1.0
    openedMs: int
    lastMs: int
    count: int = 1
    status: Literal["open", "acknowledged", "resolved"] = "open"
    escalated: bool = False
    acknowledgedBy: str = ""
    resolvedMs: int | None = None


class Incident(Model):
    id: str
    type: IncidentType
    targetId: str = ""
    params: dict[str, Any] = {}
    startMs: int
    endMs: int | None = None
    active: bool = True
    polygonM: list[Point] = []
    responderPathM: list[Point] = []


class Announcement(Model):
    id: str
    planId: str
    simTimeMs: int
    zoneId: str
    texts: dict[str, str]
    reviewed: dict[str, bool]
    status: Literal["preview", "logged"] = "preview"


class StaffTask(Model):
    id: str
    kind: str
    positionM: Point
    text: str
    status: Literal["suggested", "assigned", "arrived", "done"] = "suggested"
    steward: str = ""


class AuditEntry(Model):
    id: str
    runId: str
    simTimeMs: int
    wallTime: str = ""
    userId: str
    action: str
    objectId: str = ""
    reason: str = ""
    thresholdVersion: int = 1
    engineVersion: str = ""
    snapshot: dict[str, Any] = {}


class Metrics(Model):
    total: int = 0
    evacuated: int = 0
    notEvacuated: int = 0
    evacuationTimeSec: float | None = Field(default=None, description="None if people remain at the time limit")
    t95Sec: float | None = None
    peakLocalDensity: float = 0
    personSecRed: float = 0
    personSecCritical: float = 0
    exitUse: dict[str, int] = {}
    reducedMobilityClearanceSec: float | None = None
    replanDelaySec: float | None = None


# ---------- configuration ----------
class LevelBands(Model):
    yellow: float = Field(gt=0, le=10)
    red: float = Field(gt=0, le=10)
    critical: float = Field(gt=0, le=10)

    @model_validator(mode="after")
    def _ordered(self):
        if not self.yellow < self.red < self.critical:
            raise ValueError("thresholds must satisfy yellow < red < critical")
        return self


class Thresholds(Model):
    version: int = 1
    moving: LevelBands
    standing: LevelBands
    zoneOverrides: dict[str, dict[Literal["moving", "standing"], LevelBands]] = Field(
        default={}, description="Keyed by 'venueId/zoneId'")

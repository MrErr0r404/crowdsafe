"""What a run leaves behind: alerts, incidents, messages, tasks, the audit log and final results."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .base import IncidentType, Level, Model, Point
from .state import Reason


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

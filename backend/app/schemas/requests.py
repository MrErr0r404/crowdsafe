"""Request bodies. Domain objects live in engine.models."""
from typing import Any, Literal

from pydantic import Field

from engine.models import IncidentType, LevelBands, Model, Point, VideoArea, ZoneCount


class Login(Model):
    name: str = Field(max_length=64)
    password: str = Field(max_length=200)


class DemoLogin(Model):
    role: Literal["viewer", "operator", "supervisor"]


class ErrorBody(Model):
    code: str
    message: str
    details: Any = None
    requestId: str


class RunCreate(Model):
    scenarioId: str
    strategy: Literal["baseline", "optimized"] = "optimized"
    seed: int | None = None
    autoApprove: bool = False


class CountRunCreate(Model):
    venueId: str
    csv: str | None = Field(default=None, max_length=4_000_000, description="None: counts are sent while the run is open")
    name: str = Field(default="", max_length=120)


class Counts(Model):
    counts: list[ZoneCount] = Field(min_length=1, max_length=200)


class Control(Model):
    action: Literal["start", "pause", "step", "reset", "speed", "finish"]
    speed: Literal[1, 2, 5] | None = None


class IncidentCreate(Model):
    type: IncidentType
    targetId: str = Field(default="", max_length=64)
    params: dict[str, Any] = {}


class IncidentPatch(Model):
    params: dict[str, Any] | None = None
    clear: bool = False


class ShareEdit(Model):
    zoneId: str
    exitId: str
    share: float = Field(ge=0, le=1)


class Decision(Model):
    decision: Literal["approve", "modify", "reject"]
    version: int
    reason: str = Field(default="", max_length=500)
    assignments: list[ShareEdit] | None = None


class ProposeBody(Model):
    phased: bool = False


class WhatIfAction(Model):
    type: Literal["none", "approve_plan", "phased_plan", "block_exit", "open_exit", "limit_inflow", "start_evacuation"]
    planId: str = ""
    exitId: str = ""
    factor: float = Field(default=0, ge=0, le=1)
    label: str = Field(default="", max_length=80)


class WhatIf(Model):
    actions: list[WhatIfAction] = Field(min_length=1, max_length=3)
    horizonSec: int = Field(default=120, ge=10, le=300)


class StaffPatch(Model):
    status: Literal["suggested", "assigned", "arrived", "done"]
    steward: str = Field(default="", max_length=60)


class CorridorBody(Model):
    pointsM: list[Point] = Field(max_length=50)


class NoteCreate(Model):
    simTimeMs: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=500)


class CompareCreate(Model):
    scenarioId: str
    seeds: int = Field(default=10, ge=1, le=30)
    firstSeed: int = 42
    approvalDelaySec: float = Field(default=10, ge=0, le=600)


class AuditRequest(Model):
    people: int | None = Field(default=None, ge=1, le=200_000)
    targetSec: float | None = Field(default=None, gt=0, le=7200)


class ThresholdUpdate(Model):
    moving: LevelBands
    standing: LevelBands
    zoneOverrides: dict[str, dict[Literal["moving", "standing"], LevelBands]] = {}
    reason: str = Field(min_length=5, max_length=500)


class VideoCreate(Model):
    venueId: str
    areas: list[VideoArea] = Field(min_length=1, max_length=8)

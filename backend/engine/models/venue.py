"""The venue as drawn: zones, doors, walls, and the plan for when planning fails."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .base import Model, Point, Share, Stored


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

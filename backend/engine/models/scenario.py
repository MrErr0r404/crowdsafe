"""What a run starts from: the crowd, its arrivals and scripted events. Also the entry planner's input."""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, model_validator

from .base import IncidentType, Model, Share, Stored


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

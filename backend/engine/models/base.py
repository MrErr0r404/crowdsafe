"""Types and base classes that all domain models share.

Units are metres, seconds, people and people/m2 everywhere. Pixels exist only in the UI.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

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

"""Evacuation and entry plans."""
from __future__ import annotations

from typing import Literal

from pydantic import model_validator

from .base import Model, PlanStatus, Share
from .venue import Assignment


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

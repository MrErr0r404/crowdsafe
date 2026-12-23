"""Density levels that a supervisor can change."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .base import Model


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

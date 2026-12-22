import json
from pathlib import Path

import pytest

from engine.config import default_thresholds
from engine.models import Run, Scenario, Venue
from engine.session import RunSession

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def load(kind, name, model):
    return model(**json.loads((SAMPLES / kind / f"{name}.json").read_text("utf-8")))


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def small_venue(**kw) -> Venue:
    """30 x 20 m room split in two zones, with an exit at each end."""
    base = dict(
        id="room", name="Room", metresPerPixel=0.1, widthM=30, heightM=20,
        zones=[dict(id="w", name="West", polygonM=box(0, 0, 15, 20), capacity=600),
               dict(id="e", name="East", polygonM=box(15, 0, 30, 20), capacity=600)],
        exits=[dict(id="x1", name="Exit 1", segmentM=((0, 8), (0, 11)), widthM=3),
               dict(id="x2", name="Exit 2", segmentM=((30, 8), (30, 10)), widthM=2)],
        entrances=[dict(id="in", name="Gate", segmentM=((14, 0), (16, 0)), ratePerMin=600)])
    return Venue(**{**base, **kw})


def small_scenario(**kw) -> Scenario:
    base = dict(id="s", venueId="room", crowdSize=200, reactionMedianSec=3, timeLimitSec=400,
                distribution=[dict(zoneId="w", share=0.5), dict(zoneId="e", share=0.5)])
    return Scenario(**{**base, **kw})


def session(venue=None, scenario=None, strategy="optimized", auto=None, thresholds=None, seed=1) -> RunSession:
    return RunSession(venue or small_venue(), scenario or small_scenario(), thresholds or default_thresholds(),
                      Run(id="r", scenarioId="s", strategy=strategy, seed=seed), auto_delay=auto)


@pytest.fixture
def ground():
    return load("venues", "demo-ground", Venue)


@pytest.fixture
def hall():
    return load("venues", "small-hall", Venue)

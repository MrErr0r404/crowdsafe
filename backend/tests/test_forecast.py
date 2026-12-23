import numpy as np
import pytest
from conftest import small_venue, zs

from engine.config import default_thresholds
from engine.models import CrowdState, ExitState
from engine.predict.forecast import Predictor, theil_sen
from engine.risk.risk import RiskEngine


def test_theil_sen_ignores_an_outlier():
    t = np.arange(20)
    v = .05 * t
    v[7] = 50
    assert theil_sen(t, v) == pytest.approx(.05, abs=.005)
    assert theil_sen([1], [1]) == 0


def forecast(seq, exits=(), near=None, others=()):
    p = Predictor(near or {"w": {"e"}}, {"w": ["x1"]})
    e = RiskEngine(small_venue(), default_thresholds(), {"w": ["x1"], "e": ["x2"]})
    for i, kw in enumerate(seq):
        s = CrowdState(runId="r", simTimeMs=i * 1000, zones=[zs(**kw), *others], exits=list(exits))
        out = p.update(s, e.bands(s))
    return out["w"]


def test_rising_trend_gives_time_to_red():
    f = forecast([dict(densityLocal=2 + .05 * i) for i in range(21)])  # 3.0 now, +0.05/s: red in 20 s
    assert f.timeToRedSec == pytest.approx(20, abs=1)
    assert f.mainCause == "DENSITY_RISING" and f.horizons[1].level == "critical"
    assert f.confidence < 1


def test_flow_balance_is_limited_by_people_upstream():
    feeding = [zs(zoneId="e", count=50)]
    f = forecast([dict(densityLocal=3, inflowPerMin=600)] * 21, others=feeding)
    assert f.horizons[2].flowBalance == pytest.approx(3 * 150 / 100)  # only 50 people can still arrive
    assert f.mainCause == "INFLOW_EXCEEDS_OUTFLOW" and f.horizons[0].low < f.horizons[0].high


def test_closed_exit_stops_counting_as_outflow():
    ex = [ExitState(exitId="x1", status="blocked", capacityPerMin=0, flowPerMin=100)]
    f = forecast([dict(densityLocal=3, inflowPerMin=100, outflowPerMin=100)] * 21, ex, others=[zs(zoneId="e", count=500)])
    assert f.horizons[1].flowBalance == pytest.approx(6) and f.mainCause == "EXIT_BLOCKED"


def test_already_red_is_zero_seconds_and_steady_is_none():
    assert forecast([dict(densityLocal=4.5)] * 5).timeToRedSec == 0
    assert forecast([dict(densityLocal=1)] * 21).timeToRedSec is None

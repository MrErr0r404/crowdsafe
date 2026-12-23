import pytest
from conftest import small_venue, zs
from pydantic import ValidationError

from engine.config import default_thresholds
from engine.models import CrowdState, ExitState, LevelBands
from engine.predict.forecast import Predictor
from engine.risk.levels import density_level
from engine.risk.risk import RiskEngine


def feed(engine, seq, start=0, pred=None, exits=()):
    """One value per second; returns the levels."""
    out = []
    for i, kw in enumerate(seq):
        s = CrowdState(runId="r", simTimeMs=(start + i) * 1000, zones=[zs(**kw)], exits=list(exits))
        b = engine.bands(s)
        out.append(engine.update(s, b, pred.update(s, b) if pred else {})[0])
    return out


def engine(**t):
    return RiskEngine(small_venue(), default_thresholds().model_copy(update=t), {"w": ["x1"], "e": ["x2"]})


def test_density_bands():
    m, s = default_thresholds().moving, default_thresholds().standing
    assert [density_level(d, m) for d in (1.9, 2, 4, 5)] == ["green", "yellow", "red", "critical"]
    assert [density_level(d, s) for d in (2.9, 3, 4, 5.9, 6)] == ["green", "yellow", "red", "red", "critical"]


def test_hotspot_raises_alert_even_when_average_is_low():
    r = feed(engine(), [dict(densityAvg=1.2, densityLocal=5.0)] * 4)[-1]
    assert r.level == "critical" and "DENSITY_HIGH" in r.reasonCodes
    assert r.score < 80  # the score alone would have hidden it


def test_stale_or_uncertain_data_is_unknown_never_green():
    r = feed(engine(), [dict(dataAgeSec=6)])[0]
    assert r.level == "unknown" and r.reasonCodes == ["DATA_STALE"]
    r = feed(engine(), [dict(confidence=.4)])[0]
    assert r.level == "unknown" and r.reasonCodes == ["LOW_CONFIDENCE"]


def test_no_flicker_around_a_threshold():
    noisy = [dict(densityLocal=4 + .15 * (-1) ** i) for i in range(60)]
    levels = [r.level for r in feed(engine(), [dict(densityLocal=4.2)] * 5 + noisy)]
    assert levels[0] == "green"  # needs 2 s of evidence
    assert set(levels[3:]) == {"red"}


def test_level_drops_only_after_ten_seconds_well_below():
    e = engine()
    feed(e, [dict(densityLocal=4.2)] * 5)
    levels = [r.level for r in feed(e, [dict(densityLocal=1)] * 12, start=5)]
    assert levels[9] == "red" and levels[10] == "green"
    feed(e, [dict(densityLocal=4.2)] * 5, start=20)
    assert {r.level for r in feed(e, [dict(densityLocal=3.7)] * 30, start=25)} == {"red"}  # above 90% of red


def test_score_terms_and_reasons():
    seq = [dict(densityLocal=2 + i * .1, slowdown=.8, inflowPerMin=200, outflowPerMin=20, queueLength=20 + 5 * i,
                counterflowShare=.3) for i in range(21)]
    ex = [ExitState(exitId="x1", status="open", capacityPerMin=100, queueLength=250)]
    r = feed(engine(), seq, pred=Predictor({}, {}), exits=ex)[-1]
    assert set(r.reasonCodes) >= {"DENSITY_HIGH", "DENSITY_RISING", "SPEED_DROP", "INFLOW_EXCEEDS_OUTFLOW", "EXIT_OVERLOADED",
                                  "COUNTERFLOW", "QUEUE_GROWING"}
    t = r.terms
    assert r.score == pytest.approx(100 * (.45 * t["density"] + .2 * t["slowdown"] + .2 * t["flow"] + .15 * t["trend"]), abs=.2)
    assert all(x.text for x in r.reasons)
    closed = [ExitState(exitId="x1", status="blocked", capacityPerMin=0)]
    assert "EXIT_BLOCKED" in feed(engine(), [{}], exits=closed)[0].reasonCodes


def test_hazard_reason():
    e = engine()
    s = CrowdState(runId="r", simTimeMs=0, zones=[zs()])
    assert "HAZARD_NEAR" in e.update(s, e.bands(s), {}, {"w": 4})[0].reasonCodes


def test_standing_people_are_not_slow_and_use_standing_bands():
    v = small_venue()
    v.zones[0].densityProfile = "standing"
    e = RiskEngine(v, default_thresholds(), {})
    r = feed(e, [dict(movingShare=0, slowdown=1, densityLocal=2.5)] * 4)[-1]
    assert r.profile == "standing" and r.level == "green" and r.terms["slowdown"] == 0
    assert feed(e, [dict(movingShare=.3)])[0].profile == "standing"  # in between: keep the last profile


def test_zone_threshold_override():
    t = default_thresholds()
    t.zoneOverrides = {"room/w": {"moving": LevelBands(yellow=.5, red=.8, critical=.9)}}
    assert feed(RiskEngine(small_venue(), t, {}), [{}] * 4)[-1].level == "critical"
    with pytest.raises(ValidationError):
        LevelBands(yellow=3, red=2, critical=5)

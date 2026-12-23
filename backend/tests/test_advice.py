import pytest
from conftest import context, small_venue, zs

from engine.models import CrowdState, EvacuationPlan, ExitState, RiskEvent
from engine.recommend.advice import announcements, direction, inflow_advice, inflow_limits, minutes, plan_diff, staff_tasks

RED = dict(w=4, e=4)


def inflow(outside=0, factor=1.0, eta: float | None = 30, level="yellow", **zone):
    """Advice for one gate of 600 people/min while the west zone is heading for high risk in `eta` seconds."""
    state = CrowdState(runId="r", simTimeMs=0, zones=[zs(**{**dict(densityLocal=3, inflowPerMin=300, outflowPerMin=60), **zone}), zs(zoneId="e")])
    risk = [RiskEvent(id="1", runId="r", simTimeMs=0, zoneId="w", level=level, score=0, timeToRedSec=eta)]
    return inflow_advice(small_venue(), state, risk, {}, RED, outside, {"in": factor})


def test_entry_is_slowed_to_what_the_zone_can_still_take():
    a = inflow()  # room for 100 * (4/3 - 1) = 33 more, and 60 leave: 93 of 600 a minute
    assert a["factor"] == .1 and a["max"] == 60 and a["zone"] == "w"
    assert "West is forecast to reach high risk in about 30 s" in a["why"] and "about 93/min" in a["why"]


def test_entry_is_held_when_the_zone_is_already_full():
    a = inflow(eta=0, densityLocal=5, outflowPerMin=0)
    assert a["factor"] == 0 and a["action"] == "Hold entry at all entrances." and "already at high risk" in a["why"]


def test_a_full_hold_is_not_advised_when_a_crush_could_form_outside():
    a = inflow(outside=900, densityLocal=5, outflowPerMin=0)
    assert a["factor"] == .5 and "900 people already wait outside" in a["action"]


def test_no_advice_without_need():
    assert inflow(eta=None) is None                        # nothing is heading for high risk
    assert inflow(level="unknown", eta=0) is None          # the data cannot be trusted
    assert inflow(inflowPerMin=2) is None                  # slowing entry would not help
    assert inflow(factor=.1) is None                       # already slowed that much
    assert inflow_advice(small_venue(entrances=[]), CrowdState(runId="r", simTimeMs=0, zones=[]), [], {}, RED, 0, {}) is None


def test_entry_reopens_only_when_every_zone_is_calm():
    assert inflow(eta=None, factor=.5, densityLocal=1)["factor"] == 1
    assert inflow(eta=None, factor=.5, densityLocal=3.5) is None
    assert inflow_limits(small_venue(), .5)[0].maxPerMin == 300


def test_plan_changes_say_why():
    ctx = context(caps=dict(x1=0, x2=120))
    why = {(d.zoneId, d.exitId): d.why for d in plan_diff(ctx, {"w": {"x1": 1}, "e": {"x2": 1}}, {"w": {"x2": 1}, "e": {"x2": .97}})}
    assert why == {("w", "x1"): "Exit 1 is closed or unsafe", ("w", "x2"): "Exit 2 has spare capacity"}  # 3% is too small to mention


def test_directions_face_the_stage(ground):
    assert direction(ground, "z_d", "exit_a") == "left" and direction(ground, "z_d", "exit_c") == "right"
    assert direction(ground, "z_d", "exit_b") == "behind"


def test_messages_name_the_main_exit_and_tell_held_zones_to_wait():
    plan = EvacuationPlan(id="p", runId="r", version=1, status="active", releaseOrder=["w", "e"], assignments=[
        dict(zoneId="e", exitId="x1", share=.3, releaseAtSec=90), dict(zoneId="e", exitId="x2", share=.7, releaseAtSec=90), dict(zoneId="w", exitId="x1", share=1)])
    first, second = announcements(small_venue(), plan, 5000)
    assert (first.zoneId, second.zoneId) == ("w", "e") and first.simTimeMs == 5000
    assert "Exit 1" in first.texts["en"] and "Exit 2" in second.texts["en"] and "Exit 1" not in second.texts["en"]
    assert first.texts["en"] != second.texts["en"].replace("East", "West").replace("Exit 2", "Exit 1")  # move against wait
    assert set(first.texts) == set(first.reviewed)


def test_stewards_go_where_they_are_needed():
    v = small_venue(zones=[*small_venue().model_dump()["zones"], dict(id="help", name="Help point", polygonM=[(0, 0), (2, 0), (2, 2)], type="assistance")])
    state = CrowdState(runId="r", simTimeMs=0, zones=[zs(hotspotM=(4, 5), densityLocal=4.5), zs(zoneId="e")], exits=[
        ExitState(exitId="x1", status="blocked", capacityPerMin=0), ExitState(exitId="x2", status="open", capacityPerMin=120, queueLength=150)])
    risk = [RiskEvent(id=z, runId="r", simTimeMs=0, zoneId=z, level="red", score=0) for z in ("w", "e")]
    tasks = {t.id: t for t in staff_tasks(v, state, risk, guided=True)}
    assert set(tasks) == {"turn:x1", "queue:x2", "hot:w", "assist:help"}  # no hotspot is known in the east
    assert tasks["hot:w"].positionM == (4, 5) and "150 people" in tasks["queue:x2"].text
    assert "assist:help" not in {t.id for t in staff_tasks(v, state, risk, guided=False)}


@pytest.mark.parametrize("sec, text", [(5, "5 s"), (59.4, "59 s"), (60, "1.0 min"), (150, "2.5 min")])
def test_minutes(sec, text):
    assert minutes(sec) == text

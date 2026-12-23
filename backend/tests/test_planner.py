import pytest
from conftest import context, small_venue

from engine.models import EvacuationPlan
from engine.plan.planner import PlanTimeout, evaluate, make_fallback, make_plan
from engine.venue.validate import refresh_derived


def test_planner_splits_load_by_capacity():
    d = make_plan(context(counts={"w": 600, "e": 0}, compliance=1.0))
    assert d.valid and set(d.shares["w"]) == {"x1", "x2"}
    assert d.evaluation.eta < evaluate(context(counts={"w": 600, "e": 0}), None).eta
    for z in d.shares:
        assert sum(d.shares[z].values()) == pytest.approx(1)
    assert d.eta_range[0] <= d.evaluation.eta <= d.eta_range[1]


def test_planner_handles_no_exit():
    assert make_plan(context(caps={"x1": 0, "x2": 0})) is None


def test_planner_deadline():
    with pytest.raises(PlanTimeout):
        make_plan(context(deadline=0.0))


def test_planner_never_assigns_a_closed_exit():
    d = make_plan(context(caps={"x1": 0, "x2": 120}))
    assert {a.exitId for a in d.assignments} == {"x2"}


def test_plan_predicting_a_new_critical_zone_is_not_valid():
    d = make_plan(context(counts={"w": 3000, "e": 10}, caps={"x1": 0, "x2": 20}))
    assert not d.valid and any("critical" in v for v in d.violations)


def test_phased_release_holds_far_zones_but_not_those_near_a_hazard():
    calm = make_plan(context(counts={"w": 600, "e": 600}, caps={"x1": 180, "x2": 0}), phased=True)
    by = {a.zoneId: a.releaseAtSec for a in calm.assignments}
    assert by["w"] == 0 and by["e"] > 30
    near = make_plan(context(counts={"w": 600, "e": 600}, caps={"x1": 180, "x2": 0}, hazard_m={"e": 2, "w": 12}), phased=True)
    assert all(a.releaseAtSec == 0 for a in near.assignments) and near.release_order[0] == "e"


def test_plan_shares_must_total_one():
    with pytest.raises(ValueError, match="total 1"):
        EvacuationPlan(id="p", runId="r", version=1, status="proposed", assignments=[dict(zoneId="w", exitId="x1", share=.5)])


def test_clearance_estimate_waits_for_slow_walkers():
    few = evaluate(context(counts={"w": 4, "e": 0}, compliance=1.0), {"w": {"x2": 1.0}})
    walk = 23 / 1.34  # seconds at average speed from the middle of the west zone to the east exit
    assert few.eta > walk * 1.3


def test_moving_people_off_the_active_plan_costs_time():
    counts, keep, swap = {"w": 100, "e": 0}, {"w": {"x1": 1.0}}, {"w": {"x2": 1.0}}
    free = evaluate(context(counts=counts, compliance=1.0), swap).eta
    assert evaluate(context(counts=counts, compliance=1.0, previous=keep), swap).eta >= free + 30
    assert evaluate(context(counts=counts, compliance=1.0, previous=keep), keep) == \
        evaluate(context(counts=counts, compliance=1.0), keep)


def test_fallback_needs_an_exit(hall):
    plan = make_fallback(refresh_derived(hall), "me", "now")
    assert sum(a.share for a in plan.assignments if a.zoneId == "main") == pytest.approx(1)
    with pytest.raises(ValueError):
        make_fallback(small_venue(exits=[]), "me", "now")

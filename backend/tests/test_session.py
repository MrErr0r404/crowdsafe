import pickle

import numpy as np
import pytest
from conftest import blocked, box, load, session, small_scenario, small_venue

from engine import session as session_module
from engine.models import Scenario
from engine.monitor import CommandError
from engine.plan.planner import PlanTimeout


def test_blocked_exit_proposes_a_plan_and_alert_at_once():
    s = blocked()
    p = s.plan("proposed")
    assert p and {a.exitId for a in p.assignments} == {"x2"}
    assert p.diffFrom == "unguided" and p.noActionEtaSec and "Exit 1 is closed" in p.rationale
    assert any(a.cause == "INCIDENT_EXIT_BLOCKED" for a in s.alerts.values())
    types = [t for t, _ in s.drain()]
    assert "incident" in types and "alert" in types and "plan_proposed" in types


@pytest.mark.parametrize("how", ["ignored", "rejected", "expired"])
def test_unapproved_plans_never_change_behaviour(how):
    s = blocked()
    ref = pickle.loads(pickle.dumps(s))
    ref.run.strategy = "baseline"
    p = s.plan("proposed")
    if how == "rejected":
        s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="reject", reason="staff say no"))
        assert p.status == "rejected"
    if how == "expired":
        p.expiresMs = 0
    s.run_for(20)
    ref.run_for(20)
    assert (s.sim.assigned == -1).all()
    assert np.array_equal(s.sim.x, ref.sim.x) and np.array_equal(s.sim.state, ref.sim.state)
    if how == "expired":
        assert p.status == "expired"


def test_approval_reroutes_and_is_audited():
    s = blocked()
    p = s.plan("proposed")
    s.command("decide", "olga", "operator", dict(planId=p.id, version=p.version, decision="approve"))
    assert p.status == "active" and (s.sim.assigned >= 0).any()
    log = {e.action: e for e in s.drain_audit()}
    assert log["plan_approved"].userId == "olga" and log["plan_approved"].snapshot["inputs"]["zones"]["w"]["count"] > 0
    assert {"plan_proposed", "plan_activated", "incident_reported", "announcements_logged"} <= set(log)
    texts = s.announcements[0].texts
    assert {"en", "hi"} <= set(texts) and not any(w in texts["en"].lower() for w in ("panic", "stampede"))
    s.run_to_end()
    assert s.metrics().notEvacuated == 0 and p.status == "completed"


def test_outdated_decisions_are_refused():
    s = blocked()
    p = s.plan("proposed")
    for args, code in ((dict(planId=p.id, version=99, decision="approve"), 409), (dict(planId="p9", version=1, decision="approve"), 404)):
        with pytest.raises(CommandError) as e:
            s.command("decide", "op", "operator", args)
        assert e.value.http == code
    s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="approve"))
    with pytest.raises(CommandError) as e:
        s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="approve"))
    assert e.value.code == "PLAN_OUTDATED"


def test_plan_is_refused_if_its_exit_closed_meanwhile():
    s = blocked()
    p = s.plan("proposed")
    s.sim.add_incident("exit_blocked", "x2")
    with pytest.raises(CommandError) as e:
        s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="approve"))
    assert e.value.http == 409


def test_modify_checks_shares_exits_and_reason():
    s = session(scenario=small_scenario(crowdSize=400))
    s.run_for(3)
    p = s.propose("test", force=True)

    def modify(parts, reason="local knowledge"):
        return s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="modify", reason=reason,
                         assignments=[dict(zoneId=z, exitId=e, share=q) for z, e, q in parts]))
    for parts, reason in (([("w", "x1", .5)], "r"), ([("w", "nope", 1)], "r"), ([("w", "x1", 2)], "r"),
                          ([("w", "x1", 1)], " "), ([], "r")):
        with pytest.raises(CommandError):
            modify(parts, reason)
    assert p.status == "proposed"
    out = modify([("w", "x1", 1), ("e", "x1", .5), ("e", "x2", .5)])
    assert out["status"] == "active" and len(out["assignments"]) == 3


def test_full_evacuation_needs_a_supervisor():
    s = session(scenario=small_scenario(egressStartSec=None))
    s.run_for(2)
    s.command("report_incident", "op", "operator", dict(type="fire", params=dict(x=3, y=3, radiusM=2)))
    p = s.plan("proposed")
    assert p.scope == "full" and s.sim.phase == "event"
    with pytest.raises(CommandError) as e:
        s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="approve"))
    assert e.value.code == "SUPERVISOR_REQUIRED"
    s.command("decide", "sue", "supervisor", dict(planId=p.id, version=p.version, decision="approve"))
    assert s.sim.phase == "egress"
    s.run_to_end()
    assert s.metrics().notEvacuated == 0


def test_no_exit_advises_emergency_services():
    s = session()
    s.run_for(2)
    for e in ("x1", "x2"):
        s.command("report_incident", "op", "operator", dict(type="exit_blocked", targetId=e))
    assert any("emergency services" in a.title for a in s.alerts.values())
    with pytest.raises(CommandError):
        s.command("propose", "op", "operator", {})
    s.command("clear_incident", "op", "operator", dict(incidentId="i1"))
    s.run_for(2)
    assert s.alerts["INCIDENT:noexit"].status == "resolved"


def test_planning_timeout_uses_the_approved_fallback(monkeypatch, ground):
    def late(*a, **k):
        raise PlanTimeout
    monkeypatch.setattr(session_module, "make_plan", late)
    s = session(ground, load("scenarios", "blocked-exit", Scenario).model_copy(update=dict(crowdSize=300)))
    s.run_for(1)
    s.command("report_incident", "op", "operator", dict(type="exit_blocked", targetId="exit_a"))
    p = s.plan("proposed")
    assert "fallback" in p.rationale and all(a.exitId != "exit_a" for a in p.assignments)


def test_critical_alert_escalates_until_acknowledged():
    s = session(small_venue(), small_scenario(crowdSize=100, egressStartSec=None))
    s.run_for(1)
    s._upsert("w:CROWDING", dict(zoneId="w", zoneName="West", level="critical", cause="DENSITY_HIGH", title="t", predicted=False))
    a = s.alerts["w:CROWDING"]
    s._upsert("w:CROWDING", dict(zoneId="w", zoneName="West", level="critical", cause="DENSITY_HIGH", title="t", predicted=False))
    assert len(s.alerts) == 1  # grouped, not repeated
    a.lastMs = 10**9
    s.run_for(16)
    assert a.escalated and a.status == "open"
    s.command("ack", "op", "operator", dict(alertId=a.id))
    assert a.status == "acknowledged"


def test_pending_plan_is_stable_enough_to_read():
    s = blocked()
    first = s.plan("proposed")
    s.run_for(8)
    assert s.plan("proposed") is first


def test_inflow_control_slows_entry_and_reopens():
    v = small_venue(entrances=[dict(id="in", name="Gate", segmentM=((20, 0), (24, 0)), ratePerMin=900)])
    s = session(v, small_scenario(crowdSize=500, egressStartSec=None, timeLimitSec=300, distribution=[dict(zoneId="e", share=1)],
                                  arrivals=dict(count=900, durationSec=60, destinations=[dict(zoneId="e", share=1)])))
    while s.plan("proposed", "inflow") is None and s.sim.t < 60:
        s.step()
    p = s.plan("proposed", "inflow")
    assert p and p.inflow[0].factor < 1 and "safe inflow" in p.rationale
    s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="approve"))
    assert s.sim.entr_factor[0] == p.inflow[0].factor
    with pytest.raises(CommandError):
        s.command("decide", "op", "operator", dict(planId=p.id, version=p.version, decision="modify", reason="x"))


def test_hazard_between_crowd_and_exit_relaxes_with_a_violation():
    v = small_venue(zones=[dict(id="w", name="West", polygonM=box(0, 0, 30, 20))],
                    exits=[dict(id="x1", name="Exit 1", segmentM=((0, 8), (0, 11)), widthM=3)])
    s = session(v, small_scenario(distribution=[dict(zoneId="w", share=1)]))
    s.run_for(1)
    s.command("report_incident", "op", "operator", dict(type="barrier_failure", params=dict(segmentM=[(5, 0), (5, 7)])))
    s.command("report_incident", "op", "operator", dict(type="fire", params=dict(x=5, y=13, radiusM=7)))
    p = s.plan("proposed")
    assert p is None or not p.valid or p.assignments
    s.auto_delay = 0
    s.run_for(3)
    if p and not p.valid:
        assert p.status != "active"  # auto-approval must never accept a plan with a safety violation


def test_guidance_never_turns_back_people_who_have_nearly_arrived():
    s = session(scenario=small_scenario(crowdSize=400, compliance=1, reducedMobilityShare=.2))
    s.run_for(25)
    sim = s.sim
    near = sim._near_exit()
    before = sim.target.copy()
    assert near.sum() > 50
    sim.apply_plan([dict_assignment("w", "x2"), dict_assignment("e", "x1")])
    s.run_for(5)
    still = near & sim.inside
    assert (sim.target[still] == before[still]).all()


def dict_assignment(z, e):
    from engine.models import Assignment
    return Assignment(zoneId=z, exitId=e, share=1)


def test_people_who_nearly_arrive_while_guidance_is_on_its_way_keep_going():
    hall = small_venue(
        widthM=100, zones=[dict(id="w", name="West", polygonM=box(0, 0, 50, 20)), dict(id="e", name="East", polygonM=box(50, 0, 100, 20))],
        exits=[dict(id="x1", name="Exit 1", segmentM=((0, 8), (0, 11)), widthM=3), dict(id="x2", name="Exit 2", segmentM=((100, 8), (100, 10)), widthM=2)])
    s = session(hall, small_scenario(crowdSize=100, compliance=1, reactionMedianSec=0))
    s.run_for(1)
    sim = s.sim
    sim.reaction[:] = 12  # long enough to come close to the exit before the message lands
    far = sim.inside & ~sim._near_exit()
    before = sim.target.copy()
    sim.apply_plan([dict_assignment("w", "x2"), dict_assignment("e", "x1")])
    s.run_for(11)
    late = far & sim.inside & sim._near_exit() & (sim.assigned != before)
    assert late.any()
    s.run_for(3)
    still = late & sim.inside
    assert still.any() and (sim.target[still] == before[still]).all()

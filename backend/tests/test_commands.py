import pytest
from conftest import blocked, session, small_scenario

from engine.monitor import CommandError


def test_roles_and_bad_commands():
    s = session(scenario=small_scenario(egressStartSec=None))
    s.run_for(1)
    cases = [("report_incident", "viewer", dict(type="exit_blocked", targetId="x1"), 403),
             ("report_incident", "operator", dict(type="egress_start"), 403), ("report_incident", "operator", dict(type="fire"), 422),
             ("ack", "operator", dict(alertId="zz"), 404), ("staff", "operator", dict(taskId="zz", status="done"), 404),
             ("clear_incident", "operator", dict(incidentId="zz"), 404), ("corridor", "operator", dict(pointsM=[(1, 1)]), 422),
             ("run_for", "supervisor", {}, 404)]
    for name, role, args, http in cases:
        with pytest.raises(CommandError) as e:
            s.command(name, "u", role, args)
        assert e.value.http == http, name


def test_staff_corridor_and_snapshot():
    s = blocked()
    s.run_for(6)
    tid = next(t for t in s.staff if t.startswith("turn:"))
    s.command("staff", "op", "operator", dict(taskId=tid, status="assigned", steward="Demo 1"))
    assert s.staff[tid].steward == "Demo 1"
    s.command("corridor", "op", "operator", dict(pointsM=[(15, 1), (15, 19)]))
    assert s.sim.reserved.any()
    s.run_for(3)
    s.command("corridor", "op", "operator", dict(pointsM=[]))
    assert not s.sim.reserved.any()
    snap = s.snapshot()
    assert snap["staff"] and snap["plans"] and snap["analytics"]["metrics"]["remaining"] > 0


def test_an_incident_can_be_corrected_and_cleared():
    s = session(scenario=small_scenario(egressStartSec=None))
    s.run_for(1)
    act = lambda name, **args: s.command(name, "op", "operator", args)  # noqa: E731
    fire = act("report_incident", type="fire", params=dict(x=3, y=3, radiusM=1))
    small = s.sim.hazard.sum()
    assert act("update_incident", incidentId=fire["id"], params=dict(radiusM=4))["params"]["radiusM"] == 4
    assert s.sim.hazard.sum() > small
    with pytest.raises(CommandError) as e:
        act("update_incident", incidentId=fire["id"], params=dict(radiusM=-1))
    assert e.value.http == 422 and s.sim.hazard.sum() > small  # a bad value changes nothing
    act("clear_incident", incidentId=fire["id"])
    assert not s.sim.hazard.any() and s.alerts[f"INCIDENT:{fire['id']}"].status == "resolved"
    assert {"incident_reported", "incident_updated", "incident_cleared"} <= {a.action for a in s.drain_audit()}


def test_a_steward_keeps_their_name_through_the_task():
    s = blocked()
    s.run_for(6)
    task = next(iter(s.staff))
    s.command("staff", "op", "operator", dict(taskId=task, status="assigned", steward="Demo 1"))
    done = s.command("staff", "op", "operator", dict(taskId=task, status="done"))
    assert (done["status"], done["steward"]) == ("done", "Demo 1")
    with pytest.raises(CommandError):
        s.command("staff", "op", "operator", dict(taskId=task, status="asleep"))

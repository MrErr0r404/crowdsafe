import pytest
from conftest import small_venue

from engine import monitor
from engine.config import default_thresholds
from engine.counts import CountSession
from engine.models import Run
from engine.monitor import CommandError
from engine.venue.validate import refresh_derived


@pytest.fixture
def s():
    return CountSession(refresh_derived(small_venue()), default_thresholds(), Run(id="r", scenarioId="", source="manual"))


def crowd(s, count, seconds, zone="w"):
    """Counts a zone of 300 m2 every 10 s and lets the clock run."""
    for i in range(seconds):
        if i % 10 == 0:
            s.command("counts", "op", "operator", dict(counts=[dict(zoneId=zone, count=count)]))
        for _ in range(10):
            s.step()


def test_a_lasting_problem_is_one_alert(s):
    crowd(s, 1300, 60)
    assert [a.count for a in s.alerts.values()] == [1] and not s.past_alerts
    assert len([e for e in s.drain_audit() if e.action == "alert_opened"]) == 1


def test_a_worse_level_needs_a_new_acknowledgement(s):
    crowd(s, 1300, 5)
    a = s.alerts["w:CROWDING"]
    s.command("ack", "asha", "operator", dict(alertId=a.id))
    assert (a.level, a.status, a.acknowledgedBy) == ("red", "acknowledged", "asha")
    crowd(s, 1700, 5)
    assert (a.level, a.status, a.acknowledgedBy) == ("critical", "open", "")


def test_only_an_unread_critical_alert_escalates(s):
    crowd(s, 1300, 40)
    assert not s.alerts["w:CROWDING"].escalated  # high risk, not critical
    crowd(s, 1700, 20)
    assert s.alerts["w:CROWDING"].escalated
    assert "alert_escalated" in [e.action for e in s.drain_audit()]


def test_a_problem_that_returns_gets_a_new_alert_and_history_is_limited(s, monkeypatch):
    monkeypatch.setattr(monitor, "KEPT_ALERTS", 2)
    for _ in range(4):
        crowd(s, 1300, 5)
        crowd(s, 50, 25)
    assert s.alerts["w:CROWDING"].count == 4 and [a.count for a in s.past_alerts] == [2, 3]
    assert all(a.status == "resolved" and a.resolvedMs > a.openedMs for a in s.past_alerts)
    assert len({a["id"] for a in s.snapshot()["alerts"]}) == 3


def test_every_reading_is_taken_once(s):
    crowd(s, 1300, 5)
    assert s.drain() and not s.drain()
    assert s.drain_audit() and not s.drain_audit()


@pytest.mark.parametrize("role, name, args, http", [
    ("operator", "launch", {}, 404), ("operator", "decide", {}, 404), ("viewer", "ack", dict(alertId="a1"), 403),
    ("operator", "ack", dict(alertId="a1"), 404), ("operator", "ack", dict(wrong=1), 422)])
def test_commands_are_refused_with_a_reason(s, role, name, args, http):
    with pytest.raises(CommandError) as e:
        s.command(name, "u", role, args)
    assert e.value.http == http and e.value.message


def test_an_error_survives_the_trip_between_processes():
    import pickle
    e = pickle.loads(pickle.dumps(CommandError("CODE", "Text.", 409)))
    assert (e.code, e.message, e.http) == ("CODE", "Text.", 409)

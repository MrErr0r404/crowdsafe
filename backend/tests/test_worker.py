"""The loop that plays one live run, driven without a second process."""
from types import SimpleNamespace

import pytest
from conftest import small_scenario, small_venue

from app import worker
from engine.config import default_thresholds
from engine.models import Run
from engine.venue.validate import refresh_derived


class Pipe:
    """Stands in for the API: hands over messages one by one, then asks the loop to stop."""

    def __init__(self, *messages, idle=0):
        self.inbox, self.idle, self.sent = [*messages, (0, "stop", "", "", {})], idle, []

    def poll(self, _wait):
        if len(self.inbox) == 1 and self.idle > 0:
            self.idle -= 1
            return False
        return bool(self.inbox)

    def recv(self):
        return self.inbox.pop(0)

    def send(self, m):
        self.sent.append(m)

    def replies(self):
        return {m[1]: m[2:] for m in self.sent if m[0] == "reply"}

    def events(self, kind):
        return [m[3] for m in self.sent if m[0] == "event" and m[1] == kind]


def play(tmp_path, *messages, source="simulation", rows=None, idle=0, **scenario):
    pipe = Pipe(*((i, name, "op", "operator", args) for i, (name, args) in enumerate(messages, 1)), idle=idle)
    doc = small_scenario(crowdSize=100, **scenario).model_dump() if source == "simulation" else dict(rows=rows)
    worker.run_worker(pipe, refresh_derived(small_venue()).model_dump(), doc, default_thresholds().model_dump(),
                      Run(id="r", scenarioId="s", source=source).model_dump(), None, str(tmp_path / "r.frames"))
    assert not [m for m in pipe.sent if m[0] == "crash"]
    return pipe


STEP = ("control", dict(action="step"))


def test_a_step_moves_one_second_and_is_recorded(tmp_path):
    p = play(tmp_path, STEP, STEP)
    assert p.replies()[2] == (True, dict(status="paused", speed=1, simTimeMs=2000))
    assert [m[2] for m in p.sent if m[0] == "msg" and m[1] == "risk_update"] == [1000, 2000]
    assert (tmp_path / "r.frames").stat().st_size > 0 and ("ready",) in p.sent


@pytest.mark.parametrize("name, args, code", [
    ("control", dict(action="speed", speed=3), "INVALID_INPUT"), ("control", dict(action="dance"), "INVALID_INPUT"),
    ("control", dict(action="finish"), "INVALID_INPUT"), ("run_for", {}, "UNKNOWN_COMMAND")])
def test_a_bad_command_is_answered_and_the_run_goes_on(tmp_path, name, args, code):
    replies = play(tmp_path, (name, args), STEP).replies()
    assert replies[1][0] is False and replies[1][1][0] == code and replies[2][0] is True


@pytest.mark.parametrize("command", [("report_incident", dict(type="exit_blocked", targetId="x1")), ("control", dict(action="pause"))])
def test_the_audit_entry_is_sent_before_the_answer(tmp_path, command):
    p = play(tmp_path, command)
    kinds = [m[0] for m in p.sent]
    assert kinds.index("audit") < kinds.index("reply")


def test_a_finished_run_reports_once_and_takes_no_more_commands(tmp_path):
    p = play(tmp_path, *[STEP] * 4, ("propose", {}), ("control", dict(action="start")), timeLimitSec=2)
    assert len([m for m in p.sent if m[0] == "metrics"]) == 1 and p.events("run_status")[-1]["status"] == "completed"
    assert [p.replies()[i][1][0] for i in (5, 6)] == ["RUN_FINISHED"] * 2


def test_reset_starts_over_with_a_clean_recording(tmp_path):
    p = play(tmp_path, *[STEP] * 5, ("control", dict(action="reset")), STEP)
    assert p.replies()[6][1] == dict(status="created", speed=1, simTimeMs=0) and p.replies()[7][1]["simTimeMs"] == 1000
    from app.frames import read_frames
    assert [f["simTimeMs"] for f in read_frames(tmp_path / "r.frames", 0, 99)[0]] == [1000]


def test_counting_by_hand_follows_the_wall_clock(tmp_path):
    p = play(tmp_path, *[("control", dict(action=a)) for a in ("pause", "step", "reset")], ("control", dict(action="speed", speed=5)),
             ("fork", {}), ("counts", dict(counts=[dict(zoneId="w", count=5)])), ("control", dict(action="finish")), source="manual")
    assert [p.replies()[i][1][0] for i in range(1, 6)] == ["REAL_TIME"] * 4 + ["NOT_SIMULATED"]
    assert p.replies()[6] == (True, dict(ok=True)) and p.replies()[7][1]["status"] == "completed"
    assert not [m for m in p.sent if m[0] == "metrics"]  # counts have no evacuation result


@pytest.mark.parametrize("source, idle, behind", [("manual", 320, 0), ("simulation", 20, 30)])
def test_after_the_computer_slept(tmp_path, monkeypatch, source, idle, behind):
    """Counts must grow old while the computer sleeps for 30 s. A simulation must not rush to catch up."""
    clock, slept = [1000.0], []

    class Bed(Pipe):
        def poll(self, wait):
            if any(m[:2] == ("event", "run_status") for m in self.sent):  # the run has started
                clock[0] += wait if slept else 30
                slept.append(1)
            return super().poll(wait)
    monkeypatch.setattr(worker, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    pipe = Bed((1, "control", "op", "operator", dict(action="start")), idle=idle)
    doc = small_scenario(crowdSize=100).model_dump() if source == "simulation" else dict(rows=None)
    worker.run_worker(pipe, refresh_derived(small_venue()).model_dump(), doc, default_thresholds().model_dump(),
                      Run(id="r", scenarioId="s", source=source).model_dump(), None, str(tmp_path / "r.frames"))
    played = [m[1] for m in pipe.sent if m[0] == "frame"][-1] / 1000
    assert clock[0] - 1000 - played == pytest.approx(behind, abs=.5)


def test_a_crash_is_reported(tmp_path):
    pipe = Pipe()
    worker.run_worker(pipe, dict(nonsense=1), {}, {}, dict(source="simulation"), None, str(tmp_path / "r.frames"))
    assert pipe.sent[0][0] == "crash" and "Traceback" in pipe.sent[0][1]

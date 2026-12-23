from types import SimpleNamespace as Row

from conftest import small_scenario, small_venue

from app import report
from engine.models import Run


def build(run, events=(), scenario=None, metrics=None):
    row = Row(doc=run.model_dump(), venue_doc=small_venue().model_dump(), scenario_doc=scenario or small_scenario().model_dump(), metrics=metrics)
    return report.build(row, events, [], [])


def alert(status, title="West: High risk"):
    return Row(type="alert", payload=dict(id="a1", openedMs=65_000, level="red", title=title, reasons=[], status=status))


def test_report_keeps_the_last_state_of_each_alert():
    data = build(Run(id="r", scenarioId="s"), [alert("open"), alert("resolved")])
    assert [a["status"] for a in data["alerts"]] == ["resolved"] and not data["complete"]


def test_names_cannot_break_the_pdf():
    assert report.pdf(build(Run(id="r", scenarioId="s"), [alert("open", "<b>West & <i>East")])).startswith(b"%PDF")


def test_a_run_with_real_counts_is_not_called_a_simulation():
    data = build(Run(id="r", scenarioId="", source="manual"), scenario=dict(id="", name="Counts by hand"))
    assert data["scenario"]["name"] == "Counts by hand" and data["scenario"]["crowdSize"] is None
    assert not any("simulation" in x for x in data["limitations"])
    assert report.pdf(data).startswith(b"%PDF")


def test_clock():
    assert [report.clock(ms) for ms in (0, 65_999, 3_600_000)] == ["0:00", "1:05", "60:00"]

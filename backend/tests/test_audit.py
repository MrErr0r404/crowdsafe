import pytest
from conftest import small_venue

from engine.plan.audit import safety_audit


def test_safety_audit_ranks_exits(ground):
    a = safety_audit(ground, 5000)
    assert a["idealClearanceSec"] == pytest.approx(5000 / 1080 * 60)
    assert a["exitRemoval"][0]["exitId"] == "exit_a"
    assert a["guidedClearanceSec"] >= a["idealClearanceSec"]
    extra = [r["extraSec"] for r in a["exitRemoval"]]
    assert extra == sorted(extra, reverse=True)
    assert a["result"] == "warning"
    assert safety_audit(ground, 5000, target=200)["result"] == "fail"


def test_safety_audit_reports_impossible_exit_loss():
    v = small_venue(exits=small_venue().model_dump()["exits"][:1])
    a = safety_audit(v)
    assert a["exitRemoval"][0]["clearanceSec"] is None and a["result"] == "fail"
    v = small_venue(exits=[{**e, "stepFree": False, "flowRatePerMPerMin": 48} for e in small_venue().model_dump()["exits"]])
    assert any(f["title"] == "No step-free route" for f in safety_audit(v)["findings"])

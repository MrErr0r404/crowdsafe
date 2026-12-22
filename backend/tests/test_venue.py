import numpy as np
import pytest
from conftest import box, small_scenario, small_venue
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from engine.compare.runner import safety_audit
from engine.models import Exit, Venue
from engine.plan.planner import make_fallback
from engine.venue.graph import build_graph
from engine.venue.grid import build_grid, calibrate
from engine.venue.validate import refresh_derived, validate


def codes(v, s=None):
    return {f.code for f in validate(v, s).findings}


@given(st.floats(0, 900), st.floats(0, 900), st.floats(5, 900), st.floats(0.01, 0.5))
def test_calibration_within_one_percent(x, y, length, scale):
    p2 = (x + length * 0.6, y + length * 0.8)
    mpp = calibrate((x, y), p2, length * scale)
    assert 100 * mpp == pytest.approx(100 * scale, rel=0.01)


def test_calibration_rejects_bad_input():
    for args in (((0, 0), (0, 0), 5), ((0, 0), (10, 0), 0)):
        with pytest.raises(ValueError):
            calibrate(*args)


def test_exit_capacity_is_computed():
    seg = ((0, 0), (0, 6))
    assert Exit(id="a", name="A", segmentM=seg, widthM=6).capacityPerMin == 360
    assert Exit(id="a", name="A", segmentM=seg, widthM=5, flowRatePerMPerMin=48, conditionFactor=.5,
                stepFree=False).capacityPerMin == 120
    with pytest.raises(ValidationError, match="reason"):
        Exit(id="a", name="A", segmentM=seg, widthM=6, capacityOverridePerMin=100)
    with pytest.raises(ValidationError, match="66"):
        Exit(id="a", name="A", segmentM=seg, widthM=6, flowRatePerMPerMin=80, stepFree=False)


def test_samples_are_valid(ground, hall):
    for v in (ground, hall):
        r = validate(v)
        assert r.ok, r.findings
        assert Venue(**v.model_dump()) == v
    assert validate(ground).totalExitCapacityPerMin == 1080


def test_validation_errors():
    assert "SCALE_MISSING" in codes(small_venue(metresPerPixel=None))
    z = small_venue().model_dump()["zones"]
    over = [z[0], {**z[1], "polygonM": box(10, 0, 30, 20)}]
    assert "ZONE_OVERLAP" in codes(small_venue(zones=over))
    cut = [dict(id="wall", kind="wall", polygonM=[(15, 0), (15, 20)])]
    one_exit = small_venue().model_dump()["exits"][:1]
    assert "ZONE_NO_ROUTE" in codes(small_venue(obstacles=cut, exits=one_exit))
    zero = [dict(id="x", name="X", segmentM=((0, 8), (0, 11)), widthM=0)]
    assert "EXIT_ZERO_WIDTH" in codes(small_venue(exits=zero))
    inside = [dict(id="x", name="X", segmentM=((60, 60), (60, 63)), widthM=3)]
    assert "EXIT_UNREACHABLE" in codes(small_venue(exits=inside))
    assert "NO_EXITS" in codes(small_venue(exits=[]))
    assert "NO_ZONES" in codes(small_venue(zones=[]))
    assert "OUT_OF_BOUNDS" in codes(small_venue(widthM=20))
    bow = [dict(id="b", name="Bow", polygonM=[(0, 0), (9, 9), (9, 0), (0, 9)])]
    assert "ZONE_SHAPE" in codes(small_venue(zones=bow))
    blocked = [{**e, "status": "blocked"} for e in small_venue().model_dump()["exits"]]
    assert "NO_OPEN_EXIT" in codes(small_venue(exits=blocked))
    assert "DUPLICATE_ID" in codes(small_venue(zones=[z[0], {**z[1], "id": "w"}]))
    s = small_scenario(distribution=[dict(zoneId="stage", share=1)])
    stage = z + [dict(id="stage", name="Stage", polygonM=box(30, 0, 31, 1), type="stage")]
    assert "SPAWN_INVALID" in codes(small_venue(zones=stage, widthM=31), s)


def test_validation_warnings():
    v = small_venue(zones=[
        dict(id="w", name="West", polygonM=box(0, 0, 15, 20), capacity=50),
        dict(id="c", name="Link", polygonM=box(15, 9, 30, 10), type="corridor")])
    c = codes(v, small_scenario(distribution=[dict(zoneId="w", share=1)]))
    assert {"CORRIDOR_NARROW", "OVER_CAPACITY", "NO_ASSISTANCE_POINT", "NO_FALLBACK_PLAN"} <= c
    lone = small_venue(zones=[*small_venue().model_dump()["zones"],
                              dict(id="nook", name="Nook", polygonM=box(30, 0, 34, 4))], widthM=34)
    assert "DEAD_END" in codes(lone)
    wide = [dict(id="x", name="X", segmentM=((0, 8), (0, 10)), widthM=4)]
    assert "EXIT_WIDTH_MISMATCH" in codes(small_venue(exits=wide))


def test_thin_diagonal_wall_does_not_leak():
    v = small_venue(obstacles=[dict(id="d", kind="wall", polygonM=[(10, 0), (20, 20)], thicknessM=0.05)])
    g = build_grid(v)
    d = g.distance_from(g.exit_cells["x1"])
    assert np.isinf(d[g.exit_cells["x2"]]).all()


def test_graph_edges_carry_real_dimensions(ground):
    g = build_grid(ground)
    graph = build_graph(ground, g)
    e = graph["z_b"]["exit_a"]
    assert e["widthM"] == 6 and e["capacityPerMin"] == 360 and e["stepFree"] and not e["steps"]
    assert 10 < e["lengthM"] < 40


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


def test_fallback_needs_an_exit(hall):
    plan = make_fallback(refresh_derived(hall), "me", "now")
    assert sum(a.share for a in plan.assignments if a.zoneId == "main") == pytest.approx(1)
    with pytest.raises(ValueError):
        make_fallback(small_venue(exits=[]), "me", "now")

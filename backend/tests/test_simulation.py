import os

import numpy as np
import pytest
from conftest import box, load, small_scenario, small_venue
from hypothesis import given, settings
from hypothesis import strategies as st
from scipy.spatial import cKDTree

from engine.kernels import neighbours
from engine.models import Scenario
from engine.sim.common import ARRIVING, DT, MIN_SPEED, PENDING, RHO_MAX, weidmann
from engine.sim.simulation import Simulation

slow = pytest.mark.skipif(os.environ.get("NUMBA_DISABLE_JIT") == "1", reason="full-size run needs compiled kernels")


def run(sim, seconds, check=None):
    for _ in range(round(seconds / DT)):
        if sim.finished():
            break
        sim.step()
        if check:
            check(sim)


def balance(sim):
    assert sim.metrics.total == int(sim.inside.sum()) + int(sim.exited_by.sum())


def test_weidmann_shape():
    assert weidmann(0) == 1
    assert weidmann(RHO_MAX) == 0 and weidmann(9) == 0
    v = weidmann(np.linspace(0.1, 5.4, 50))
    assert (np.diff(v) <= 1e-12).all()
    assert weidmann(2) == pytest.approx(1 - np.exp(-1.913 * (1 / 2 - 1 / 5.4)))


@settings(max_examples=25, deadline=None)
@given(st.integers(2, 300), st.integers(0, 10_000))
def test_neighbour_counts_match_ckdtree(n, seed):
    rng = np.random.default_rng(seed)
    x, y = rng.random(n) * 8, rng.random(n) * 6
    z = np.zeros(n)
    total = neighbours(x, y, np.full(n, .2), z, z, z, 1.0, 8.0, 6.0)[0]
    tree = cKDTree(np.c_[x, y])
    assert total.tolist() == [len(tree.query_ball_point(p, 1.0)) for p in np.c_[x, y]]


def test_conservation_walls_and_exits():
    wall = dict(id="w1", kind="wall", polygonM=[(15, 0), (15, 14)])
    sim = Simulation(small_venue(obstacles=[wall]), small_scenario(crowdSize=250))

    def check(s):
        balance(s)
        i = s.inside
        cy, cx = s.grid.cell_of(s.x[i], s.y[i])
        assert s.grid.walk[cy, cx].all()

    run(sim, 400, check)
    m = sim.final_metrics()
    assert m.evacuated == 250 and m.notEvacuated == 0
    assert m.evacuationTimeSec >= m.t95Sec > 0
    assert sum(m.exitUse.values()) == 250


def test_nobody_leaves_through_a_blocked_exit():
    sim = Simulation(small_venue(), small_scenario(events=[dict(timeSec=0, type="exit_blocked", targetId="x1")]))
    run(sim, 400, balance)
    assert sim.exited_by.tolist() == [0, 200]


def test_everyone_waits_when_all_exits_are_blocked_then_leaves_when_one_opens():
    ev = [dict(timeSec=0, type="exit_blocked", targetId=e) for e in ("x1", "x2")]
    sim = Simulation(small_venue(), small_scenario(events=ev))
    run(sim, 60, balance)
    assert sim.exited_by.sum() == 0
    sim.clear_incident("i1")
    run(sim, 300)
    assert sim.final_metrics().notEvacuated == 0


def test_throughput_never_exceeds_capacity():
    sim = Simulation(small_venue(), small_scenario(crowdSize=600, events=[
        dict(timeSec=20, type="exit_restricted", targetId="x1", params=dict(factor=0.5))]))
    log = []
    run(sim, 120, lambda s: log.append(s.exited_by.copy()))
    log = np.array(log)
    window = round(20 / DT)
    late = log[round(22 / DT):]
    per_min = (late[window:] - late[:-window]).max(0) * 3
    cap = np.array([90, 120])
    assert (per_min <= cap + 3 * 2).all(), per_min
    assert per_min[1] > 0.9 * cap[1]  # and a queue really uses the exit


@pytest.mark.parametrize("rho", [0.5, 1.5, 2.5, 3.5])
def test_corridor_speed_follows_weidmann(rho):
    """Evenly spaced people in a long corridor. Speed must match the relation at the density they feel."""
    venue = small_venue(widthM=60, heightM=6, entrances=[],
                        zones=[dict(id="w", name="Corridor", polygonM=box(0, 0, 60, 6), type="corridor")],
                        exits=[dict(id="x", name="X", segmentM=((60, 0), (60, 6)), widthM=6)])
    n = int(rho * 40 * 6)
    sim = Simulation(venue, small_scenario(crowdSize=max(n, 100), desiredSpeedSd=0, reducedMobilityShare=0, groupShare=0,
                                           urgency=0, reactionMedianSec=0, distribution=[dict(zoneId="w", share=1)]))
    d = 1 / np.sqrt(max(n, 100) / 240)
    gx, gy = np.meshgrid(np.arange(d / 2, 40, d), np.arange(d / 2, 6, d))
    k = min(gx.size, len(sim.x))
    sim.x[:k], sim.y[:k] = gx.ravel()[:k], gy.ravel()[:k]
    run(sim, 0.5)
    x0 = sim.x.copy()
    rhos = []
    run(sim, 2, lambda s: rhos.append(s.rho.copy()))
    mid = (x0 > 8) & (x0 < 30) & (sim.y > 1.2) & (sim.y < 4.8) & sim.inside
    expected = np.maximum(1.34 * weidmann(np.array(rhos)[:, mid]), MIN_SPEED).mean()
    measured = (sim.x[mid] - x0[mid]).mean() / 2
    assert measured == pytest.approx(expected, rel=0.12)


def test_speed_falls_as_density_rises():
    speeds = [float(weidmann(r)) for r in (0.5, 1, 2, 3, 4, 5)]
    assert speeds == sorted(speeds, reverse=True)


def test_same_seed_same_run_other_seed_differs():
    def final(seed):
        s = Simulation(small_venue(), small_scenario(events=[dict(timeSec=10, type="exit_blocked", targetId="x1")]), seed)
        run(s, 40)
        return s.x, s.y, s.state
    a, b, c = final(7), final(7), final(8)
    assert all(np.array_equal(p, q) for p, q in zip(a, b, strict=True))
    assert not np.array_equal(a[0], c[0])


def test_fire_grows_closes_an_exit_and_is_avoided():
    fire = dict(timeSec=1, type="fire", params=dict(x=1, y=9.5, radiusM=1, growthMPerS=0.3))
    sim = Simulation(small_venue(), small_scenario(events=[fire], reactionMedianSec=10))
    run(sim, 2)
    r0 = len(np.nonzero(sim.hazard)[0])
    run(sim, 10)
    assert np.count_nonzero(sim.hazard) > r0
    assert {e.exitId: e.status for e in sim.get_state().exits}["x1"] == "unsafe"
    before = sim.exited_by[0]
    run(sim, 60)
    assert sim.exited_by[0] == before and sim.exited_by[1] > 0


def test_arrivals_enter_and_settle():
    sim = Simulation(small_venue(), small_scenario(crowdSize=100, egressStartSec=None, timeLimitSec=150, arrivals=dict(
        count=80, durationSec=20, destinations=[dict(zoneId="e", share=1)])))
    assert sim.metrics.total == 100
    run(sim, 150, balance)
    assert sim.metrics.total == 180 and not (sim.state == PENDING).any()
    assert (sim.state == ARRIVING).mean() < 0.05
    assert sim.finished()


def test_stage_surge_creates_a_hotspot_then_ends(ground):
    sc = load("scenarios", "stage-surge", Scenario).model_copy(update=dict(crowdSize=1500))
    sim = Simulation(ground, sc)
    run(sim, 19)
    before = next(z for z in sim.get_state().zones if z.zoneId == "z_a")
    run(sim, 60)
    after = next(z for z in sim.get_state().zones if z.zoneId == "z_a")
    assert after.densityLocal > before.densityLocal + 1 and after.densityLocal > 2 * after.densityAvg


def test_other_incidents_change_the_model():
    v = small_venue(obstacles=[dict(id="bar", kind="barrier", polygonM=[(15, 0), (15, 20)])])
    sim = Simulation(v, small_scenario(egressStartSec=None))
    assert not sim.grid.walk[20, 30]
    sim.add_incident("barrier_failure", "bar")
    assert sim.grid.walk[20, 30]
    inc = sim.add_incident("barrier_failure", "", dict(segmentM=[(5, 0), (5, 20)]))
    cy, cx = sim.grid.cell_of(sim.x, sim.y)
    assert not sim.grid.walk[20, 10] and sim.grid.walk[cy, cx].all()
    sim.clear_incident(inc.id)
    assert sim.grid.walk[20, 10]
    sim.add_incident("severe_weather", "", dict(surfaceFactor=0.5, zoneIds=["w"]))
    assert sim.surface[5, 5] == 0.5 and sim.surface[5, 40] == 1
    med = sim.add_incident("medical", "", dict(x=20, y=15, radiusM=2))
    assert len(med.responderPathM) >= 2 and sim.reserved.any()
    up = sim.update_incident(med.id, dict(radiusM=4))
    assert up.params["radiusM"] == 4


@pytest.mark.parametrize("args", [
    ("exit_blocked", "nope", {}), ("exit_restricted", "x1", dict(factor=2)), ("fire", "", {}), ("fire", "", dict(x=5, y=5, radiusM=-1)),
    ("barrier_failure", "nope", {}), ("severe_weather", "", dict(surfaceFactor=0)), ("severe_weather", "", dict(zoneIds=["q"])),
    ("stage_surge", "", {})])
def test_bad_incidents_are_refused(args):
    sim = Simulation(small_venue(), small_scenario())
    with pytest.raises(ValueError):
        sim.add_incident(*args)
    assert not sim.incidents


def test_unknown_incident_ids():
    sim = Simulation(small_venue(), small_scenario())
    with pytest.raises(KeyError):
        sim.clear_incident("i9")
    with pytest.raises(KeyError):
        sim.update_incident("i9", {})


def test_step_free_people_never_use_stairs(hall):
    sim = Simulation(hall, load("scenarios", "hall-egress", Scenario).model_copy(update=dict(
        crowdSize=200, reducedMobilityShare=0.3)))
    rear = next(i for i, e in enumerate(hall.exits) if e.id == "rear")

    def check(s):
        assert not (s.step_free & (s.target == rear)).any()

    run(sim, 300, check)
    assert sim.final_metrics().reducedMobilityClearanceSec is not None


@slow
def test_demo_clearance_respects_the_capacity_bound(ground):
    sc = load("scenarios", "peak-egress", Scenario)
    sim = Simulation(ground, sc)
    run(sim, 1800, None)
    m = sim.final_metrics()
    assert m.notEvacuated == 0
    assert m.evacuationTimeSec >= 5000 / 1080 * 60 - 2
    assert m.evacuationTimeSec < 900

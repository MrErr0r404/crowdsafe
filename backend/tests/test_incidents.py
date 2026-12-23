import numpy as np
import pytest
from conftest import load, run, small_scenario, small_venue

from engine.models import Scenario
from engine.sim.simulation import Simulation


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

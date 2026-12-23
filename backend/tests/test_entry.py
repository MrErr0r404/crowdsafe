import numpy as np
import pytest
from conftest import load, small_scenario, small_venue
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from engine.config import default_thresholds
from engine.models import EntryPlan, Scenario
from engine.plan.entry import busiest_window, plan_entry, simulate_entry
from engine.session import CommandError
from engine.sim.common import PENDING
from engine.sim.simulation import Simulation

LATE = [1, 1, 3, 3]  # 75% come in the second half


def plan(lanes=4, **kw):
    return EntryPlan(**{**dict(people=3000, durationMin=60, lanePerMin=10, maxWaitMin=0,
                               gates=[dict(entranceId="in", lanes=lanes, share=1)]), **kw})


def big():
    v = small_venue()
    for z in v.zones:
        z.capacity = 5000
    return v


def two_gates():
    v = big()
    v.entrances.append(v.entrances[0].model_copy(update=dict(id="in2", name="Side gate", segmentM=((20, 0), (22, 0)))))
    return v


@pytest.mark.parametrize("lanes, profile, wait, needed", [(4, [1], 15, 5), (5, [1], 0, 5), (5, LATE, 15, 8), (8, LATE, 0, 8)])
def test_waits_and_lanes_match_a_hand_calculation(lanes, profile, wait, needed):
    r = plan_entry(big(), plan(lanes, profile=profile))
    assert r["gates"][0]["maxWaitMin"] == pytest.approx(wait, abs=0.05)
    assert r["gates"][0]["lanesNeeded"] == needed
    assert r["lastInMin"] == pytest.approx(60 + wait, abs=0.05)
    assert r["outsideAtStart"] == pytest.approx(wait * lanes * 10, abs=1)


@settings(max_examples=60, deadline=None)
@given(st.integers(100, 20000), st.floats(10, 300), st.lists(st.integers(0, 9), min_size=1, max_size=8).filter(sum),
       st.floats(2, 40), st.integers(0, 60), st.sampled_from([0, 50, 500]))
def test_the_lanes_it_asks_for_are_enough_and_one_fewer_is_not(people, minutes, profile, rate, limit, space):
    def ask(lanes):
        gate = dict(entranceId="in", lanes=lanes, share=1, spaceM2=space)
        return EntryPlan(people=people, durationMin=minutes, profile=profile, lanePerMin=rate, maxWaitMin=limit, gates=[gate])
    need = plan_entry(big(), ask(1))["gates"][0]["lanesNeeded"]
    if need <= 100:
        assert plan_entry(big(), ask(need))["cases"][0]["ok"]
        assert need == 1 or not plan_entry(big(), ask(need - 1))["cases"][0]["ok"]


def test_queue_space_can_decide_the_number_of_lanes():
    gate = dict(entranceId="in", lanes=4, share=1, spaceM2=100)  # room for 200
    r = plan_entry(big(), plan(maxWaitMin=60, gates=[gate]))
    assert r["gates"][0]["queueHolds"] == 200 and r["gates"][0]["lanesNeeded"] == 5
    assert "No room for the queue at Gate" in [f["title"] for f in r["findings"]]


def test_a_closed_gate_sends_its_people_to_the_other():
    gates = [dict(entranceId="in", lanes=3, share=.5), dict(entranceId="in2", lanes=3, share=.5)]
    r = plan_entry(two_gates(), plan(gates=gates))
    case = {c["label"]: c for c in r["cases"]}
    assert case["Your plan"]["maxWaitMin"] == 0
    # 3,000 people through 30 a minute take 100 minutes; the last arrives at 60.
    assert case["Gate fails"]["maxWaitMin"] == pytest.approx(40, abs=.1) and case["Gate fails"]["lanesNeeded"] == 5


def test_timed_slots_shorten_a_late_rush():
    r = plan_entry(big(), plan(5, profile=LATE))
    case = {c["label"]: c["maxWaitMin"] for c in r["cases"]}
    assert case["Timed arrival slots, kept by 80%"] < case["Your plan"] / 2 < case["60% come in the last quarter"]


def test_entry_pauses_when_the_first_zone_is_full():
    to = [dict(zoneId="w", share=.8), dict(zoneId="e", share=.2)]
    r = plan_entry(small_venue(), plan(5, destinations=to))  # West holds 600: full after 750 people at 50 a minute
    assert r["pauseAtMin"] == pytest.approx(15, abs=.1) and r["slowAtMin"] == pytest.approx(12.75, abs=.1)
    assert "West is full" in next(f for f in r["findings"] if f["title"] == "Entry must pause")["detail"]
    _, sc, start = busiest_window(small_venue(), plan(5, destinations=to))
    assert start == pytest.approx(10, abs=.1) and sc.crowdSize + sc.arrivals.count == pytest.approx(750, abs=3)


def test_bad_plans_are_refused():
    for bad in (dict(gates=[dict(entranceId="in", lanes=0, share=1)]), dict(gates=[dict(entranceId="in", lanes=1, share=.5)]), dict(profile=[0, 0])):
        with pytest.raises(ValidationError):
            plan(**bad)
    for bad in (dict(gates=[dict(entranceId="zz", lanes=1, share=1)]), dict(destinations=[dict(zoneId="zz", share=1)])):
        with pytest.raises(CommandError):
            plan_entry(big(), plan(**bad))


def test_simulated_arrivals_follow_the_profile_and_gate_shares():
    gates = [dict(entranceId="in", share=.8), dict(entranceId="in2", share=.2)]
    sc = small_scenario(crowdSize=2000, arrivals=dict(count=2000, durationSec=400, profile=LATE, entrances=gates))
    s = Simulation(two_gates(), sc, 1)
    new = s.state == PENDING
    assert new.sum() == 2000  # equal crowds inside and arriving used to put everyone at the gates at once
    assert (s.arrive_at[new] > 200).mean() == pytest.approx(.75, abs=.04)
    assert (s.entrance[new] == 0).mean() == pytest.approx(.8, abs=.03)
    with pytest.raises(ValidationError):
        Scenario(venueId="room", crowdSize=20)


def test_the_simulator_check_agrees_with_the_queue_model_and_spots_a_crush():
    v, sc, _ = busiest_window(big(), plan(5, people=1000, durationMin=20))
    s = Simulation(v, sc, 1)
    while not s.finished():
        s.step()
    assert s.inside.sum() == pytest.approx(1000, abs=5)
    calm = simulate_entry(*busiest_window(small_venue(), plan(5, people=300, durationMin=10))[:2], default_thresholds(), 1)
    everyone_west = plan(20, people=1900, durationMin=10, destinations=[dict(zoneId="w", share=1)])
    packed = simulate_entry(*busiest_window(big(), everyone_west)[:2], default_thresholds(), 1)
    assert calm["w"]["density"] < packed["w"]["density"] and packed["w"]["level"] in ("red", "critical")


def test_sample_venue_series_adds_up():
    v = load("venues", "demo-ground", type(small_venue()))
    r = plan_entry(v, plan(gates=[dict(entranceId="gate_n", lanes=3, share=.6), dict(entranceId="gate_s", lanes=2, share=.4)]))
    assert r["series"][-1]["inside"] == 3000 and r["series"][-1]["queue"] == 0
    assert np.all(np.diff([s["inside"] for s in r["series"]]) >= 0)

import pickle

import numpy as np
import pytest
from conftest import blocked, session, small_scenario, small_venue

from engine.compare.runner import fork, run_fork, run_one, summarize
from engine.config import default_thresholds
from engine.monitor import CommandError


def test_sandbox_leaves_the_live_run_unchanged():
    s = blocked()
    ref = pickle.loads(fork(s))
    blob = fork(s)
    p = s.plan("proposed")
    acts = [dict(type="none"), dict(type="approve_plan", planId=p.id), dict(type="phased_plan"), dict(type="open_exit", exitId="x1")]
    out = [run_fork(blob, a, 30) for a in acts]
    assert fork(s) == blob
    s.run_for(10)
    ref.run_for(10)
    assert np.array_equal(s.sim.x, ref.sim.x)
    assert all(r["simulated"] and len(r["series"]) == 7 for r in out)
    assert run_fork(blob, acts[0], 30) == out[0]
    assert run_fork(blob, dict(type="block_exit", exitId="x2"), 10)["remainingClearanceSec"] is None
    run_fork(blob, dict(type="limit_inflow", factor=0), 1)
    run_fork(blob, dict(type="start_evacuation"), 1)
    for bad in (dict(type="rm -rf"), dict(type="block_exit", exitId="q"), dict(type="approve_plan", planId="q")):
        with pytest.raises(CommandError):
            run_fork(blob, bad, 5)


def test_paired_runs_start_identical_and_report_both_ways():
    v, t = small_venue(), default_thresholds()
    sc = small_scenario(crowdSize=300, distribution=[dict(zoneId="w", share=.9), dict(zoneId="e", share=.1)])
    a, b = session(v, sc, "baseline"), session(v, sc, "optimized")
    assert np.array_equal(a.sim.x, b.sim.x) and np.array_equal(a.sim.reaction, b.sim.reaction)
    pairs = [dict(seed=k, **{s: run_one(v, sc, t, k, s).model_dump() for s in ("baseline", "optimized")}) for k in (1, 2)]
    r = summarize(pairs)
    w = r["metrics"]["evacuationTimeSec"]["wins"]
    assert sum(w.values()) == 2 and r["verdict"]


def test_summary_does_not_hide_a_losing_plan():
    base = dict(evacuationTimeSec=100, t95Sec=90, peakLocalDensity=4, personSecRed=10, personSecCritical=0,
                reducedMobilityClearanceSec=95, notEvacuated=0, replanDelaySec=None)
    worse = {**base, "evacuationTimeSec": None, "t95Sec": 80, "personSecRed": 50, "notEvacuated": 3}
    r = summarize([dict(seed=1, baseline=base, optimized=worse)])
    assert r["metrics"]["evacuationTimeSec"]["wins"]["baseline"] == 1
    text = " ".join(r["verdict"])
    assert "never finished" in text and "The baseline did better" in text and "Faster is not always safer" in text

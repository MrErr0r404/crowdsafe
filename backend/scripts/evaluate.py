"""Reproduces every number in docs/results.md.

    python backend/scripts/evaluate.py [--seeds 10] [--only compare|forecast|bench]

Nothing is selected: every seed and scenario that runs is written to docs/results.json.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from engine import ENGINE_VERSION  # noqa: E402
from engine.compare.runner import METRICS, fork, run_fork, run_one, summarize  # noqa: E402
from engine.config import default_thresholds  # noqa: E402
from engine.models import Run, Scenario, Venue  # noqa: E402
from engine.session import RunSession  # noqa: E402

COMPARE = ["blocked-exit", "peak-egress", "normal-egress", "fire", "severe-weather"]
FORECAST = ["normal-egress", "peak-egress", "blocked-exit", "arrival-surge", "stage-surge", "fire"]
HELD_OUT = [101, 102, 103, 104, 105]  # never used while setting defaults


def load(scenario):
    s = Scenario(**json.loads((ROOT / f"samples/scenarios/{scenario}.json").read_text("utf-8")))
    v = Venue(**json.loads((ROOT / f"samples/venues/{s.venueId}.json").read_text("utf-8")))
    return v, s


def compare_job(job):
    name, seed, strategy = job
    v, s = load(name)
    return job, run_one(v, s, default_thresholds(), seed, strategy).model_dump()


def episodes(flags, gap=10):
    """Start times of runs of True, joining runs separated by less than `gap` seconds."""
    out, last = [], None
    for t, on in enumerate(flags):
        if on:
            if last is None or t - last > gap:
                out.append(t)
            last = t
    return out


def forecast_job(job):
    """Warning: a method first says 'red within 60 s'. Hit: the zone's local density reaches high risk within 90 s."""
    name, seed = job
    v, s = load(name)
    run = RunSession(v, s, default_thresholds(), Run(id="f", scenarioId=name, strategy="baseline", seed=seed))
    rec = {z: dict(red=[], combined=[], trend=[], flow=[]) for z in run.sim.grid.zone_ids}
    while not run.sim.finished() and run.sim.t < 900:
        run.run_for(1)
        for z in run.state.zones:
            red = run.bands[z.zoneId].red
            f = run.forecasts[z.zoneId]
            near = [h for h in f.horizons if h.horizonSec <= 60]
            calm = z.densityLocal < red
            r = rec[z.zoneId]
            r["red"].append(not calm)
            r["combined"].append(calm and f.timeToRedSec is not None and f.timeToRedSec <= 60 and f.confidence >= 0.4)
            r["trend"].append(calm and any(h.trend >= red for h in near))
            r["flow"].append(calm and any(h.flowBalance >= red for h in near))
    out = dict(hours=len(next(iter(rec.values()))["red"]) / 3600)
    for m in ("combined", "trend", "flow"):
        tp = fp = caught = entries = 0
        leads = []
        for r in rec.values():
            reds, warns = episodes(r["red"]), episodes(r[m])
            entries += len(reds)
            for w in warns:
                hit = any(w < t <= w + 90 for t in reds)
                tp, fp = tp + hit, fp + (not hit)
            for t in reds:
                before = [w for w in warns if t - 90 <= w < t]
                if before:
                    caught += 1
                    leads.append(t - min(before))
        out[m] = dict(tp=tp, fp=fp, caught=caught, entries=entries, leads=leads)
    return name, seed, out


def forecasts(pool):
    rows = list(pool.map(forecast_job, [(n, s) for n in FORECAST for s in HELD_OUT]))
    hours = sum(r[2]["hours"] for r in rows)
    out = dict(seeds=HELD_OUT, scenarios=FORECAST, simulatedHours=round(hours, 2))
    for m in ("combined", "trend", "flow"):
        tot = {k: sum(r[2][m][k] for r in rows) for k in ("tp", "fp", "caught", "entries")}
        leads = [x for r in rows for x in r[2][m]["leads"]]
        out[m] = dict(precision=round(tot["tp"] / max(tot["tp"] + tot["fp"], 1), 3),
                      recall=round(tot["caught"] / max(tot["entries"], 1), 3),
                      medianWarningSec=statistics.median(leads) if leads else None,
                      falseAlarmsPerHour=round(tot["fp"] / hours, 2), **tot)
    return out


def bench():
    v, s = load("blocked-exit")
    r = RunSession(v, s, default_thresholds(), Run(id="b", scenarioId="b"))
    r.run_for(5)  # compile and warm up
    t = time.perf_counter()
    r.run_for(60)
    out = dict(cpu=platform.processor(), cores=os.cpu_count(), agents=s.crowdSize,
               stepsPerSec=round(600 / (time.perf_counter() - t), 1))
    plan = []
    for k in range(40):
        exit_id = v.exits[k % 4].id
        t = time.perf_counter()
        inc = r.command("report_incident", "bench", "supervisor", dict(type="exit_blocked", targetId=exit_id)) \
            if not any(i.active and i.targetId == exit_id for i in r.sim.incidents) else None
        plan.append(time.perf_counter() - t) if inc else None
        if inc:
            r.command("clear_incident", "bench", "supervisor", dict(incidentId=inc["id"]))
        r.run_for(1)
    out["incidentToPlanMsP95"] = round(sorted(plan)[int(len(plan) * .95) - 1] * 1000)
    blob = fork(r)
    t = time.perf_counter()
    run_fork(blob, dict(type="none"))
    out["sandbox120sSec"] = round(time.perf_counter() - t, 1)
    return out


def cell(x, seeds):
    return "not finished" if x["median"] is None else f"{x['median']:g} ({x['min']:g} to {x['max']:g})" + \
        ("" if x["n"] == seeds else f", {x['n']} seeds finished")


def markdown(r):
    out = [f"# Measured results\n\nGenerated by `python backend/scripts/evaluate.py`. Engine {r['engineVersion']}.\n"]
    if b := r.get("bench"):
        out.append(f"## Performance\n\nMeasured on {b['cores']} logical cores ({b['cpu']}).\n\n| Target | Measured |\n|---|---|\n"
                   f"| 5,000 agents at 10 steps/s or more | {b['stepsPerSec']} steps/s |\n"
                   f"| Incident to proposed plan under 2 s (P95) | {b['incidentToPlanMsP95']} ms |\n"
                   f"| One 120 s sandbox branch within 10 s | {b['sandbox120sSec']} s |\n")
    for name, c in r.get("compare", {}).items():
        out.append(f"## {name}: baseline against guidance, {c['summary']['seeds']} paired seeds\n\n"
                   "Guidance includes a 10 s approval delay. Median (range).\n\n| Metric | Baseline | Guided | Seeds better: baseline / guided / tie |\n|---|---|---|---|")
        seeds = c["summary"]["seeds"]
        for k in METRICS:
            m = c["summary"]["metrics"][k]
            w = m["wins"]
            out.append(f"| {k} | {cell(m['baseline'], seeds)} | {cell(m['optimized'], seeds)} | {w['baseline']} / {w['optimized']} / {w['tie']} |")
        out.append("\n" + "\n".join(f"- {v}" for v in c["summary"]["verdict"]) + "\n")
    if f := r.get("forecast"):
        out.append(f"## Forecasts on held-out seeds {f['seeds'][0]} to {f['seeds'][-1]}\n\n{f['simulatedHours']} simulated hours over "
                   f"{', '.join(f['scenarios'])}. A warning counts as correct if the zone's local density reaches high risk within 90 s.\n\n"
                   "| Method | Precision | Recall | Median warning | False alarms per simulated hour |\n|---|---|---|---|---|")
        for m in ("combined", "trend", "flow"):
            x = f[m]
            out.append(f"| {m} | {x['precision']:.0%} | {x['recall']:.0%} ({x['caught']} of {x['entries']}) | {x['medianWarningSec']} s | {x['falseAlarmsPerHour']} |")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--first-seed", type=int, default=42, help="any other value prints results without saving them")
    ap.add_argument("--only", choices=["compare", "forecast", "bench"])
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    a = ap.parse_args()
    path = ROOT / "docs" / "results.json"
    r = json.loads(path.read_text("utf-8")) if path.exists() else {}
    r["engineVersion"] = ENGINE_VERSION
    if a.only in (None, "bench"):
        r["bench"] = bench()
    with ProcessPoolExecutor(a.workers) as pool:
        if a.only in (None, "compare"):
            seeds = range(a.first_seed, a.first_seed + a.seeds)
            res = dict(pool.map(compare_job, [(n, s, g) for n in COMPARE for s in seeds for g in ("baseline", "optimized")]))
            r["compare"] = {}
            for n in COMPARE:
                pairs = [dict(seed=s, baseline=res[n, s, "baseline"], optimized=res[n, s, "optimized"]) for s in seeds]
                r["compare"][n] = dict(pairs=pairs, summary=summarize(pairs))
        if a.only in (None, "forecast"):
            r["forecast"] = forecasts(pool)
    if a.first_seed == 42:
        path.write_text(json.dumps(r, indent=1), "utf-8")
        (ROOT / "docs" / "results.md").write_text(markdown(r), "utf-8")
    print(markdown(r))


if __name__ == "__main__":
    main()

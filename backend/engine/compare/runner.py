"""Paired baseline-vs-optimized runs and the what-if sandbox."""
from __future__ import annotations

import pickle
import statistics
from typing import Any

from .. import ENGINE_VERSION
from ..config import CONFIG
from ..models import Metrics, Run, Scenario, Thresholds, Venue
from ..plan.planner import evaluate
from ..session import CommandError, RunSession

METRICS = {  # name -> lower is better
    "evacuationTimeSec": True, "t95Sec": True, "peakLocalDensity": True, "personSecRed": True, "personSecCritical": True,
    "reducedMobilityClearanceSec": True, "notEvacuated": True}


def run_one(venue: Venue, scenario: Scenario, thresholds: Thresholds, seed: int, strategy: str,
            approval_delay: float | None = None) -> Metrics:
    """Same seed means the same people, start positions, reaction delays and incidents for both strategies."""
    run = Run(id=f"cmp-{strategy}-{seed}", scenarioId=scenario.id, strategy=strategy, seed=seed, engineVersion=ENGINE_VERSION)
    delay = CONFIG["plan"]["approvalDelaySec"] if approval_delay is None else approval_delay
    return RunSession(venue, scenario, thresholds, run, auto_delay=delay).run_to_end()


def summarize(pairs: list[dict]) -> dict:
    """pairs: [{seed, baseline: Metrics dict, optimized: Metrics dict}]. Missing values are never hidden."""
    out: dict[str, Any] = {}
    for name in METRICS:
        row: dict[str, Any] = {}
        for s in ("baseline", "optimized"):
            v = [p[s][name] for p in pairs if p[s][name] is not None]
            row[s] = dict(median=round(statistics.median(v), 2), min=min(v), max=max(v), n=len(v)) if v else \
                dict(median=None, min=None, max=None, n=0)
        wins = dict(baseline=0, optimized=0, tie=0)
        for p in pairs:
            # Not finishing inside the time limit is the worst possible time.
            a, b = (float("inf") if p[s][name] is None else p[s][name] for s in ("baseline", "optimized"))
            wins["tie" if a == b else "baseline" if a < b else "optimized"] += 1
        out[name] = {**row, "wins": wins}
    delays = [p["optimized"]["replanDelaySec"] for p in pairs if p["optimized"]["replanDelaySec"] is not None]
    out["replanDelaySec"] = dict(optimized=dict(median=statistics.median(delays), min=min(delays), max=max(delays),
                                                n=len(delays))) if delays else {}
    return dict(metrics=out, seeds=len(pairs), verdict=verdict(out, len(pairs)))


def verdict(m: dict, n: int) -> list[str]:
    """Plain statements in both directions. A faster plan that is denser says so."""
    label = {"evacuationTimeSec": "Total evacuation time", "t95Sec": "Time for 95% to leave",
             "peakLocalDensity": "Peak local density", "personSecRed": "Time spent at high-risk density",
             "reducedMobilityClearanceSec": "Reduced-mobility clearance"}
    out = []
    for k, name in label.items():
        b, o, w = m[k]["baseline"]["median"], m[k]["optimized"]["median"], m[k]["wins"]
        if b is None or o is None:
            out.append(f"{name}: at least one strategy never finished within the time limit, so medians cannot be compared.")
        elif abs(o - b) <= 0.01 * max(b, 1e-9):
            out.append(f"{name}: no meaningful difference ({b:g} and {o:g}).")
        else:
            better, count = ("Guidance", w["optimized"]) if o < b else ("The baseline", w["baseline"])
            out.append(f"{name}: {better} did better, {min(o, b):g} against {max(o, b):g} (median), in {count} of {n} seeds.")
    t, d = m["t95Sec"], m["personSecRed"]
    if None not in (t["optimized"]["median"], t["baseline"]["median"]) and \
            t["optimized"]["median"] < t["baseline"]["median"] and d["optimized"]["median"] > d["baseline"]["median"]:
        out.append("Caution: guidance was faster but kept people in dense areas for longer. Faster is not always safer.")
    return out


# ---------- sandbox ----------
ACTIONS = ("none", "approve_plan", "phased_plan", "block_exit", "open_exit", "limit_inflow", "start_evacuation")


def fork(session: RunSession) -> bytes:
    """A full copy of the live state, random state included. Nothing done to it can reach the live run."""
    return pickle.dumps(session)


def run_fork(blob: bytes, action: dict, horizon: float = 120) -> dict:
    s: RunSession = pickle.loads(blob)  # noqa: S301 - bytes made by fork() in this process group, never user input
    s.run = s.run.model_copy(update=dict(mode="sandbox"))
    s.auto_delay = None
    kind = action.get("type", "none")
    note = ""
    s.drain(), s.drain_audit()
    active = s.plan("active")
    try:
        if kind == "approve_plan":
            p = next((p for p in s.plans if p.id == action.get("planId")), None)
            if p is None:
                raise CommandError("NOT_FOUND", "The plan was not found.", 404)
            p.status = "proposed"  # it may have expired while the operator was testing it
            s.decide(p.id, p.version, "approve", "sandbox", "supervisor", "sandbox")
            note = p.action
        elif kind == "phased_plan":
            p = s.propose("sandbox", force=True, phased=True)
            if p is None:
                raise CommandError("NO_PLAN", "No safe exit is available.", 409)
            s.decide(p.id, p.version, "approve", "sandbox", "supervisor", "sandbox")
            note = "Release zones in turn: " + ", ".join(s.names[z] for z in p.releaseOrder) + "."
        elif kind in ("block_exit", "open_exit"):
            s.sim.add_incident("exit_blocked" if kind == "block_exit" else "exit_open", action.get("exitId", ""))
        elif kind == "limit_inflow":
            s.sim.entr_factor[:] = min(max(float(action.get("factor", 0)), 0), 1)
        elif kind == "start_evacuation":
            s.sim.start_egress()
        elif kind != "none":
            raise CommandError("INVALID_INPUT", f"Unknown sandbox action '{kind}'.")
    except ValueError as e:
        raise CommandError("INVALID_INPUT", str(e)) from e
    m0 = s.metrics()
    s.sim.metrics.peakLocalDensity = 0  # measure this window only
    series, levels = [], {}
    for k in range(int(horizon) + 1):
        if k % 5 == 0:
            worst = max(s.state.zones, key=lambda z: z.densityLocal)
            series.append(dict(t=k, remaining=s.state.remaining, peak=worst.densityLocal, peakZone=worst.zoneId))
        if k < horizon and not s.sim.finished():
            s.run_for(1)
    m1 = s.metrics()
    levels = {r.zoneId: r.level for r in s.risk}
    ctx = s._context(None)
    now = s.plan("active")
    eta = None
    if s.sim.phase == "egress" and ctx.open and s.state.remaining:
        from ..recommend.advice import shares_of
        ev = evaluate(ctx, shares_of(now.assignments) if now else None)
        eta = None if ev.stranded else ev.eta
    return dict(action=action, label=action.get("label") or kind.replace("_", " "), note=note, simulated=True,
                horizonSec=horizon, evacuated=m1.evacuated - m0.evacuated, remaining=s.state.remaining,
                peakDensity=m1.peakLocalDensity, personSecRed=round(m1.personSecRed - m0.personSecRed),
                personSecCritical=round(m1.personSecCritical - m0.personSecCritical), levels=levels, series=series,
                outsideQueue=s.sim.outside_queue(), remainingClearanceSec=eta, hadActivePlan=active is not None)

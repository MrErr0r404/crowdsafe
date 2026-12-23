"""Paired baseline-vs-optimized runs, the what-if sandbox and the pre-event safety audit."""
from __future__ import annotations

import pickle
import statistics
from typing import Any

from .. import ENGINE_VERSION
from ..config import CONFIG
from ..models import Metrics, Run, Scenario, Thresholds, Venue
from ..plan.planner import PlanContext, evaluate, make_plan
from ..session import CommandError, RunSession
from ..venue.graph import build_graph
from ..venue.grid import build_grid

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


# ---------- pre-event safety audit ----------
def safety_audit(venue: Venue, people: int | None = None, target: float | None = None) -> dict:
    """Exit capacity check plus a test that removes each exit in turn. Uses the planner's queue model."""
    cfg = CONFIG["audit"]
    target = target or cfg["targetClearanceSec"]
    grid = build_grid(venue)
    graph = build_graph(venue, grid)
    caps = {e.id: (e.capacityPerMin if e.status in ("open", "restricted") else 0.0) for e in venue.exits}
    full = {z.id: z.capacity or int(z.areaM2) for z in venue.zones if z.id in grid.zone_ids}
    people = people or sum(full.values())
    scale = people / max(sum(full.values()), 1)
    counts = {z: round(n * scale) for z, n in full.items()}
    names = {o.id: o.name for o in [*venue.zones, *venue.exits]}
    findings = []

    def add(result, title, detail, fix="", ids=()):
        findings.append(dict(result=result, title=title, detail=detail, fix=fix, objectIds=list(ids)))

    def grade(sec):
        return "fail" if sec is None or sec > target else "warning" if sec > target * cfg["warnMargin"] else "pass"

    def ctx(c):
        return PlanContext(venue, grid, graph, counts, {}, c, compliance=1.0)

    def clearance(c):
        draft = make_plan(ctx(c))
        if draft is None or draft.violations and any("no safe route" in v for v in draft.violations):
            return None, draft
        return draft.evaluation.eta, draft

    total = sum(caps.values())
    ideal = people / total * 60 if total else None
    base, draft = clearance(caps)
    unguided = evaluate(ctx(caps), None).eta if total else None

    def t(sec):
        return "never" if sec is None else f"{sec / 60:.1f} min"

    need = people / (target / 60)
    add(grade(ideal), "Exit capacity", f"{total:.0f} people/min for {people} people: {t(ideal)} at best, target {t(target)}.",
        "" if grade(ideal) == "pass" else f"Add about {max(0, need / cfg['warnMargin'] - total) / 60:.1f} m of clear exit "
                                          f"width, or admit at most {int(total * target / 60 * cfg['warnMargin'])} people.")
    add(grade(base), "Guided clearance", f"About {t(base)} with guidance and {t(unguided)} without.",
        "" if grade(base) == "pass" else "Reduce the crowd or widen the exits that finish last.")
    routes = []
    if draft:
        from ..plan.planner import _travel
        for a in draft.assignments:
            path = _travel(ctx(caps), a.exitId, False)[1].get(a.zoneId, [])
            points = [(graph.nodes[n]["widthM"], n) for n in path if graph.nodes[n]["kind"] != "zone"]
            if points:
                w, n = min(points)
                routes.append(dict(zoneId=a.zoneId, exitId=a.exitId, share=a.share, narrowestM=round(w, 1),
                                   at=names.get(n, "opening between " + " and ".join(names[p] for p in n.split(":")[1:3])
                                                if n.startswith("j:") else n)))
        for r in routes:
            exit_w = next(e.widthM for e in venue.exits if e.id == r["exitId"])
            if r["narrowestM"] < exit_w:
                add("warning", "Bottleneck before an exit", f"{r['at']} is {r['narrowestM']} m wide; {names[r['exitId']]} "
                    f"is {exit_w:g} m.", "Widen the opening or move the barrier.", [r["zoneId"], r["exitId"]])
    removal = []
    for e in venue.exits:
        if caps[e.id] <= 0:
            continue
        sec, _ = clearance({**caps, e.id: 0.0})
        removal.append(dict(exitId=e.id, name=e.name, clearanceSec=sec, extraSec=None if sec is None or base is None else
                            round(sec - base, 1), result=grade(sec)))
    removal.sort(key=lambda r: -(float("inf") if r["extraSec"] is None else r["extraSec"]))
    for i, r in enumerate(removal):
        detail = "Some people could not leave at all." if r["clearanceSec"] is None else \
            f"Clearance becomes {t(r['clearanceSec'])}, {r['extraSec']:.0f} s longer."
        add(r["result"], f"Without {r['name']}", detail + (" This is the most critical exit." if i == 0 else ""),
            "" if r["result"] == "pass" else "Keep this exit staffed and clear, and prepare a reserve exit.", [r["exitId"]])
    sf = graph.edge_subgraph([(a, b) for a, b, d in graph.edges(data=True) if d["stepFree"]])
    import networkx as nx
    ok = [e.id for e in venue.exits if e.stepFree and caps[e.id] > 0 and e.id in sf]
    for z in full:
        if z not in sf or not any(nx.has_path(sf, z, x) for x in ok):
            add("fail", "No step-free route", f"{names[z]} has no step-free route to an open exit.",
                "Add a ramp, or plan assisted evacuation from this zone.", [z])
    if not any(z.type == "assistance" for z in venue.zones):
        add("warning", "No assistance point", "Visitors who need help have no marked place to wait.", "Mark an assistance point.")
    if venue.fallbackPlan is None:
        add("warning", "No approved fallback plan", "A static plan is used if live planning fails.",
            "A supervisor should review and approve one.")
    worst = "fail" if any(f["result"] == "fail" for f in findings) else \
        "warning" if any(f["result"] == "warning" for f in findings) else "pass"
    return dict(result=worst, people=people, targetSec=target, capacityPerMin=total, idealClearanceSec=ideal,
                guidedClearanceSec=base, unguidedClearanceSec=unguided, exitRemoval=removal, routes=routes, findings=findings)

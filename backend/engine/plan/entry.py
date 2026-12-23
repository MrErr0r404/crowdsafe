"""Pre-event entry planning: a queue model for the gates, and a simulator check of the busiest minutes inside."""
from __future__ import annotations

import math

import numpy as np

from ..config import CONFIG
from ..models import (Arrivals, EntranceShare, EntryGate, EntryPlan, Run, Scenario, Thresholds, Venue, ZoneShare)
from ..risk.levels import rank
from ..session import CommandError, RunSession

CFG = CONFIG["entry"]


def _arrived(plan: EntryPlan, t):
    """Share of the crowd that has reached the gates by minute t."""
    done = np.cumsum([0, *plan.profile]) / sum(plan.profile)
    return np.interp(t, np.linspace(0, plan.durationMin, len(done)), done)


def _queue(people: float, plan: EntryPlan, rate: float, t) -> np.ndarray:
    """People waiting at one gate at each time t, which must start at 0."""
    behind = people * _arrived(plan, t) - rate * t
    return behind - np.minimum.accumulate(np.minimum(behind, 0))


def _times(plan: EntryPlan) -> np.ndarray:
    """Quarter-minute steps plus the moments when the arrival rate changes, where queues peak."""
    d = plan.durationMin
    return np.union1d(np.linspace(0, d, int(d * 4) + 1), np.linspace(0, d, len(plan.profile) + 1))


def _lanes_needed(people: float, plan: EntryPlan, space: float) -> int:
    t = _times(plan)

    def enough(lanes):
        rate = lanes * plan.lanePerMin
        q = _queue(people, plan, rate, t).max()
        return q / rate <= plan.maxWaitMin + 1e-6 and (not space or q <= space * CFG["queueDensity"] + 1e-6)
    peak = people * max(plan.profile) / sum(plan.profile) / (plan.durationMin / len(plan.profile))
    lo, hi = 1, max(1, math.ceil(peak / plan.lanePerMin - 1e-9))  # hi keeps up with the busiest minute
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if enough(mid) else (mid + 1, hi)
    return lo


def _close(gates: list[EntryGate], closed: str | None = None) -> list[EntryGate]:
    """Open gates only. People meant for a closed gate spread over the rest in the same proportions."""
    left = [g for g in gates if g.lanes and g.entranceId != closed]
    total = sum(g.share for g in left)
    return [g.model_copy(update=dict(share=g.share / total if total else 1 / len(left))) for g in left]


def _run(plan: EntryPlan, closed: str | None = None) -> dict:
    """Queues at every open gate, until the last person is in."""
    gates, t = _close(plan.gates, closed), _times(plan)
    last = [_queue(plan.people * g.share, plan, g.lanes * plan.lanePerMin, t)[-1] / (g.lanes * plan.lanePerMin) for g in gates]
    if max(last) > 0:
        t = np.union1d(t, plan.durationMin + np.r_[last, np.linspace(0, max(last), 60)])
    q = np.array([_queue(plan.people * g.share, plan, g.lanes * plan.lanePerMin, t) for g in gates])
    came = plan.people * np.array([g.share for g in gates])[:, None] * _arrived(plan, t)
    return dict(gates=gates, t=t, queue=q, entered=came - q)


def _summary(plan: EntryPlan, label: str, closed: str | None = None) -> dict:
    r = _run(plan, closed)
    rates = np.array([g.lanes * plan.lanePerMin for g in r["gates"]])
    wait = float((r["queue"].max(1) / rates).max())
    over = any(g.spaceM2 and q > g.spaceM2 * CFG["queueDensity"] + 1e-6 for g, q in zip(r["gates"], r["queue"].max(1), strict=True))
    return dict(label=label, maxWaitMin=round(wait, 1), maxQueue=round(float(r["queue"].sum(0).max())),
                lanes=sum(g.lanes for g in r["gates"]),
                lanesNeeded=sum(_lanes_needed(plan.people * g.share, plan, g.spaceM2) for g in r["gates"] if g.share),
                ok=wait <= plan.maxWaitMin + 1e-6 and not over)


def _destinations(venue: Venue, plan: EntryPlan) -> tuple[dict[str, float], dict[str, int]]:
    """Share and capacity of each zone people head for."""
    open_zones = {z.id: z.capacity or int(z.areaM2) for z in venue.zones if z.type not in ("stage", "restricted")}
    if plan.destinations:
        shares = {d.zoneId: d.share for d in plan.destinations if d.share}
        if not set(shares) <= set(open_zones):
            raise CommandError("INVALID_INPUT", "People can only be sent to walkable zones of this venue.")
    else:
        main = {z.id: open_zones[z.id] for z in venue.zones if z.type == "walkable"} or open_zones
        shares = {z: c / sum(main.values()) for z, c in main.items()}
    return shares, {z: open_zones[z] for z in shares}


def _check_gates(venue: Venue, plan: EntryPlan):
    ids = [g.entranceId for g in plan.gates]
    if len(set(ids)) < len(ids) or not set(ids) <= {e.id for e in venue.entrances}:
        raise CommandError("INVALID_INPUT", "Each gate must be a different entrance of this venue.")


def _reaches(t: np.ndarray, entered: np.ndarray, people: float) -> float | None:
    """The minute when this many people are inside."""
    return float(np.interp(people, entered, t)) if entered[-1] > people + 0.5 else None


def plan_entry(venue: Venue, plan: EntryPlan) -> dict:
    _check_gates(venue, plan)
    r, names = _run(plan), {o.id: o.name for o in [*venue.entrances, *venue.zones]}
    widths = {e.id: math.dist(*e.segmentM) for e in venue.entrances}
    t, inside = r["t"], r["entered"].sum(0)
    gates, findings = [], []

    def add(result, title, detail, fix=""):
        findings.append(dict(result=result, title=title, detail=detail, fix=fix))

    for g, q in zip(r["gates"], r["queue"], strict=True):
        rate, longest, name = g.lanes * plan.lanePerMin, float(q.max()), names[g.entranceId]
        need = _lanes_needed(plan.people * g.share, plan, g.spaceM2)
        holds = round(g.spaceM2 * CFG["queueDensity"]) if g.spaceM2 else None
        gates.append(dict(entranceId=g.entranceId, name=name, lanes=g.lanes, lanesNeeded=need, people=round(plan.people * g.share),
                          maxWaitMin=round(longest / rate, 1), maxQueue=round(longest), peakAtMin=round(float(t[q.argmax()]), 1),
                          queueHolds=holds))
        more = f"Open {need} lanes at this gate, or send people to another gate." if need > g.lanes else ""
        if longest / rate > plan.maxWaitMin + 1e-6:
            add("fail", f"Long wait at {name}", f"The longest wait is {longest / rate:.0f} min. Your limit is {plan.maxWaitMin:g} min.", more)
        if holds is not None and longest > holds + 1e-6:
            add("fail", f"No room for the queue at {name}", f"Up to {longest:.0f} people wait, and the space holds about {holds}.", more)
        if max(need, g.lanes) * CFG["laneWidthM"] > widths[g.entranceId] + 1e-6:
            add("warning", f"Lanes may not fit at {name}", f"The gate is {widths[g.entranceId]:.0f} m wide and the plan needs "
                f"{max(need, g.lanes)} lanes.", "Put the checks further out, where there is more width.")
    late = round(float(r["queue"][:, np.searchsorted(t, plan.durationMin)].sum()))
    if late:
        add("warning", "People miss the start", f"About {late} people are still outside when the event starts.",
            "Open the gates earlier or add lanes.")
    shares, room = _destinations(venue, plan)
    margin, zones = CONFIG["audit"]["warnMargin"], []
    for z, s in shares.items():
        zones.append(dict(zoneId=z, name=names[z], people=round(plan.people * s), capacity=room[z],
                          slowAtMin=_reaches(t, inside, margin * room[z] / s), pauseAtMin=_reaches(t, inside, room[z] / s)))
    slow, pause = (min((x for z in zones if (x := z[k]) is not None), default=None) for k in ("slowAtMin", "pauseAtMin"))
    if pause is not None:
        first = min((z for z in zones if z["pauseAtMin"] is not None), key=lambda z: z["pauseAtMin"])
        left = plan.people - float(np.interp(pause, t, inside))
        add("fail", "Entry must pause", f"{first['name']} is full with {first['capacity']} people. About {left:.0f} people are not in yet.",
            "Send people to emptier zones, or sell fewer tickets.")
    elif slow is not None:
        first = min((z for z in zones if z["slowAtMin"] is not None), key=lambda z: z["slowAtMin"])
        add("warning", "A zone gets nearly full", f"{first['name']} passes {margin:.0%} of its capacity.", "Slow entry from then on and watch it.")

    even, keep = np.full(len(plan.profile), 1 / len(plan.profile)), CONFIG["plan"]["compliancePrior"]
    slots = keep * even + (1 - keep) * np.array(plan.profile) / sum(plan.profile)
    cases = [_summary(plan, "Your plan")]
    if len(r["gates"]) > 1:
        cases += [_summary(plan, f"{names[g.entranceId]} fails", g.entranceId) for g in r["gates"]]
    cases += [_summary(plan.model_copy(update=dict(people=round(plan.people * CFG["morePeople"]))), f"{CFG['morePeople'] - 1:.0%} more people"),
              _summary(plan.model_copy(update=dict(profile=CFG["laterRush"])), "60% come in the last quarter"),
              _summary(plan.model_copy(update=dict(profile=slots.tolist())), f"Timed arrival slots, kept by {keep:.0%}")]
    at = np.unique(np.linspace(0, len(t) - 1, 160).astype(int))
    results = [f["result"] for f in findings]
    return dict(result="fail" if "fail" in results else "warning" if results else "pass", gates=gates, zones=zones, findings=findings,
                cases=cases, slowAtMin=slow, pauseAtMin=pause, lastInMin=round(float(t[-1]), 1), outsideAtStart=late,
                series=[dict(t=round(float(t[i]), 2), queue=round(float(r["queue"][:, i].sum())), inside=round(float(inside[i]))) for i in at])


def busiest_window(venue: Venue, plan: EntryPlan) -> tuple[Venue, Scenario, float]:
    """The last minutes before entry ends or must pause, when the venue is fullest. Returns the start minute too."""
    _check_gates(venue, plan)
    r = _run(plan)
    t, entered = r["t"], r["entered"]
    shares, room = _destinations(venue, plan)
    stops = [x for z, s in shares.items() if (x := _reaches(t, entered.sum(0), room[z] / s)) is not None]
    end = min(stops, default=float(t[-1]))
    start = max(0.0, end - CFG["simWindowSec"] / 60)
    edges = np.linspace(start, end, 21)
    by_gate = np.array([np.interp(edges, t, e) for e in entered])
    before, new = round(by_gate[:, 0].sum()), by_gate[:, -1] - by_gate[:, 0]
    if before + new.sum() > 20000:
        raise CommandError("TOO_MANY_PEOPLE", "The simulator holds up to 20,000 people. The queue results above still apply.")
    if before + round(new.sum()) < 100:
        raise CommandError("TOO_FEW_PEOPLE", "The simulator needs at least 100 people.")
    venue = venue.model_copy(deep=True)
    lanes = {g.entranceId: g.lanes for g in r["gates"]}
    for e in venue.entrances:
        e.ratePerMin = min(lanes.get(e.id, 0) * plan.lanePerMin, 5000)
    to = [ZoneShare(zoneId=z, share=s) for z, s in shares.items()]
    return venue, Scenario(
        venueId=venue.id, name="Entry check", crowdSize=before, distribution=to, egressStartSec=None,
        timeLimitSec=(end - start) * 60 + 60,
        arrivals=Arrivals(count=round(new.sum()), durationSec=(end - start) * 60, destinations=to,
                          profile=np.maximum(np.diff(by_gate.sum(0)), 0).tolist(),
                          entrances=[EntranceShare(entranceId=g.entranceId, share=n / new.sum()) for g, n in zip(r["gates"], new, strict=True)])), start


def simulate_entry(venue: Venue, scenario: Scenario, thresholds: Thresholds, seed: int) -> dict[str, dict]:
    """Worst level and highest local density in each zone."""
    s = RunSession(venue, scenario, thresholds, Run(id=f"entry-{seed}", scenarioId="entry", strategy="baseline", seed=seed))
    worst = {r.zoneId: dict(level="green", density=0.0, reasons=[]) for r in s.risk}
    while not s.sim.finished():
        s.run_for(1)
        for z, r in zip(s.state.zones, s.risk, strict=True):
            w = worst[z.zoneId]
            w["density"] = max(w["density"], z.densityLocal)
            if rank(r.level) > rank(w["level"]):
                w["level"], w["reasons"] = r.level, [x.text for x in r.reasons]
    return worst

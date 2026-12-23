"""Turns engine numbers into recommendations, announcements and steward positions. No number is invented here."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from ..config import CONFIG
from ..models import (Announcement, Assignment, CrowdState, EvacuationPlan, InflowLimit, PlanChange, RiskEvent, StaffTask,
                      Venue, ZoneForecast)
from ..plan.planner import Evaluation, PlanContext, PlanDraft, Shares

TEMPLATES = json.loads((Path(__file__).parents[1] / "config" / "announcements.json").read_text("utf-8"))["languages"]


def minutes(sec: float) -> str:
    return f"{sec / 60:.1f} min" if sec >= 60 else f"{sec:.0f} s"


def shares_of(assignments: list[Assignment]) -> Shares:
    out: Shares = {}
    for a in assignments:
        out.setdefault(a.zoneId, {})[a.exitId] = a.share
    return out


def plan_diff(ctx: PlanContext, old: Shares, new: Shares) -> list[PlanChange]:
    out = []
    for z in sorted(set(old) | set(new)):
        for e in sorted(set(old.get(z, {})) | set(new.get(z, {}))):
            a, b = old.get(z, {}).get(e, 0), new.get(z, {}).get(e, 0)
            if abs(a - b) < 0.05:
                continue
            why = f"{ctx.names[e]} is closed or unsafe" if ctx.capacity.get(e, 0) <= 0 else \
                f"{ctx.names[e]} has spare capacity" if b > a else f"shortens the queue at {ctx.names[e]}"
            out.append(PlanChange(zoneId=z, exitId=e, fromShare=round(a, 2), toShare=round(b, 2), why=why))
    return out


def describe(ctx: PlanContext, draft: PlanDraft, old: Shares, no_action: Evaluation, trigger: str, full: bool) -> dict:
    """Wording and confidence for an evacuation plan."""
    diff = plan_diff(ctx, old, draft.shares)
    weight = {z: sum(abs(d.toShare - d.fromShare) for d in diff if d.zoneId == z) * ctx.counts.get(z, 0) for z in draft.shares}
    lead = sorted((z for z in draft.shares if ctx.counts.get(z)), key=lambda z: -weight[z])
    parts = []
    for z in lead[:3]:
        split = sorted(draft.shares[z].items(), key=lambda kv: -kv[1])
        parts.append("Send " + " and ".join(f"{s:.0%} of {ctx.names[z]} to {ctx.names[e]}" if i == 0 else
                                            f"{s:.0%} to {ctx.names[e]}" for i, (e, s) in enumerate(split)) + ".")
    if len(lead) > 3:
        parts.append(f"Guide {len(lead) - 3} more zones as listed.")
    ev = draft.evaluation
    gain = no_action.eta - ev.eta
    closed = [n.name for n in ctx.venue.exits if ctx.capacity.get(n.id, 0) <= 0 and n.status != "reserve"]
    effect = f"Estimated clearance {'falls' if gain > 0 else 'changes'} from {minutes(no_action.eta)} to {minutes(ev.eta)} " \
             f"(range {minutes(draft.eta_range[0])} to {minutes(draft.eta_range[1])})."
    busiest = max(no_action.peak_queue.items(), key=lambda kv: kv[1], default=(None, 0))
    spread = (draft.eta_range[1] - draft.eta_range[0]) / max(ev.eta, 1)
    conf = round(max(0.1, min(0.9, 0.95 - 0.5 * spread)) * (1 if draft.valid else 0.5), 2)
    return dict(
        action=("Start a full evacuation. " if full else "") + " ".join(parts),
        rationale=" ".join(filter(None, [
            f"{' and '.join(closed)} {'is' if len(closed) == 1 else 'are'} closed or unsafe." if closed else "",
            f"Trigger: {trigger}.",
            "The plan keeps each exit's queue in proportion to its capacity and shortens walking distance."])),
        expectedEffect=effect,
        riskOfInaction=f"Without this change about {busiest[1]} people may queue at {ctx.names[busiest[0]]}."
        if busiest[0] else "",
        urgency="high" if closed or full or any(v in ("red", "critical") for v in ctx.levels.values()) else "medium",
        confidence=conf, confidenceLabel="high" if conf >= 0.7 else "medium" if conf >= 0.4 else "low", diff=diff)


# ---------- inflow ----------
def inflow_advice(venue: Venue, state: CrowdState, risk: list[RiskEvent], forecasts: dict[str, ZoneForecast],
                  red: dict[str, float], outside: int, factors: dict[str, float]) -> dict | None:
    """Largest safe entry rate when a zone is heading for red, or None when no change is needed."""
    cfg = CONFIG["inflow"]
    total = sum(e.ratePerMin for e in venue.entrances)
    if not total:
        return None
    zones = {z.zoneId: z for z in state.zones}
    names = {z.id: z.name for z in venue.zones}
    now = sum(e.ratePerMin * factors.get(e.id, 1) for e in venue.entrances)
    hot = []
    for r in risk:
        z = zones[r.zoneId]
        if r.level != "unknown" and r.timeToRedSec is not None and z.inflowPerMin > 5 and z.count:
            # People the zone can still take before its hotspot reaches red, spread over 60 s.
            room = z.count * (red[r.zoneId] / max(z.densityLocal, 0.1) - 1)
            hot.append((max(0.0, z.outflowPerMin + room), r, z))
    if not hot:
        calm = all(z.densityLocal < cfg["reopenDensityFactor"] * red[z.zoneId] for z in state.zones)
        if now < total - 1 and calm:
            return dict(factor=1.0, max=total, zone=None,
                        action="Reopen all entrances at the normal rate.",
                        why=f"Every zone is below {cfg['reopenDensityFactor']:.0%} of its high-risk density.", risk="")
        return None
    safe, r, z = min(hot, key=lambda h: (h[0], h[1].zoneId))
    factor = min(1.0, safe / total)
    factor = 0.0 if factor < 0.1 else math.floor(factor * 10) / 10
    note = ""
    if outside > cfg["outsideQueueLimit"] and factor < cfg["slowFactor"]:
        factor = cfg["slowFactor"]
        note = f" A full hold is not advised: {outside} people already wait outside. Redirect them to another gate or area."
    if factor >= factors_mean(venue, factors) - 0.05:
        return None
    verb = "Hold entry at all entrances" if factor == 0 else f"Slow entry to {factor:.0%} ({factor * total:.0f}/min)"
    when = "is already at high risk" if r.timeToRedSec == 0 else f"is forecast to reach high risk in about {r.timeToRedSec:.0f} s"
    return dict(factor=factor, max=factor * total, zone=r.zoneId, action=f"{verb}.{note}",
                why=f"{names[r.zoneId]} {when}: {z.inflowPerMin:.0f}/min enter, {z.outflowPerMin:.0f}/min leave, "
                    f"local density {z.densityLocal:.1f}/m². The safe inflow is about {safe:.0f}/min.",
                risk=f"{names[r.zoneId]} may pass {red[r.zoneId]:g} people/m².")


def factors_mean(venue, factors):
    total = sum(e.ratePerMin for e in venue.entrances)
    return sum(e.ratePerMin * factors.get(e.id, 1) for e in venue.entrances) / total if total else 1


def inflow_limits(venue: Venue, factor: float) -> list[InflowLimit]:
    pct = CONFIG["inflow"]["reopenDensityFactor"]
    return [InflowLimit(entranceId=e.id, factor=factor, maxPerMin=round(e.ratePerMin * factor, 1),
                        reopenWhen=f"Every zone is below {pct:.0%} of its high-risk density") for e in venue.entrances]


# ---------- announcements ----------
def direction(venue: Venue, zone_id: str, exit_id: str) -> str:
    """Left or right for someone facing the stage (or the top of the plan if there is none)."""
    z = np.mean(next(z.polygonM for z in venue.zones if z.id == zone_id), axis=0)
    e = np.mean(next(x.segmentM for x in venue.exits if x.id == exit_id), axis=0)
    stage = next((np.mean(s.polygonM, axis=0) for s in venue.zones if s.type == "stage"), z + [0, -1])
    f, d = stage - z, e - z
    angle = math.degrees(math.atan2(f[0] * d[1] - f[1] * d[0], f @ d))  # y points down: positive is to the right
    return "ahead" if abs(angle) <= 45 else "behind" if abs(angle) >= 135 else "right" if angle > 0 else "left"


def announcements(venue: Venue, plan: EvacuationPlan, ms: int) -> list[Announcement]:
    names = {o.id: o.name for o in [*venue.zones, *venue.exits]}
    by_zone: dict[str, Assignment] = {}
    for a in plan.assignments:
        if a.zoneId not in by_zone or a.share > by_zone[a.zoneId].share:
            by_zone[a.zoneId] = a
    out = []
    order = {z: i for i, z in enumerate(plan.releaseOrder)}
    for z, a in sorted(by_zone.items(), key=lambda kv: order.get(kv[0], 99)):
        if z not in order:
            continue
        way = direction(venue, z, a.exitId)
        texts = {}
        for lang, t in TEMPLATES.items():
            kind = "wait" if a.releaseAtSec >= 30 else "move"
            texts[lang] = t[kind].format(zone=names[z], exit=names[a.exitId], direction=t["directions"][way],
                                         minutes=max(1, round(a.releaseAtSec / 60)))
        out.append(Announcement(id=f"{plan.id}:{z}", planId=plan.id, simTimeMs=ms, zoneId=z, texts=texts,
                                reviewed={k: t["reviewed"] for k, t in TEMPLATES.items()}))
    return out


# ---------- stewards ----------
def staff_tasks(venue: Venue, state: CrowdState, risk: list[RiskEvent], guided: bool) -> list[StaffTask]:
    """Where stewards help most right now. Demo positions only: no real staff are tracked."""
    names = {o.id: o.name for o in [*venue.zones, *venue.exits]}
    mids = {e.id: tuple(round(float(c), 1) for c in np.mean(e.segmentM, axis=0)) for e in venue.exits}
    zones = {z.zoneId: z for z in state.zones}
    out = []
    for e in state.exits:
        if e.status in ("blocked", "unsafe"):
            out.append(StaffTask(id=f"turn:{e.exitId}", kind="redirect", positionM=mids[e.exitId],
                                 text=f"{names[e.exitId]} is {e.status}: turn people back early and point to open exits."))
        elif e.queueLength > 100:
            out.append(StaffTask(id=f"queue:{e.exitId}", kind="queue", positionM=mids[e.exitId],
                                 text=f"Manage the queue at {names[e.exitId]} ({e.queueLength} people)."))
    for r in risk:
        if r.level in ("red", "critical") and zones[r.zoneId].hotspotM:
            out.append(StaffTask(id=f"hot:{r.zoneId}", kind="hotspot", positionM=zones[r.zoneId].hotspotM,
                                 text=f"Ease crowding in {names[r.zoneId]} ({zones[r.zoneId].densityLocal:.1f}/m² at the hotspot)."))
    if guided:
        for z in venue.zones:
            if z.type == "assistance":
                c = np.mean(z.polygonM, axis=0)
                out.append(StaffTask(id=f"assist:{z.id}", kind="assistance", positionM=(float(c[0]), float(c[1])),
                                     text=f"Staff {z.name} for visitors who need help."))
    return out

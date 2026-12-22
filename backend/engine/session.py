"""One run: simulation + risk + forecast + planning + operator decisions + audit.

Headless and deterministic. The API worker, the sandbox and the comparison runner all drive this class.
"""
from __future__ import annotations

import time
from typing import Any

from . import ENGINE_VERSION
from .config import CONFIG
from .models import (Alert, AuditEntry, EvacuationPlan, RiskEvent, Run, Scenario, StaffTask, Thresholds, Venue,
                     ZoneForecast, check_shares)
from .plan.planner import (PlanContext, PlanTimeout, evaluate, finish_plan, graph_avoiding, hazard_distances, make_plan)
from .predict.forecast import Predictor
from .recommend.advice import (announcements, describe, inflow_advice, inflow_limits, minutes, shares_of, staff_tasks)
from .risk.levels import density_level, rank
from .risk.risk import RiskEngine
from .sim.simulation import DT, Simulation
from .venue.graph import build_graph

CFG = CONFIG["plan"]
DANGER = {"exit_blocked", "exit_restricted", "exit_open", "fire", "medical", "barrier_failure"}
OPERATOR_ACTIONS = {"report_incident", "update_incident", "clear_incident", "decide", "ack", "staff", "corridor", "propose"}
CAUSE_ORDER = ["EXIT_BLOCKED", "HAZARD_NEAR", "COUNTERFLOW", "EXIT_OVERLOADED", "DENSITY_HIGH", "DENSITY_RISING",
               "INFLOW_EXCEEDS_OUTFLOW", "QUEUE_GROWING", "SPEED_DROP", "DATA_STALE", "LOW_CONFIDENCE"]


class CommandError(Exception):
    def __init__(self, code: str, message: str, http: int = 422):
        super().__init__(message)
        self.code, self.message, self.http = code, message, http

    def __reduce__(self):
        return CommandError, (self.code, self.message, self.http)


class RunSession:
    def __init__(self, venue: Venue, scenario: Scenario, thresholds: Thresholds, run: Run,
                 auto_delay: float | None = None, phased: bool = False):
        self.venue, self.scenario, self.thresholds, self.run = venue, scenario, thresholds, run
        self.sim = Simulation(venue, scenario, run.seed)
        self.auto_delay, self.phased = auto_delay, phased
        graph = build_graph(venue, self.sim.grid)
        exits = {e.id for e in venue.exits}
        near: dict[str, set[str]] = {z: set() for z in self.sim.grid.zone_ids}
        for n, d in graph.nodes(data=True):
            if d["kind"] == "junction":
                sides = [z for z in graph[n] if z in near]
                for z in sides:
                    near[z] |= set(sides) - {z}
        exits_of = {z: sorted(n for n in graph[z] if n in exits) for z in near}
        self.risk_engine = RiskEngine(venue, thresholds, exits_of)
        self.predictor = Predictor(near, exits_of)
        self.names = {o.id: o.name for o in [*venue.zones, *venue.exits, *venue.entrances, *venue.obstacles]}
        self.plans: list[EvacuationPlan] = []
        self.alerts: dict[str, Alert] = {}
        self.announcements: list = []
        self.staff: dict[str, StaffTask] = {}
        self.risk: list[RiskEvent] = []
        self.forecasts: dict[str, ZoneForecast] = {}
        self.state = self.sim.get_state(run.id)
        self.red_at: dict[str, float] = {}
        self._out: list[tuple[str, Any]] = []
        self._audit: list[AuditEntry] = []
        self._audit_no = self._alert_no = 0
        self._last_plan_check = -1e9
        self._trigger: str | None = None
        self._danger_since: float | None = None
        self._clear_at_plan: dict[str, float] = {}
        self._last_reject: tuple[float, dict] | None = None
        self._inflow_quiet = -1e9
        self._last_eval: tuple[float, float] | None = None
        self._update_analytics()

    # ---------- plumbing ----------
    def emit(self, type_: str, payload):
        self._out.append((type_, payload))

    def drain(self) -> list[tuple[str, Any]]:
        out, self._out = self._out, []
        return out

    def drain_audit(self) -> list[AuditEntry]:
        out, self._audit = self._audit, []
        return out

    def audit(self, act, /, user="system", obj="", reason="", **snapshot):
        self._audit_no += 1
        self._audit.append(AuditEntry(
            id=f"{self.run.id}:{self._audit_no}", runId=self.run.id, simTimeMs=self.sim.ms, userId=user, action=act,
            objectId=obj, reason=reason, thresholdVersion=self.thresholds.version, engineVersion=ENGINE_VERSION,
            snapshot=snapshot))

    def facts(self) -> dict:
        """The data a decision was based on, for the audit log."""
        return dict(remaining=self.state.remaining, phase=self.sim.phase,
                    zones={z.zoneId: dict(count=z.count, density=z.densityLocal) for z in self.state.zones},
                    levels={r.zoneId: r.level for r in self.risk},
                    exits={e.exitId: dict(status=e.status, capacity=e.capacityPerMin, queue=e.queueLength)
                           for e in self.state.exits})

    def plan(self, status: str, kind="evacuation") -> EvacuationPlan | None:
        return next((p for p in reversed(self.plans) if p.status == status and p.kind == kind), None)

    # ---------- clock ----------
    def step(self) -> None:
        before = self.sim.egress_at
        for inc in self.sim.step():
            self._incident_started(inc, "scenario")
        if before is None and self.sim.egress_at is not None:
            self._trigger = self._trigger or "evacuation started"
        if self.sim.tick % 10 == 0:
            self._update_analytics()
            self._housekeeping()
            if self.run.strategy == "optimized":
                self._recommend()
                self._auto_approve()

    def run_for(self, seconds: float):
        for _ in range(round(seconds / DT)):
            if self.sim.finished():
                break
            self.step()

    def run_to_end(self):
        while not self.sim.finished():
            self.step()
        return self.finish()

    def finish(self):
        """Bring the last partial second up to date and close the active plan."""
        self._update_analytics()
        self._housekeeping()
        return self.metrics()

    def metrics(self):
        return self.sim.final_metrics()

    # ---------- analytics ----------
    def _hazard_polygons(self):
        return [i.polygonM for i in self.sim.incidents if i.active and i.type == "fire" and i.polygonM]

    def _update_analytics(self):
        self.state = self.sim.get_state(self.run.id)
        bands = self.risk_engine.bands(self.state)
        self.bands = bands
        self.hazard_m = hazard_distances(self.venue, self._hazard_polygons())
        self.forecasts = self.predictor.update(self.state, bands, self.sim.outside_queue())
        self.risk = self.risk_engine.update(self.state, bands, self.forecasts, self.hazard_m)
        for r in self.risk:
            if rank(r.level) >= 2:
                self.red_at.setdefault(r.zoneId, self.sim.t)

    def analytics(self) -> dict:
        """The 1 Hz dashboard payload."""
        m, active = self.sim.metrics, self.plan("active")
        rm = self.sim.rm & self.sim.inside
        return dict(
            state=self.state.model_dump(), risk=[r.model_dump() for r in self.risk], phase=self.sim.phase,
            metrics=dict(remaining=self.state.remaining, exited=self.state.exited, total=m.total,
                         outsideQueue=self.sim.outside_queue(), peakDensity=round(m.peakLocalDensity, 2),
                         personSecRed=m.personSecRed, reducedMobilityRemaining=int(rm.sum()),
                         clearanceSec=self._clearance(), egressStartSec=self.sim.egress_at,
                         redZones=sum(r.level in ("red", "critical") for r in self.risk)),
            release=self._countdown(active))

    def _countdown(self, plan):
        if not plan or plan.activatedMs is None:
            return {}
        gone = (self.sim.ms - plan.activatedMs) / 1000
        out: dict[str, float] = {}
        for a in plan.assignments:
            if a.releaseAtSec > 0:
                out[a.zoneId] = max(0, round(max(out.get(a.zoneId, 0), a.releaseAtSec - gone)))
        return out

    def _clearance(self) -> float | None:
        """Seconds to clear from now with the current plan (or none). Refreshed every 5 s."""
        if self.sim.phase != "egress" or not self.state.remaining:
            return None
        if self._last_eval is None or self.sim.t - self._last_eval[0] >= 5:
            active = self.plan("active")
            ctx = self._context(None)
            ev = evaluate(ctx, shares_of(active.assignments) if active else None) if ctx.open else None
            self._last_eval = (self.sim.t, ev.eta if ev and not ev.stranded else -1)
        eta = self._last_eval[1]
        return None if eta < 0 else round(max(0, eta - (self.sim.t - self._last_eval[0])), 0)

    # ---------- alerts ----------
    def _housekeeping(self):
        ms = self.sim.ms
        for r in self.risk:
            danger = rank(r.level) >= 2
            soon = r.timeToRedSec is not None and 0 < r.timeToRedSec <= 60 and \
                self.forecasts[r.zoneId].confidence >= 0.4
            if danger or soon or r.level == "unknown":
                self._raise_alert(r, predicted=soon and not danger)
            else:
                for a in self.alerts.values():
                    if a.zoneId == r.zoneId and a.status != "resolved" and not a.cause.startswith("INCIDENT"):
                        if rank(r.level) <= 1 and ms - a.lastMs >= 10_000:
                            a.status = "resolved"
                            self.emit("alert", a.model_dump())
        for a in self.alerts.values():
            if a.level == "critical" and a.status == "open" and not a.escalated and \
                    ms - a.openedMs >= CONFIG["alerts"]["escalateAfterSec"] * 1000:
                a.escalated = True
                self.audit("alert_escalated", obj=a.id, title=a.title)
                self.emit("alert", a.model_dump())
        self._check_corridor()
        for p in self.plans:
            if p.status == "proposed" and ms >= p.expiresMs:
                p.status = "expired"
                self.audit("plan_expired", obj=p.id)
                self.emit("plan_proposed", p.model_dump())
        if self.sim.tick % 50 == 0:
            self._update_staff()
        if self.sim.phase == "egress" and not self.state.remaining and (p := self.plan("active")):
            p.status = "completed"
            self.audit("plan_completed", obj=p.id)
            self.emit("plan_active", p.model_dump())

    def _raise_alert(self, r: RiskEvent, predicted: bool):
        code = next((c for c in CAUSE_ORDER if c in r.reasonCodes), "DENSITY_RISING")
        group = code if code in ("EXIT_BLOCKED", "HAZARD_NEAR", "DATA_STALE", "LOW_CONFIDENCE") else "CROWDING"
        name = self.names[r.zoneId]
        density = next(z.densityLocal for z in self.state.zones if z.zoneId == r.zoneId)
        by_score = r.level in ("red", "critical") and rank(density_level(density, self.bands[r.zoneId])) < rank(r.level)
        basis = f"risk score {r.score:.0f}" if by_score else f"{density:.1f}/m²"
        title = f"{name}: data is not reliable" if r.level == "unknown" else \
            f"{name} may turn red in {r.timeToRedSec:.0f} s" if predicted else f"{name} is {r.level} ({basis})"
        level = "yellow" if predicted or r.level == "unknown" else r.level
        self._upsert(f"{r.zoneId}:{group}", dict(
            zoneId=r.zoneId, zoneName=name, level=level, cause=code, title=title, reasons=r.reasons, predicted=predicted,
            timeToRedSec=r.timeToRedSec, confidence=min(r.confidence, self.forecasts[r.zoneId].confidence if predicted else 1)))

    def _upsert(self, key: str, data: dict):
        ms, a = self.sim.ms, self.alerts.get(key)
        if a is None or a.status == "resolved":
            self._alert_no += 1
            a = self.alerts[key] = Alert(id=f"a{self._alert_no}", runId=self.run.id, openedMs=ms, lastMs=ms,
                                         count=a.count + 1 if a else 1, **data)
            self.audit("alert_opened", obj=a.id, title=a.title, level=a.level, predicted=a.predicted)
            self.emit("alert", a.model_dump())
            return
        worse = rank(data["level"]) > rank(a.level) or (a.predicted and not data["predicted"])
        changed = worse or rank(data["level"]) != rank(a.level)
        for k, v in data.items():
            setattr(a, k, v)
        a.lastMs = ms
        if worse:  # a more serious state needs a new acknowledgement
            a.status, a.openedMs, a.escalated = "open", ms, False
        if changed or ms % 5000 == 0:
            self.emit("alert", a.model_dump())

    def _check_corridor(self):
        if not self.sim.reserved.any():
            return
        i = self.sim.inside
        cy, cx = self.sim.grid.cell_of(self.sim.x[i], self.sim.y[i])
        on = self.sim.reserved[cy, cx]
        limit = CONFIG["corridor"]["congestedDensity"]
        dense = int((on & (self.sim.rho[i] >= limit)).sum())
        if dense >= CONFIG["risk"]["hotspotMinPeople"]:
            self._upsert("INCIDENT:corridor", dict(level="red", cause="INCIDENT_CORRIDOR", predicted=False,
                         title=f"The responder route is congested: {dense} people above {limit:g}/m²"))
        elif (a := self.alerts.get("INCIDENT:corridor")) and a.status != "resolved":
            a.status = "resolved"
            self.emit("alert", a.model_dump())

    def _update_staff(self):
        fresh = {s.id: s for s in staff_tasks(self.venue, self.state, self.risk, self.sim.phase == "egress")}
        kept = {k: s for k, s in self.staff.items() if s.status in ("assigned", "arrived", "done") or k in fresh}
        for k, s in fresh.items():
            if k in kept:
                kept[k].text, kept[k].positionM = s.text, s.positionM
            else:
                kept[k] = s
        self.staff = kept

    # ---------- planning ----------
    def _context(self, deadline: float | None) -> PlanContext:
        sim = self.sim
        counts = {z.zoneId: z.count for z in self.state.zones}
        capacity = {e.exitId: e.capacityPerMin for e in self.state.exits}
        queued = {}
        for e in self.state.exits:
            if e.capacityPerMin > 0:  # nobody is turned back from an open exit they have nearly reached
                queued[e.exitId] = sum(e.arriving.values())
                for z, n in e.arriving.items():
                    counts[z] -= n
        hazard, reserved = sim.hazard, sim.reserved
        key = (hazard.tobytes(), reserved.tobytes(), tuple(c > 0 for c in capacity.values()), id(sim.grid),
               tuple(n > 0 for n in counts.values()))
        if getattr(self, "_graph_key", None) != key:
            self._graph, self._graph_key = graph_avoiding(sim.venue, sim.grid, hazard, reserved, counts, capacity), key
        graph, relaxed, notes = self._graph
        return PlanContext(
            venue=sim.venue, grid=sim.grid, graph=graph, counts=counts,
            density={z.zoneId: z.densityAvg for z in self.state.zones}, capacity=capacity, hazard_m=self.hazard_m,
            avoid=hazard | reserved if (hazard.any() or reserved.any()) else None,
            critical={z: b.critical for z, b in self.bands.items()}, levels={r.zoneId: r.level for r in self.risk},
            rm_share=self.scenario.reducedMobilityShare, surface=sim.surface, deadline=deadline, relaxed=relaxed,
            notes=list(notes), queued=queued,
            previous=shares_of(active.assignments) if (active := self.plan("active")) else {})

    def _recommend(self):
        if self.sim.phase == "event":
            self._recommend_inflow()
            if self._trigger == "fire reported":
                self.propose("fire reported", full=True)
            self._trigger = None
            return
        if not self.state.remaining:
            return
        t = self.sim.t
        trigger, danger = self._trigger, self._trigger not in (None, "evacuation started")
        self._trigger = None
        if trigger is None:
            for r in self.risk:
                if r.level in ("red", "critical") and self.red_at.get(r.zoneId) == t:
                    trigger = f"{self.names[r.zoneId]} entered red"
        if trigger is None:
            for e in self.state.exits:
                if e.capacityPerMin:
                    sec, old = e.queueLength / e.capacityPerMin * 60, self._clear_at_plan.get(e.exitId)
                    if old is not None and sec > old * (1 + CFG["exitClearanceRise"]) and sec > old + 30:
                        trigger = f"the queue at {self.names[e.exitId]} now needs {minutes(sec)} to clear"
        if trigger is None and t - self._last_plan_check >= CFG["periodicSec"]:
            trigger = "regular check"
        if trigger:
            self.propose(trigger, danger=danger)

    def propose(self, trigger: str, full=False, force=False, danger=False, phased: bool | None = None) -> EvacuationPlan | None:
        """Compute a plan and offer it if it is worth an operator's attention.

        danger: an exit or hazard just changed, so people need new guidance even if the time gain is small.
        """
        t = self.sim.t
        self._last_plan_check = t
        self._clear_at_plan = {e.exitId: e.queueLength / e.capacityPerMin * 60 for e in self.state.exits if e.capacityPerMin}
        incident = danger
        active = self.plan("active")
        ctx = self._context(time.perf_counter() + CFG["timeoutSec"])
        old = shares_of(active.assignments) if active else {}
        fallback = ""
        try:
            draft = make_plan(ctx, self.phased if phased is None else phased)
        except PlanTimeout:
            draft, fallback = self._fallback(ctx), "Planning took too long, so this is the approved fallback plan. "
        if draft is None or not draft.assignments:
            # shortcut: shown as an alert, not a plan. There is nothing to approve when no exit works.
            self._upsert("INCIDENT:noexit", dict(level="critical", cause="INCIDENT_NO_EXIT", predicted=False,
                         title="No safe exit is available. Contact the emergency services now."))
            return None
        if (a := self.alerts.get("INCIDENT:noexit")) and a.status != "resolved":
            a.status = "resolved"
            self.emit("alert", a.model_dump())
        current = evaluate(ctx, old or None)
        danger = danger or any(ctx.capacity.get(e, 0) <= 0 for p in old.values() for e in p)
        gain = (current.objective - draft.evaluation.objective) / max(current.objective, 1)
        pending = self.plan("proposed")
        saved = current.objective - draft.evaluation.objective
        if not (force or full or danger) and (gain < CFG["minImprovement"] or saved < CFG["minImprovementSec"]):
            return None
        if pending and not (force or incident) and not any(ctx.capacity.get(a.exitId, 0) <= 0 for a in pending.assignments):
            # Give the operator time to read: replace a plan under review only for a clear improvement.
            same = evaluate(ctx, shares_of(pending.assignments))
            if draft.evaluation.objective > same.objective * (1 - CFG["minImprovement"]):
                return pending
        if self._last_reject and not force and trigger == "regular check" and \
                t - self._last_reject[0] < CFG["rejectCooldownSec"]:
            return None
        full = full or self.sim.phase == "event"
        text = describe(ctx, draft, old, current, trigger, full)
        text["rationale"] = fallback + text["rationale"]
        return self._publish(EvacuationPlan(
            id=f"p{len(self.plans) + 1}", runId=self.run.id, version=len(self.plans) + 1, status="proposed",
            scope="full" if full else "routine", createdMs=self.sim.ms, expiresMs=self.sim.ms + CFG["expirySec"] * 1000,
            assignments=draft.assignments, etaSec=draft.evaluation.eta, etaRangeSec=draft.eta_range,
            noActionEtaSec=current.eta, exitLoads=draft.loads, releaseOrder=draft.release_order, valid=draft.valid,
            violations=draft.violations + (["Contact the emergency services: no fully valid plan exists."]
                                           if not draft.valid else []),
            limitations=draft.limitations, diffFrom=active.id if active else "unguided", trigger=trigger, **text))

    def _fallback(self, ctx):
        plan = self.venue.fallbackPlan
        shares = {}
        for z, parts in (shares_of(plan.assignments) if plan else {}).items():
            left = {e: s for e, s in parts.items() if ctx.capacity.get(e, 0) > 0}
            if left:
                shares[z] = {e: s / sum(left.values()) for e, s in left.items()}
        ctx.deadline = None
        return finish_plan(ctx, shares) if shares else None

    def _publish(self, plan: EvacuationPlan) -> EvacuationPlan:
        for p in self.plans:
            if p.status == "proposed" and p.kind == plan.kind:
                p.status = "expired"
                self.audit("plan_replaced", obj=p.id, reason=f"replaced by {plan.id}")
                self.emit("plan_proposed", p.model_dump())
        self.plans.append(plan)
        self.audit("plan_proposed", obj=plan.id, reason=plan.trigger, action=plan.action, etaSec=plan.etaSec,
                   noActionEtaSec=plan.noActionEtaSec, valid=plan.valid, confidence=plan.confidence, inputs=self.facts())
        self.emit("plan_proposed", plan.model_dump())
        return plan

    def _recommend_inflow(self):
        if not self.scenario.arrivals.count or self.sim.t < self._inflow_quiet or self.plan("proposed", "inflow"):
            return
        factors = {e.id: float(f) for e, f in zip(self.venue.entrances, self.sim.entr_factor)}
        red = {z: b.red for z, b in self.bands.items()}
        adv = inflow_advice(self.venue, self.state, self.risk, self.forecasts, red, self.sim.outside_queue(), factors)
        if adv is None:
            return
        fc = self.forecasts.get(adv["zone"]) if adv["zone"] else None
        conf = fc.confidence if fc else 0.7
        n = len(self.plans) + 1
        self._publish(EvacuationPlan(
            id=f"p{n}", runId=self.run.id, kind="inflow", version=n, status="proposed", createdMs=self.sim.ms,
            expiresMs=self.sim.ms + CFG["expirySec"] * 1000, inflow=inflow_limits(self.venue, adv["factor"]),
            action=adv["action"], rationale=adv["why"], riskOfInaction=adv["risk"], trigger="inflow check",
            expectedEffect=f"Entry is limited to {adv['max']:.0f} people/min.", urgency="high" if adv["zone"] else "low",
            confidence=conf, confidenceLabel="high" if conf >= .7 else "medium" if conf >= .4 else "low",
            limitations=["People already inside keep moving towards their destination."]))

    def _auto_approve(self):
        if self.auto_delay is None:
            return
        for p in list(self.plans):
            if p.status == "proposed" and p.valid and not self._closed_exits(p) and self.sim.ms - p.createdMs >= self.auto_delay * 1000:
                self.decide(p.id, p.version, "approve", "auto-approval", "supervisor", "Automatic approval (demo mode)")

    # ---------- commands ----------
    def _incident_started(self, inc, user):
        name = self.names.get(inc.targetId, "")
        title = {"exit_blocked": f"{name} is blocked", "exit_restricted": f"{name} is partly blocked",
                 "exit_open": f"{name} is open again", "fire": "Fire or smoke reported", "medical": "Medical emergency",
                 "stage_surge": "Crowd surge towards the stage", "barrier_failure": f"Barrier failure {name}".strip(),
                 "severe_weather": "Severe weather", "egress_start": "Evacuation started"}[inc.type]
        self.audit("incident_reported", user, inc.id, type=inc.type, target=inc.targetId, params=inc.params)
        self.emit("incident", inc.model_dump())
        if inc.type not in ("exit_open", "egress_start"):
            self._upsert(f"INCIDENT:{inc.id}", dict(level="red", cause=f"INCIDENT_{inc.type.upper()}", title=title,
                                                    predicted=False))
        if inc.type in DANGER:
            self._trigger = {"fire": "fire reported"}.get(inc.type, title)
            self._danger_since = self.sim.t if self.sim.egress_at is not None else None
        elif inc.type == "egress_start":
            self._trigger = "evacuation started"
        self._last_eval = None

    def command(self, name: str, user: str, role: str, args: dict) -> Any:
        """Operator entry point. Role checks are repeated here so no caller can skip them."""
        if name not in OPERATOR_ACTIONS:
            raise CommandError("UNKNOWN_COMMAND", f"Unknown command '{name}'.", 404)
        if role not in ("operator", "supervisor"):
            raise CommandError("FORBIDDEN", "This action needs an operator or a supervisor.", 403)
        if name == "decide":
            return self.decide(args["planId"], args["version"], args["decision"], user, role, args.get("reason", ""),
                               args.get("assignments")).model_dump()
        try:
            return getattr(self, f"_cmd_{name}")(user, role, **args)
        except KeyError as e:
            raise CommandError("NOT_FOUND", f"{e.args[0]} was not found.", 404) from e
        except (ValueError, TypeError) as e:
            raise CommandError("INVALID_INPUT", str(e)) from e

    def _cmd_report_incident(self, user, role, type, targetId="", params=None):
        if type == "egress_start" and role != "supervisor":
            raise CommandError("SUPERVISOR_REQUIRED", "Starting a full evacuation needs a supervisor.", 403)
        inc = self.sim.add_incident(type, targetId, params)
        self._incident_started(inc, user)
        self._update_analytics()
        if self.run.strategy == "optimized":
            self._recommend()
        return inc.model_dump()

    def _cmd_update_incident(self, user, role, incidentId, params):
        inc = self.sim.update_incident(incidentId, params)
        return self._incident_changed(inc, user, "incident_updated")

    def _cmd_clear_incident(self, user, role, incidentId):
        inc = self.sim.clear_incident(incidentId)
        a = self.alerts.get(f"INCIDENT:{incidentId}")
        if a:
            a.status = "resolved"
            self.emit("alert", a.model_dump())
        return self._incident_changed(inc, user, "incident_cleared")

    def _incident_changed(self, inc, user, action):
        self.audit(action, user, inc.id, type=inc.type, params=inc.params)
        self.emit("incident", inc.model_dump())
        if inc.type in DANGER:
            self._trigger = action.replace("_", " ")
        self._last_eval = None
        return inc.model_dump()

    def _cmd_ack(self, user, role, alertId):
        a = next((a for a in self.alerts.values() if a.id == alertId), None)
        if a is None:
            raise KeyError("The alert")
        if a.status == "open":
            a.status = "acknowledged"
            self.audit("alert_acknowledged", user, a.id, title=a.title)
            self.emit("alert", a.model_dump())
        return a.model_dump()

    def _cmd_staff(self, user, role, taskId, status, steward=""):
        s = self.staff[taskId] if taskId in self.staff else None
        if s is None:
            raise KeyError("The steward task")
        s = StaffTask(**{**s.model_dump(), "status": status, "steward": steward or s.steward})
        self.staff[taskId] = s
        self.audit("staff_updated", user, taskId, status=status, steward=s.steward)
        return s.model_dump()

    def _cmd_corridor(self, user, role, pointsM):
        pts = [(float(x), float(y)) for x, y in pointsM]
        if len(pts) == 1 or len(pts) > 50:
            raise ValueError("a corridor needs 2 to 50 points, or none to remove it")
        self.sim.responder_corridor = pts or None
        self.sim._update_hazard()
        self.audit("corridor_set" if pts else "corridor_removed", user, points=pts)
        self._trigger = "responder route changed"
        return dict(pointsM=pts)

    def _cmd_propose(self, user, role, phased=False):
        """The operator asks for a plan now, for example a phased one or before starting an evacuation."""
        p = self.propose("operator request", force=True, phased=phased)
        if p is None:
            raise CommandError("NO_PLAN", "No safe exit is available. Contact the emergency services.", 409)
        return p.model_dump()

    def decide(self, plan_id, version, decision, user, role, reason="", assignments=None) -> EvacuationPlan:
        p = next((p for p in self.plans if p.id == plan_id), None)
        if p is None:
            raise CommandError("NOT_FOUND", "The plan was not found.", 404)
        if p.status != "proposed" or p.version != version:
            raise CommandError("PLAN_OUTDATED", f"This plan is {p.status}. Review the current proposal.", 409)
        if p.scope == "full" and decision != "reject" and role != "supervisor":
            raise CommandError("SUPERVISOR_REQUIRED", "A full evacuation needs supervisor approval.", 403)
        if decision == "reject":
            if not reason.strip():
                raise CommandError("REASON_REQUIRED", "Give a short reason for rejecting the plan.")
            p.status, p.decidedBy, p.decisionReason = "rejected", user, reason.strip()
            self._last_reject = (self.sim.t, {})
            if p.kind == "inflow":
                self._inflow_quiet = self.sim.t + CFG["rejectCooldownSec"]
            self.audit("plan_rejected", user, p.id, p.decisionReason, inputs=self.facts())
            self.emit("plan_proposed", p.model_dump())
            return p
        if decision not in ("approve", "modify"):
            raise CommandError("INVALID_INPUT", "The decision must be approve, modify or reject.")
        if decision == "modify":
            self._modify(p, assignments, reason)
        stale = self._closed_exits(p)
        if stale:
            raise CommandError("PLAN_OUTDATED", f"{self.names[stale[0]]} has closed since this plan was made.", 409)
        p.decidedBy, p.decisionReason = user, reason
        p.status = "approved" if decision == "approve" else "modified"
        self.audit(f"plan_{p.status}", user, p.id, reason, action=p.action, version=p.version, inputs=self.facts(),
                   assignments=[a.model_dump(exclude={"pathM"}) for a in p.assignments])
        self._activate(p)
        return p

    def _closed_exits(self, p: EvacuationPlan) -> list[str]:
        closed = self.sim.exit_closed()
        return [a.exitId for a in p.assignments if closed[self.sim.exit_index[a.exitId]]]

    def _modify(self, p: EvacuationPlan, assignments, reason):
        if p.kind != "evacuation" or not assignments:
            raise CommandError("INVALID_INPUT", "Give the changed zone shares.")
        if not reason.strip():
            raise CommandError("REASON_REQUIRED", "Give a short reason for changing the plan.")
        shares: dict[str, dict[str, float]] = {}
        for a in assignments:
            if a["zoneId"] not in self.sim.grid.zone_ids or a["exitId"] not in self.sim.exit_index:
                raise CommandError("INVALID_INPUT", "Unknown zone or exit.")
            if not 0 <= float(a["share"]) <= 1:
                raise CommandError("INVALID_INPUT", "Shares must be between 0 and 1.")
            if a["share"]:
                shares.setdefault(a["zoneId"], {})[a["exitId"]] = float(a["share"])
        ctx = self._context(None)
        for e in {e for s in shares.values() for e in s}:
            if ctx.capacity.get(e, 0) <= 0:
                raise CommandError("EXIT_UNAVAILABLE", f"{self.names[e]} is closed or unsafe.")
        draft = finish_plan(ctx, shares)
        try:
            check_shares(draft.assignments)
        except ValueError as e:
            raise CommandError("INVALID_INPUT", str(e)) from e
        old = shares_of(active.assignments) if (active := self.plan("active")) else {}
        text = describe(ctx, draft, old, evaluate(ctx, old or None), "operator changes", p.scope == "full")
        for k, v in dict(text, assignments=draft.assignments, etaSec=draft.evaluation.eta, etaRangeSec=draft.eta_range,
                         exitLoads=draft.loads, releaseOrder=draft.release_order, valid=draft.valid,
                         violations=draft.violations, limitations=draft.limitations).items():
            setattr(p, k, v)

    def _activate(self, p: EvacuationPlan):
        for q in self.plans:
            if q.status == "active" and q.kind == p.kind:
                q.status = "completed"
                self.emit("plan_active", q.model_dump())
        p.status, p.activatedMs = "active", self.sim.ms
        if p.kind == "inflow":
            by_id = {i.entranceId: i.factor for i in p.inflow}
            for i, e in enumerate(self.venue.entrances):
                self.sim.entr_factor[i] = by_id.get(e.id, 1.0)
        else:
            if self.sim.phase == "event":
                self.sim.start_egress()
                self.audit("egress_started", p.decidedBy, p.id)
            self.sim.apply_plan(p.assignments)
            if self._danger_since is not None and self.sim.metrics.replanDelaySec is None:
                self.sim.metrics.replanDelaySec = round(self.sim.t - self._danger_since, 1)
            self.announcements = announcements(self.venue, p, self.sim.ms)
            for a in self.announcements:
                a.status = "logged"
            # MVP: messages are logged for review and never sent anywhere.
            self.audit("announcements_logged", p.decidedBy, p.id, texts=[a.texts for a in self.announcements])
        self._last_eval = None
        self.audit("plan_activated", p.decidedBy, p.id)
        self.emit("plan_active", p.model_dump())

    # ---------- views ----------
    def snapshot(self) -> dict:
        return dict(
            run=self.run.model_dump(), analytics=self.analytics(), forecasts=[f.model_dump() for f in self.forecasts.values()],
            alerts=[a.model_dump() for a in self.alerts.values()], incidents=[i.model_dump() for i in self.sim.incidents],
            plans=[p.model_dump() for p in self.plans[-20:]], announcements=[a.model_dump() for a in self.announcements],
            staff=[s.model_dump() for s in self.staff.values()], corridorM=self.sim.responder_corridor or [],
            obstacles=[o.model_dump() for o in self.sim.venue.obstacles])

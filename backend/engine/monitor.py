"""Everything that works for any source of crowd data: risk, forecasts, alerts and the audit trail."""
from __future__ import annotations

from typing import Any, Protocol

import numpy as np

from . import ENGINE_VERSION
from .config import CONFIG
from .models import Alert, AuditEntry, CrowdState, RiskEvent, Run, Thresholds, Venue, ZoneForecast
from .predict.forecast import Predictor
from .risk.levels import LEVEL_NAMES, density_level, rank
from .risk.risk import RiskEngine

CAUSE_ORDER = ["EXIT_BLOCKED", "HAZARD_NEAR", "COUNTERFLOW", "EXIT_OVERLOADED", "DENSITY_HIGH", "DENSITY_RISING",
               "INFLOW_EXCEEDS_OUTFLOW", "QUEUE_GROWING", "SPEED_DROP", "DATA_STALE", "LOW_CONFIDENCE"]
KEPT_ALERTS = 200


class CommandError(Exception):
    def __init__(self, code: str, message: str, http: int = 422):
        super().__init__(message)
        self.code, self.message, self.http = code, message, http

    def __reduce__(self):
        return CommandError, (self.code, self.message, self.http)


class Source(Protocol):
    """Where the numbers come from: the simulation, counts, or later a sensor adapter.

    A source reports totals per zone. It never carries identities or pictures.
    """
    tick: int       # tenths of a second since the start
    ms: int
    realtime: bool  # True: the clock is the wall clock, so it cannot be paused or sped up

    def step(self) -> list: ...
    def get_state(self, run_id: str = "") -> CrowdState: ...
    def frame(self) -> tuple[np.ndarray, np.ndarray]: ...
    def outside_queue(self) -> int: ...
    def finished(self) -> bool: ...


class Monitor:
    actions = {"ack"}

    def __init__(self, venue: Venue, thresholds: Thresholds, run: Run, source: Source, risk: RiskEngine, predictor: Predictor):
        self.venue, self.thresholds, self.run, self.source = venue, thresholds, run, source
        self.risk_engine, self.predictor = risk, predictor
        self.names = {o.id: o.name for o in [*venue.zones, *venue.exits, *venue.entrances, *venue.obstacles]}
        self.alerts: dict[str, Alert] = {}
        self.past_alerts: list[Alert] = []
        self.risk: list[RiskEvent] = []
        self.forecasts: dict[str, ZoneForecast] = {}
        self.state = source.get_state(run.id)
        self.hazard_m: dict[str, float] = {}
        self._out: list[tuple[str, Any]] = []
        self._audit: list[AuditEntry] = []
        self._audit_no = self._alert_no = 0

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
            id=f"{self.run.id}:{self._audit_no}", runId=self.run.id, simTimeMs=self.source.ms, userId=user, action=act,
            objectId=obj, reason=reason, thresholdVersion=self.thresholds.version, engineVersion=ENGINE_VERSION,
            snapshot=snapshot))

    # ---------- analytics ----------
    incidents: list = []  # only the simulation has these three
    announcements: list = []
    staff: dict = {}

    def _update_analytics(self):
        self.state = self.source.get_state(self.run.id)
        self.bands = self.risk_engine.bands(self.state)
        self.forecasts = self.predictor.update(self.state, self.bands, self.source.outside_queue())
        self.risk = self.risk_engine.update(self.state, self.bands, self.forecasts, self.hazard_m)
        for r in self.risk:
            if r.level == "unknown":  # no forecast from data that cannot be trusted
                self.forecasts.pop(r.zoneId, None)

    def analytics(self) -> dict:
        return dict(state=self.state.model_dump(), risk=[r.model_dump() for r in self.risk],
                    bands={z: b.model_dump() for z, b in self.bands.items()}, 
                    scale=dict(moving=self.thresholds.moving.model_dump(), standing=self.thresholds.standing.model_dump()))

    def snapshot(self) -> dict:
        return dict(
            run=self.run.model_dump(), analytics=self.analytics(), forecasts=[f.model_dump() for f in self.forecasts.values()],
            alerts=[a.model_dump() for a in [*self.past_alerts, *self.alerts.values()]],
            incidents=[i.model_dump() for i in self.incidents], plans=[], announcements=[], staff=[], corridorM=[], obstacles=None)

    # ---------- alerts ----------
    def _update_alerts(self):
        ms = self.source.ms
        for r in self.risk:
            if r.level != "unknown":
                for a in self.alerts.values():
                    if a.zoneId == r.zoneId and a.cause in ("DATA_STALE", "LOW_CONFIDENCE") and a.status != "resolved":
                        self._resolve(a)
            danger = rank(r.level) >= 2
            soon = r.timeToRedSec is not None and 0 < r.timeToRedSec <= 60 and \
                self.forecasts[r.zoneId].confidence >= 0.4
            if danger or soon or r.level == "unknown":
                self._raise_alert(r, predicted=soon and not danger)
            else:
                for a in self.alerts.values():
                    if a.zoneId == r.zoneId and a.status != "resolved" and not a.cause.startswith("INCIDENT"):
                        if rank(r.level) <= 1 and ms - a.lastMs >= 10_000:
                            self._resolve(a)
        for a in self.alerts.values():
            if a.level == "critical" and a.status == "open" and not a.escalated and \
                    ms - a.openedMs >= CONFIG["alerts"]["escalateAfterSec"] * 1000:
                a.escalated = True
                self.audit("alert_escalated", obj=a.id, title=a.title)
                self.emit("alert", a.model_dump())

    def _resolve(self, a: Alert):
        a.status, a.resolvedMs = "resolved", self.source.ms
        self.emit("alert", a.model_dump())

    def _raise_alert(self, r: RiskEvent, predicted: bool):
        code = next((c for c in CAUSE_ORDER if c in r.reasonCodes), "DENSITY_RISING")
        group = code if code in ("EXIT_BLOCKED", "HAZARD_NEAR", "DATA_STALE", "LOW_CONFIDENCE") else "CROWDING"
        name = self.names[r.zoneId]
        density = next(z.densityLocal for z in self.state.zones if z.zoneId == r.zoneId)
        by_score = r.level in ("red", "critical") and rank(density_level(density, self.bands[r.zoneId])) < rank(r.level)
        basis = f"risk score {r.score:.0f}" if by_score else f"{density:.1f}/m²"
        title = f"{name}: data is not reliable" if r.level == "unknown" else \
            f"{name}: high risk expected in {r.timeToRedSec:.0f} s" if predicted else f"{name}: {LEVEL_NAMES[r.level]} ({basis})"
        level = "yellow" if predicted else r.level
        self._upsert(f"{r.zoneId}:{group}", dict(
            zoneId=r.zoneId, zoneName=name, level=level, cause=code, title=title, reasons=r.reasons, predicted=predicted,
            timeToRedSec=r.timeToRedSec, confidence=min(r.confidence, self.forecasts[r.zoneId].confidence if predicted else 1)))

    def _upsert(self, key: str, data: dict):
        ms, a = self.source.ms, self.alerts.get(key)
        if a is None or a.status == "resolved":
            if a:
                self.past_alerts = [*self.past_alerts, a][-KEPT_ALERTS:]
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
            a.status, a.openedMs, a.escalated, a.acknowledgedBy = "open", ms, False, ""
        if changed or ms % 5000 == 0:
            self.emit("alert", a.model_dump())

    # ---------- commands ----------
    def command(self, name: str, user: str, role: str, args: dict) -> Any:
        if name not in self.actions:
            raise CommandError("UNKNOWN_COMMAND", f"Unknown command '{name}'.", 404)
        if role not in ("operator", "supervisor"):
            raise CommandError("FORBIDDEN", "This action needs an operator or a supervisor.", 403)
        try:
            return getattr(self, f"_cmd_{name}")(user, role, **args)
        except KeyError as e:
            raise CommandError("NOT_FOUND", f"{e.args[0]} was not found.", 404) from e
        except (ValueError, TypeError) as e:
            raise CommandError("INVALID_INPUT", str(e)) from e

    def _cmd_ack(self, user, role, alertId):
        a = next((a for a in self.alerts.values() if a.id == alertId), None)
        if a is None:
            raise KeyError("The alert")
        if a.status == "open":
            a.status, a.acknowledgedBy = "acknowledged", user
            self.audit("alert_acknowledged", user, a.id, title=a.title)
            self.emit("alert", a.model_dump())
        return a.model_dump()

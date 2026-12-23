"""What an operator can do in a simulated run, apart from deciding on plans."""
from __future__ import annotations

from typing import Any

from .models import StaffTask
from .monitor import CommandError, Monitor

DANGER = {"exit_blocked", "exit_restricted", "exit_open", "fire", "medical", "barrier_failure"}
OPERATOR_ACTIONS = {"report_incident", "update_incident", "clear_incident", "decide", "ack", "staff", "corridor", "propose"}


class OperatorCommands(Monitor):
    actions = OPERATOR_ACTIONS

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
        if name == "decide" and role in ("operator", "supervisor"):
            return self.decide(args["planId"], args["version"], args["decision"], user, role, args.get("reason", ""),
                               args.get("assignments")).model_dump()
        return super().command(name, user, role, args)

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
            self._resolve(a)
        return self._incident_changed(inc, user, "incident_cleared")

    def _incident_changed(self, inc, user, action):
        self.audit(action, user, inc.id, type=inc.type, params=inc.params)
        self.emit("incident", inc.model_dump())
        if inc.type in DANGER:
            self._trigger = action.replace("_", " ")
        self._last_eval = None
        return inc.model_dump()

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

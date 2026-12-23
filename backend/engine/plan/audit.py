"""Pre-event safety audit: exit capacity, clearance times and what happens when each exit is lost."""
from __future__ import annotations

import networkx as nx

from ..config import CONFIG
from ..models import Venue
from ..venue.graph import build_graph, step_free_part
from ..venue.grid import build_grid
from .planner import PlanContext, PlanDraft, evaluate, make_plan, walk_paths

CFG = CONFIG["audit"]


def minutes(sec: float | None) -> str:
    return "never" if sec is None else f"{sec / 60:.1f} min"


class _Audit:
    def __init__(self, venue: Venue, people: int | None, target: float | None):
        self.venue, self.target = venue, target or CFG["targetClearanceSec"]
        self.grid = build_grid(venue)
        self.graph = build_graph(venue, self.grid)
        self.caps = {e.id: (e.capacityPerMin if e.status in ("open", "restricted") else 0.0) for e in venue.exits}
        full = {z.id: z.capacity or int(z.areaM2) for z in venue.zones if z.id in self.grid.zone_ids}
        self.people = people or sum(full.values())
        scale = self.people / max(sum(full.values()), 1)
        self.counts = {z: round(n * scale) for z, n in full.items()}
        self.names = {o.id: o.name for o in [*venue.zones, *venue.exits]}
        self.findings: list[dict] = []

    def add(self, result, title, detail, fix="", ids=()):
        self.findings.append(dict(result=result, title=title, detail=detail, fix=fix, objectIds=list(ids)))

    def grade(self, sec: float | None) -> str:
        if sec is None or sec > self.target:
            return "fail"
        return "warning" if sec > self.target * CFG["warnMargin"] else "pass"

    def context(self, caps: dict[str, float]) -> PlanContext:
        return PlanContext(self.venue, self.grid, self.graph, self.counts, {}, caps, compliance=1.0)

    def clearance(self, caps: dict[str, float]) -> tuple[float | None, PlanDraft | None]:
        """Seconds to clear with guidance, or None if someone cannot leave."""
        draft = make_plan(self.context(caps))
        if draft is None or any("no safe route" in v for v in draft.violations):
            return None, draft
        return draft.evaluation.eta, draft

    def check_capacity(self, ideal: float | None):
        total, target, margin = sum(self.caps.values()), self.target, CFG["warnMargin"]
        result, fix = self.grade(ideal), ""
        if result != "pass":
            need = self.people / (target / 60)
            fix = f"Add about {max(0, need / margin - total) / 60:.1f} m of clear exit width, " \
                  f"or admit at most {int(total * target / 60 * margin)} people."
        self.add(result, "Exit capacity",
                 f"{total:.0f} people/min for {self.people} people: {minutes(ideal)} at best, target {minutes(target)}.", fix)

    def check_clearance(self, guided: float | None, unguided: float | None):
        result = self.grade(guided)
        self.add(result, "Guided clearance", f"About {minutes(guided)} with guidance and {minutes(unguided)} without.",
                 "" if result == "pass" else "Reduce the crowd or widen the exits that finish last.")

    def _place(self, node: str) -> str:
        if node in self.names:
            return self.names[node]
        return "opening between " + " and ".join(self.names[p] for p in node.split(":")[1:3]) if node.startswith("j:") else node

    def check_routes(self, draft: PlanDraft | None) -> list[dict]:
        """The narrowest point on the way to each exit, and a warning where it is narrower than the exit."""
        routes = []
        for a in draft.assignments if draft else []:
            path = walk_paths(self.context(self.caps), a.exitId).get(a.zoneId, [])
            points = [(self.graph.nodes[n]["widthM"], n) for n in path if self.graph.nodes[n]["kind"] != "zone"]
            if points:
                w, n = min(points)
                routes.append(dict(zoneId=a.zoneId, exitId=a.exitId, share=a.share, narrowestM=round(w, 1), at=self._place(n)))
        widths = {e.id: e.widthM for e in self.venue.exits}
        for r in routes:
            if r["narrowestM"] < widths[r["exitId"]]:
                self.add("warning", "Bottleneck before an exit",
                         f"{r['at']} is {r['narrowestM']} m wide; {self.names[r['exitId']]} is {widths[r['exitId']]:g} m.",
                         "Widen the opening or move the barrier.", [r["zoneId"], r["exitId"]])
        return routes

    def check_removal(self, base: float | None) -> list[dict]:
        """Clearance without each exit in turn, the worst loss first."""
        out = []
        for e in self.venue.exits:
            if self.caps[e.id] <= 0:
                continue
            sec, _ = self.clearance({**self.caps, e.id: 0.0})
            out.append(dict(exitId=e.id, name=e.name, clearanceSec=sec, result=self.grade(sec),
                            extraSec=None if sec is None or base is None else round(sec - base, 1)))
        out.sort(key=lambda r: -(float("inf") if r["extraSec"] is None else r["extraSec"]))
        for i, r in enumerate(out):
            detail = "Some people could not leave at all."
            if r["clearanceSec"] is not None:
                detail = f"Clearance becomes {minutes(r['clearanceSec'])}"
                detail += "." if r["extraSec"] is None else f", {r['extraSec']:.0f} s longer."
            self.add(r["result"], f"Without {r['name']}", detail + (" This is the most critical exit." if i == 0 else ""),
                     "" if r["result"] == "pass" else "Keep this exit staffed and clear, and prepare a reserve exit.", [r["exitId"]])
        return out

    def check_assistance(self):
        free = step_free_part(self.graph)
        ok = [e.id for e in self.venue.exits if e.stepFree and self.caps[e.id] > 0 and e.id in free]
        for z in self.counts:
            if z not in free or not any(nx.has_path(free, z, x) for x in ok):
                self.add("fail", "No step-free route", f"{self.names[z]} has no step-free route to an open exit.",
                         "Add a ramp, or plan assisted evacuation from this zone.", [z])
        if not any(z.type == "assistance" for z in self.venue.zones):
            self.add("warning", "No assistance point", "Visitors who need help have no marked place to wait.", "Mark an assistance point.")
        if self.venue.fallbackPlan is None:
            self.add("warning", "No approved fallback plan", "A static plan is used if live planning fails.",
                     "A supervisor should review and approve one.")


def safety_audit(venue: Venue, people: int | None = None, target: float | None = None) -> dict:
    """Exit capacity check plus a test that removes each exit in turn. Uses the planner's queue model."""
    a = _Audit(venue, people, target)
    total = sum(a.caps.values())
    ideal = a.people / total * 60 if total else None
    guided, draft = a.clearance(a.caps)
    unguided = evaluate(a.context(a.caps), None).eta if total else None
    a.check_capacity(ideal)
    a.check_clearance(guided, unguided)
    routes = a.check_routes(draft)
    removal = a.check_removal(guided)
    a.check_assistance()
    results = {f["result"] for f in a.findings}
    return dict(result=next(r for r in ("fail", "warning", "pass") if r in results), people=a.people, targetSec=a.target,
                capacityPerMin=total, idealClearanceSec=ideal, guidedClearanceSec=guided, unguidedClearanceSec=unguided,
                exitRemoval=removal, routes=routes, findings=a.findings)

"""Venues, their blueprints, checks before an event and the entry planner."""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi import APIRouter, Request, Response, UploadFile
from sqlalchemy import delete, select

from app.api.access import Operator, Supervisor, Viewer, limit
from app.api.lookup import current_thresholds, find_scenario, find_venue, valid_venue
from app.blueprints import MAX_BYTES, TYPES, check_blueprint
from app.db.store import ScenarioRow, VenueRow
from app.schemas import requests as rq
from engine.models import EntryPlan, ValidationResult, Venue, utcnow
from engine.monitor import CommandError
from engine.plan.audit import safety_audit
from engine.plan.entry import busiest_window, plan_entry, simulate_entry
from engine.plan.planner import make_fallback
from engine.risk.levels import rank
from engine.venue.graph import build_graph
from engine.venue.grid import build_grid
from engine.venue.validate import refresh_derived, validate

router = APIRouter()


def _save_venue(store, v: Venue) -> Venue:
    refresh_derived(v)
    with store.tx() as s:
        s.merge(VenueRow(id=v.id, name=v.name, updated_at=v.updatedAt, doc=v.model_dump()))
    return v


def _sane_polygons(v: Venue):
    for z in [*v.zones, *v.obstacles]:
        for x, y in z.polygonM:
            if not (-1000 <= x <= 2000 and -1000 <= y <= 2000):
                raise CommandError("INVALID_INPUT", f"{z.name or z.id} has a point far outside the venue.")


@router.get("/venues")
def list_venues(request: Request, user=Viewer):
    with request.app.state.store.tx() as s:
        return [dict(id=r.id, name=r.name, updatedAt=r.updated_at) for r in s.scalars(select(VenueRow).order_by(VenueRow.name))]


@router.post("/venues", status_code=201)
def create_venue(v: Venue, request: Request, user=Operator) -> Venue:
    _sane_polygons(v)
    v.id, v.createdAt = f"v-{uuid.uuid4().hex[:10]}", utcnow()
    v.updatedAt = v.createdAt
    v.fallbackPlan, v.fallbackPlanId = None, ""  # approval is per venue and never imported
    v.blueprintUrl = ""
    return _save_venue(request.app.state.store, v)


@router.get("/venues/{vid}")
def get_venue(vid: str, request: Request, user=Viewer) -> Venue:
    return find_venue(request.app.state.store, vid)


@router.put("/venues/{vid}")
def put_venue(vid: str, v: Venue, request: Request, user=Operator) -> Venue:
    _sane_polygons(v)
    old = find_venue(request.app.state.store, vid)
    if v.updatedAt != old.updatedAt:
        raise CommandError("EDIT_CONFLICT", "Someone else saved this venue. Reload before saving again.", 409)
    v.id, v.createdAt, v.updatedAt, v.blueprintUrl = vid, old.createdAt, utcnow(), old.blueprintUrl
    # Moving walls, zones or exits invalidates the supervisor's approval of the fallback plan.
    same = all([getattr(v, k) == getattr(old, k) for k in ("exits", "obstacles")]) and \
        [(z.id, z.polygonM, z.type) for z in v.zones] == [(z.id, z.polygonM, z.type) for z in old.zones]
    v.fallbackPlan = old.fallbackPlan if same else None
    v.fallbackPlanId = v.fallbackPlan.id if v.fallbackPlan else ""
    return _save_venue(request.app.state.store, v)


@router.delete("/venues/{vid}")
def delete_venue(vid: str, request: Request, user=Supervisor):
    find_venue(request.app.state.store, vid)
    with request.app.state.store.tx() as s:
        if s.scalar(select(ScenarioRow.id).where(ScenarioRow.venue_id == vid).limit(1)):
            raise CommandError("IN_USE", "Delete this venue's scenarios first.", 409)
        s.execute(delete(VenueRow).where(VenueRow.id == vid))
    return dict(ok=True)


@router.post("/venues/{vid}/validate")
def validate_venue(vid: str, request: Request, scenarioId: str | None = None, user=Viewer) -> ValidationResult:
    store = request.app.state.store
    return validate(find_venue(store, vid), find_scenario(store, scenarioId) if scenarioId else None)


@router.post("/venues/{vid}/graph")
def venue_graph(vid: str, request: Request, user=Viewer):
    v = valid_venue(request.app.state.store, vid)
    g = build_grid(v)
    graph = build_graph(v, g)
    return dict(cellM=0.5, columns=g.nx, rows=g.ny, walkableM2=float(g.walk.sum() * 0.25),
                nodes=[dict(id=n, **d) for n, d in graph.nodes(data=True)],
                edges=[dict(a=a, b=b, **d) for a, b, d in graph.edges(data=True)])


@router.post("/venues/{vid}/audit")
def audit_venue(vid: str, body: rq.AuditRequest, request: Request, user=Viewer):
    return safety_audit(valid_venue(request.app.state.store, vid), body.people, body.targetSec)


@router.post("/venues/{vid}/entry-plan")
def entry_plan(vid: str, body: EntryPlan, request: Request, user=Viewer):
    return plan_entry(valid_venue(request.app.state.store, vid), body)


@router.post("/venues/{vid}/entry-plan/simulate")
async def simulate_entry_plan(vid: str, body: EntryPlan, request: Request, user=Operator):
    """Plays the fullest minutes three times with different random people. Keeps the worst result for each zone."""
    st = request.app.state
    limit(("entry", user.name), 6, 60)
    v = await asyncio.to_thread(valid_venue, st.store, vid)
    v, sc, start = busiest_window(v, body)
    loop, th = asyncio.get_running_loop(), current_thresholds(st.store)
    runs = await asyncio.gather(*(loop.run_in_executor(st.runs.compare_pool, simulate_entry, v, sc, th, seed) for seed in (1, 2, 3)))
    names = {z.id: z.name for z in v.zones}
    zones = [dict(max((r[z] for r in runs), key=lambda w: (rank(w["level"]), w["density"])), zoneId=z, name=names[z],
                  density=max(r[z]["density"] for r in runs)) for z in runs[0]]
    return dict(simulated=True, fromMin=round(start, 1), toMin=round(start + sc.arrivals.durationSec / 60, 1), zones=zones,
                people=sc.crowdSize + sc.arrivals.count)


@router.post("/venues/{vid}/fallback")
def approve_fallback(vid: str, request: Request, user=Supervisor) -> Venue:
    """A supervisor approves the computed static plan used when live planning fails."""
    v = valid_venue(request.app.state.store, vid)
    try:
        v.fallbackPlan = make_fallback(v, user.name, utcnow())
    except ValueError as e:
        raise CommandError("NO_PLAN", str(e), 422) from e
    v.fallbackPlanId, v.updatedAt = v.fallbackPlan.id, utcnow()
    return _save_venue(request.app.state.store, v)


@router.post("/venues/{vid}/blueprint")
async def upload_blueprint(vid: str, file: UploadFile, request: Request, user=Operator) -> Venue:
    limit(("upload", user.name), 10, 60)
    v = find_venue(request.app.state.store, vid)
    ext, data = check_blueprint(await file.read(MAX_BYTES + 1))
    folder: Path = request.app.state.data / "blueprints"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (folder / name).write_bytes(data)
    if v.blueprintUrl.startswith("/api/v1/blueprints/"):
        (folder / Path(v.blueprintUrl).name).unlink(missing_ok=True)
    v.blueprintUrl, v.updatedAt = f"/api/v1/blueprints/{name}", utcnow()
    return _save_venue(request.app.state.store, v)


@router.get("/blueprints/{name}")
def blueprint(name: str, request: Request, user=Viewer):
    path = request.app.state.data / "blueprints" / Path(name).name
    ext = path.suffix[1:]
    if ext not in TYPES or not path.is_file():
        raise CommandError("NOT_FOUND", "The blueprint was not found.", 404)
    return Response(path.read_bytes(), media_type=TYPES[ext],
                    headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})

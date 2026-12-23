from __future__ import annotations

import asyncio
import ipaddress
import json
import shutil
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Form, Header, Request, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy import delete, select

from app import report as reports
from app.blueprints import MAX_BYTES, TYPES, check_blueprint
from app.db.store import AuditRow, ComparisonRow, EventRow, IdempotencyRow, RunRow, ScenarioRow, ThresholdRow, VenueRow, VideoRow
from app.frames import read_frames
from app.schemas import requests as rq
from app.videos import check_video
from engine import ENGINE_VERSION
from engine.compare.runner import run_fork, run_one, safety_audit, summarize
from engine.config import CONFIG, PERSON_MODEL, default_thresholds
from engine.counts import read_csv
from engine.models import AuditEntry, EntryPlan, Run, Scenario, Thresholds, ValidationResult, Venue, utcnow
from engine.plan.entry import busiest_window, plan_entry, simulate_entry
from engine.plan.planner import make_fallback
from engine.risk.levels import rank
from engine.session import CommandError
from engine.venue.graph import build_graph
from engine.venue.grid import build_grid
from engine.venue.validate import refresh_derived, validate

router = APIRouter(prefix="/api/v1")
COOKIE = "crowdsafe_session"
RANK = {"viewer": 0, "operator": 1, "supervisor": 2}


# ---------- access ----------
def current_user(request: Request, token: Annotated[str | None, Cookie(alias=COOKIE)] = None):
    t = request.app.state.store.token(token) if token else None
    if t is None:
        raise CommandError("NOT_SIGNED_IN", "Sign in to continue.", 401)
    return t


def need(role: str):
    def check(user=Depends(current_user)):
        if RANK[user.role] < RANK[role]:
            raise CommandError("FORBIDDEN", f"This action needs the {role} role.", 403)
        return user
    return check


Viewer, Operator, Supervisor = (Depends(need(r)) for r in ("viewer", "operator", "supervisor"))
_hits: dict[tuple, deque] = defaultdict(deque)


def limit(key: tuple, count: int, seconds: float):
    q, now = _hits[key], time.monotonic()
    while q and now - q[0] > seconds:
        q.popleft()
    if len(q) >= count:
        raise CommandError("RATE_LIMITED", "Too many requests. Wait a minute and try again.", 429)
    q.append(now)


def local_client(request: Request) -> bool:
    try:
        return ipaddress.ip_address(request.client.host).is_loopback
    except (ValueError, AttributeError):
        return False


def sign_in(request: Request, response: Response, name: str, role: str):
    token = request.app.state.store.new_token(name, role)
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=request.url.scheme == "https", max_age=12 * 3600)
    return dict(name=name, role=role)


@router.post("/auth/login")
def login(body: rq.Login, request: Request, response: Response):
    limit(("login", request.client.host), 10, 60)
    u = request.app.state.store.check_password(body.name, body.password)
    if u is None:
        raise CommandError("BAD_CREDENTIALS", "The name or password is wrong.", 401)
    return sign_in(request, response, u.name, u.role)


@router.post("/auth/demo")
def demo_login(body: rq.DemoLogin, request: Request, response: Response):
    """Passwordless demo roles. Only from this computer and only while demo mode is on."""
    if not request.app.state.demo or not local_client(request):
        raise CommandError("DEMO_OFF", "Demo sign-in is only available on this computer in demo mode.", 403)
    return sign_in(request, response, f"demo-{body.role}", body.role)


@router.post("/auth/logout")
def logout(request: Request, response: Response, token: Annotated[str | None, Cookie(alias=COOKIE)] = None):
    if token:
        request.app.state.store.drop_token(token)
    response.delete_cookie(COOKIE)
    return dict(ok=True)


@router.get("/auth/me")
def me(user=Viewer):
    return dict(name=user.name, role=user.role)


@router.get("/meta")
def meta(request: Request):
    return dict(engineVersion=ENGINE_VERSION, notice=reports.NOTICE, demo=request.app.state.demo and local_client(request))


# ---------- venues ----------
def _venue(store, vid) -> Venue:
    with store.tx() as s:
        row = s.get(VenueRow, vid)
    if row is None:
        raise CommandError("NOT_FOUND", "The venue was not found.", 404)
    return Venue(**row.doc)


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
    return _venue(request.app.state.store, vid)


@router.put("/venues/{vid}")
def put_venue(vid: str, v: Venue, request: Request, user=Operator) -> Venue:
    _sane_polygons(v)
    old = _venue(request.app.state.store, vid)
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
    _venue(request.app.state.store, vid)
    with request.app.state.store.tx() as s:
        if s.scalar(select(ScenarioRow.id).where(ScenarioRow.venue_id == vid).limit(1)):
            raise CommandError("IN_USE", "Delete this venue's scenarios first.", 409)
        s.execute(delete(VenueRow).where(VenueRow.id == vid))
    return dict(ok=True)


@router.post("/venues/{vid}/validate")
def validate_venue(vid: str, request: Request, scenarioId: str | None = None, user=Viewer) -> ValidationResult:
    store = request.app.state.store
    return validate(_venue(store, vid), _scenario(store, scenarioId) if scenarioId else None)


def _valid_venue(store, vid, scenario=None) -> Venue:
    v = _venue(store, vid)
    r = validate(v, scenario)
    if not r.ok:
        raise CommandError("VENUE_INVALID", "Fix the venue errors first: " +
                           " ".join(f.message for f in r.findings if f.severity == "error"), 422)
    return v


@router.post("/venues/{vid}/graph")
def venue_graph(vid: str, request: Request, user=Viewer):
    v = _valid_venue(request.app.state.store, vid)
    g = build_grid(v)
    graph = build_graph(v, g)
    return dict(cellM=0.5, columns=g.nx, rows=g.ny, walkableM2=float(g.walk.sum() * 0.25),
                nodes=[dict(id=n, **d) for n, d in graph.nodes(data=True)],
                edges=[dict(a=a, b=b, **d) for a, b, d in graph.edges(data=True)])


@router.post("/venues/{vid}/audit")
def audit_venue(vid: str, body: rq.AuditRequest, request: Request, user=Viewer):
    return safety_audit(_valid_venue(request.app.state.store, vid), body.people, body.targetSec)


@router.post("/venues/{vid}/entry-plan")
def entry_plan(vid: str, body: EntryPlan, request: Request, user=Viewer):
    return plan_entry(_valid_venue(request.app.state.store, vid), body)


@router.post("/venues/{vid}/entry-plan/simulate")
async def simulate_entry_plan(vid: str, body: EntryPlan, request: Request, user=Operator):
    """Plays the fullest minutes three times with different random people. Keeps the worst result for each zone."""
    st = request.app.state
    limit(("entry", user.name), 6, 60)
    v = await asyncio.to_thread(_valid_venue, st.store, vid)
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
    v = _valid_venue(request.app.state.store, vid)
    try:
        v.fallbackPlan = make_fallback(v, user.name, utcnow())
    except ValueError as e:
        raise CommandError("NO_PLAN", str(e), 422) from e
    v.fallbackPlanId, v.updatedAt = v.fallbackPlan.id, utcnow()
    return _save_venue(request.app.state.store, v)


@router.post("/venues/{vid}/blueprint")
async def upload_blueprint(vid: str, file: UploadFile, request: Request, user=Operator) -> Venue:
    limit(("upload", user.name), 10, 60)
    v = _venue(request.app.state.store, vid)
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


# ---------- scenarios ----------
def _scenario(store, sid) -> Scenario:
    with store.tx() as s:
        row = s.get(ScenarioRow, sid)
    if row is None:
        raise CommandError("NOT_FOUND", "The scenario was not found.", 404)
    return Scenario(**row.doc)


def _save_scenario(store, sc: Scenario) -> Scenario:
    _venue(store, sc.venueId)
    with store.tx() as s:
        s.merge(ScenarioRow(id=sc.id, venue_id=sc.venueId, name=sc.name, updated_at=sc.updatedAt, doc=sc.model_dump()))
    return sc


@router.get("/scenarios")
def list_scenarios(request: Request, venueId: str | None = None, user=Viewer) -> list[Scenario]:
    q = select(ScenarioRow).order_by(ScenarioRow.name)
    with request.app.state.store.tx() as s:
        return [Scenario(**r.doc) for r in s.scalars(q.where(ScenarioRow.venue_id == venueId) if venueId else q)]


@router.post("/scenarios", status_code=201)
def create_scenario(sc: Scenario, request: Request, user=Operator) -> Scenario:
    sc.id, sc.createdAt = f"s-{uuid.uuid4().hex[:10]}", utcnow()
    sc.updatedAt = sc.createdAt
    return _save_scenario(request.app.state.store, sc)


@router.get("/scenarios/{sid}")
def get_scenario(sid: str, request: Request, user=Viewer) -> Scenario:
    return _scenario(request.app.state.store, sid)


@router.put("/scenarios/{sid}")
def put_scenario(sid: str, sc: Scenario, request: Request, user=Operator) -> Scenario:
    sc.id, sc.createdAt, sc.updatedAt = sid, _scenario(request.app.state.store, sid).createdAt, utcnow()
    return _save_scenario(request.app.state.store, sc)


@router.delete("/scenarios/{sid}")
def delete_scenario(sid: str, request: Request, user=Operator):
    _scenario(request.app.state.store, sid)
    with request.app.state.store.tx() as s:
        s.execute(delete(ScenarioRow).where(ScenarioRow.id == sid))
    return dict(ok=True)


# ---------- thresholds ----------
def current_thresholds(store) -> Thresholds:
    with store.tx() as s:
        row = s.scalar(select(ThresholdRow).order_by(ThresholdRow.version.desc()).limit(1))
    return Thresholds(**row.doc) if row else default_thresholds()


@router.get("/settings/thresholds")
def get_thresholds(request: Request, user=Viewer):
    store = request.app.state.store
    with store.tx() as s:
        rows = s.scalars(select(ThresholdRow).order_by(ThresholdRow.version.desc()).limit(50)).all()
    return dict(current=current_thresholds(store).model_dump(), defaults=default_thresholds().model_dump(),
                history=[dict(version=r.version, user=r.user, reason=r.reason, createdAt=r.created_at) for r in rows])


@router.put("/settings/thresholds")
def put_thresholds(body: rq.ThresholdUpdate, request: Request, user=Supervisor) -> Thresholds:
    store = request.app.state.store
    new = Thresholds(version=current_thresholds(store).version + 1, **body.model_dump(exclude={"reason"}))
    with store.tx() as s:
        s.add(ThresholdRow(version=new.version, doc=new.model_dump(), user=user.name, reason=body.reason))
    return new


# ---------- runs ----------
def _run_row(store, rid) -> RunRow:
    with store.tx() as s:
        row = s.get(RunRow, rid)
    if row is None:
        raise CommandError("NOT_FOUND", "The run was not found.", 404)
    return row


def _run_view(r: RunRow) -> dict:
    return dict(run=dict(r.doc, status=r.status), scenarioName=r.scenario_doc["name"], venueName=r.venue_doc["name"],
                metrics=r.metrics, note=r.note)


@router.post("/runs", status_code=201)
async def create_run(body: rq.RunCreate, request: Request, user=Operator) -> Run:
    st = request.app.state
    sc = _scenario(st.store, body.scenarioId)
    v = await asyncio.to_thread(_valid_venue, st.store, sc.venueId, sc)
    th = current_thresholds(st.store)
    run = Run(id=f"r-{uuid.uuid4().hex[:10]}", scenarioId=sc.id, venueId=v.id, strategy=body.strategy,
              seed=sc.seed if body.seed is None else body.seed, engineVersion=ENGINE_VERSION, thresholdVersion=th.version,
              autoApprove=body.autoApprove)
    with st.store.tx() as s:
        s.add(RunRow(id=run.id, scenario_id=sc.id, venue_id=v.id, status="created", created_at=run.createdAt,
                     doc=run.model_dump(), venue_doc=v.model_dump(), scenario_doc=sc.model_dump()))
    try:
        st.runs.start(run.model_dump(), v.model_dump(), sc.model_dump(), th.model_dump(),
                      CONFIG["plan"]["approvalDelaySec"] if body.autoApprove else None)
    except CommandError:
        with st.store.tx() as s:
            s.execute(delete(RunRow).where(RunRow.id == run.id))
        raise
    return run


@router.post("/runs/counts", status_code=201)
async def create_count_run(body: rq.CountRunCreate, request: Request, user=Operator) -> Run:
    """A run fed by real counts instead of the simulation: a CSV file to play, or counts sent while it is open."""
    st = request.app.state
    limit(("counts", user.name), 20, 60)
    v = await asyncio.to_thread(_valid_venue, st.store, body.venueId)
    rows = None
    if body.csv is not None:
        try:
            rows = [(t, c.model_dump()) for t, c in await asyncio.to_thread(read_csv, body.csv, v)]
        except ValueError as e:
            raise CommandError("INVALID_CSV", str(e)) from e
    th = current_thresholds(st.store)
    name = body.name.strip() or ("Counts by hand" if rows is None else "Counts from a file")
    run = Run(id=f"r-{uuid.uuid4().hex[:10]}", scenarioId="", venueId=v.id, strategy="baseline", mode="live" if rows is None else "simulation",
              engineVersion=ENGINE_VERSION, thresholdVersion=th.version, source="manual" if rows is None else "csv")
    with st.store.tx() as s:
        s.add(RunRow(id=run.id, scenario_id="", venue_id=v.id, status="created", created_at=run.createdAt,
                     doc=run.model_dump(), venue_doc=v.model_dump(), scenario_doc=dict(id="", name=name)))
    try:
        h = st.runs.start(run.model_dump(), v.model_dump(), dict(rows=rows), th.model_dump(), None)
        if rows is None:
            await h.call("control", user.name, user.role, timeout=60, action="start")
    except CommandError:
        st.runs.close(run.id)
        with st.store.tx() as s:
            s.execute(delete(EventRow).where(EventRow.run_id == run.id))
            s.execute(delete(RunRow).where(RunRow.id == run.id))
        raise
    return run


@router.post("/runs/{rid}/counts")
async def add_counts(rid: str, body: rq.Counts, request: Request, user=Operator):
    """Also the way in for a future sensor adapter: totals per zone, never identities or pictures."""
    return await request.app.state.runs.get(rid).call("counts", user.name, user.role, counts=[c.model_dump() for c in body.counts])


@router.get("/runs")
def list_runs(request: Request, user=Viewer):
    with request.app.state.store.tx() as s:
        rows = s.scalars(select(RunRow).order_by(RunRow.created_at.desc()).limit(200)).all()
    return [dict(_run_view(r), active=(h := request.app.state.runs.handles.get(r.id)) is not None and h.alive) for r in rows]


@router.get("/runs/{rid}")
def get_run(rid: str, request: Request, user=Viewer):
    r = _run_row(request.app.state.store, rid)
    h = request.app.state.runs.handles.get(rid)
    return dict(_run_view(r), venue=r.venue_doc, scenario=r.scenario_doc, active=h is not None and h.alive)


@router.delete("/runs/{rid}")
def delete_run(rid: str, request: Request, user=Supervisor):
    """Removes frames, events and the run. Its audit entries stay: the log is append-only."""
    st = request.app.state
    _run_row(st.store, rid)
    st.runs.close(rid)
    st.runs.frame_path(rid).unlink(missing_ok=True)
    with st.store.tx() as s:
        s.execute(delete(EventRow).where(EventRow.run_id == rid))
        s.execute(delete(RunRow).where(RunRow.id == rid))
    return dict(ok=True)


@router.post("/runs/{rid}/control")
async def control(rid: str, body: rq.Control, request: Request, user=Operator):
    return await request.app.state.runs.get(rid).call("control", user.name, user.role, timeout=60, **body.model_dump())


async def _once(request: Request, rid: str, scope: str, key: str | None, work):
    """Run a command once per request key. A retry gets the first answer back."""
    h = request.app.state.runs.get(rid)
    store, scope = request.app.state.store, f"{rid}:{scope}"
    if key and len(key) > 100:
        raise CommandError("INVALID_INPUT", "The request key is too long.")
    async with h.command_lock:
        if key:
            with store.tx() as s:
                old = s.scalar(select(IdempotencyRow).where(IdempotencyRow.scope == scope, IdempotencyRow.key == key))
            if old:
                return old.response
        result = await work(h)
        if key:
            with store.tx() as s:
                s.add(IdempotencyRow(scope=scope, key=key, response=result))
        return result


Key = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.post("/runs/{rid}/incidents", status_code=201)
async def report_incident(rid: str, body: rq.IncidentCreate, request: Request, key: Key = None, user=Operator):
    return await _once(request, rid, "incident", key, lambda h: h.call("report_incident", user.name, user.role, **body.model_dump()))


@router.patch("/runs/{rid}/incidents/{iid}")
async def patch_incident(rid: str, iid: str, body: rq.IncidentPatch, request: Request, key: Key = None, user=Operator):
    if body.clear:
        return await _once(request, rid, f"clear:{iid}", key, lambda h: h.call("clear_incident", user.name, user.role, incidentId=iid))
    return await _once(request, rid, f"update:{iid}", key, lambda h: h.call(
        "update_incident", user.name, user.role, incidentId=iid, params=body.params or {}))


@router.post("/runs/{rid}/plans/{pid}/decision")
async def decide(rid: str, pid: str, body: rq.Decision, request: Request, key: Key = None, user=Operator):
    return await _once(request, rid, f"decision:{pid}", key, lambda h: h.call(
        "decide", user.name, user.role, planId=pid, **body.model_dump()))


@router.post("/runs/{rid}/plans", status_code=201)
async def propose(rid: str, body: rq.ProposeBody, request: Request, user=Operator):
    return await request.app.state.runs.get(rid).call("propose", user.name, user.role, phased=body.phased)


@router.post("/runs/{rid}/alerts/{aid}/ack")
async def ack(rid: str, aid: str, request: Request, user=Operator):
    return await request.app.state.runs.get(rid).call("ack", user.name, user.role, alertId=aid)


@router.patch("/runs/{rid}/staff/{task_id}")
async def staff(rid: str, task_id: str, body: rq.StaffPatch, request: Request, user=Operator):
    return await request.app.state.runs.get(rid).call("staff", user.name, user.role, taskId=task_id, **body.model_dump())


@router.put("/runs/{rid}/corridor")
async def corridor(rid: str, body: rq.CorridorBody, request: Request, user=Operator):
    return await request.app.state.runs.get(rid).call("corridor", user.name, user.role, pointsM=body.pointsM)


@router.post("/runs/{rid}/what-if")
async def what_if(rid: str, body: rq.WhatIf, request: Request, user=Operator):
    """'Do nothing' plus up to three actions, each on its own copy of the live state."""
    st, t0 = request.app.state, time.perf_counter()
    limit(("what-if", user.name), 20, 60)
    blob = await st.runs.get(rid).call("fork")
    actions = [dict(type="none", label="Do nothing")] + [a.model_dump() for a in body.actions if a.type != "none"]
    loop = asyncio.get_running_loop()
    results = await asyncio.gather(*(loop.run_in_executor(st.runs.sandbox_pool, run_fork, blob, a, float(body.horizonSec))
                                     for a in actions))
    return dict(simulated=True, horizonSec=body.horizonSec, results=results, computeSec=round(time.perf_counter() - t0, 1))


# ---------- replay, audit log, report ----------
@router.get("/runs/{rid}/frames")
def frames(rid: str, request: Request, fromMs: int = 0, limit: int = 60, stride: int = 1, user=Viewer):
    _run_row(request.app.state.store, rid)
    out, last = read_frames(request.app.state.runs.frame_path(rid), max(fromMs, 0), min(max(limit, 1), 120), max(stride, 1))
    return dict(frames=out, lastMs=last)


@router.get("/runs/{rid}/events")
def events(rid: str, request: Request, user=Viewer):
    _run_row(request.app.state.store, rid)
    with request.app.state.store.tx() as s:
        rows = s.scalars(select(EventRow).where(EventRow.run_id == rid).order_by(EventRow.seq)).all()
    return [dict(seq=r.seq, type=r.type, simTimeMs=r.sim_ms, payload=r.payload) for r in rows]


@router.get("/runs/{rid}/audit-log")
def audit_log(rid: str, request: Request, user=Viewer):
    with request.app.state.store.tx() as s:
        return [r.doc for r in s.scalars(select(AuditRow).where(AuditRow.run_id == rid).order_by(AuditRow.n))]


@router.post("/runs/{rid}/notes", status_code=201)
def add_note(rid: str, body: rq.NoteCreate, request: Request, user=Operator):
    row = _run_row(request.app.state.store, rid)
    entry = AuditEntry(id=f"{rid}:note-{uuid.uuid4().hex[:8]}", runId=rid, simTimeMs=body.simTimeMs, wallTime=utcnow(),
                       userId=user.name, action="note", reason=body.text, thresholdVersion=row.doc["thresholdVersion"],
                       engineVersion=row.doc["engineVersion"])
    with request.app.state.store.tx() as s:
        s.add(AuditRow(id=entry.id, run_id=rid, doc=entry.model_dump()))
    return entry


@router.get("/runs/{rid}/report")
def run_report(rid: str, request: Request, format: str = "json", user=Viewer):
    st = request.app.state
    row = _run_row(st.store, rid)
    if format not in ("json", "pdf"):
        raise CommandError("INVALID_INPUT", "The format must be json or pdf.")
    with st.store.tx() as s:
        ev = s.scalars(select(EventRow).where(EventRow.run_id == rid).order_by(EventRow.seq)).all()
        au = s.scalars(select(AuditRow).where(AuditRow.run_id == rid).order_by(AuditRow.n)).all()
    fr, _ = read_frames(st.runs.frame_path(rid), 0, 2000, 5)
    series = [dict(t=f["simTimeMs"] / 1000, remaining=f["analytics"]["state"]["remaining"],
                   peak=max((z["densityLocal"] for z in f["analytics"]["state"]["zones"]), default=0)) for f in fr]
    data = reports.build(row, ev, au, series)
    data["run"] = dict(data["run"], status=row.status)
    name = f'attachment; filename="crowdsafe-{row.id}.{format}"'
    if format == "pdf":
        return Response(reports.pdf(data), media_type="application/pdf", headers={"Content-Disposition": name})
    return Response(json.dumps(data, indent=1), media_type="application/json", headers={"Content-Disposition": name})


# ---------- comparisons ----------
@router.post("/comparisons", status_code=202)
async def create_comparison(body: rq.CompareCreate, request: Request, user=Operator):
    st = request.app.state
    limit(("compare", user.name), 6, 60)
    sc = _scenario(st.store, body.scenarioId)
    v = await asyncio.to_thread(_valid_venue, st.store, sc.venueId, sc)
    if sc.egressStartSec is None:
        raise CommandError("NO_EVACUATION", "This scenario has no evacuation, so there is nothing to compare.")
    th = current_thresholds(st.store)
    seeds = list(range(body.firstSeed, body.firstSeed + body.seeds))
    doc = dict(id=f"c-{uuid.uuid4().hex[:10]}", status="running", createdAt=utcnow(), scenarioId=sc.id, scenarioName=sc.name,
               seeds=seeds, approvalDelaySec=body.approvalDelaySec, engineVersion=ENGINE_VERSION, thresholdVersion=th.version,
               done=0, total=2 * len(seeds), pairs=[], summary=None, error="")
    _save_comparison(st.store, doc)
    st.comparisons[doc["id"]] = doc
    task = asyncio.create_task(_compare(st, doc, v, sc, th))
    st.tasks.add(task)
    task.add_done_callback(st.tasks.discard)
    return doc


def _save_comparison(store, doc):
    with store.tx() as s:
        s.merge(ComparisonRow(id=doc["id"], created_at=doc["createdAt"], doc=dict(doc)))


async def _compare(st, doc, v, sc, th):
    loop = asyncio.get_running_loop()
    got: dict[int, dict] = {s: {} for s in doc["seeds"]}

    async def one(seed, strategy):
        m = await loop.run_in_executor(st.runs.compare_pool, run_one, v, sc, th, seed, strategy, doc["approvalDelaySec"])
        got[seed][strategy] = m.model_dump()
        doc["done"] += 1
    try:
        await asyncio.gather(*(one(s, g) for s in doc["seeds"] for g in ("baseline", "optimized")))
        doc["pairs"] = [dict(seed=s, **got[s]) for s in doc["seeds"]]
        doc["summary"], doc["status"] = summarize(doc["pairs"]), "completed"
    except Exception as e:
        doc["status"], doc["error"] = "failed", f"The comparison stopped: {type(e).__name__}."
        raise
    finally:
        _save_comparison(st.store, doc)
        st.comparisons.pop(doc["id"], None)


@router.get("/comparisons")
def list_comparisons(request: Request, user=Viewer):
    with request.app.state.store.tx() as s:
        rows = s.scalars(select(ComparisonRow).order_by(ComparisonRow.created_at.desc()).limit(50)).all()
    return [{k: request.app.state.comparisons.get(r.id, r.doc)[k] for k in ("id", "status", "createdAt", "scenarioName", "done", "total")}
            for r in rows]


@router.get("/comparisons/{cid}")
def get_comparison(cid: str, request: Request, user=Viewer):
    if cid in request.app.state.comparisons:
        return request.app.state.comparisons[cid]
    with request.app.state.store.tx() as s:
        row = s.get(ComparisonRow, cid)
    if row is None:
        raise CommandError("NOT_FOUND", "The comparison was not found.", 404)
    return row.doc


# ---------- video counts ----------
@router.post("/videos", status_code=202)
async def count_video(file: UploadFile, setup: Annotated[str, Form()], request: Request, user=Operator):
    """setup is a VideoCreate as JSON, because the file makes this a form."""
    st = request.app.state
    limit(("upload", user.name), 10, 60)
    try:
        body = rq.VideoCreate.model_validate_json(setup)
    except ValidationError as e:
        raise CommandError("INVALID_INPUT", e.errors()[0]["msg"].removeprefix("Value error, ").capitalize() + ".") from e
    v = _venue(st.store, body.venueId)
    ids = [a.zoneId for a in body.areas]
    if len(set(ids)) < len(ids) or not set(ids) <= {z.id for z in v.zones}:
        raise CommandError("INVALID_INPUT", "Give each marked area its own zone of this venue.")
    if file.size > CONFIG["video"]["maxMB"] * 1024 * 1024:
        raise CommandError("FILE_TOO_LARGE", f"The video must be {CONFIG['video']['maxMB']} MB or smaller.", 413)
    check_video(await file.read(12))
    await file.seek(0)
    if not PERSON_MODEL.is_file():
        raise CommandError("NO_DETECTOR", "The person detector is missing. Connect to the internet and start CrowdSafe with run.py again.", 503)
    if st.videos.doc:
        raise CommandError("VIDEO_BUSY", "Another video is being counted. Wait for it to finish.", 429)
    th = current_thresholds(st.store)
    doc = st.videos.doc = dict(
        id=f"vc-{uuid.uuid4().hex[:10]}", status="running", createdAt=utcnow(), createdBy=user.name, name=(file.filename or "Video")[:120],
        venueId=v.id, venueName=v.name, zoneNames={z.id: z.name for z in v.zones if z.id in ids}, areas=[a.model_dump() for a in body.areas],
        engineVersion=ENGINE_VERSION, thresholdVersion=th.version, done=0, samples=[], error="")
    path = st.videos.folder / doc["id"]
    try:
        with path.open("wb") as out:
            await asyncio.to_thread(shutil.copyfileobj, file.file, out, 1 << 20)
        st.videos.save(doc)
    except BaseException:
        path.unlink(missing_ok=True)
        st.videos.doc = None
        raise
    task = asyncio.create_task(asyncio.to_thread(st.videos.run, doc, path, v.model_dump(), th.model_dump()))
    st.tasks.add(task)
    task.add_done_callback(st.tasks.discard)
    return dict(doc)


@router.get("/videos")
def list_videos(request: Request, user=Viewer):
    with request.app.state.store.tx() as s:
        rows = s.scalars(select(VideoRow).order_by(VideoRow.created_at.desc()).limit(50)).all()
    return [{k: r.doc[k] for k in ("id", "status", "createdAt", "name", "venueName")} for r in rows]


@router.get("/videos/{cid}")
def get_video(cid: str, request: Request, user=Viewer):
    doc = request.app.state.videos.doc
    if doc and doc["id"] == cid:
        return dict(doc, samples=list(doc["samples"]))
    with request.app.state.store.tx() as s:
        row = s.get(VideoRow, cid)
    if row is None:
        raise CommandError("NOT_FOUND", "The video count was not found.", 404)
    return row.doc


@router.delete("/videos/{cid}")
def delete_video(cid: str, request: Request, user=Supervisor):
    if get_video(cid, request)["status"] == "running":
        raise CommandError("VIDEO_BUSY", "Wait until the count has finished.", 409)
    with request.app.state.store.tx() as s:
        s.execute(delete(VideoRow).where(VideoRow.id == cid))
    return dict(ok=True)

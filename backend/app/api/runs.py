"""Starting runs and acting on them while they are live."""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Request
from sqlalchemy import delete, select

from app.api.access import Operator, Supervisor, Viewer, limit
from app.api.lookup import current_thresholds, find_run, find_scenario, valid_venue
from app.db.store import EventRow, IdempotencyRow, RunRow
from app.schemas import requests as rq
from engine import ENGINE_VERSION
from engine.compare.runner import run_fork
from engine.config import CONFIG
from engine.counts import read_csv
from engine.models import Run
from engine.monitor import CommandError

router = APIRouter()


def _run_view(r: RunRow) -> dict:
    return dict(run=dict(r.doc, status=r.status), scenarioName=r.scenario_doc["name"], venueName=r.venue_doc["name"],
                metrics=r.metrics, note=r.note)


@router.post("/runs", status_code=201)
async def create_run(body: rq.RunCreate, request: Request, user=Operator) -> Run:
    st = request.app.state
    sc = find_scenario(st.store, body.scenarioId)
    v = await asyncio.to_thread(valid_venue, st.store, sc.venueId, sc)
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
    v = await asyncio.to_thread(valid_venue, st.store, body.venueId)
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
    r = find_run(request.app.state.store, rid)
    h = request.app.state.runs.handles.get(rid)
    return dict(_run_view(r), venue=r.venue_doc, scenario=r.scenario_doc, active=h is not None and h.alive)


@router.delete("/runs/{rid}")
def delete_run(rid: str, request: Request, user=Supervisor):
    """Removes frames, events and the run. Its audit entries stay: the log is append-only."""
    st = request.app.state
    find_run(st.store, rid)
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

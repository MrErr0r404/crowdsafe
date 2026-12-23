"""Looking back at a run: frames, events, the audit log, notes and the report."""
from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from app import report as reports
from app.api.access import Operator, Viewer
from app.api.lookup import find_run
from app.db.store import AuditRow, EventRow
from app.frames import read_frames
from app.schemas import requests as rq
from engine.models import AuditEntry, utcnow
from engine.monitor import CommandError

router = APIRouter()


@router.get("/runs/{rid}/frames")
def frames(rid: str, request: Request, fromMs: int = 0, limit: int = 60, stride: int = 1, user=Viewer):
    find_run(request.app.state.store, rid)
    out, last = read_frames(request.app.state.runs.frame_path(rid), max(fromMs, 0), min(max(limit, 1), 120), max(stride, 1))
    return dict(frames=out, lastMs=last)


@router.get("/runs/{rid}/events")
def events(rid: str, request: Request, user=Viewer):
    find_run(request.app.state.store, rid)
    with request.app.state.store.tx() as s:
        rows = s.scalars(select(EventRow).where(EventRow.run_id == rid).order_by(EventRow.seq)).all()
    return [dict(seq=r.seq, type=r.type, simTimeMs=r.sim_ms, payload=r.payload) for r in rows]


@router.get("/runs/{rid}/audit-log")
def audit_log(rid: str, request: Request, user=Viewer):
    with request.app.state.store.tx() as s:
        return [r.doc for r in s.scalars(select(AuditRow).where(AuditRow.run_id == rid).order_by(AuditRow.n))]


@router.post("/runs/{rid}/notes", status_code=201)
def add_note(rid: str, body: rq.NoteCreate, request: Request, user=Operator):
    row = find_run(request.app.state.store, rid)
    entry = AuditEntry(id=f"{rid}:note-{uuid.uuid4().hex[:8]}", runId=rid, simTimeMs=body.simTimeMs, wallTime=utcnow(),
                       userId=user.name, action="note", reason=body.text, thresholdVersion=row.doc["thresholdVersion"],
                       engineVersion=row.doc["engineVersion"])
    with request.app.state.store.tx() as s:
        s.add(AuditRow(id=entry.id, run_id=rid, doc=entry.model_dump()))
    return entry


@router.get("/runs/{rid}/report")
def run_report(rid: str, request: Request, format: str = "json", user=Viewer):
    st = request.app.state
    row = find_run(st.store, rid)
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

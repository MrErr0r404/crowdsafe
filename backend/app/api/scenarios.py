"""Scenarios and density levels."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Request
from sqlalchemy import delete, select

from app.api.access import Operator, Supervisor, Viewer
from app.api.lookup import current_thresholds, find_scenario, find_venue
from app.db.store import ScenarioRow, ThresholdRow
from app.schemas import requests as rq
from engine.config import default_thresholds
from engine.models import Scenario, Thresholds, utcnow

router = APIRouter()


def _save_scenario(store, sc: Scenario) -> Scenario:
    find_venue(store, sc.venueId)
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
    return find_scenario(request.app.state.store, sid)


@router.put("/scenarios/{sid}")
def put_scenario(sid: str, sc: Scenario, request: Request, user=Operator) -> Scenario:
    sc.id, sc.createdAt, sc.updatedAt = sid, find_scenario(request.app.state.store, sid).createdAt, utcnow()
    return _save_scenario(request.app.state.store, sc)


@router.delete("/scenarios/{sid}")
def delete_scenario(sid: str, request: Request, user=Operator):
    find_scenario(request.app.state.store, sid)
    with request.app.state.store.tx() as s:
        s.execute(delete(ScenarioRow).where(ScenarioRow.id == sid))
    return dict(ok=True)


# ---------- thresholds ----------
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

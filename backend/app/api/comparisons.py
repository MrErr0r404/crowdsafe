"""Paired runs with and without guidance."""
from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Request
from sqlalchemy import select

from app.api.access import Operator, Viewer, limit
from app.api.lookup import current_thresholds, find_scenario, valid_venue
from app.db.store import ComparisonRow
from app.schemas import requests as rq
from engine import ENGINE_VERSION
from engine.compare.runner import run_one, summarize
from engine.models import utcnow
from engine.monitor import CommandError

router = APIRouter()


@router.post("/comparisons", status_code=202)
async def create_comparison(body: rq.CompareCreate, request: Request, user=Operator):
    st = request.app.state
    limit(("compare", user.name), 6, 60)
    sc = find_scenario(st.store, body.scenarioId)
    v = await asyncio.to_thread(valid_venue, st.store, sc.venueId, sc)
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

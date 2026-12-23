"""Counting people in recorded videos."""
from __future__ import annotations

import asyncio
import shutil
import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request, UploadFile
from pydantic import ValidationError
from sqlalchemy import delete, select

from app.api.access import Operator, Supervisor, Viewer, limit
from app.api.lookup import current_thresholds, find_venue
from app.db.store import VideoRow
from app.schemas import requests as rq
from app.videos import check_video
from engine import ENGINE_VERSION
from engine.config import CONFIG, PERSON_MODEL
from engine.models import utcnow
from engine.monitor import CommandError

router = APIRouter()


@router.post("/videos", status_code=202)
async def count_video(file: UploadFile, setup: Annotated[str, Form()], request: Request, user=Operator):
    """setup is a VideoCreate as JSON, because the file makes this a form."""
    st = request.app.state
    limit(("upload", user.name), 10, 60)
    try:
        body = rq.VideoCreate.model_validate_json(setup)
    except ValidationError as e:
        raise CommandError("INVALID_INPUT", e.errors()[0]["msg"].removeprefix("Value error, ").capitalize() + ".") from e
    v = find_venue(st.store, body.venueId)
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

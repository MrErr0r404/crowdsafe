"""CrowdSafe API. Start with `python run.py` from the project folder."""
from __future__ import annotations

import contextvars
import gzip
import json
import logging
import os
import shutil
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from starlette.exceptions import HTTPException

from app.api.routes import router
from app.db.store import AuditRow, ComparisonRow, EventRow, RunRow, ScenarioRow, Store, VenueRow, VideoRow
from app.runs import RunManager
from app.videos import VideoJobs
from app.ws.live import router as ws_router
from engine import ENGINE_VERSION
from engine.models import Scenario, Venue
from engine.session import CommandError

ROOT = Path(__file__).resolve().parents[2]
request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
log = logging.getLogger("crowdsafe")


class JsonLog(logging.Formatter):
    def format(self, r):
        out = dict(time=self.formatTime(r), level=r.levelname, logger=r.name, message=r.getMessage(), requestId=request_id.get())
        for k in ("runId", "path", "status", "ms", "trace"):
            if hasattr(r, k):
                out[k] = getattr(r, k)
        if r.exc_info:
            out["trace"] = self.formatException(r.exc_info)
        return json.dumps({k: v for k, v in out.items() if v != ""})


def _seed(store: Store, data: Path):
    """Load the sample venues, scenarios and the prerecorded run into an empty database."""
    with store.tx() as s:
        if s.scalar(select(func.count()).select_from(VenueRow)):
            return
        for f in sorted((ROOT / "samples/venues").glob("*.json")):
            v = Venue(**json.loads(f.read_text("utf-8")))
            s.add(VenueRow(id=v.id, name=v.name, updated_at=v.updatedAt, doc=v.model_dump()))
        s.flush()
        for f in sorted((ROOT / "samples/scenarios").glob("*.json")):
            c = Scenario(**json.loads(f.read_text("utf-8")))
            s.add(ScenarioRow(id=c.id, venue_id=c.venueId, name=c.name, updated_at=c.updatedAt, doc=c.model_dump()))
        saved = ROOT / "samples/prerecorded"
        if (saved / "run.json.gz").exists():
            d = json.loads(gzip.decompress((saved / "run.json.gz").read_bytes()))
            r = d["run"]
            s.add(RunRow(id=r["id"], scenario_id=r["scenarioId"], venue_id=r["venueId"], status=r["status"], created_at=r["createdAt"],
                         doc=r, venue_doc=d["venue"], scenario_doc=d["scenario"], metrics=d["metrics"],
                         note="Prerecorded backup for the demo. Plans were approved automatically."))
            s.add_all(EventRow(run_id=r["id"], seq=i, sim_ms=e["simTimeMs"], type=e["type"], payload=e["payload"])
                      for i, e in enumerate(d["events"], 1))
            s.add_all(AuditRow(id=e["id"], run_id=r["id"], doc=e) for e in d["audit"])
            (data / "runs").mkdir(exist_ok=True)
            shutil.copyfile(saved / "run.frames", data / "runs" / f"{r['id']}.frames")


def _expire_frames(data: Path, days: float):
    for f in (data / "runs").glob("*.frames"):
        if f.stat().st_mtime < time.time() - days * 86400:
            f.unlink(missing_ok=True)


def _close_interrupted(store: Store):
    """Work that was running when the server stopped can never finish."""
    with store.tx() as s:
        for table, what in ((ComparisonRow, "comparison"), (VideoRow, "count")):
            for c in s.scalars(select(table)):
                if c.doc["status"] == "running":
                    c.doc = dict(c.doc, status="failed", error=f"The server stopped during this {what}.")


def _start_logging():
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonLog())
    root = logging.getLogger("crowdsafe")
    root.handlers, root.propagate = [handler], False
    root.setLevel(logging.INFO)


def _error(status, code, message, details=None):
    return JSONResponse(dict(code=code, message=message, details=details, requestId=request_id.get()), status)


async def _wrap(request: Request, call_next):
    """Gives every response a request id and safe headers, and turns a crash into a plain error."""
    request_id.set(uuid.uuid4().hex[:12])
    t = time.perf_counter()
    try:
        res = await call_next(request)
    except Exception:
        log.exception("unhandled error", extra=dict(path=request.url.path))
        res = _error(500, "INTERNAL", "Something went wrong on the server.")
    res.headers["X-Request-ID"] = request_id.get()
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; media-src blob:; style-src 'self' "
                           "'unsafe-inline'; connect-src 'self' ws: wss:; frame-ancestors 'none'")
    if request.url.path.startswith("/api"):
        log.info("request", extra=dict(path=f"{request.method} {request.url.path}", status=res.status_code,
                                       ms=round((time.perf_counter() - t) * 1000)))
    return res


async def _on_command(_, e: CommandError):
    return _error(e.http, e.code, e.message)


async def _on_invalid(_, e: RequestValidationError):
    return _error(422, "INVALID_INPUT", "Some values are not valid.",
                  [dict(field=".".join(str(x) for x in i["loc"][1:]), problem=i["msg"]) for i in e.errors()])


async def _on_http(_, e: HTTPException):
    return _error(e.status_code, "NOT_FOUND" if e.status_code == 404 else "HTTP_ERROR", str(e.detail))


def _serve_frontend(app: FastAPI, dist: Path):
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith(("api/", "ws/")):
            raise HTTPException(404, "Not found")
        return FileResponse(dist / "index.html")


def create_app(data: Path | None = None, demo: bool | None = None, database: str | None = None) -> FastAPI:
    data = Path(data or os.environ.get("CROWDSAFE_DATA") or ROOT / "data").resolve()
    data.mkdir(parents=True, exist_ok=True)
    url = database or os.environ.get("CROWDSAFE_DATABASE_URL") or f"sqlite:///{(data / 'crowdsafe.db').as_posix()}"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = Store(url)
        _seed(app.state.store, data)
        _expire_frames(data, float(os.environ.get("CROWDSAFE_FRAME_RETENTION_DAYS", 30)))
        _close_interrupted(app.state.store)
        app.state.runs = RunManager(app.state.store, data)
        app.state.videos = VideoJobs(app.state.store, data)
        app.state.comparisons, app.state.tasks = {}, set()
        yield
        for t in app.state.tasks:
            t.cancel()
        app.state.runs.shutdown()
        app.state.videos.shutdown()
        app.state.store.engine.dispose()

    _start_logging()
    app = FastAPI(title="CrowdSafe", version=ENGINE_VERSION, lifespan=lifespan)
    app.state.data = data
    app.state.demo = os.environ.get("CROWDSAFE_DEMO", "1") == "1" if demo is None else demo

    app.middleware("http")(_wrap)
    app.add_exception_handler(CommandError, _on_command)
    app.add_exception_handler(RequestValidationError, _on_invalid)
    app.add_exception_handler(HTTPException, _on_http)
    app.include_router(router)
    app.include_router(ws_router)
    app.mount("/samples", StaticFiles(directory=ROOT / "samples/venues"), name="samples")
    if (ROOT / "frontend/dist").is_dir():
        _serve_frontend(app, ROOT / "frontend/dist")
    return app

"""Owns the worker processes: commands in, messages out to the database and WebSocket clients."""
from __future__ import annotations

import asyncio
import logging
import multiprocessing as mp
import threading
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from sqlalchemy import func, select

from app.db.store import AuditRow, EventRow, RunRow, Store
from app.frames import live_message
from app.worker import run_worker
from engine.models import utcnow
from engine.session import CommandError

log = logging.getLogger("crowdsafe.runs")
MAX_LIVE = 4
MAX_BACKLOG = 5000


class Client:
    """Outbox for one WebSocket. Old position frames are dropped; nothing else ever is."""

    def __init__(self):
        self.reliable: deque[str | bytes | dict] = deque()
        self.frame: bytes | None = None
        self.wake = asyncio.Event()
        self.closed = False

    def push(self, msg: dict):
        self.reliable.append(msg)
        if len(self.reliable) > MAX_BACKLOG:
            self.closed = True  # hopelessly slow: disconnect, it will reconnect and get a fresh snapshot
        self.wake.set()

    def push_frame(self, data: bytes):
        self.frame = data
        self.wake.set()


class Handle:
    def __init__(self, run_id: str, args: tuple, store: Store, loop: asyncio.AbstractEventLoop):
        self.id, self.store, self.loop = run_id, store, loop
        ctx = mp.get_context("spawn")
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=run_worker, args=(child, *args), daemon=True, name=f"run-{run_id}")
        self.proc.start()
        child.close()
        self.ready = asyncio.Event()
        self.alive = True
        self.clients: set[Client] = set()
        self.recent: deque[dict] = deque(maxlen=500)
        self.last_frame: bytes | None = None
        self.pending: dict[int, asyncio.Future] = {}
        self.next_id = 0
        self.send_lock = threading.Lock()
        self.command_lock = asyncio.Lock()
        with store.tx() as s:
            self.seq = s.scalar(select(func.max(EventRow.seq)).where(EventRow.run_id == run_id)) or 0
        threading.Thread(target=self._read, daemon=True, name=f"reader-{run_id}").start()

    # ---------- reader thread ----------
    def _read(self):
        try:
            while True:
                self._store_and_forward(self.conn.recv())
        except (EOFError, OSError):
            pass
        except Exception:
            log.exception("run reader failed", extra=dict(runId=self.id))
        self._post(self._ended)

    def _post(self, fn, *args):
        try:
            self.loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:
            pass  # the API is shutting down

    def _store_and_forward(self, m):
        kind = m[0]
        if kind == "frame":
            self.seq += 1
            self._post(self._frame, live_message(self.seq, m[1], m[2]))
        elif kind in ("msg", "event"):
            self.seq += 1
            msg = dict(type=m[1], seq=self.seq, simTimeMs=m[2], payload=m[3])
            if kind == "event":
                with self.store.tx() as s:
                    s.add(EventRow(run_id=self.id, seq=self.seq, sim_ms=m[2], type=m[1], payload=m[3]))
                    if m[1] == "run_status":
                        self._set(s, status=m[3]["status"])
            self._post(self._broadcast, msg, kind == "event")
        elif kind == "audit":
            now = utcnow()
            with self.store.tx() as s:
                s.add_all(AuditRow(id=e["id"], run_id=self.id, doc=dict(e, wallTime=now)) for e in m[1])
        elif kind == "metrics":
            with self.store.tx() as s:
                s.get(RunRow, self.id).metrics = m[1]
        elif kind == "reset":
            with self.store.tx() as s:
                s.query(EventRow).filter(EventRow.run_id == self.id).delete()
                s.get(RunRow, self.id).metrics = None
        elif kind == "reply":
            if isinstance(m[3], dict) and "analytics" in m[3]:
                m[3]["seq"] = self.seq  # the pipe is ordered: a snapshot covers every message up to here
            self._post(self._reply, *m[1:])
        elif kind == "ready":
            self._post(self.ready.set)
        elif kind == "crash":
            log.error("run crashed", extra=dict(runId=self.id, trace=m[1]))
            with self.store.tx() as s:
                self._set(s, status="failed", note="The simulation stopped because of an internal error.")

    def _set(self, s, status, note=None):
        row = s.get(RunRow, self.id)
        row.status = status
        row.doc = dict(row.doc, status=status, updatedAt=utcnow())
        if note is not None:
            row.note = note

    # ---------- event loop ----------
    def _broadcast(self, msg, keep):
        if keep:
            self.recent.append(msg)
        for c in self.clients:
            c.push(msg)

    def _frame(self, data):
        self.last_frame = data
        for c in self.clients:
            c.push_frame(data)

    def _reply(self, rid, ok, value):
        fut = self.pending.pop(rid, None)
        if fut and not fut.done():
            fut.set_result(value) if ok else fut.set_exception(CommandError(*value))

    def _ended(self):
        self.alive = False
        self.ready.set()
        for f in self.pending.values():
            if not f.done():
                f.set_exception(CommandError("RUN_STOPPED", "The run is no longer active.", 409))
        self.pending.clear()
        for c in self.clients:
            c.closed = True
            c.wake.set()

    async def call(self, name: str, user="", role="", timeout=15.0, **args):
        await asyncio.wait_for(self.ready.wait(), 60)  # the first start compiles the engine
        if not self.alive:
            raise CommandError("RUN_STOPPED", "The run is no longer active.", 409)
        self.next_id += 1
        fut = self.pending[self.next_id] = self.loop.create_future()
        msg = (self.next_id, name, user, role, args)

        def send():
            with self.send_lock:
                self.conn.send(msg)
        try:
            await asyncio.to_thread(send)
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError as e:
            raise CommandError("TIMEOUT", "The simulation did not answer in time.", 504) from e
        except OSError as e:
            raise CommandError("RUN_STOPPED", "The run is no longer active.", 409) from e

    def stop(self):
        self.proc.terminate()
        self.proc.join(2)


class RunManager:
    def __init__(self, store: Store, data: Path):
        self.store, self.data = store, data
        self.handles: dict[str, Handle] = {}
        self._sandbox: ProcessPoolExecutor | None = None
        self._compare: ProcessPoolExecutor | None = None
        with store.tx() as s:
            for r in s.scalars(select(RunRow).where(RunRow.status.in_(("created", "running", "paused")))):
                r.status, r.note = "failed", "The server stopped while this run was active."
                r.doc = dict(r.doc, status="failed")

    def frame_path(self, run_id: str) -> Path:
        return self.data / "runs" / f"{run_id}.frames"

    def start(self, run: dict, venue: dict, scenario: dict, thresholds: dict, auto_delay) -> Handle:
        live = [h for h in self.handles.values() if h.alive]
        if len(live) >= MAX_LIVE:
            # Free a run that nobody watches and that is not playing: finished ones first, then the oldest.
            order = ("completed", "failed", "created", "paused")
            with self.store.tx() as s:
                free = [(order.index(st), i, h) for i, h in enumerate(live)
                        if not h.clients and (st := s.get(RunRow, h.id).status) in order]
                idle = min(free, key=lambda f: f[:2])[2] if free else None
                if idle and (row := s.get(RunRow, idle.id)).status in ("created", "paused"):
                    row.status, row.note = "failed", "Closed to make room for another run."
                    row.doc = dict(row.doc, status="failed")
            if idle is None:
                raise CommandError("TOO_MANY_RUNS", f"{MAX_LIVE} runs are playing or being watched. Leave or pause one first.", 429)
            self.close(idle.id)
        h = Handle(run["id"], (venue, scenario, thresholds, run, auto_delay, str(self.frame_path(run["id"]))),
                   self.store, asyncio.get_running_loop())
        self.handles[run["id"]] = h
        return h

    def get(self, run_id: str) -> Handle:
        h = self.handles.get(run_id)
        if h is None or not h.alive:
            raise CommandError("RUN_NOT_ACTIVE", "This run is not active. Open it in Replay instead.", 409)
        return h

    def close(self, run_id: str):
        if h := self.handles.pop(run_id, None):
            h.stop()

    @property
    def sandbox_pool(self):
        if self._sandbox is None:
            self._sandbox = ProcessPoolExecutor(4, mp_context=mp.get_context("spawn"))
        return self._sandbox

    @property
    def compare_pool(self):
        if self._compare is None:
            self._compare = ProcessPoolExecutor(max(1, min(6, (mp.cpu_count() or 2) // 2)), mp_context=mp.get_context("spawn"))
        return self._compare

    def shutdown(self):
        for rid in list(self.handles):
            self.close(rid)
        for pool in (self._sandbox, self._compare):
            if pool:
                pool.shutdown(wait=False, cancel_futures=True)

"""One process per live run. Talks to the API over a pipe, so a busy simulation never blocks a request."""
from __future__ import annotations

import time
import traceback
from pathlib import Path

from app.frames import FrameWriter, positions
from engine.compare.runner import fork
from engine.models import Run, Scenario, Thresholds, Venue
from engine.session import CommandError, RunSession
from engine.sim.simulation import DT

SPEEDS = (1, 2, 5)


def run_worker(conn, venue: dict, scenario: dict, thresholds: dict, run: dict, auto_delay: float | None, frame_path: str):
    frames = None
    try:
        def fresh():
            return RunSession(Venue(**venue), Scenario(**scenario), Thresholds(**thresholds), Run(**run), auto_delay)

        s = fresh()
        frames = FrameWriter(Path(frame_path))
        _Loop(conn, s, fresh, frames, frame_path).run()
    except (EOFError, BrokenPipeError, ConnectionResetError):
        pass  # the API went away
    except Exception:
        conn.send(("crash", traceback.format_exc()))
    finally:
        if frames:
            frames.close()


class _Loop:
    def __init__(self, conn, session, fresh, frames, frame_path):
        self.conn, self.s, self.fresh, self.frames, self.frame_path = conn, session, fresh, frames, frame_path
        self.status, self.speed = "created", 1
        self.due = self.last_frame = self.beat = time.perf_counter()
        self.done = False

    def run(self):
        self.flush()
        self.frame()
        self.conn.send(("ready",))
        while not self.done:
            running = self.status == "running"
            now = time.perf_counter()
            wait = min(max(self.due - now, 0), 0.1) if running else 0.1
            while self.conn.poll(wait):
                self.handle(self.conn.recv())
                wait = 0
            now = time.perf_counter()
            if self.status == "running" and now >= self.due:
                self.s.step()
                # If the machine cannot keep up, fall behind smoothly instead of bursting later.
                self.due = max(self.due + DT / self.speed, now - 0.25)
                self.after_step()
            if now - self.beat >= 1:
                self.beat = now
                self.conn.send(("msg", "heartbeat", self.s.sim.ms, dict(status=self.status, speed=self.speed)))

    def after_step(self):
        if self.s.sim.tick % 10 == 0:
            self.analytics()
        if time.perf_counter() - self.last_frame >= 0.1:
            self.frame()
        self.flush()
        if self.s.sim.finished():
            metrics = self.s.finish()
            self.analytics()
            self.frame()
            self.s.audit("run_completed", metrics=metrics.model_dump())
            self.flush()
            self.conn.send(("metrics", metrics.model_dump()))
            self.set_status("completed")

    def analytics(self, record=True):
        a = self.s.analytics()
        ms = self.s.sim.ms
        self.conn.send(("msg", "risk_update", ms, dict(a, announcements=[x.model_dump() for x in self.s.announcements],
                                                       staff=[x.model_dump() for x in self.s.staff.values()])))
        self.conn.send(("msg", "forecast", ms, [f.model_dump() for f in self.s.forecasts.values()]))
        # Growing hazards change shape without a new event.
        self.conn.send(("msg", "incident", ms, [i.model_dump() for i in self.s.sim.incidents]))
        if not record:
            return
        self.frames.write(ms, dict(analytics=a, incidents=[i.model_dump() for i in self.s.sim.incidents if i.active]),
                          positions(*self.s.sim.frame()))

    def frame(self):
        self.last_frame = time.perf_counter()
        self.conn.send(("frame", self.s.sim.ms, positions(*self.s.sim.frame())))

    def flush(self):
        if entries := self.s.drain_audit():
            self.conn.send(("audit", [e.model_dump() for e in entries]))
        for type_, payload in self.s.drain():
            self.conn.send(("event", type_, self.s.sim.ms, payload))

    def set_status(self, status):
        self.status = status
        self.s.run.status = status
        self.conn.send(("event", "run_status", self.s.sim.ms, dict(status=status, speed=self.speed)))

    def handle(self, msg):
        rid, name, user, role, args = msg
        try:
            value = self.dispatch(name, user, role, args)
            self.flush()  # audit entries reach the database before the caller hears back
            self.conn.send(("reply", rid, True, value))
        except CommandError as e:
            self.conn.send(("reply", rid, False, (e.code, e.message, e.http)))

    def dispatch(self, name, user, role, args):
        if name == "snapshot":
            return dict(self.s.snapshot(), status=self.status, speed=self.speed, simTimeMs=self.s.sim.ms)
        if name == "fork":
            return fork(self.s)
        if name == "stop":
            self.done = True
            return None
        if name == "control":
            return self.control(user, **args)
        if self.status == "completed":
            raise CommandError("RUN_FINISHED", "This run has finished.", 409)
        value = self.s.command(name, user, role, args)
        self.flush()
        self.analytics(record=False)  # a paused run must show the effect of a decision too
        return value

    def control(self, user, action, speed=None):
        if action == "speed":
            if speed not in SPEEDS:
                raise CommandError("INVALID_INPUT", "Speed must be 1, 2 or 5.")
            self.speed = speed
            self.set_status(self.status)
        elif action == "reset":
            # Replays depend on one timeline per run, so a reset also restarts the frame file.
            old = self.s._audit_no
            self.frames.close()
            Path(self.frame_path).unlink(missing_ok=True)
            self.frames = FrameWriter(Path(self.frame_path))
            self.s = self.fresh()
            self.s._audit_no = old
            self.conn.send(("reset",))
            self.s.audit("run_reset", user)
            self.set_status("created")
            self.frame()
        elif self.status == "completed":
            raise CommandError("RUN_FINISHED", "This run has finished. Reset it to start again.", 409)
        elif action == "start":
            self.due = time.perf_counter()
            self.s.audit("run_started", user, speed=self.speed)
            self.set_status("running")
        elif action == "pause":
            self.s.audit("run_paused", user)
            self.set_status("paused")
        elif action == "step":
            self.set_status("paused")
            for _ in range(10):
                if not self.s.sim.finished():
                    self.s.step()
                    self.after_step()
            self.frame()
        else:
            raise CommandError("INVALID_INPUT", "Unknown control action.")
        return dict(status=self.status, speed=self.speed, simTimeMs=self.s.sim.ms)

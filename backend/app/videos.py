"""Runs one video count at a time, in its own process: a broken file cannot take the live runs down with it."""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
from pathlib import Path

from app.db.store import Store, VideoRow
from engine.models import Thresholds, Venue, VideoArea
from engine.session import CommandError

log = logging.getLogger("crowdsafe.videos")
FAILED = "The video could not be read. Use an MP4 (H.264) or WebM file."


def check_video(head: bytes):
    """Only MP4, MOV and WebM. Playlist formats could make the decoder open other files or addresses."""
    if head[4:8] != b"ftyp" and head[:4] != b"\x1a\x45\xdf\xa3":
        raise CommandError("UNSUPPORTED_FILE", "Use an MP4, MOV or WebM video.", 415)


def _work(conn, path: str, venue: dict, areas: list, thresholds: dict):
    import cv2

    from engine.video import count
    cv2.setNumThreads(max(1, (os.cpu_count() or 2) // 2))  # leave room for live runs
    try:
        for s in count(path, Venue(**venue), [VideoArea(**a) for a in areas], Thresholds(**thresholds)):
            conn.send(s)
        conn.send(None)
    except (BrokenPipeError, ConnectionResetError):
        pass  # the API went away


class VideoJobs:
    def __init__(self, store: Store, data: Path):
        self.store, self.folder = store, data / "videos"
        self.folder.mkdir(exist_ok=True)
        for f in self.folder.iterdir():  # left behind if the server was killed mid-count
            f.unlink()
        self.doc: dict | None = None
        self.proc = None

    def save(self, doc: dict):
        with self.store.tx() as s:
            s.merge(VideoRow(id=doc["id"], created_at=doc["createdAt"], doc=dict(doc)))

    def run(self, doc: dict, path: Path, venue: dict, thresholds: dict):
        """Blocks until the video is done. The video file is always deleted."""
        ctx, status, error = mp.get_context("spawn"), "failed", FAILED
        conn, child = ctx.Pipe(duplex=False)
        try:
            self.proc = ctx.Process(target=_work, args=(child, str(path), venue, doc["areas"], thresholds), daemon=True)
            self.proc.start()
            child.close()
            while (s := conn.recv()) is not None:
                doc["done"] = s.pop("done")
                doc["samples"].append(s)
            if doc["samples"]:
                status, error = "completed", ""
        except EOFError:
            if doc["samples"]:
                error = "Counting stopped partway through the video."
        except Exception:
            log.exception("video count failed")
            error = "Counting stopped because of an internal error."
        finally:
            conn.close()
            self.proc.join(5)
            path.unlink(missing_ok=True)
            try:
                self.save(dict(doc, status=status, error=error))
            finally:
                self.doc = None  # only now does the count show as finished, so the next one can start at once

    def shutdown(self):
        if self.proc and self.proc.is_alive():
            self.proc.terminate()

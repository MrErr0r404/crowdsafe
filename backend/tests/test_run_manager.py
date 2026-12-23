import asyncio

import pytest

from app import runs
from app.db.store import RunRow, Store
from app.runs import Client, RunManager
from engine.monitor import CommandError


def test_a_slow_viewer_loses_old_pictures_but_no_events():
    async def go():
        c = Client()
        for i in range(3):
            c.push_frame(bytes([i]))
            c.push(dict(seq=i))
        return c
    c = asyncio.run(go())
    assert c.frame == b"\x02" and [m["seq"] for m in c.reliable] == [0, 1, 2] and c.wake.is_set() and not c.closed


def test_a_hopelessly_slow_viewer_is_disconnected(monkeypatch):
    monkeypatch.setattr(runs, "MAX_BACKLOG", 3)

    async def go():
        c = Client()
        for i in range(4):
            c.push(dict(seq=i))
        return c.closed
    assert asyncio.run(go())


def test_runs_do_not_survive_a_restart(tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    with store.tx() as s:
        s.add_all(RunRow(id=st, scenario_id="", venue_id="", status=st, created_at="", doc=dict(status=st), venue_doc={}, scenario_doc={})
                  for st in ("created", "running", "paused", "completed"))
    m = RunManager(store, tmp_path)
    with store.tx() as s:
        rows = {r.id: (r.status, r.doc["status"], bool(r.note)) for r in s.query(RunRow)}
    assert rows.pop("completed") == ("completed", "completed", False)
    assert set(rows.values()) == {("failed", "failed", True)}
    with pytest.raises(CommandError) as e:
        m.get("running")
    assert e.value.code == "RUN_NOT_ACTIVE" and "Replay" in e.value.message
    m.close("running")  # closing something that is not open does nothing
    m.shutdown()

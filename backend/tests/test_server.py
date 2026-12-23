"""What every answer has in common, and what happens at start-up."""
import json
import logging
import os
import time

import pytest
from fastapi.testclient import TestClient

from app.db.store import ComparisonRow, RunRow, Store, VideoRow
from app.main import JsonLog, create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, demo=True)

    @app.post("/api/v1/boom")
    def boom():
        raise RuntimeError("secret detail")
    with TestClient(app, client=("127.0.0.1", 1)) as c:
        yield c


def test_every_answer_has_safe_headers(client):
    for r in (client.get("/api/v1/meta"), client.get("/api/v1/venues"), client.get("/api/v1/nothing")):
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"] and len(r.headers["x-request-id"]) == 12


def test_a_crash_gives_a_plain_error_without_details(client):
    r = client.post("/api/v1/boom")
    assert r.status_code == 500 and r.json()["code"] == "INTERNAL" and r.json()["requestId"] == r.headers["x-request-id"]
    assert "secret" not in r.text


def test_errors_name_the_field_or_the_missing_page(client):
    bad = client.post("/api/v1/auth/demo", json=dict(role="king")).json()
    assert bad["code"] == "INVALID_INPUT" and bad["details"][0]["field"] == "role"
    missing = client.get("/api/v1/nothing")
    assert missing.status_code == 404 and missing.json()["code"] == "NOT_FOUND"


def test_work_cut_off_by_a_stop_is_marked_failed(tmp_path):
    with TestClient(create_app(tmp_path)):
        pass
    store = Store(f"sqlite:///{(tmp_path / 'crowdsafe.db').as_posix()}")
    with store.tx() as s:
        for table, i in ((ComparisonRow, "c"), (VideoRow, "v")):
            s.add_all(table(id=f"{i}{st}", created_at="", doc=dict(status=st, error="")) for st in ("running", "completed"))
        s.add(RunRow(id="live", scenario_id="", venue_id="", status="running", created_at="", doc=dict(status="running"), venue_doc={}, scenario_doc={}))
    with TestClient(create_app(tmp_path)):
        with store.tx() as s:
            assert [(r.doc["status"], bool(r.doc["error"])) for t in (ComparisonRow, VideoRow) for r in s.query(t).order_by(t.id)] == \
                [("completed", False), ("failed", True)] * 2
            assert s.get(RunRow, "live").status == "failed"


def test_old_recordings_are_deleted_and_samples_load_once(tmp_path):
    with TestClient(create_app(tmp_path, demo=True), client=("127.0.0.1", 1)) as c:
        c.post("/api/v1/auth/demo", json=dict(role="viewer"))
        venues = len(c.get("/api/v1/venues").json())
    old, new = tmp_path / "runs/old.frames", tmp_path / "runs/new.frames"
    for f in (old, new):
        f.write_bytes(b"")
    os.utime(old, (0, time.time() - 31 * 86400))
    with TestClient(create_app(tmp_path, demo=True), client=("127.0.0.1", 1)) as c:
        c.post("/api/v1/auth/demo", json=dict(role="viewer"))
        assert len(c.get("/api/v1/venues").json()) == venues >= 2
    assert not old.exists() and new.exists()


def test_log_lines_are_json_with_only_known_fields():
    r = logging.LogRecord("crowdsafe", logging.INFO, "f", 1, "request %s", ("x",), None)
    r.path, r.password = "GET /", "hunter2"
    line = json.loads(JsonLog().format(r))
    assert line["message"] == "request x" and line["path"] == "GET /" and "hunter2" not in str(line)

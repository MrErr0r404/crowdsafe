import json
import struct
import time
from concurrent.futures import CancelledError
from contextlib import contextmanager

import pytest
from conftest import small_scenario, small_venue
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.blueprints import check_blueprint
from app.main import create_app
from engine.session import CommandError

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    app = create_app(tmp_path_factory.mktemp("data"), demo=True)
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        app.state.test_client = c
        yield app


@contextmanager
def role(app, name):
    c = app.state.test_client
    c.cookies.clear()
    if name:
        assert c.post("/api/v1/auth/demo", json=dict(role=name)).status_code == 200
    yield c


@pytest.fixture
def op(app):
    with role(app, "operator") as c:
        yield c


@contextmanager
def live(c, url):
    """The test client cancels the handler on exit, which can race the handler's own clean finish."""
    try:
        with c.websocket_connect(url) as ws:
            yield ws
    except CancelledError:
        pass


def make(c, **scenario):
    v = c.post("/api/v1/venues", json=small_venue().model_dump()).json()
    s = small_scenario(**scenario).model_dump()
    s["venueId"] = v["id"]
    return v, c.post("/api/v1/scenarios", json=s).json()


def wait(fn, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        if x := fn():
            return x
        time.sleep(0.1)
    raise AssertionError("timed out")


def test_sign_in_roles_and_error_shape(app):
    with role(app, None) as c:
        r = c.get("/api/v1/venues")
        assert r.status_code == 401 and set(r.json()) == {"code", "message", "details", "requestId"}
        assert r.headers["x-request-id"] == r.json()["requestId"]
        assert c.post("/api/v1/auth/login", json=dict(name="x", password="y")).status_code == 401
    with role(app, "viewer") as c:
        assert len(c.get("/api/v1/venues").json()) >= 2
        assert c.post("/api/v1/venues", json=small_venue().model_dump()).status_code == 403
        assert c.post("/api/v1/runs", json=dict(scenarioId="peak-egress")).status_code == 403
        c.post("/api/v1/auth/logout")
        assert c.get("/api/v1/auth/me").status_code == 401


def test_password_users(app):
    app.state.store.add_user("asha", "correct horse battery", "supervisor")
    with pytest.raises(ValueError):
        app.state.store.add_user("bo", "short", "viewer")
    with app.state.store.tx() as s:
        raw = s.execute(text("select salt, hash from users where name='asha'")).one()
    assert "correct horse" not in "".join(raw)
    with role(app, None) as c:
        assert c.post("/api/v1/auth/login", json=dict(name="asha", password="wrong")).status_code == 401
        assert c.post("/api/v1/auth/login", json=dict(name="asha", password="correct horse battery")).json()["role"] == "supervisor"


def test_demo_sign_in_is_local_only(tmp_path):
    with TestClient(create_app(tmp_path, demo=True), client=("10.0.0.9", 1)) as c:
        assert c.post("/api/v1/auth/demo", json=dict(role="viewer")).status_code == 403
    with TestClient(create_app(tmp_path, demo=False), client=("127.0.0.1", 1)) as c:
        assert c.post("/api/v1/auth/demo", json=dict(role="viewer")).status_code == 403


def test_venue_lifecycle(app, op):
    v, _ = make(op)
    vid = v["id"]
    assert v["zones"][0]["areaM2"] == 300 and v["exits"][0]["capacityPerMin"] == 180
    assert op.post(f"/api/v1/venues/{vid}/validate").json()["ok"]
    assert op.post(f"/api/v1/venues/{vid}/graph").json()["edges"]
    assert op.post(f"/api/v1/venues/{vid}/audit", json=dict(people=500)).json()["findings"]
    changed = dict(v, name="Renamed")
    saved = op.put(f"/api/v1/venues/{vid}", json=changed).json()
    assert saved["name"] == "Renamed"
    assert op.put(f"/api/v1/venues/{vid}", json=changed).status_code == 409  # stale edit
    assert op.post(f"/api/v1/venues/{vid}/fallback").status_code == 403
    assert op.put(f"/api/v1/venues/{vid}", json=dict(saved, bogus=1)).json()["code"] == "INVALID_INPUT"
    with role(app, "supervisor") as c:
        got = c.post(f"/api/v1/venues/{vid}/fallback").json()
        assert got["fallbackPlan"]["approvedBy"] == "demo-supervisor"
        got["exits"][0]["widthM"] = 1
        assert c.put(f"/api/v1/venues/{vid}", json=got).json()["fallbackPlan"] is None  # approval lapses
        assert c.delete(f"/api/v1/venues/{vid}").status_code == 409
        for s in c.get(f"/api/v1/scenarios?venueId={vid}").json():
            c.delete(f"/api/v1/scenarios/{s['id']}")
        assert c.delete(f"/api/v1/venues/{vid}").json()["ok"]
        assert c.get(f"/api/v1/venues/{vid}").status_code == 404


def test_run_refused_until_scale_is_set(op):
    v = op.post("/api/v1/venues", json=dict(small_venue().model_dump(), metresPerPixel=None)).json()
    s = op.post("/api/v1/scenarios", json=dict(small_scenario().model_dump(), venueId=v["id"])).json()
    r = op.post("/api/v1/runs", json=dict(scenarioId=s["id"]))
    assert r.status_code == 422 and r.json()["code"] == "VENUE_INVALID" and "scale" in r.json()["message"]


def test_blueprint_upload(op):
    v, _ = make(op)
    url = f"/api/v1/venues/{v['id']}/blueprint"
    got = op.post(url, files=dict(file=("../../x.png", PNG))).json()
    r = op.get(got["blueprintUrl"])
    assert r.content == PNG and r.headers["content-type"] == "image/png"
    assert op.post(url, files=dict(file=("x.png", b"MZ exe"))).status_code == 415
    evil = (b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink" onload="a()"><script>a()</script>'
            b'<rect width="5" height="5" style="fill:url(http://e.com/a)" onclick="b()"/><image x:href="http://e.com/p.png"/>'
            b'<foreignObject><iframe/></foreignObject><use x:href="http://e.com/#a"/></svg>')
    body = op.get(op.post(url, files=dict(file=("x.svg", evil))).json()["blueprintUrl"]).text
    assert "<rect" in body
    for bad in ("script", "onload", "onclick", "e.com", "foreignObject", "iframe", "image"):
        assert bad not in body
    bomb = b'<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>'
    assert op.post(url, files=dict(file=("x.svg", bomb))).status_code == 422
    with pytest.raises(CommandError) as e:
        check_blueprint(b"\x89PNG\r\n\x1a\n" + b"0" * (20 * 1024 * 1024))
    assert e.value.http == 413


def test_thresholds_need_supervisor_and_reason(app, op):
    t = op.get("/api/v1/settings/thresholds").json()["current"]
    body = dict(moving=dict(t["moving"], yellow=1.9), standing=t["standing"], reason="Site survey result")
    assert op.put("/api/v1/settings/thresholds", json=body).status_code == 403
    with role(app, "supervisor") as c:
        assert c.put("/api/v1/settings/thresholds", json=dict(body, reason="")).status_code == 422
        assert c.put("/api/v1/settings/thresholds", json=body).json()["version"] == t["version"] + 1
        h = c.get("/api/v1/settings/thresholds").json()
        assert h["current"]["moving"]["yellow"] == 1.9 and h["history"][0]["user"] == "demo-supervisor"


def test_end_to_end(app, op):
    """Create venue, run, block exit, test and approve the plan, finish, replay and export the report."""
    _, sc = make(op, crowdSize=400, distribution=[dict(zoneId="w", share=.8), dict(zoneId="e", share=.2)])
    run = op.post("/api/v1/runs", json=dict(scenarioId=sc["id"])).json()
    url = f"/api/v1/runs/{run['id']}"
    with live(op, f"/ws/v1/runs/{run['id']}") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot" and snap["payload"]["status"] == "created"
        head = ws.receive_bytes()
        magic, _, ms, n = struct.unpack_from("<4sIII", head)
        assert magic == b"CSF1" and n == 400 and len(head) == 16 + 5 * n
        for _ in range(5):
            assert op.post(f"{url}/control", json=dict(action="step")).json()["status"] == "paused"
        key = {"Idempotency-Key": "k1"}
        body = dict(type="exit_blocked", targetId="x1")
        t0 = time.perf_counter()
        a = op.post(f"{url}/incidents", json=body, headers=key).json()
        assert time.perf_counter() - t0 < 2
        assert op.post(f"{url}/incidents", json=body, headers=key).json() == a  # retried, not repeated
        types, plan = set(), None
        while not (plan and "alert" in types and plan["trigger"] == "Exit 1 is blocked"):
            m = ws.receive()
            if m.get("text"):
                m = json.loads(m["text"])
                types.add(m["type"])
                plan = m["payload"] if m["type"] == "plan_proposed" else plan
    assert wait(lambda: not app.state.runs.handles[run["id"]].clients)  # the closed socket left nothing behind
    r = op.post(f"{url}/what-if", json=dict(horizonSec=30, actions=[dict(type="approve_plan", planId=plan["id"])])).json()
    assert r["simulated"] and [x["label"] for x in r["results"]][0] == "Do nothing" and len(r["results"]) == 2
    decision = f"{url}/plans/{plan['id']}/decision"
    assert op.post(decision, json=dict(decision="approve", version=99)).status_code == 409
    with role(app, "viewer") as c:
        assert c.post(decision, json=dict(decision="approve", version=plan["version"])).status_code == 403
    with role(app, "operator") as c:
        got = c.post(decision, json=dict(decision="approve", version=plan["version"]), headers={"Idempotency-Key": "d1"}).json()
        assert got["status"] == "active" and got["decidedBy"] == "demo-operator"
        assert c.post(decision, json=dict(decision="approve", version=plan["version"]), headers={"Idempotency-Key": "d1"}).json() == got
        assert c.post(decision, json=dict(decision="approve", version=plan["version"])).status_code == 409
        # Reconnecting gives the current state at once.
        t0 = time.perf_counter()
        with live(c, f"/ws/v1/runs/{run['id']}?lastSeq=3") as ws:
            snap = ws.receive_json()["payload"]
            assert time.perf_counter() - t0 < 3
            assert any(p["status"] == "active" for p in snap["plans"]) and snap["missed"]
        c.post(f"{url}/control", json=dict(action="speed", speed=5))
        c.post(f"{url}/control", json=dict(action="start"))
        done = wait(lambda: (x := c.get(url).json())["run"]["status"] == "completed" and x["metrics"] and x, 120)
        assert done["metrics"]["notEvacuated"] == 0 and done["metrics"]["exitUse"]["x1"] < 50
        log = c.get(f"{url}/audit-log").json()
        acts = [e["action"] for e in log]
        assert {"incident_reported", "plan_proposed", "plan_approved", "plan_activated", "run_completed"} <= set(acts)
        assert next(e for e in log if e["action"] == "plan_approved")["userId"] == "demo-operator" and log[0]["wallTime"]
        fr = c.get(f"{url}/frames?fromMs=5000&limit=3").json()
        assert [f["simTimeMs"] for f in fr["frames"]] == [5000, 6000, 7000] and fr["lastMs"] > 7000
        assert c.get(f"{url}/events").json()
        rep = c.get(f"{url}/report?format=json").json()
        assert rep["notice"].startswith("Decision support only") and rep["metrics"]["total"] == 400 and rep["auditLog"]
        assert c.get(f"{url}/report?format=pdf").content.startswith(b"%PDF")
        assert c.get(f"{url}/report?format=exe").status_code == 422
        assert c.post(f"{url}/incidents", json=body).status_code == 409
        assert c.post(f"{url}/control", json=dict(action="reset")).json()["status"] == "created"
        assert wait(lambda: c.get(url).json()["metrics"] is None)
    with app.state.store.engine.begin() as con, pytest.raises(Exception, match="append-only"):
        con.execute(text("delete from audit"))
    with role(app, "supervisor") as c:
        assert c.delete(url).json()["ok"] and c.get(url).status_code == 404


def test_comparison(op):
    _, sc = make(op, crowdSize=150)
    c = op.post("/api/v1/comparisons", json=dict(scenarioId=sc["id"], seeds=2)).json()
    done = wait(lambda: (x := op.get(f"/api/v1/comparisons/{c['id']}").json())["status"] != "running" and x, 120)
    assert done["status"] == "completed" and len(done["pairs"]) == 2 and done["summary"]["verdict"]
    assert op.post("/api/v1/comparisons", json=dict(scenarioId="stage-surge")).json()["code"] == "NO_EVACUATION"
    assert op.get("/api/v1/comparisons").json()[0]["id"] == c["id"]


def test_live_channel_says_why_it_closes(app, op):
    with live(op, "/ws/v1/runs/nope") as ws:
        assert ws.receive()["code"] == 4409
    op.cookies.clear()
    with live(op, "/ws/v1/runs/nope") as ws:
        assert ws.receive()["code"] == 4401


def test_idle_runs_make_room_for_new_ones(op):
    _, sc = make(op)
    ids = [op.post("/api/v1/runs", json=dict(scenarioId=sc["id"])).json()["id"] for _ in range(5)]
    first = op.get(f"/api/v1/runs/{ids[0]}").json()
    assert first["run"]["status"] == "failed" and "room" in first["note"] and not first["active"]
    assert op.get(f"/api/v1/runs/{ids[-1]}").json()["active"]


def test_entry_plan_and_its_simulator_check(op):
    v, _ = make(op)
    body = dict(people=500, durationMin=10, lanePerMin=10, maxWaitMin=2, gates=[dict(entranceId="in", lanes=5, share=1)])
    r = op.post(f"/api/v1/venues/{v['id']}/entry-plan", json=body)
    assert r.status_code == 200 and r.json()["gates"][0]["lanesNeeded"] == 5
    sim = op.post(f"/api/v1/venues/{v['id']}/entry-plan/simulate", json=body).json()
    assert sim["people"] == 500 and {z["zoneId"] for z in sim["zones"]} == {"w", "e"}
    assert op.post(f"/api/v1/venues/{v['id']}/entry-plan", json=dict(body, people=0)).status_code == 422


def test_runs_fed_by_real_counts(app, op):
    v, _ = make(op)
    bad = op.post("/api/v1/runs/counts", json=dict(venueId=v["id"], csv="time,zone,count\n0,Roof,5"))
    assert bad.status_code == 422 and "Line 2" in bad.json()["message"]
    run = op.post("/api/v1/runs/counts", json=dict(venueId=v["id"])).json()
    url = f"/api/v1/runs/{run['id']}"
    assert run["source"] == "manual"
    assert op.post(f"{url}/counts", json=dict(counts=[dict(zoneId="w", count=1600)])).json() == dict(ok=True)
    assert op.post(f"{url}/counts", json=dict(counts=[dict(zoneId="roof", count=1)])).status_code == 422
    assert op.post(f"{url}/control", json=dict(action="pause")).status_code == 409  # the real clock cannot stop
    assert op.post(f"{url}/what-if", json=dict(actions=[dict(type="start_evacuation")])).json()["code"] == "NOT_SIMULATED"
    with live(op, f"/ws/v1/runs/{run['id']}") as ws:
        snap = ws.receive_json()["payload"]
        assert snap["analytics"]["state"]["source"] == "manual" and snap["analytics"]["bands"]["w"]["red"] == 4
    alert = wait(lambda: [e["payload"] for e in op.get(f"{url}/events").json() if e["type"] == "alert"])[0]
    assert "High risk" in alert["title"] or "Critical" in alert["title"]
    assert op.post(f"{url}/control", json=dict(action="finish")).status_code == 200
    wait(lambda: op.get(url).json()["run"]["status"] == "completed")
    r = op.get(f"{url}/report").json()
    assert "counts_entered" in [a["action"] for a in r["auditLog"]] and "Seed" not in r["scenario"]
    assert op.get(f"{url}/report?format=pdf").content[:4] == b"%PDF"
    played = op.post("/api/v1/runs/counts", json=dict(venueId=v["id"], csv="time,zone,count\n0,West,30\n5,West,60")).json()
    url = f"/api/v1/runs/{played['id']}"
    op.post(f"{url}/control", json=dict(action="speed", speed=5))
    op.post(f"{url}/control", json=dict(action="start"))
    wait(lambda: op.get(url).json()["run"]["status"] == "completed")
    frames = op.get(f"{url}/frames").json()["frames"]
    assert [f["analytics"]["state"]["remaining"] for f in frames][::14] == [30, 60]
    with role(app, "viewer") as c:
        assert c.post("/api/v1/runs/counts", json=dict(venueId=v["id"])).status_code == 403

import json
import time

import cv2
import numpy as np
import pytest
from conftest import small_venue
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import create_app
from engine.config import PERSON_MODEL, default_thresholds
from engine.models import VideoArea
from engine.video import count, floor_map, measure, sample, to_floor

SQUARE = [(0, 0), (1, 0), (1, 1), (0, 1)]
needs_model = pytest.mark.skipif(not PERSON_MODEL.is_file(), reason="the person detector is not downloaded")


def area(corners=SQUARE, a=10, b=10, zone="w"):
    return VideoArea(zoneId=zone, corners=corners, sideAM=a, sideBM=b)


def film(path, seconds, blank=()):
    """10 frames per second of noise; the seconds in blank are plain black."""
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"VP80"), 10, (160, 120))
    noise = np.random.default_rng(0).integers(0, 255, (12, 16, 3), np.uint8)
    img = cv2.resize(noise, (160, 120), interpolation=cv2.INTER_NEAREST)
    for i in range(seconds * 10):
        out.write(np.zeros_like(img) if i // 10 in blank else img)
    out.release()
    assert path.stat().st_size
    return str(path)


def crowd(n):
    """n people on a 0.45 m lattice in the middle of a 10 m square, in pixels of a 160 x 120 frame."""
    k = int(np.ceil(np.sqrt(n)))
    return np.array([(5 + (i % k - k / 2) * .45, 5 + (i // k - k / 2) * .45) for i in range(n)]).reshape(-1, 2) / 10 * (160, 120)


def test_perspective_maps_corners_and_drops_points_above_the_horizon():
    a = area([(.4, .4), (.6, .4), (1, 1), (0, 1)], 4, 8)
    m = floor_map(a)
    assert np.allclose(to_floor(m, np.array(a.corners), a.corners[0]), [(0, 0), (4, 0), (4, 8), (0, 8)], atol=1e-4)
    assert np.allclose(to_floor(m, np.array([(.5, .7)]), a.corners[0])[0, 0], 2, atol=1e-4)
    assert np.isinf(to_floor(m, np.array([(.5, .05)]), a.corners[0])).all()


def test_count_and_density_use_the_marked_floor_only():
    alone = np.array([(5, 5), (-.5, 5), (np.inf, np.inf)])
    assert measure(alone, area())[0] == 1
    # The person standing just outside still presses on one at the edge.
    n, p95, _ = measure(np.array([(.2, 5), (-.5, 5)]), area())
    assert n == 1 and p95 == pytest.approx(2 / np.pi)
    assert measure(np.empty((0, 2)), area()) == (0, 0, 0)
    n, _, local = measure(crowd(100) / (160, 120) * 10, area())
    assert n == 100 and 4 < local < 6  # one person per 0.45 m square is 4.9/m2


def test_crossed_corners_are_refused():
    with pytest.raises(ValidationError):
        area([(0, 0), (1, 1), (1, 0), (0, 1)])


def test_a_growing_crowd_is_forecast_then_turns_red(tmp_path):
    n = iter(range(0, 200, 4))
    out = list(count(film(tmp_path / "v.webm", 40), small_venue(), [area()], default_thresholds(), lambda img: crowd(next(n))))
    assert [round(s["t"]) for s in out] == list(range(40))
    z = [s["zones"][0] for s in out]
    red = next(i for i, x in enumerate(z) if x["level"] in ("red", "critical"))
    assert any(x["timeToRedSec"] for x in z[:red])
    assert z[-1]["count"] == 156


def test_one_bad_reading_is_ignored_and_a_covered_lens_is_unknown(tmp_path):
    seen = iter([5] * 8 + [120] + [5] * 20)
    out = list(count(film(tmp_path / "v.webm", 20, blank=(14, 15)), small_venue(), [area()], default_thresholds(), lambda img: crowd(next(seen))))
    z = [s["zones"][0] for s in out]
    assert z[8]["count"] == 120 and {x["level"] for i, x in enumerate(z) if i not in (14, 15)} == {"green"}
    assert all(z[i]["level"] == "unknown" and z[i]["count"] is None for i in (14, 15))


def test_a_file_that_is_not_a_video_gives_no_samples(tmp_path):
    (tmp_path / "x").write_bytes(b"\0\0\0\x18ftypmp42" + b"junk" * 50)
    assert list(sample(str(tmp_path / "x"))) == []


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    app = create_app(tmp_path_factory.mktemp("data"), demo=True)
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.post("/api/v1/auth/demo", json=dict(role="supervisor"))
        c.vid = c.post("/api/v1/venues", json=small_venue().model_dump()).json()["id"]
        yield c


def send(c, data, areas=None):
    setup = dict(venueId=c.vid, areas=[a.model_dump() for a in areas or [area()]])
    return c.post("/api/v1/videos", files=dict(file=("gate.webm", data)), data=dict(setup=json.dumps(setup)))


def finish(c, r):
    assert r.status_code == 202, r.text
    end = time.time() + 90
    while (d := c.get(f"/api/v1/videos/{r.json()['id']}").json())["status"] == "running":
        assert time.time() < end
        time.sleep(.2)
    return d


def test_bad_uploads_are_refused(client):
    ok = b"\x1a\x45\xdf\xa3" + b"0" * 20
    assert send(client, b"#EXTM3U\nfile:///etc/passwd").json()["code"] == "UNSUPPORTED_FILE"
    assert send(client, ok, [area(), area()]).json()["code"] == "INVALID_INPUT"
    assert send(client, ok, [area(zone="nowhere")]).json()["code"] == "INVALID_INPUT"
    assert client.post("/api/v1/videos", files=dict(file=("a", ok)), data=dict(setup="{}")).json()["code"] == "INVALID_INPUT"
    client.post("/api/v1/auth/demo", json=dict(role="viewer"))
    assert send(client, ok).status_code == 403
    client.post("/api/v1/auth/demo", json=dict(role="supervisor"))


@needs_model
def test_count_a_video_and_keep_no_footage(client, tmp_path):
    folder = client.app.state.data / "videos"
    r = send(client, open(film(tmp_path / "v.webm", 4), "rb").read())
    assert send(client, b"\x1a\x45\xdf\xa3" + b"0" * 20).json()["code"] == "VIDEO_BUSY"
    d = finish(client, r)
    assert d["status"] == "completed" and len(d["samples"]) == 4
    assert d["samples"][0]["zones"][0]["count"] == 0  # noise contains nobody
    broken = finish(client, send(client, b"\x1a\x45\xdf\xa3" + b"0" * 500))
    assert broken["status"] == "failed" and "could not be read" in broken["error"]
    assert list(folder.iterdir()) == []
    assert len(client.get("/api/v1/videos").json()) == 2
    assert client.delete(f"/api/v1/videos/{d['id']}").status_code == 200
    assert client.get(f"/api/v1/videos/{d['id']}").status_code == 404

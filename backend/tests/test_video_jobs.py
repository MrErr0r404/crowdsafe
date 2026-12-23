"""What happens around a video count. The counting itself is in test_video.py."""
import pytest
from conftest import small_venue

from app.db.store import Store, VideoRow
from app.videos import FAILED, VideoJobs, _work, check_video
from engine.config import default_thresholds
from engine.monitor import CommandError


@pytest.fixture
def jobs(tmp_path):
    return VideoJobs(Store(f"sqlite:///{(tmp_path / 'a.db').as_posix()}"), tmp_path)


def doc(**kw):
    return dict(dict(id="v1", createdAt="", status="running", done=0, samples=[], error="", areas=[]), **kw)


def test_only_real_video_files_are_let_in():
    for head in (b"\0\0\0\x20ftypisom", b"\x1a\x45\xdf\xa3 webm..."):
        check_video(head)
    for head in (b"", b"#EXTM3U\nhttp", b"RIFF....AVI ", b"<svg></svg>.."):
        with pytest.raises(CommandError) as e:
            check_video(head)
        assert e.value.http == 415


def test_an_unreadable_video_fails_cleanly_and_is_deleted(jobs):
    path = jobs.folder / "v1"
    path.write_bytes(b"not a video")
    d = jobs.doc = doc()
    jobs.run(d, path, small_venue().model_dump(), default_thresholds().model_dump())
    assert not path.exists() and jobs.doc is None  # nothing is kept, and the next count can start
    with jobs.store.tx() as s:
        saved = s.get(VideoRow, "v1").doc
    assert saved["status"] == "failed" and saved["error"] in (FAILED, "Counting stopped because of an internal error.")


def test_videos_left_by_a_killed_server_are_removed(jobs, tmp_path):
    (jobs.folder / "left").write_bytes(b"footage")
    VideoJobs(jobs.store, tmp_path)
    assert not list(jobs.folder.iterdir())


class Closed:
    sent = 0

    def send(self, _):
        self.sent += 1
        raise BrokenPipeError


def test_the_counter_stops_quietly_when_the_server_is_gone(tmp_path):
    pipe = Closed()
    _work(pipe, str(tmp_path / "missing.webm"), small_venue().model_dump(), [], default_thresholds().model_dump())
    assert pipe.sent == 1


def test_shutdown_without_a_count_is_harmless(jobs):
    jobs.shutdown()

import socket
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import run  # noqa: E402


def test_work_is_repeated_only_when_its_inputs_change(tmp_path):
    done = []
    for key in ("a", "a", "b"):
        run.once(tmp_path / "stamp", key, lambda: done.append(1))
    assert len(done) == 2


def test_failed_work_is_tried_again(tmp_path):
    with pytest.raises(OSError):
        run.once(tmp_path / "stamp", "a", lambda: (_ for _ in ()).throw(OSError()))
    assert not (tmp_path / "stamp").exists()


def test_a_port_in_use_is_skipped():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert run.free_port(s.getsockname()[1]) > s.getsockname()[1]


class Reply:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self):
        return self.data


@pytest.mark.parametrize("reply", [lambda *a, **k: Reply(b"something else"), lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError("offline"))])
def test_a_wrong_or_failed_model_download_is_never_kept(tmp_path, monkeypatch, capsys, reply):
    monkeypatch.setattr(run, "MODEL", tmp_path / "models/m.onnx")
    monkeypatch.setattr(run.urllib.request, "urlopen", reply)
    run.model()
    assert not list(tmp_path.rglob("m.*")) and "Video counting is off" in capsys.readouterr().out

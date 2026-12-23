import base64

import numpy as np

from app.frames import FrameWriter, live_message, positions, read_frames


def record(path, seconds):
    w = FrameWriter(path)
    for t in range(seconds):
        w.write(t * 1000, dict(analytics=dict(n=t)), positions(np.array([[t, 2]], "<u2"), np.array([35], np.uint8)))
    w.close()


def test_frames_come_back_as_written(tmp_path):
    record(tmp_path / "a.frames", 10)
    frames, last = read_frames(tmp_path / "a.frames", 3000, 2)
    assert [f["simTimeMs"] for f in frames] == [3000, 4000] and last == 9000
    assert frames[0]["analytics"] == dict(n=3)
    assert base64.b64decode(frames[0]["positions"]) == b"\x01\0\0\0" + b"\x03\0\x02\0" + b"\x23"  # 1 person, x 3, y 2, density 3.5


def test_stride_skips_frames_and_a_missing_file_is_empty(tmp_path):
    record(tmp_path / "a.frames", 10)
    assert [f["simTimeMs"] for f in read_frames(tmp_path / "a.frames", 0, 99, 4)[0]] == [0, 4000, 8000]
    assert read_frames(tmp_path / "none.frames", 0, 5) == ([], 0)


def test_a_record_still_being_written_is_left_for_later(tmp_path):
    path = tmp_path / "a.frames"
    record(path, 3)
    path.write_bytes(path.read_bytes()[:-4])
    frames, last = read_frames(path, 0, 99)
    assert [f["simTimeMs"] for f in frames] == [0, 1000] and last == 1000


def test_live_message_header():
    assert live_message(7, 1500, b"xy") == b"CSF1\x07\0\0\0\xdc\x05\0\0xy"

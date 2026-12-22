"""Compressed replay frames: one record per simulated second in a single append-only file per run.

Record: uint32 compressed length, uint32 simTimeMs, then zlib( uint32 json length | json | positions block ).
Positions block (also the live WebSocket binary message, after its header): uint32 n, n x (uint16 x, uint16 y)
in centimetres, n x uint8 local density x 10. Positions are anonymous: they carry no person id.
"""
from __future__ import annotations

import base64
import json
import struct
import zlib
from pathlib import Path


def positions(xy, rho) -> bytes:
    return struct.pack("<I", len(rho)) + xy.tobytes() + rho.tobytes()


def live_message(seq: int, sim_ms: int, block: bytes) -> bytes:
    return struct.pack("<4sII", b"CSF1", seq, sim_ms) + block


class FrameWriter:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = path.open("ab")

    def write(self, sim_ms: int, info: dict, block: bytes):
        meta = json.dumps(info, separators=(",", ":")).encode()
        data = zlib.compress(struct.pack("<I", len(meta)) + meta + block, 5)
        self.f.write(struct.pack("<II", len(data), sim_ms) + data)
        self.f.flush()

    def close(self):
        self.f.close()


def read_frames(path: Path, from_ms: int, limit: int, stride: int = 1) -> tuple[list[dict], int]:
    """Frames from a time onwards, and the time of the last frame in the file."""
    out, last, k = [], 0, 0
    if not path.exists():
        return out, last
    with path.open("rb") as f:
        while len(head := f.read(8)) == 8:
            n, ms = struct.unpack("<II", head)
            take = ms >= from_ms and len(out) < limit and k % stride == 0
            k += ms >= from_ms
            if take:
                data = f.read(n)
                if len(data) < n:
                    break  # the run is still writing this record
                raw = zlib.decompress(data)
                m = struct.unpack_from("<I", raw)[0]
                out.append(dict(simTimeMs=ms, **json.loads(raw[4:4 + m]), positions=base64.b64encode(raw[4 + m:]).decode()))
            else:
                f.seek(n, 1)
            last = ms
    return out, last

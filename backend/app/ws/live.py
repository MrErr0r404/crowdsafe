from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.access import COOKIE
from app.runs import Client
from engine.session import CommandError

router = APIRouter()


@router.websocket("/ws/v1/runs/{rid}")
async def live(ws: WebSocket, rid: str, lastSeq: int = 0):
    st = ws.app.state
    await ws.accept()  # browsers only see a close code after the handshake
    token = ws.cookies.get(COOKIE)
    if not token or st.store.token(token) is None:
        await ws.close(4401, "Sign in to continue.")
        return
    try:
        h = st.runs.get(rid)
    except CommandError as e:
        await ws.close(4409, e.message)
        return
    client = Client()
    try:
        # Join first, then snapshot: nothing can fall between the two.
        h.clients.add(client)
        snap = await h.call("snapshot", timeout=60)
        missed = [m for m in h.recent if lastSeq < m["seq"] <= snap["seq"]] if lastSeq else []
        newer = [m for m in client.reliable if m["seq"] > snap["seq"]]
        client.reliable.clear()
        client.reliable.extend(newer)
        if newer:
            client.wake.set()
        await ws.send_json(dict(type="snapshot", seq=snap["seq"], simTimeMs=snap["simTimeMs"], payload=dict(snap, missed=missed)))
        if h.last_frame:
            client.push_frame(h.last_frame)
        reader = asyncio.create_task(_until_closed(ws))
        writer = asyncio.create_task(_send(ws, client))
        _, rest = await asyncio.wait({reader, writer}, return_when=asyncio.FIRST_COMPLETED)
        for t in rest:
            t.cancel()
        await asyncio.gather(reader, writer, return_exceptions=True)
        if client.closed:
            await ws.close(1013, "Reconnect for a fresh snapshot.")
    except CommandError as e:
        await ws.close(4409, e.message[:120])
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        h.clients.discard(client)


async def _until_closed(ws: WebSocket):
    while True:  # the channel is one-way; commands use the HTTP API
        await ws.receive_text()


async def _send(ws: WebSocket, c: Client):
    while not c.closed:
        await c.wake.wait()
        c.wake.clear()
        while c.reliable and not c.closed:
            await ws.send_json(c.reliable.popleft())
        frame, c.frame = c.frame, None
        if frame:
            await ws.send_bytes(frame)

"""Who may do what: sessions, roles and rate limits."""
from __future__ import annotations

import ipaddress
import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import Cookie, Depends, Request

from engine.monitor import CommandError

COOKIE = "crowdsafe_session"
RANK = {"viewer": 0, "operator": 1, "supervisor": 2}


def current_user(request: Request, token: Annotated[str | None, Cookie(alias=COOKIE)] = None):
    t = request.app.state.store.token(token) if token else None
    if t is None:
        raise CommandError("NOT_SIGNED_IN", "Sign in to continue.", 401)
    return t


def need(role: str):
    def check(user=Depends(current_user)):
        if RANK[user.role] < RANK[role]:
            raise CommandError("FORBIDDEN", f"This action needs the {role} role.", 403)
        return user
    return check


Viewer, Operator, Supervisor = (Depends(need(r)) for r in ("viewer", "operator", "supervisor"))
_hits: dict[tuple, deque] = defaultdict(deque)


def limit(key: tuple, count: int, seconds: float):
    q, now = _hits[key], time.monotonic()
    while q and now - q[0] > seconds:
        q.popleft()
    if len(q) >= count:
        raise CommandError("RATE_LIMITED", "Too many requests. Wait a minute and try again.", 429)
    q.append(now)


def local_client(request: Request) -> bool:
    try:
        return ipaddress.ip_address(request.client.host).is_loopback
    except (ValueError, AttributeError):
        return False

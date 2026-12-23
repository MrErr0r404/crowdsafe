"""Sign in and out."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Request, Response

from app import report as reports
from app.api.access import COOKIE, Viewer, limit, local_client
from app.schemas import requests as rq
from engine import ENGINE_VERSION
from engine.monitor import CommandError

router = APIRouter()


def sign_in(request: Request, response: Response, name: str, role: str):
    token = request.app.state.store.new_token(name, role)
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=request.url.scheme == "https", max_age=12 * 3600)
    return dict(name=name, role=role)


@router.post("/auth/login")
def login(body: rq.Login, request: Request, response: Response):
    limit(("login", request.client.host), 10, 60)
    u = request.app.state.store.check_password(body.name, body.password)
    if u is None:
        raise CommandError("BAD_CREDENTIALS", "The name or password is wrong.", 401)
    return sign_in(request, response, u.name, u.role)


@router.post("/auth/demo")
def demo_login(body: rq.DemoLogin, request: Request, response: Response):
    """Passwordless demo roles. Only from this computer and only while demo mode is on."""
    if not request.app.state.demo or not local_client(request):
        raise CommandError("DEMO_OFF", "Demo sign-in is only available on this computer in demo mode.", 403)
    return sign_in(request, response, f"demo-{body.role}", body.role)


@router.post("/auth/logout")
def logout(request: Request, response: Response, token: Annotated[str | None, Cookie(alias=COOKIE)] = None):
    if token:
        request.app.state.store.drop_token(token)
    response.delete_cookie(COOKIE)
    return dict(ok=True)


@router.get("/auth/me")
def me(user=Viewer):
    return dict(name=user.name, role=user.role)


@router.get("/meta")
def meta(request: Request):
    return dict(engineVersion=ENGINE_VERSION, notice=reports.NOTICE, demo=request.app.state.demo and local_client(request))

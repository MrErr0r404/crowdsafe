from types import SimpleNamespace as Fake

import pytest

from app.api import access
from engine.monitor import CommandError


def test_a_limit_counts_each_user_and_forgets_old_requests(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(access.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(access, "_hits", access.defaultdict(access.deque))
    for _ in range(3):
        access.limit(("login", "a"), 3, 60)
    with pytest.raises(CommandError) as e:
        access.limit(("login", "a"), 3, 60)
    assert e.value.http == 429
    access.limit(("login", "b"), 3, 60)
    now[0] += 61
    access.limit(("login", "a"), 3, 60)


@pytest.mark.parametrize("host, local", [("127.0.0.1", True), ("::1", True), ("192.168.1.20", False), ("testclient", False), (None, False)])
def test_who_counts_as_this_computer(host, local):
    assert access.local_client(Fake(client=Fake(host=host) if host else None)) is local


def test_roles_build_on_each_other():
    allowed = {need: [r for r in access.RANK if _may(need, r)] for need in access.RANK}
    assert allowed == dict(viewer=["viewer", "operator", "supervisor"], operator=["operator", "supervisor"], supervisor=["supervisor"])


def _may(need, role):
    try:
        return bool(access.need(need)(Fake(role=role)))
    except CommandError as e:
        assert e.http == 403
        return False


def test_no_or_unknown_session_is_refused():
    request = Fake(app=Fake(state=Fake(store=Fake(token=lambda t: Fake(name="asha") if t == "good" else None))))
    assert access.current_user(request, "good").name == "asha"
    for token in (None, "", "bad"):
        with pytest.raises(CommandError) as e:
            access.current_user(request, token)
        assert e.value.http == 401

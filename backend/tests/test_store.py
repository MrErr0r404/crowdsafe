import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import store as db
from app.db.store import AuditRow, IdempotencyRow, ScenarioRow, Store, Token


@pytest.fixture
def store(tmp_path):
    return Store(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")


def test_a_session_ends_after_its_time_or_on_sign_out(store, monkeypatch):
    old, new = store.new_token("asha", "viewer", hours=1), store.new_token("ravi", "operator", hours=9)
    assert store.token(old).name == "asha" and store.token("made up") is None
    now = db.time.time()
    monkeypatch.setattr(db.time, "time", lambda: now + 2 * 3600)
    assert store.token(old) is None and store.token(new).role == "operator"
    store.new_token("x", "viewer")
    with store.tx() as s:
        assert s.query(Token).count() == 2  # expired sessions are swept away
    store.drop_token(new)
    assert store.token(new) is None


def test_the_database_never_holds_a_usable_session_or_password(store):
    token = store.new_token("asha", "viewer")
    store.add_user("asha", "correct horse battery", "viewer")
    with store.tx() as s:
        rows = str(s.execute(text("select * from tokens")).all()) + str(s.execute(text("select * from users")).all())
    assert token not in rows and "horse" not in rows


def test_the_audit_log_can_only_grow(store):
    with store.tx() as s:
        s.add(AuditRow(id="1", run_id="r", doc=dict(action="a")))
    for sql in ("update audit set doc = '{}'", "delete from audit"):
        with pytest.raises(IntegrityError, match="append-only"), store.tx() as s:
            s.execute(text(sql))
    with store.tx() as s:
        assert s.query(AuditRow).one().doc == dict(action="a")


def test_a_failed_change_leaves_nothing_behind(store):
    with pytest.raises(IntegrityError), store.tx() as s:
        s.add(AuditRow(id="1", run_id="r", doc={}))
        s.add(ScenarioRow(id="s", venue_id="no such venue", name="", updated_at="", doc={}))
    with store.tx() as s:
        assert not s.query(AuditRow).count()


def test_a_request_key_is_used_once_per_action(store):
    def answer(scope):
        with store.tx() as s:
            s.add(IdempotencyRow(scope=scope, key="k", response={}))
    answer("r1:incident")
    answer("r1:decision")
    with pytest.raises(IntegrityError):
        answer("r1:incident")


def test_two_accounts_cannot_share_a_name(store):
    store.add_user("asha", "correct horse battery", "viewer")
    with pytest.raises(IntegrityError):
        store.add_user("asha", "another long password", "supervisor")

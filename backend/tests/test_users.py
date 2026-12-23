import pytest

from app import users
from app.db.store import Store


@pytest.fixture
def add(tmp_path, monkeypatch):
    monkeypatch.setenv("CROWDSAFE_DATA", str(tmp_path / "new"))
    monkeypatch.delenv("CROWDSAFE_DATABASE_URL", raising=False)

    def run(*argv, password="correct horse battery"):
        monkeypatch.setattr(users.getpass, "getpass", lambda _: password)
        users.main(argv)
        return Store(f"sqlite:///{(tmp_path / 'new/crowdsafe.db').as_posix()}")
    return run


def test_an_added_user_can_sign_in(add, capsys):
    store = add("asha", "supervisor")
    assert store.check_password("asha", "correct horse battery").role == "supervisor"
    assert store.check_password("asha", "wrong") is None
    out = capsys.readouterr().out
    assert "Added asha as supervisor" in out and "horse" not in out


@pytest.mark.parametrize("argv", [(), ("asha",), ("asha", "admin"), ("asha", "viewer", "a password")])
def test_wrong_use_explains_itself(add, argv):
    with pytest.raises(SystemExit, match="adduser <name>"):
        add(*argv)


def test_a_short_password_is_refused(add):
    with pytest.raises(SystemExit, match="at least 10"):
        add("asha", "viewer", password="short")

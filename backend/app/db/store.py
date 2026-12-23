"""SQLite through SQLAlchemy. Plain column types only, so the same schema runs on PostgreSQL."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from contextlib import contextmanager

from sqlalchemy import (JSON, DDL, Column, Float, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, event,
                        select)
from sqlalchemy.orm import Session, declarative_base

from engine.models import utcnow

Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    name = Column(String(64), unique=True, nullable=False)
    role = Column(String(16), nullable=False)
    salt = Column(String(32), nullable=False)
    hash = Column(String(128), nullable=False)
    created_at = Column(String(40), default=utcnow)


class Token(Base):
    __tablename__ = "tokens"
    hash = Column(String(64), primary_key=True)
    name = Column(String(64), nullable=False)
    role = Column(String(16), nullable=False)
    expires = Column(Float, nullable=False)


class VenueRow(Base):
    __tablename__ = "venues"
    id = Column(String(64), primary_key=True)
    name = Column(String(120), nullable=False)
    updated_at = Column(String(40), nullable=False)
    doc = Column(JSON, nullable=False)


class ScenarioRow(Base):
    __tablename__ = "scenarios"
    id = Column(String(64), primary_key=True)
    venue_id = Column(String(64), ForeignKey("venues.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    updated_at = Column(String(40), nullable=False)
    doc = Column(JSON, nullable=False)


class RunRow(Base):
    __tablename__ = "runs"
    id = Column(String(64), primary_key=True)
    scenario_id = Column(String(64), nullable=False, index=True)
    venue_id = Column(String(64), nullable=False, index=True)
    status = Column(String(16), nullable=False)
    created_at = Column(String(40), nullable=False)
    doc = Column(JSON, nullable=False)
    venue_doc = Column(JSON, nullable=False)      # what the run really used, even if the venue changes later
    scenario_doc = Column(JSON, nullable=False)
    metrics = Column(JSON)
    note = Column(Text, default="")


class EventRow(Base):
    """Alerts, incidents, plans and status changes, in order. Feeds replay and reports."""
    __tablename__ = "events"
    run_id = Column(String(64), primary_key=True)
    seq = Column(Integer, primary_key=True, autoincrement=False)
    sim_ms = Column(Integer, nullable=False)
    type = Column(String(24), nullable=False)
    payload = Column(JSON, nullable=False)


class AuditRow(Base):
    __tablename__ = "audit"
    n = Column(Integer, primary_key=True, autoincrement=True)
    id = Column(String(96), unique=True, nullable=False)
    run_id = Column(String(64), nullable=False, index=True)
    doc = Column(JSON, nullable=False)


class ComparisonRow(Base):
    __tablename__ = "comparisons"
    id = Column(String(64), primary_key=True)
    created_at = Column(String(40), nullable=False)
    doc = Column(JSON, nullable=False)


class VideoRow(Base):
    """Counts from a recorded video. The video itself is never kept."""
    __tablename__ = "videos"
    id = Column(String(64), primary_key=True)
    created_at = Column(String(40), nullable=False)
    doc = Column(JSON, nullable=False)


class ThresholdRow(Base):
    __tablename__ = "thresholds"
    version = Column(Integer, primary_key=True, autoincrement=False)
    doc = Column(JSON, nullable=False)
    user = Column(String(64), nullable=False)
    reason = Column(Text, nullable=False)
    created_at = Column(String(40), default=utcnow)


class IdempotencyRow(Base):
    __tablename__ = "idempotency"
    n = Column(Integer, primary_key=True, autoincrement=True)
    scope = Column(String(160), nullable=False)
    key = Column(String(100), nullable=False)
    response = Column(JSON, nullable=False)
    __table_args__ = (UniqueConstraint("scope", "key"),)


# The audit log is append-only at the database level too.
for verb in ("UPDATE", "DELETE"):
    event.listen(AuditRow.__table__, "after_create", DDL(
        f"CREATE TRIGGER audit_no_{verb.lower()} BEFORE {verb} ON audit "
        "BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END").execute_if(dialect="sqlite"))
    event.listen(AuditRow.__table__, "after_create", DDL(
        f"CREATE RULE audit_no_{verb.lower()} AS ON {verb} TO audit DO INSTEAD NOTHING").execute_if(dialect="postgresql"))


class Store:
    def __init__(self, url: str):
        args = {"check_same_thread": False, "timeout": 15} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, connect_args=args)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragmas(con, _):
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(self.engine)

    @contextmanager
    def tx(self):
        with Session(self.engine, expire_on_commit=False) as s, s.begin():
            yield s

    # ---------- users ----------
    def add_user(self, name: str, password: str, role: str):
        if len(password) < 10:
            raise ValueError("use at least 10 characters")
        salt = secrets.token_hex(16)
        with self.tx() as s:
            s.add(User(name=name, role=role, salt=salt, hash=_hash(password, salt)))

    def check_password(self, name: str, password: str) -> User | None:
        with self.tx() as s:
            u = s.scalar(select(User).where(User.name == name))
        # Hash even for unknown names so timing does not reveal which accounts exist.
        ok = hmac.compare_digest(_hash(password, u.salt if u else "00"), u.hash if u else "")
        return u if u and ok else None

    def new_token(self, name: str, role: str, hours: float = 12) -> str:
        token = secrets.token_urlsafe(32)
        with self.tx() as s:
            s.query(Token).filter(Token.expires < time.time()).delete()
            s.add(Token(hash=_digest(token), name=name, role=role, expires=time.time() + hours * 3600))
        return token

    def token(self, token: str) -> Token | None:
        with self.tx() as s:
            t = s.get(Token, _digest(token))
            return t if t and t.expires > time.time() else None

    def drop_token(self, token: str):
        with self.tx() as s:
            s.query(Token).filter(Token.hash == _digest(token)).delete()


def _hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

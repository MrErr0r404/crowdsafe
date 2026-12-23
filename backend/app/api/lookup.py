"""Finds stored things, with a clear error when they are missing or unusable."""
from __future__ import annotations

from sqlalchemy import select

from app.db.store import RunRow, ScenarioRow, ThresholdRow, VenueRow
from engine.config import default_thresholds
from engine.models import Scenario, Thresholds, Venue
from engine.monitor import CommandError
from engine.venue.validate import validate


def find_venue(store, vid) -> Venue:
    with store.tx() as s:
        row = s.get(VenueRow, vid)
    if row is None:
        raise CommandError("NOT_FOUND", "The venue was not found.", 404)
    return Venue(**row.doc)


def valid_venue(store, vid, scenario=None) -> Venue:
    v = find_venue(store, vid)
    r = validate(v, scenario)
    if not r.ok:
        raise CommandError("VENUE_INVALID", "Fix the venue errors first: " +
                           " ".join(f.message for f in r.findings if f.severity == "error"), 422)
    return v


def find_scenario(store, sid) -> Scenario:
    with store.tx() as s:
        row = s.get(ScenarioRow, sid)
    if row is None:
        raise CommandError("NOT_FOUND", "The scenario was not found.", 404)
    return Scenario(**row.doc)


def current_thresholds(store) -> Thresholds:
    with store.tx() as s:
        row = s.scalar(select(ThresholdRow).order_by(ThresholdRow.version.desc()).limit(1))
    return Thresholds(**row.doc) if row else default_thresholds()


def find_run(store, rid) -> RunRow:
    with store.tx() as s:
        row = s.get(RunRow, rid)
    if row is None:
        raise CommandError("NOT_FOUND", "The run was not found.", 404)
    return row

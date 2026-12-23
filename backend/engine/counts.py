"""Crowd counts made by people or read from a CSV file, as a source for the same risk, forecast and alerts."""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator

import numpy as np
from pydantic import ValidationError

from .config import CONFIG
from .models import CrowdState, Run, Thresholds, Venue, ZoneCount, ZoneState
from .monitor import Monitor
from .predict.forecast import Predictor
from .risk.risk import RiskEngine
from .venue.grid import NON_WALKABLE

CFG = CONFIG["counts"]
COLUMNS = {"time", "zone", "count", "densest_per_m2", "in_per_min", "out_per_min"}


def count_zones(venue: Venue):
    return [z for z in venue.zones if z.type not in NON_WALKABLE]


def _seconds(text: str) -> tuple[float, bool]:
    """Seconds, and whether the text was a clock time (hh:mm or hh:mm:ss)."""
    if m := re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?", text):
        if int(m[1]) < 24:
            return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0), True
    elif re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text), False
    raise ValueError("write the time as seconds, hh:mm or hh:mm:ss")


def _number(row: dict, column: str) -> float | None:
    if not (v := row.get(column, "")):
        return None
    if not re.fullmatch(r"\d{1,6}(\.\d+)?", v):
        raise ValueError(f"{column} must be a number, 0 or more")
    return float(v)


def _count(row: dict, names: dict[str, set[str]]) -> ZoneCount:
    zone = names.get(row["zone"].lower(), set())
    if len(zone) != 1:
        raise ValueError(f"zone '{row['zone'][:60]}' " + ("matches two zones: use its id" if zone else "is not in this venue"))
    if not re.fullmatch(r"\d{1,6}", row["count"]):
        raise ValueError("the count must be a whole number, 0 or more")
    densest, into, out = (_number(row, k) for k in ("densest_per_m2", "in_per_min", "out_per_min"))
    try:
        return ZoneCount(zoneId=min(zone), count=int(row["count"]), densest=densest, inPerMin=into, outPerMin=out)
    except ValidationError as e:
        raise ValueError(e.errors()[0]["msg"].removeprefix("Value error, ")) from e


def _header(names: list[str] | None) -> list[str]:
    head = [h.strip().lower() for h in names or []]
    if not {"time", "zone", "count"} <= set(head) or len(set(head)) < len(head):
        raise ValueError("The first line must name the columns time, zone and count, each once.")
    if extra := set(head) - COLUMNS:
        raise ValueError(f"Unknown column: {sorted(extra)[0] or 'one without a name'}. Use only {', '.join(sorted(COLUMNS))}.")
    return head


class _Clock:
    """Turns the time column into seconds that keep rising past midnight."""

    def __init__(self):
        self.day, self.last, self.kind = 0.0, None, None

    def read(self, text: str) -> float:
        t, is_clock = _seconds(text)
        if self.kind not in (None, is_clock):
            raise ValueError("do not mix seconds and clock times")
        if is_clock and self.last is not None and t < self.last - 43200:
            self.day += 86400
        self.kind, self.last = is_clock, t
        return t + self.day


def _rows(lines: csv.DictReader, names: dict[str, set[str]]) -> Iterator[tuple[float, ZoneCount]]:
    clock, seen = _Clock(), set()
    for row in lines:
        if None in row or None in row.values():
            raise ValueError("the number of values does not match the first line")
        row = {k: v.strip() for k, v in row.items()}
        if not any(row.values()):
            continue
        t, c = clock.read(row["time"]), _count(row, names)
        if (t, c.zoneId) in seen:
            raise ValueError("this zone already has a count at this time")
        seen.add((t, c.zoneId))
        yield t, c


def read_csv(text: str, venue: Venue) -> list[tuple[float, ZoneCount]]:
    """Rows as (seconds since the first row, count), in time order. Raises ValueError naming the line at fault."""
    lines = csv.DictReader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
    names: dict[str, set[str]] = {}
    for z in count_zones(venue):
        for k in (z.id, z.name):
            names.setdefault(k.strip().lower(), set()).add(z.id)
    try:
        lines.fieldnames = _header(lines.fieldnames)
        out = []
        try:
            for row in _rows(lines, names):
                out.append(row)
                if len(out) > CFG["maxRows"]:
                    break
        except ValueError as e:
            raise ValueError(f"Line {lines.line_num}: {e}.") from e
    except csv.Error as e:
        raise ValueError(f"Line {lines.line_num}: this is not a valid CSV file.") from e
    if len(out) > CFG["maxRows"]:
        raise ValueError(f"The file has more than {CFG['maxRows']} rows.")
    if not out:
        raise ValueError("The file has no counts.")
    out.sort(key=lambda r: r[0])
    first = out[0][0]
    if out[-1][0] - first > CFG["maxSec"]:
        raise ValueError(f"The counts must cover {CFG['maxSec'] // 3600} hours or less.")
    return [(t - first, c) for t, c in out]


class CountSource:
    """rows: a recorded series to play back. None: people send counts while the clock runs."""

    def __init__(self, venue: Venue, rows: list[tuple[float, ZoneCount]] | None = None):
        self.zones, self.realtime = count_zones(venue), rows is None
        self.rows, self.next, self.tick = rows or [], 0, 0
        self.last: dict[str, tuple[float, ZoneCount]] = {}
        self.end = self.rows[-1][0] + 10 if self.rows else CFG["maxSec"]  # 10 s to judge the last count
        self._reveal()

    @property
    def t(self) -> float:
        return self.tick / 10

    @property
    def ms(self) -> int:
        return self.tick * 100

    def _reveal(self):
        while self.next < len(self.rows) and self.rows[self.next][0] <= self.t:
            t, c = self.rows[self.next]
            self.last[c.zoneId] = (t, c)
            self.next += 1

    def step(self) -> list:
        self.tick += 1
        self._reveal()
        return []

    def add(self, counts: list[ZoneCount]):
        known = {z.id for z in self.zones}
        if bad := next((c.zoneId for c in counts if c.zoneId not in known), None):
            raise ValueError(f"Zone '{bad}' cannot be counted in this venue.")
        self.last.update({c.zoneId: (self.t, c) for c in counts})

    def get_state(self, run_id: str = "") -> CrowdState:
        zones = []
        for z in self.zones:
            at, c = self.last.get(z.id, (self.t, None))
            if c is None:
                zones.append(ZoneState(zoneId=z.id, count=0, densityAvg=0, densityP95=0, densityLocal=0, avgSpeed=0, inflowPerMin=0,
                                       outflowPerMin=0, confidence=0, notMeasured=["count", "hotspot", "speed", "flow", "queue"]))
                continue
            avg = c.count / max(z.areaM2, 1)
            local = max(avg, c.densest or 0)
            flow = c.inPerMin is not None and c.outPerMin is not None
            missing = ["speed", "queue"] + ["hotspot"] * (c.densest is None) + ["flow"] * (not flow)
            zones.append(ZoneState(
                zoneId=z.id, count=c.count, densityAvg=round(avg, 3), densityP95=round(local, 3), densityLocal=round(local, 3),
                avgSpeed=0, inflowPerMin=c.inPerMin if flow else 0, outflowPerMin=c.outPerMin if flow else 0,
                confidence=CFG["confidenceAverageOnly"] if c.densest is None else CFG["confidence"],
                dataAgeSec=round(self.t - at, 1), notMeasured=missing))
        return CrowdState(runId=run_id, simTimeMs=self.ms, source="manual" if self.realtime else "csv", zones=zones,
                          remaining=sum(z.count for z in zones))

    def frame(self):
        return np.zeros((0, 2), np.uint16), np.zeros(0, np.uint8)  # counts have no positions

    def outside_queue(self) -> int:
        return CFG["maxPeople"]  # who is upstream is not known, so the flow forecast must not be capped by it

    def finished(self) -> bool:
        return self.t >= self.end


class CountSession(Monitor):
    """A monitored venue without a simulation: no plans, incidents or guidance."""
    actions = {"ack", "counts"}

    def __init__(self, venue: Venue, thresholds: Thresholds, run: Run, rows: list[tuple[float, ZoneCount]] | None = None):
        super().__init__(venue, thresholds, run, CountSource(venue, rows), RiskEngine(venue, thresholds, {}, CFG["maxAgeSec"]),
                         Predictor({}, {}, CFG["trendSamples"], CFG["trendMinSamples"]))
        self.peak = 0.0
        self._update_analytics()

    def step(self):
        self.source.step()
        if self.source.tick % 10 == 0:
            self._update_analytics()
            self._update_alerts()

    def _update_analytics(self):
        super()._update_analytics()
        self.peak = max([self.peak, *(z.densityLocal for z in self.state.zones)])

    def _raise_alert(self, r, predicted):
        if r.zoneId in self.source.last:  # a zone nobody has counted yet shows as unknown, without an alert
            super()._raise_alert(r, predicted)

    def _cmd_counts(self, user, role, counts):
        counts = [ZoneCount(**c) for c in counts]
        if not self.source.realtime:
            raise ValueError("This run plays a CSV file, so counts cannot be added.")
        if len({c.zoneId for c in counts}) < len(counts):
            raise ValueError("Send one count per zone.")
        self.source.add(counts)
        self.audit("counts_entered", user, counts=[c.model_dump(exclude_none=True) for c in counts])
        self._update_analytics()
        return dict(ok=True)

    def finish(self):
        self._update_analytics()
        self._update_alerts()

    def analytics(self) -> dict:
        n = self.state.remaining
        return dict(super().analytics(), phase="event", release={}, metrics=dict(
            remaining=n, exited=0, total=n, outsideQueue=0, peakDensity=round(self.peak, 2), personSecRed=0,
            reducedMobilityRemaining=0, clearanceSec=None, egressStartSec=None,
            redZones=sum(r.level in ("red", "critical") for r in self.risk)))

import pytest
from conftest import small_venue

from engine.config import default_thresholds
from engine.counts import CountSession, CountSource, read_csv
from engine.models import Run, ZoneCount
from engine.monitor import CommandError
from engine.venue.validate import refresh_derived

HEAD = "time,zone,count"


def venue():
    v = small_venue()
    refresh_derived(v)  # each zone is 300 m2
    return v


def play(rows=None):
    return CountSession(venue(), default_thresholds(), Run(id="r", scenarioId="", source="csv" if rows else "manual"),
                        [(t, ZoneCount(**c)) for t, c in rows] if rows else None)


def run(s, seconds):
    for _ in range(round(seconds * 10)):
        s.step()


def level(s, zone="w"):
    return next(r for r in s.risk if r.zoneId == zone).level


def test_csv_reads_names_ids_clock_times_and_midnight():
    rows = read_csv("\ufeffTime, Zone ,COUNT,densest_per_m2,in_per_min,out_per_min\r\n23:59:30,West,120,2.5,60,30\r\n\r\n00:00:30,e,40,,,\r\n", venue())
    assert [(t, c.zoneId, c.count, c.densest, c.inPerMin) for t, c in rows] == [(0, "w", 120, 2.5, 60), (60, "e", 40, None, None)]
    assert [t for t, _ in read_csv(f"{HEAD}\n90,w,1\n30,w,2", venue())] == [0, 60]  # sorted, from the first count


@pytest.mark.parametrize("text, problem", [
    ("", "first line"), ("zone,count\nw,1", "first line"), (f"{HEAD},phone\n0,w,1,2", "Unknown column: phone"), (HEAD, "no counts"),
    (f"{HEAD}\n0,w,1\n10,Roof,5", "Line 3: zone 'Roof' is not in this venue"), (f"{HEAD}\n0,w,-4", "Line 2: the count"),
    (f"{HEAD}\n0,w,4.5", "whole number"), (f"{HEAD}\nnoon,w,4", "Line 2: write the time"), (f"{HEAD}\n25:00,w,4", "write the time"),
    (f"{HEAD}\n0,w,1\n0,w,2", "already has a count"), (f"{HEAD}\n0,w,1\n10:00,w,2", "do not mix"), (f"{HEAD}\n0,w", "does not match"),
    (f"{HEAD}\n0,w,1\n90000,w,2", "12 hours"), (f"{HEAD},in_per_min\n0,w,1,5", "both"), (f"{HEAD},densest_per_m2\n0,w,1,nan", "must be a number"),
    (f'{HEAD}\n0,"w,1', "CSV"),
])
def test_csv_errors_say_what_is_wrong(text, problem):
    with pytest.raises(ValueError, match=problem):
        read_csv(text, venue())


def test_counts_become_density_and_say_what_is_not_known():
    s = CountSource(venue(), [(0, ZoneCount(zoneId="w", count=600)), (0, ZoneCount(zoneId="e", count=300, densest=4.5, inPerMin=50, outPerMin=20))])
    w, e = s.get_state().zones
    assert (w.densityAvg, w.densityLocal, w.confidence) == (2, 2, .6) and "hotspot" in w.notMeasured and "flow" in w.notMeasured
    assert (e.densityAvg, e.densityLocal, e.inflowPerMin) == (1, 4.5, 50) and set(e.notMeasured) == {"speed", "queue"}


def test_a_zone_is_unknown_until_counted_and_again_when_the_count_is_old():
    s = play()
    run(s, 5)
    assert level(s) == level(s, "e") == "unknown" and not s.alerts and not s.forecasts  # nobody has counted: no alarm
    s.command("counts", "op", "operator", dict(counts=[dict(zoneId="w", count=100)]))
    assert level(s) == "green" and level(s, "e") == "unknown"
    run(s, 121)
    assert level(s) == "unknown"
    a = s.alerts["w:DATA_STALE"]
    assert (a.level, a.status) == ("unknown", "open") and "w" not in s.forecasts
    s.command("counts", "op", "operator", dict(counts=[dict(zoneId="w", count=1500)]))
    run(s, 3)
    assert level(s) == "critical" and a.status == "resolved" and s.alerts["w:CROWDING"].status == "open"


def test_trend_uses_when_people_counted_not_how_often_the_screen_updates():
    s = play([(60 * i, dict(zoneId="w", count=300 + 150 * i)) for i in range(5)])  # 1.0/m2, then +0.5 every minute
    run(s, 119)
    assert s.forecasts["w"].changePerMin == 0  # two counts are not a trend
    run(s, 121)  # 4 min: 3.0/m2 now
    f = s.forecasts["w"]
    assert f.changePerMin == .5 and [h.trend for h in f.horizons] == [3.25, 3.5, 4]
    assert f.timeToRedSec == 120 and f.confidence >= .4
    run(s, 9)
    assert s.forecasts["w"].horizons[0].trend == 3.33  # 9 s have passed since the count: 3 + 0.5 * 39 / 60


def test_a_fast_rise_warns_before_the_zone_is_at_high_risk():
    s = play([(60 * i, dict(zoneId="w", count=c)) for i, c in enumerate((300, 600, 960))])  # 3.2/m2 now, over +1/m2 a minute
    run(s, 122)
    a = s.alerts["w:CROWDING"]
    assert a.predicted and a.level == "yellow" and "high risk expected in" in a.title and level(s) != "red"


def test_given_flow_drives_the_forecast_without_a_trend():
    s = play([(0, dict(zoneId="w", count=900, inPerMin=400, outPerMin=100))])  # 3/m2, +1/m2 a minute
    f = s.forecasts["w"]
    assert [h.flowBalance for h in f.horizons] == [3.5, 4, 5] and f.mainCause == "INFLOW_EXCEEDS_OUTFLOW"


def test_playback_ends_after_the_last_count_and_keeps_alert_history():
    calm, full = dict(zoneId="w", count=100), dict(zoneId="w", count=1600)
    s = play([(0, full), (30, calm), (60, full), (90, calm), (120, calm)])
    run(s, 129)
    assert not s.source.finished()
    run(s, 1)
    assert s.source.finished() and s.finish() is None
    a, b = [x for x in s.snapshot()["alerts"]]
    assert (a["id"], a["status"], b["count"]) == ("a1", "resolved", 2) and a["resolvedMs"] > a["openedMs"]


def test_commands_are_checked():
    s = play()
    for user_role, name, args, http in [("viewer", "counts", dict(counts=[]), 403), ("operator", "propose", {}, 404),
                                        ("operator", "counts", dict(counts=[dict(zoneId="roof", count=1)]), 422),
                                        ("operator", "counts", dict(counts=[dict(zoneId="w", count=-1)]), 422),
                                        ("operator", "counts", dict(counts=[dict(zoneId="w", count=1)] * 2), 422)]:
        with pytest.raises(CommandError) as e:
            s.command(name, "u", user_role, args)
        assert e.value.http == http
    with pytest.raises(CommandError):
        play([(0, dict(zoneId="w", count=1))]).command("counts", "u", "operator", dict(counts=[dict(zoneId="w", count=1)]))

"""Phase 8: schedule validation and next-run maths, including timezones and daylight-saving changes."""

from datetime import datetime, timedelta, timezone

import pytest

from app.proactive.models import Schedule, ScheduleKind
from app.proactive.schedule import ScheduleError, describe_schedule, next_run, normalize_schedule

UTC = timezone.utc
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)  # a Monday


def norm(tz="UTC", now=NOW, **kw):
    return normalize_schedule(Schedule(**kw), tz, now=now, min_interval_minutes=5)


def test_once_naive_time_is_read_in_the_task_timezone_and_stored_in_utc():
    s = norm("Asia/Kolkata", kind="once", at=datetime(2026, 12, 1, 9, 0))
    assert s.at == datetime(2026, 12, 1, 3, 30, tzinfo=UTC)
    assert next_run(s, "Asia/Kolkata", after=NOW) == s.at
    assert next_run(s, "Asia/Kolkata", after=s.at) is None  # never twice


def test_once_in_the_past_is_rejected_but_a_few_seconds_is_tolerated():
    with pytest.raises(ScheduleError, match="already passed"):
        norm(kind="once", at=NOW - timedelta(hours=1))
    assert norm(kind="once", at=NOW - timedelta(seconds=20)).at == NOW - timedelta(seconds=20)


def test_daily_runs_at_local_wall_clock_time():
    s = norm("Asia/Kolkata", kind="daily", time="08:00")
    first = next_run(s, "Asia/Kolkata", after=NOW)  # 17:30 IST now -> tomorrow 08:00 IST
    assert first == datetime(2026, 12, 1, 2, 30, tzinfo=UTC)
    assert next_run(s, "Asia/Kolkata", after=first) == first + timedelta(days=1)


def test_daily_later_today_runs_today():
    s = norm(kind="daily", time="18:15")
    assert next_run(s, "UTC", after=NOW) == datetime(2026, 11, 30, 18, 15, tzinfo=UTC)


def test_weekly_picks_the_next_listed_day():
    s = norm(kind="weekly", time="09:00", days=[2, 4])  # Wed, Fri
    first = next_run(s, "UTC", after=NOW)
    assert first == datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    second = next_run(s, "UTC", after=first)
    assert second == datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
    assert next_run(s, "UTC", after=second) == datetime(2026, 12, 9, 9, 0, tzinfo=UTC)


def test_weekly_needs_valid_days():
    with pytest.raises(ScheduleError, match="at least one day"):
        norm(kind="weekly", time="09:00", days=[])
    with pytest.raises(ScheduleError, match="0 \\(Monday\\)"):
        norm(kind="weekly", time="09:00", days=[7])
    assert norm(kind="weekly", time="9:05", days=[4, 1, 1]).days == [1, 4]


def test_interval_has_a_minimum_and_steps_from_its_anchor():
    with pytest.raises(ScheduleError, match="every 5 minutes"):
        norm(kind="interval", every_minutes=1)
    s = norm(kind="interval", every_minutes=30)
    assert s.start_at == NOW + timedelta(minutes=30)
    assert next_run(s, "UTC", after=NOW) == s.start_at
    # long after the anchor: the next slot on the grid, never a burst of missed ones
    assert next_run(s, "UTC", after=NOW + timedelta(hours=5, minutes=1)) == NOW + timedelta(hours=5, minutes=30)


def test_end_at_stops_the_schedule():
    s = norm(kind="daily", time="13:00", end_at=NOW + timedelta(days=1, hours=2))
    first = next_run(s, "UTC", after=NOW)
    assert first == datetime(2026, 11, 30, 13, 0, tzinfo=UTC)
    assert next_run(s, "UTC", after=first) == datetime(2026, 12, 1, 13, 0, tzinfo=UTC)
    assert next_run(s, "UTC", after=datetime(2026, 12, 1, 13, 0, tzinfo=UTC)) is None
    with pytest.raises(ScheduleError, match="end time"):
        norm(kind="daily", time="13:00", end_at=NOW - timedelta(minutes=1))


def test_bad_inputs_have_clear_errors():
    with pytest.raises(ScheduleError, match="Unknown timezone"):
        norm("Mars/Olympus", kind="daily", time="08:00")
    with pytest.raises(ScheduleError, match="08:30"):
        norm(kind="daily", time="8am")
    with pytest.raises(ScheduleError, match="'at'"):
        norm(kind="once")
    with pytest.raises(ScheduleError, match="every_minutes"):
        norm(kind="interval")


def test_daily_keeps_local_time_across_spring_forward():
    tz = "America/New_York"  # 2026-03-08: 02:00 -> 03:00
    s = norm(tz, now=datetime(2026, 3, 6, 12, tzinfo=UTC), kind="daily", time="08:00")
    before = next_run(s, tz, after=datetime(2026, 3, 7, 0, tzinfo=UTC))
    after = next_run(s, tz, after=before)
    assert before == datetime(2026, 3, 7, 13, 0, tzinfo=UTC)  # 08:00 EST
    assert after == datetime(2026, 3, 8, 12, 0, tzinfo=UTC)  # 08:00 EDT


def test_time_inside_the_skipped_hour_still_runs_once():
    tz = "America/New_York"
    s = norm(tz, now=datetime(2026, 3, 6, 12, tzinfo=UTC), kind="daily", time="02:30")
    run = next_run(s, tz, after=datetime(2026, 3, 8, 5, tzinfo=UTC))
    assert run == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)  # the moment just after the change (03:30 EDT)
    assert next_run(s, tz, after=run) == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)


def test_ambiguous_time_at_fall_back_runs_once():
    tz = "America/New_York"  # 2026-11-01: 02:00 -> 01:00
    s = norm(tz, now=datetime(2026, 10, 30, 12, tzinfo=UTC), kind="daily", time="01:30")
    run = next_run(s, tz, after=datetime(2026, 11, 1, 4, tzinfo=UTC))
    assert run == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)  # first 01:30 (EDT)
    assert next_run(s, tz, after=run) == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)  # next day, EST


def test_describe():
    assert describe_schedule(norm(kind="daily", time="08:00"), "UTC") == "Daily at 08:00 (UTC)"
    assert describe_schedule(norm(kind="weekly", time="09:00", days=[0, 1, 2, 3, 4]), "UTC") == "Weekdays at 09:00 (UTC)"
    assert describe_schedule(norm(kind="weekly", time="09:00", days=[0, 3]), "UTC") == "Every Mon, Thu at 09:00 (UTC)"
    assert describe_schedule(norm(kind="interval", every_minutes=120), "UTC") == "Every 2 hours"
    assert describe_schedule(norm(kind="interval", every_minutes=45), "UTC") == "Every 45 minutes"
    once = norm("Europe/London", kind="once", at=datetime(2026, 12, 25, 9, 0))
    assert describe_schedule(once, "Europe/London") == "Once on Fri 25 Dec 2026 at 09:00 (Europe/London)"
    assert ScheduleKind.ONCE.value == "once"

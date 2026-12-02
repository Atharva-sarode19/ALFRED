"""
Schedule maths for proactive tasks (pure functions, no I/O).

All stored moments are timezone-aware UTC. Times of day ("08:00 every weekday") are wall-clock times in the task's
IANA timezone, so a daily 08:00 stays at 08:00 local across daylight-saving changes. On the day clocks spring
forward, a time inside the skipped hour runs at the equivalent moment just after the change; on the day they fall
back, an ambiguous time runs once, at its first occurrence.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.proactive.models import WEEKDAYS, Schedule, ScheduleKind

_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
MAX_INTERVAL_MINUTES = 60 * 24 * 7


class ScheduleError(ValueError):
    """The schedule cannot be used as given (message is safe to show)."""


def resolve_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError(f"Unknown timezone '{name}'. Use an IANA name such as 'Europe/London' or 'Asia/Kolkata'.") from exc


def parse_time_of_day(value: str | None) -> time:
    match = _TIME.match((value or "").strip())
    if not match:
        raise ScheduleError("A time of day must look like 08:30 (24-hour clock).")
    return time(int(match.group(1)), int(match.group(2)))


def to_utc(moment: datetime, zone: ZoneInfo) -> datetime:
    """A naive time is read in `zone`; the result is aware UTC without microseconds."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone)
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def normalize_schedule(
    schedule: Schedule,
    tz_name: str,
    *,
    now: datetime,
    min_interval_minutes: int = 5,
    require_future: bool = True,
) -> Schedule:
    """Validate a schedule and return it with every moment in UTC. Raises ScheduleError."""
    zone = resolve_zone(tz_name)
    data = schedule.model_copy(deep=True)
    if data.end_at is not None:
        data.end_at = to_utc(data.end_at, zone)
        if data.end_at <= now:
            raise ScheduleError("The end time has already passed.")

    if data.kind == ScheduleKind.ONCE:
        if data.at is None:
            raise ScheduleError("A one-time task needs the date and time to run ('at').")
        data.at = to_utc(data.at, zone)
        if require_future and data.at < now - timedelta(minutes=1):
            local = now.astimezone(zone)
            raise ScheduleError(f"That time has already passed (it is now {local:%Y-%m-%d %H:%M} in {tz_name}).")
        data.time, data.days, data.every_minutes, data.start_at = None, [], None, None
    elif data.kind in (ScheduleKind.DAILY, ScheduleKind.WEEKLY):
        data.time = parse_time_of_day(data.time).strftime("%H:%M")
        if data.kind == ScheduleKind.WEEKLY:
            days = sorted(set(data.days))
            if not days:
                raise ScheduleError("A weekly task needs at least one day.")
            if any(d < 0 or d > 6 for d in days):
                raise ScheduleError("Days are numbered 0 (Monday) to 6 (Sunday).")
            data.days = days
        else:
            data.days = []
        data.at, data.every_minutes, data.start_at = None, None, None
    else:  # interval
        if data.every_minutes is None:
            raise ScheduleError("A repeating task needs 'every_minutes'.")
        if data.every_minutes < min_interval_minutes:
            raise ScheduleError(f"Repeating tasks can run at most every {min_interval_minutes} minutes.")
        if data.every_minutes > MAX_INTERVAL_MINUTES:
            raise ScheduleError("Repeating tasks must run at least once a week; use a weekly schedule instead.")
        data.start_at = to_utc(data.start_at, zone) if data.start_at else now + timedelta(minutes=data.every_minutes)
        data.at, data.time, data.days = None, None, []
    return data


def next_run(schedule: Schedule, tz_name: str, *, after: datetime) -> datetime | None:
    """The first run strictly after `after` (aware), or None when the schedule has no further run."""
    after = after.astimezone(timezone.utc)
    found = _next(schedule, resolve_zone(tz_name), after)
    if found is not None and schedule.end_at is not None and found > schedule.end_at:
        return None
    return found


def _next(schedule: Schedule, zone: ZoneInfo, after: datetime) -> datetime | None:
    if schedule.kind == ScheduleKind.ONCE:
        return schedule.at if schedule.at is not None and schedule.at > after else None

    if schedule.kind == ScheduleKind.INTERVAL:
        assert schedule.every_minutes and schedule.start_at
        step = timedelta(minutes=schedule.every_minutes)
        if schedule.start_at > after:
            return schedule.start_at
        elapsed = (after - schedule.start_at) // step
        return schedule.start_at + (elapsed + 1) * step

    at = parse_time_of_day(schedule.time)
    day: date = after.astimezone(zone).date()
    for offset in range(0, 9):
        candidate_day = day + timedelta(days=offset)
        if schedule.kind == ScheduleKind.WEEKLY and candidate_day.weekday() not in schedule.days:
            continue
        candidate = datetime.combine(candidate_day, at, tzinfo=zone).astimezone(timezone.utc)
        if candidate > after:
            return candidate
    return None  # pragma: no cover - a valid weekly schedule always has a day within 8 days


def describe_schedule(schedule: Schedule, tz_name: str) -> str:
    """'Daily at 08:00 (Asia/Kolkata)', 'Every 30 minutes', ... for traces, the tool and the API."""
    zone = resolve_zone(tz_name)
    if schedule.kind == ScheduleKind.ONCE and schedule.at:
        local = schedule.at.astimezone(zone)
        return f"Once on {local:%a %d %b %Y} at {local:%H:%M} ({tz_name})"
    if schedule.kind == ScheduleKind.DAILY:
        return f"Daily at {schedule.time} ({tz_name})"
    if schedule.kind == ScheduleKind.WEEKLY:
        days = schedule.days
        if days == [0, 1, 2, 3, 4]:
            return f"Weekdays at {schedule.time} ({tz_name})"
        if days == [5, 6]:
            return f"Weekends at {schedule.time} ({tz_name})"
        return f"Every {', '.join(WEEKDAYS[d].capitalize() for d in days)} at {schedule.time} ({tz_name})"
    minutes = schedule.every_minutes or 0
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"Every {hours} hour{'s' if hours != 1 else ''}"
    return f"Every {minutes} minutes"

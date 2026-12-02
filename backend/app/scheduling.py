"""
Spoken confirmations for reminders and scheduled tasks.

Pure and dependency-free (standard library only, objects are read by attribute) so it is trivially testable.
It is called only AFTER the backend has saved or scheduled the item, so a confirmation can never describe
something that did not happen.

A confirmation is a small dict:

    {"key": "reminder:42", "kind": "reminder", "id": "42", "text": "Certainly. I've set a reminder ...",
     "when": "2026-12-03T19:00:00+05:30"}

`key` is derived from the stored item's id, so the same item always has the same key: the browser uses it to
say each confirmation at most once, however many times the response is delivered or retried.

The time is always spoken in the user's configured timezone (the one passed in), never in whatever timezone the
model happened to put in the tool call.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

KIND_REMINDER = "reminder"
KIND_TASK = "task"

_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MAX_SUBJECT = 90

# A reminder title that starts with one of these reads naturally after "to" ("to call the doctor").
_VERBS = frozenset(
    (
        "submit send call text email message buy get pick take bring pay book cancel renew check review finish "
        "complete write read study practice practise prepare print sign fill file upload download return clean "
        "wash cook eat drink walk run exercise stretch meditate sleep wake water feed charge update backup reply "
        "respond follow remember schedule plan join attend visit meet leave go start stop turn lock order post "
        "publish share ask tell drop collect fix test deploy push pull merge refill ring watch pack set take "
        "see do make have give open close pay renew move switch put wear catch"
    ).split()
)


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _aware_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def spoken_clock(local: datetime) -> str:
    """'7 PM', '9:30 AM', 'noon', 'midnight'."""
    hour, minute = local.hour, local.minute
    if minute == 0 and hour == 0:
        return "midnight"
    if minute == 0 and hour == 12:
        return "noon"
    suffix = "AM" if hour < 12 else "PM"
    display = hour % 12 or 12
    return f"{display} {suffix}" if minute == 0 else f"{display}:{minute:02d} {suffix}"


def spoken_when(moment: datetime, tz_name: str, now: datetime | None = None) -> str:
    """
    A moment as ALFRED says it, in `tz_name`: '7 PM' (today), 'tomorrow at 9 AM', 'Friday at 9 AM' (within the
    coming week), otherwise '5 December at 9 AM' (with the year when it is not the current one).
    """
    zone = _zone(tz_name)
    local = _aware_utc(moment).astimezone(zone)
    today = _aware_utc(now or datetime.now(timezone.utc)).astimezone(zone).date()
    clock = spoken_clock(local)
    days_ahead = (local.date() - today).days
    if days_ahead == 0:
        return clock
    if days_ahead == 1:
        return f"tomorrow at {clock}"
    if 1 < days_ahead < 7:
        return f"{_WEEKDAY_NAMES[local.weekday()]} at {clock}"
    year = f" {local.year}" if local.year != today.year else ""
    return f"{local.day} {local:%B}{year} at {clock}"


def _tidy(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().rstrip(".!?,;:")


def _truncate(text: str, limit: int = _MAX_SUBJECT) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def spoken_subject(title: str | None) -> str:
    """'Call the doctor' -> 'to call the doctor'; 'doctor appointment' -> 'about doctor appointment'."""
    core = _tidy(title)
    core = re.sub(r"^(please\s+)?remind me\s+(to\s+|about\s+|that\s+)?", "", core, flags=re.IGNORECASE)
    core = re.sub(r"^reminder:\s*", "", core, flags=re.IGNORECASE)
    if not core:
        return ""
    core = _truncate(core)
    lowered = core[0].lower() + core[1:]
    if re.match(r"^to\s+", lowered):
        return lowered
    if re.match(r"^(about|that|for)\s+", lowered):
        return lowered
    first = lowered.split(" ")[0]
    return f"to {lowered}" if first in _VERBS else f"about {lowered}"


def _payload(kind: str, item_id: Any, text: str, when: datetime | None) -> dict[str, Any]:
    return {
        "key": f"{kind}:{item_id}",
        "kind": kind,
        "id": str(item_id),
        "text": text,
        "when": _aware_utc(when).isoformat(timespec="seconds") if when is not None else None,
    }


def reminder_confirmation(row: dict[str, Any], tz_name: str, now: datetime | None = None) -> dict[str, Any]:
    """
    For a reminder row as stored (`id`, `title`, `due_at` ISO UTC). "Certainly. I've set a reminder for 7 PM to
    call the doctor."
    """
    due = datetime.fromisoformat(str(row["due_at"]))
    when = spoken_when(due, tz_name, now)
    subject = spoken_subject(row.get("title"))
    text = f"Certainly. I've set a reminder for {when}"
    text += f" {subject}." if subject else "."
    return _payload(KIND_REMINDER, row["id"], text, due)


def _value(obj: Any) -> Any:
    """An Enum member's value, or the object itself."""
    return getattr(obj, "value", obj)


def _recurrence(schedule: Any, tz_name: str, now: datetime | None) -> str | None:
    """'every day at 8 AM', 'every Monday, Wednesday and Friday at 8 AM', 'every 30 minutes'; None for a one-off."""
    kind = _value(getattr(schedule, "kind", None))
    if kind == "daily" and getattr(schedule, "time", None):
        return f"every day at {_clock_from_hhmm(schedule.time)}"
    if kind == "weekly" and getattr(schedule, "time", None):
        days = sorted(set(getattr(schedule, "days", None) or []))
        at = _clock_from_hhmm(schedule.time)
        if days == [0, 1, 2, 3, 4]:
            return f"every weekday at {at}"
        if days == [5, 6]:
            return f"every weekend at {at}"
        names = [_WEEKDAY_NAMES[d] for d in days if 0 <= d < 7]
        if not names:
            return f"every week at {at}"
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f"every {joined} at {at}"
    if kind == "interval":
        minutes = int(getattr(schedule, "every_minutes", 0) or 0)
        if minutes and minutes % 60 == 0:
            hours = minutes // 60
            return "every hour" if hours == 1 else f"every {hours} hours"
        if minutes:
            return "every minute" if minutes == 1 else f"every {minutes} minutes"
    return None


def _clock_from_hhmm(value: str) -> str:
    hour, minute = (int(part) for part in value.split(":")[:2])
    return spoken_clock(datetime(2000, 1, 1, hour, minute))


def task_confirmation(task: Any, tz_name: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """
    For a proactive task (read by attribute: `id`, `name`, `mode`, `instructions`, `schedule`, `next_run_at`,
    `timezone`). A reminder-style (notify-only) task is confirmed like a reminder; any other task as "The task
    ... has been scheduled ...".
    """
    zone_name = tz_name or getattr(task, "timezone", None) or "UTC"
    schedule = getattr(task, "schedule", None)
    next_run = getattr(task, "next_run_at", None)
    repeats = _recurrence(schedule, zone_name, now) if schedule is not None else None
    notify = _value(getattr(task, "mode", None)) == "notify"

    when_moment = next_run
    if when_moment is None and schedule is not None and getattr(schedule, "at", None) is not None:
        when_moment = schedule.at
    one_off = spoken_when(when_moment, zone_name, now) if when_moment is not None and repeats is None else None

    if notify:
        subject = spoken_subject(getattr(task, "instructions", None)) or spoken_subject(getattr(task, "name", None))
        suffix = f" {subject}" if subject else ""
        if repeats:
            text = f"Certainly. I've set a reminder {repeats}{suffix}."
        elif one_off:
            text = f"Certainly. I've set a reminder for {one_off}{suffix}."
        else:
            text = "Certainly. Your reminder has been scheduled successfully."
    else:
        name = _truncate(_tidy(getattr(task, "name", None)))
        label = f"The task {name}" if name else "The task"
        if repeats:
            text = f"{label} has been scheduled to run {repeats}."
        elif one_off:
            text = f"{label} has been scheduled for {one_off}."
        else:
            text = f"{label} has been scheduled successfully."
    return _payload(KIND_TASK, getattr(task, "id", "task"), text, when_moment if isinstance(when_moment, datetime) else None)

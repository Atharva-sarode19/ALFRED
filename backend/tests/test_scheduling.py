"""Spoken scheduling confirmations: the wording, the user's timezone, and a stable key per stored item.

`app.scheduling` is pure (standard library only), so these need no database, key or network."""

from datetime import datetime, timezone
from types import SimpleNamespace as NS

from app.scheduling import reminder_confirmation, spoken_clock, spoken_subject, spoken_when, task_confirmation

IST = "Asia/Kolkata"  # UTC+5:30, no daylight saving
NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)  # 13:30 in Kolkata, Wednesday


def reminder(due_utc, title="Call the doctor", rid=7):
    return {"id": rid, "title": title, "due_at": due_utc}


def test_a_reminder_today_is_confirmed_like_the_example():
    c = reminder_confirmation(reminder("2026-12-02T13:30:00+00:00"), IST, NOW)  # 19:00 in Kolkata
    assert c["text"] == "Certainly. I've set a reminder for 7 PM to call the doctor."
    assert c["key"] == "reminder:7" and c["kind"] == "reminder" and c["id"] == "7"
    assert c["when"] == "2026-12-02T13:30:00+00:00"


def test_the_time_is_spoken_in_the_configured_timezone_not_utc():
    due = "2026-12-03T03:30:00+00:00"
    assert "tomorrow at 9 AM" in reminder_confirmation(reminder(due), IST, NOW)["text"]
    assert "tomorrow at 3:30 AM" in reminder_confirmation(reminder(due), "UTC", NOW)["text"]
    # 03:30 UTC on the 3rd is 19:30 on the 2nd in Los Angeles (UTC-8): still "today" there.
    assert "for 7:30 PM to" in reminder_confirmation(reminder(due), "America/Los_Angeles", NOW)["text"]


def test_day_phrases():
    assert spoken_when(datetime(2026, 12, 2, 13, 30, tzinfo=timezone.utc), IST, NOW) == "7 PM"
    assert spoken_when(datetime(2026, 12, 3, 3, 30, tzinfo=timezone.utc), IST, NOW) == "tomorrow at 9 AM"
    assert spoken_when(datetime(2026, 12, 5, 4, 0, tzinfo=timezone.utc), IST, NOW) == "Saturday at 9:30 AM"
    assert spoken_when(datetime(2026, 12, 25, 18, 30, tzinfo=timezone.utc), IST, NOW) == "26 December at midnight"
    assert spoken_when(datetime(2027, 1, 10, 6, 30, tzinfo=timezone.utc), IST, NOW) == "10 January 2027 at noon"


def test_the_local_date_decides_today_and_tomorrow_across_midnight():
    # 23:30 UTC on the 2nd is already 05:00 on the 3rd in Kolkata.
    assert spoken_when(datetime(2026, 12, 2, 23, 30, tzinfo=timezone.utc), IST, NOW) == "tomorrow at 5 AM"


def test_clock_wording():
    assert [spoken_clock(datetime(2000, 1, 1, h, m)) for h, m in ((0, 0), (0, 5), (9, 0), (12, 0), (12, 30), (19, 45))] == [
        "midnight", "12:05 AM", "9 AM", "noon", "12:30 PM", "7:45 PM",
    ]


def test_subject_reads_naturally():
    assert spoken_subject("Call the doctor") == "to call the doctor"
    assert spoken_subject("remind me to take the pills.") == "to take the pills"
    assert spoken_subject("doctor appointment") == "about doctor appointment"
    assert spoken_subject("") == ""
    assert len(spoken_subject("call " + "x" * 400)) < 120


def test_a_reminder_without_a_title_still_confirms():
    assert reminder_confirmation(reminder("2026-12-03T03:30:00+00:00", title="  "), IST, NOW)["text"] == (
        "Certainly. I've set a reminder for tomorrow at 9 AM."
    )


def test_the_key_depends_only_on_the_stored_item():
    one = reminder_confirmation(reminder("2026-12-03T03:30:00+00:00"), IST, NOW)
    again = reminder_confirmation(reminder("2026-12-03T03:30:00+00:00"), IST, NOW)
    other = reminder_confirmation(reminder("2026-12-03T03:30:00+00:00", rid=8), IST, NOW)
    assert one["key"] == again["key"] != other["key"]


def task(**over):
    base = dict(id="abc", name="Morning briefing", mode="agent", instructions="weather in Pune", timezone=IST,
                next_run_at=datetime(2026, 12, 3, 2, 30, tzinfo=timezone.utc),
                schedule=NS(kind="daily", time="08:00", days=[], every_minutes=None, at=None))
    base.update(over)
    return NS(**base)


def test_task_confirmations():
    assert task_confirmation(task(), IST, NOW)["text"] == "The task Morning briefing has been scheduled to run every day at 8 AM."
    weekly = task(schedule=NS(kind="weekly", time="08:00", days=[0, 2, 4], every_minutes=None, at=None))
    assert "every Monday, Wednesday and Friday at 8 AM" in task_confirmation(weekly, IST, NOW)["text"]
    weekdays = task(schedule=NS(kind="weekly", time="18:00", days=[0, 1, 2, 3, 4], every_minutes=None, at=None))
    assert "every weekday at 6 PM" in task_confirmation(weekdays, IST, NOW)["text"]
    interval = task(schedule=NS(kind="interval", time=None, days=[], every_minutes=120, at=None))
    assert "every 2 hours" in task_confirmation(interval, IST, NOW)["text"]
    at = datetime(2026, 12, 3, 3, 30, tzinfo=timezone.utc)
    once = task(next_run_at=at, schedule=NS(kind="once", time=None, days=[], every_minutes=None, at=at))
    assert task_confirmation(once, IST, NOW)["text"] == "The task Morning briefing has been scheduled for tomorrow at 9 AM."
    assert task_confirmation(once, IST, NOW)["key"] == "task:abc"


def test_a_notify_only_task_is_confirmed_as_a_reminder():
    at = datetime(2026, 12, 3, 3, 30, tzinfo=timezone.utc)
    notify = task(mode="notify", instructions="Drink water", next_run_at=at,
                  schedule=NS(kind="once", time=None, days=[], every_minutes=None, at=at))
    assert task_confirmation(notify, IST, NOW)["text"] == "Certainly. I've set a reminder for tomorrow at 9 AM to drink water."


def test_a_task_without_a_schedule_falls_back_to_a_plain_confirmation():
    monitor = task(schedule=None, next_run_at=None, name="Temperature alert")
    assert task_confirmation(monitor, IST, NOW)["text"] == "The task Temperature alert has been scheduled successfully."

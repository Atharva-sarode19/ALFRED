"""Plain reminders (the `reminders` tool / POST /api/reminders) produce one spoken notification when they come due,
and notify-only scheduled tasks are flagged for speech. In-memory fakes only: no database, key or network."""

from datetime import timedelta

from app.proactive.models import RunMode, Schedule, TaskSpec
from tests.proactive_helpers import make_service, settle


class FakeSQLite:
    """The slice of SQLiteStore the reminder bridge uses: `run(fn, *args)` and `list_reminders`."""

    def __init__(self, rows):
        self.rows = rows

    async def run(self, fn, *args):
        return fn(*args)

    def list_reminders(self, scope, now_utc, limit=50):
        assert scope == "past"
        return sorted((r for r in self.rows if r["due_at"] < now_utc), key=lambda r: r["due_at"], reverse=True)[:limit]


def reminder(rid, due, title="Submit my assignment", notes=None):
    return {"id": rid, "title": title, "due_at": due.isoformat(timespec="seconds"), "notes": notes}


async def test_a_due_plain_reminder_creates_one_spoken_notification_with_its_text():
    service, store, clock = make_service()
    due = clock.now + timedelta(minutes=1)
    service._ctx.store = FakeSQLite([reminder(7, due, notes="Portal closes at 10")])  # noqa: SLF001

    assert (await service.tick())["reminders"] == 0  # not due yet
    assert store.notes == {}

    clock.advance(minutes=2)
    assert (await service.tick())["reminders"] == 1
    [note] = await service.notifications()
    assert note.kind == "task_notice" and note.speak is True
    assert note.title == "Submit my assignment" and note.body == "Portal closes at 10"
    assert note.dedupe_key == "reminder:7"


async def test_a_reminder_never_notifies_twice_across_ticks():
    service, store, clock = make_service()
    service._ctx.store = FakeSQLite([reminder(1, clock.now + timedelta(seconds=30))])  # noqa: SLF001
    clock.advance(minutes=1)
    for _ in range(4):
        await service.tick()
        clock.advance(seconds=30)
    assert len(store.notes) == 1


async def test_several_due_reminders_each_notify_once_oldest_first():
    service, store, clock = make_service()
    base = clock.now
    service._ctx.store = FakeSQLite([  # noqa: SLF001
        reminder(2, base + timedelta(seconds=20), "Second"),
        reminder(1, base + timedelta(seconds=10), "First"),
    ])
    clock.advance(minutes=1)
    assert (await service.tick())["reminders"] == 2
    assert [n.title for n in sorted(store.notes.values(), key=lambda n: n.id)] == ["First", "Second"]


async def test_reminders_long_overdue_are_not_announced_late():
    service, store, clock = make_service(misfire_grace_minutes=30)
    service._ctx.store = FakeSQLite([reminder(1, clock.now - timedelta(hours=3))])  # noqa: SLF001
    assert (await service.tick())["reminders"] == 0
    assert store.notes == {}


async def test_a_reminder_notification_survives_a_failing_reminder_store():
    class Broken(FakeSQLite):
        def list_reminders(self, *a, **k):
            raise RuntimeError("database is locked")

    service, store, clock = make_service()
    service._ctx.store = Broken([])  # noqa: SLF001
    report = await service.tick()  # the tick must not raise
    assert report["reminders"] == 0


async def test_notify_only_scheduled_tasks_are_spoken_but_agent_results_are_not():
    service, store, clock = make_service()
    await service.create_task(TaskSpec(name="Stretch", instructions="Time to stretch", mode=RunMode.NOTIFY,
                                       schedule=Schedule(kind="once", at=clock.now)))
    await service.tick()
    await settle(service)
    [note] = await service.notifications()
    assert note.kind == "task_notice" and note.speak is True

    # an ordinary notification (anything else the service raises) stays silent by default
    other = await service._notify("task_completed", "success", "Done", "ok", None, None, dedupe="x")  # noqa: SLF001
    assert other is not None and other.speak is False

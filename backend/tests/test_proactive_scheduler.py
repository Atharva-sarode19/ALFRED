"""Phase 8: the scheduler loop -- periodic ticks, wake-ups, and surviving errors and database outages."""

import asyncio

from app.database.postgres import DatabaseUnavailable
from app.proactive.scheduler import ProactiveScheduler


class FakeService:
    def __init__(self, outcomes=None):
        self.ticks = 0
        self.outcomes = list(outcomes or [])
        self.wakeup = None
        self.shut = False

    def set_wakeup(self, callback):
        self.wakeup = callback

    async def tick(self):
        self.ticks += 1
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
        return {"reconciled": 0, "claimed": 0, "started": 0, "checked": 0}

    async def shutdown(self):
        self.shut = True


async def test_ticks_periodically_and_stops_cleanly():
    service = FakeService()
    scheduler = ProactiveScheduler(service, tick_seconds=1)
    scheduler._tick = 0.05  # noqa: SLF001 - speed the loop up for the test
    scheduler.start()
    scheduler.start()  # idempotent
    await asyncio.sleep(0.2)
    assert scheduler.running and service.ticks >= 3 and service.wakeup is not None
    await scheduler.stop()
    assert not scheduler.running and service.shut and service.wakeup is None
    ticks = service.ticks
    await asyncio.sleep(0.1)
    assert service.ticks == ticks


async def test_wake_runs_the_next_tick_immediately():
    service = FakeService()
    scheduler = ProactiveScheduler(service, tick_seconds=60)
    scheduler.start()
    await asyncio.sleep(0.05)
    assert service.ticks == 1
    service.wakeup()
    await asyncio.sleep(0.05)
    assert service.ticks == 2
    await scheduler.stop()


async def test_errors_and_outages_never_stop_the_loop():
    service = FakeService([DatabaseUnavailable("down"), RuntimeError("boom")])
    scheduler = ProactiveScheduler(service, tick_seconds=60)
    assert await scheduler.run_once() is None and "PostgreSQL is unreachable" in scheduler.last_error
    assert await scheduler.run_once() is None and "failed" in scheduler.last_error
    assert await scheduler.run_once() is not None and scheduler.last_error is None

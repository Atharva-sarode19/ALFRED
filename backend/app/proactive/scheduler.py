"""
ProactiveScheduler: one background loop that calls `ProactiveService.tick()` every PROACTIVE_TICK_SECONDS.

There are no per-task timers: what is due lives in PostgreSQL (`proactive_tasks.next_run_at`), so nothing is lost
when the backend restarts -- the first tick after a start reconciles interrupted runs and picks up whatever is due
(runs missed by more than PROACTIVE_MISFIRE_GRACE_MINUTES are recorded as skipped, never run late in a burst).
A database outage only delays the next tick; the loop never exits on an error.
"""

from __future__ import annotations

import asyncio
import logging

from app.database.postgres import DatabaseUnavailable
from app.proactive.service import ProactiveService

logger = logging.getLogger("alfred.proactive.scheduler")


class ProactiveScheduler:
    def __init__(self, service: ProactiveService, *, tick_seconds: int = 30):
        self._service = service
        self._tick = max(1, tick_seconds)
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self.ticks = 0
        self.last_error: str | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.running:
            return
        self._wake = asyncio.Event()
        self._service.set_wakeup(self.wake)
        self._task = asyncio.create_task(self._loop(), name="proactive-scheduler")
        logger.info("Proactive scheduler started (every %s s)", self._tick)

    def wake(self) -> None:
        """Run the next tick now (after a task was created, edited or run on request)."""
        self._wake.set()

    async def stop(self) -> None:
        self._service.set_wakeup(None)
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        await self._service.shutdown()
        logger.info("Proactive scheduler stopped")

    async def run_once(self) -> dict[str, int] | None:
        """One tick with the loop's error handling (also used by tests)."""
        try:
            report = await self._service.tick()
            self.last_error = None
            if any(report.values()):
                logger.info("Proactive tick: %s", report)
            return report
        except asyncio.CancelledError:
            raise
        except DatabaseUnavailable as exc:
            self.last_error = "PostgreSQL is unreachable; proactive tasks resume when it is back."
            logger.warning("Proactive tick skipped: %s", exc)
        except Exception:  # noqa: BLE001 - the loop must survive anything a tick throws
            self.last_error = "The last scheduler tick failed; see the server log."
            logger.exception("Proactive tick failed")
        return None

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            await self.run_once()
            self.ticks += 1
            try:
                await asyncio.wait_for(self._wake.wait(), self._tick)
            except TimeoutError:
                pass

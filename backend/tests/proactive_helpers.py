"""Shared fakes for the Phase 8 proactive tests: no Gemini key, network or database needed.

`InMemoryProactiveStore` mirrors the guarantees `PostgresProactiveStore` gets from its constraints (one execution
per trigger key, at most one unfinished execution per task, one notification per dedupe key). It exists for tests
only: the application never schedules anything without PostgreSQL.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel

from app.proactive.conditions import ConditionEvaluator, ConditionResult, _CONDITIONS, register_condition
from app.proactive.models import (
    ACTIVE_EXECUTION_STATUSES,
    Execution,
    ExecutionDraft,
    Notification,
    NotificationDraft,
    ProactiveTask,
    TaskState,
    utcnow,
)
from app.proactive.service import ProactiveConfig, ProactiveService
from app.proactive.store import EXECUTION_FIELDS, TASK_RUNTIME_FIELDS, Claimed, Decide
from tests.workflow_helpers import FakeLLM, build_registry, make_engine


class InMemoryProactiveStore:
    persistent = False

    def __init__(self) -> None:
        self.tasks: dict[str, ProactiveTask] = {}
        self.executions: dict[int, Execution] = {}
        self.notes: dict[int, Notification] = {}
        self._eid = itertools.count(1)
        self._nid = itertools.count(1)
        self.claim_calls = 0

    # ---- tasks
    async def create_task(self, task: ProactiveTask) -> ProactiveTask:
        self.tasks[task.id] = task.model_copy(deep=True)
        return task.model_copy(deep=True)

    async def save_task(self, task: ProactiveTask) -> ProactiveTask | None:
        if task.id not in self.tasks:
            return None
        self.tasks[task.id] = task.model_copy(deep=True)
        return task.model_copy(deep=True)

    async def update_task_fields(self, task_id: str, **fields: Any) -> ProactiveTask | None:
        assert set(fields) <= TASK_RUNTIME_FIELDS, set(fields) - TASK_RUNTIME_FIELDS
        task = self.tasks.get(task_id)
        if task is None:
            return None
        updated = ProactiveTask.model_validate({**task.model_dump(), **fields})
        self.tasks[task_id] = updated
        return updated.model_copy(deep=True)

    async def get_task(self, task_id: str) -> ProactiveTask | None:
        task = self.tasks.get(task_id)
        return task.model_copy(deep=True) if task else None

    async def list_tasks(self, *, kind: str | None = None, limit: int = 100) -> list[ProactiveTask]:
        found = [t for t in self.tasks.values() if kind is None or t.kind.value == kind]
        far = datetime.max.replace(tzinfo=timezone.utc)
        found.sort(key=lambda t: (not t.enabled, t.next_run_at or far))
        return [t.model_copy(deep=True) for t in found[:limit]]

    async def count_tasks(self) -> int:
        return len(self.tasks)

    async def delete_task(self, task_id: str) -> bool:
        if self.tasks.pop(task_id, None) is None:
            return False
        for eid in [e.id for e in self.executions.values() if e.task_id == task_id]:
            del self.executions[eid]
        for note in self.notes.values():
            if note.task_id == task_id:
                note.task_id = None
        return True

    # ---- scheduling
    def _has_active(self, task_id: str) -> bool:
        return any(e.task_id == task_id and e.status in ACTIVE_EXECUTION_STATUSES for e in self.executions.values())

    def _insert(self, task_id: str, draft: ExecutionDraft) -> Execution | None:
        if any(e.task_id == task_id and e.trigger_key == draft.trigger_key for e in self.executions.values()):
            return None
        if draft.status in ACTIVE_EXECUTION_STATUSES and self._has_active(task_id):
            return None
        execution = Execution(id=next(self._eid), task_id=task_id, created_at=utcnow(), **draft.model_dump())
        self.executions[execution.id] = execution
        return execution.model_copy(deep=True)

    async def claim_due(self, now: datetime, limit: int, decide: Decide) -> list[Claimed]:
        self.claim_calls += 1
        due = sorted(
            (t for t in self.tasks.values() if t.enabled and t.state == TaskState.ACTIVE and t.next_run_at and t.next_run_at <= now),
            key=lambda t: t.next_run_at,
        )[:limit]
        out = []
        for task in due:
            claim = decide(task.model_copy(deep=True), self._has_active(task.id))
            execution = self._insert(task.id, claim.execution) if claim.execution else None
            self.tasks[task.id] = claim.task.model_copy(deep=True)
            out.append(Claimed(task=claim.task, execution=execution, evaluate=claim.evaluate))
        return out

    async def insert_execution(self, task_id: str, draft: ExecutionDraft) -> Execution | None:
        if task_id not in self.tasks:
            return None
        return self._insert(task_id, draft)

    async def update_execution(self, execution_id: int, **fields: Any) -> Execution | None:
        assert set(fields) <= EXECUTION_FIELDS
        execution = self.executions.get(execution_id)
        if execution is None:
            return None
        updated = Execution.model_validate({**execution.model_dump(), **fields})
        self.executions[execution_id] = updated
        return updated.model_copy(deep=True)

    async def get_execution(self, execution_id: int) -> Execution | None:
        execution = self.executions.get(execution_id)
        return execution.model_copy(deep=True) if execution else None

    async def list_executions(self, *, task_id: str | None = None, status: str | None = None, limit: int = 20) -> list[Execution]:
        found = [
            e for e in self.executions.values()
            if (task_id is None or e.task_id == task_id) and (status is None or e.status.value == status)
        ]
        found.sort(key=lambda e: e.id, reverse=True)
        return [e.model_copy(deep=True) for e in found[:limit]]

    async def active_executions(self) -> list[Execution]:
        return [e.model_copy(deep=True) for e in sorted(self.executions.values(), key=lambda e: e.id) if e.active]

    # ---- notifications
    async def add_notification(self, draft: NotificationDraft) -> Notification | None:
        if any(n.dedupe_key == draft.dedupe_key for n in self.notes.values()):
            return None
        data = draft.model_dump()
        if data["task_id"] not in self.tasks:
            data["task_id"] = None
        note = Notification(id=next(self._nid), created_at=utcnow(), **data)
        self.notes[note.id] = note
        return note.model_copy(deep=True)

    async def list_notifications(self, *, unread_only: bool = False, limit: int = 20, after_id: int | None = None) -> list[Notification]:
        found = [n for n in self.notes.values() if (not unread_only or n.acknowledged_at is None)
                 and (after_id is None or n.id > after_id)]
        found.sort(key=lambda n: n.id, reverse=after_id is None)
        return [n.model_copy(deep=True) for n in found[:limit]]

    async def acknowledge(self, ids: list[int] | None, now: datetime) -> int:
        count = 0
        for note in self.notes.values():
            if note.acknowledged_at is None and (ids is None or note.id in ids):
                note.acknowledged_at = now
                count += 1
        return count

    async def counts(self) -> dict[str, int]:
        execs = list(self.executions.values())
        return {
            "tasks": len(self.tasks),
            "enabled": sum(t.enabled and t.state == TaskState.ACTIVE for t in self.tasks.values()),
            "monitors": sum(t.kind.value == "monitor" for t in self.tasks.values()),
            "running": sum(e.status.value in ("pending", "running") for e in execs),
            "waiting": sum(e.status.value == "waiting_for_approval" for e in execs),
            "unread": sum(n.acknowledged_at is None for n in self.notes.values()),
            "latest_notification": max(self.notes, default=0),
        }

    # ---- test conveniences
    def kinds(self) -> list[str]:
        return [n.kind for n in sorted(self.notes.values(), key=lambda n: n.id)]


class Clock:
    """A controllable clock for the service (the workflow engine keeps real time)."""

    def __init__(self, start: datetime | None = None):
        self.now = (start or datetime.now(timezone.utc)).replace(microsecond=0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> datetime:
        self.now += timedelta(**delta)
        return self.now


class FlagParams(BaseModel):
    name: str = "default"


class FlagCondition(ConditionEvaluator):
    """A condition the test controls: `FlagCondition.values[name]` is met / fingerprint / an exception to raise."""

    type = "test_flag"
    label = "Test flag"
    description = "Controlled by the test."
    params_model = FlagParams
    values: dict[str, Any] = {}
    calls: dict[str, int] = {}

    def describe(self, params: FlagParams) -> str:  # type: ignore[override]
        return f"Flag {params.name}"

    async def evaluate(self, params: FlagParams, previous, ctx, now) -> ConditionResult:  # type: ignore[override]
        FlagCondition.calls[params.name] = FlagCondition.calls.get(params.name, 0) + 1
        value = FlagCondition.values.get(params.name, False)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, tuple):
            met, fingerprint = value
        else:
            met, fingerprint = bool(value), None
        return ConditionResult(met=met, summary=f"flag {params.name} is {'on' if met else 'off'}", fingerprint=fingerprint,
                               details="outside text" if met else "")


class OneShotFlag(FlagCondition):
    type = "test_flag_once"
    one_shot = True


class ExternalFlag(FlagCondition):
    type = "test_flag_external"
    external = True


for _cls in (FlagCondition, OneShotFlag, ExternalFlag):
    if _cls.type not in _CONDITIONS:
        register_condition(_cls())


def make_service(
    llm: FakeLLM | None = None,
    *extra_tools,
    clock: Clock | None = None,
    store: InMemoryProactiveStore | None = None,
    engine=None,
    engine_config: dict | None = None,
    **config,
) -> tuple[ProactiveService, InMemoryProactiveStore, Clock]:
    registry = build_registry(*extra_tools)
    engine = engine or make_engine(llm or FakeLLM(), registry, **(engine_config or {}))
    store = store or InMemoryProactiveStore()
    clock = clock or Clock()
    config.setdefault("min_interval_minutes", 5)
    service = ProactiveService(store, engine, registry, ProactiveConfig(**config), clock=clock)
    return service, store, clock


async def settle(service: ProactiveService) -> None:
    """Wait until every run the service is driving has finished."""
    import asyncio

    for _ in range(200):
        running = [t for t in service._running.values() if not t.done()]  # noqa: SLF001
        if not running:
            return
        await asyncio.gather(*running, return_exceptions=True)

"""
Proactive task persistence (PostgreSQL, tables added by migration 003).

Duplicate protection lives in the database, not in process memory:

* `claim_due` locks due task rows with `FOR UPDATE SKIP LOCKED`, so two schedulers (or a restart racing a running
  process) can never claim the same occurrence; the due time is advanced in the same transaction.
* `proactive_executions` is unique on `(task_id, trigger_key)`: an occurrence can be recorded once only.
* A partial unique index allows at most one unfinished execution per task: a task never runs concurrently.
* `notifications.dedupe_key` is unique: the same event never notifies twice.

All methods are async; the synchronous bodies run in a worker thread (`PostgresManager.run`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb

from app.database.postgres import PostgresManager
from app.proactive.models import (
    ACTIVE_EXECUTION_STATUSES,
    Execution,
    ExecutionDraft,
    Notification,
    NotificationDraft,
    ProactiveTask,
)

_ACTIVE = [s.value for s in ACTIVE_EXECUTION_STATUSES]


@dataclass
class Claim:
    """What the service decided for one due task: its new state, and possibly an execution to record."""

    task: ProactiveTask
    execution: ExecutionDraft | None = None
    #: A monitor: evaluate its condition now (outside the transaction).
    evaluate: bool = False


@dataclass
class Claimed:
    task: ProactiveTask
    execution: Execution | None
    evaluate: bool


Decide = Callable[[ProactiveTask, bool], Claim]


class ProactiveStore(Protocol):
    persistent: bool

    async def create_task(self, task: ProactiveTask) -> ProactiveTask: ...
    async def save_task(self, task: ProactiveTask) -> ProactiveTask | None: ...
    async def update_task_fields(self, task_id: str, **fields: Any) -> ProactiveTask | None: ...
    async def get_task(self, task_id: str) -> ProactiveTask | None: ...
    async def list_tasks(self, *, kind: str | None = None, limit: int = 100) -> list[ProactiveTask]: ...
    async def count_tasks(self) -> int: ...
    async def delete_task(self, task_id: str) -> bool: ...
    async def claim_due(self, now: datetime, limit: int, decide: Decide) -> list[Claimed]: ...
    async def insert_execution(self, task_id: str, draft: ExecutionDraft) -> Execution | None: ...
    async def update_execution(self, execution_id: int, **fields: Any) -> Execution | None: ...
    async def get_execution(self, execution_id: int) -> Execution | None: ...
    async def list_executions(self, *, task_id: str | None = None, status: str | None = None, limit: int = 20) -> list[Execution]: ...
    async def active_executions(self) -> list[Execution]: ...
    async def add_notification(self, draft: NotificationDraft) -> Notification | None: ...
    async def list_notifications(
        self, *, unread_only: bool = False, limit: int = 20, after_id: int | None = None
    ) -> list[Notification]: ...
    async def acknowledge(self, ids: list[int] | None, now: datetime) -> int: ...
    async def counts(self) -> dict[str, int]: ...


#: Columns the service may change on its own (runtime bookkeeping), without overwriting user edits.
TASK_RUNTIME_FIELDS = frozenset({
    "enabled", "state", "run_count", "failure_count", "next_run_at", "last_run_at", "last_status", "last_error",
    "last_checked_at", "last_triggered_at", "condition_state", "updated_at",
})
EXECUTION_FIELDS = frozenset({
    "status", "workflow_id", "detail", "result", "error", "started_at", "finished_at", "duration_ms",
})
_JSON_FIELDS = frozenset({"schedule", "condition", "permissions", "condition_state"})
_TASK_COLUMNS = (
    "id, name, kind, instructions, mode, schedule, condition, check_interval_seconds, timezone, permissions, enabled, "
    "state, max_runs, cooldown_seconds, max_failures, run_count, failure_count, next_run_at, last_run_at, last_status, "
    "last_error, last_checked_at, last_triggered_at, condition_state, created_at, updated_at"
)
_TASK_FIELDS = [c.strip() for c in _TASK_COLUMNS.split(",")]
_EXECUTION_COLUMNS = (
    "id, task_id, trigger, trigger_key, scheduled_for, status, workflow_id, detail, result, error, created_at, "
    "started_at, finished_at, duration_ms"
)
_NOTIFICATION_COLUMNS = (
    "id, kind, severity, title, body, task_id, execution_id, workflow_id, dedupe_key, speak, created_at, acknowledged_at"
)


def _task_params(task: ProactiveTask) -> dict[str, Any]:
    data = task.model_dump(mode="python")
    for key in ("schedule", "condition", "permissions"):
        value = getattr(task, key)
        data[key] = Jsonb(value.model_dump(mode="json")) if value is not None else None
    data["condition_state"] = Jsonb(task.condition_state or {})
    data["kind"], data["mode"], data["state"] = task.kind.value, task.mode.value, task.state.value
    return data


def _field_value(name: str, value: Any) -> Any:
    if name in _JSON_FIELDS:
        return Jsonb(value) if value is not None else None
    return getattr(value, "value", value)


class PostgresProactiveStore:
    persistent = True

    def __init__(self, db: PostgresManager, ready: Callable[[], Awaitable[None]] | None = None):
        self._db = db
        self._ready = ready

    async def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
        if self._ready is not None:
            await self._ready()
        return await self._db.run(fn, *args)

    # ---- tasks ----------------------------------------------------------------------------------------------
    async def create_task(self, task: ProactiveTask) -> ProactiveTask:
        return await self._call(self._create_task, task)

    def _create_task(self, task: ProactiveTask) -> ProactiveTask:
        placeholders = ", ".join(f"%({f})s" for f in _TASK_FIELDS)
        with self._db.transaction() as conn:
            row = conn.execute(
                f"INSERT INTO proactive_tasks ({_TASK_COLUMNS}) VALUES ({placeholders}) RETURNING {_TASK_COLUMNS}",
                _task_params(task),
            ).fetchone()
        return ProactiveTask.model_validate(row)

    async def save_task(self, task: ProactiveTask) -> ProactiveTask | None:
        """Write every column (a user edit)."""
        return await self._call(self._save_task, task)

    def _save_task(self, task: ProactiveTask) -> ProactiveTask | None:
        with self._db.transaction() as conn:
            return self._write_task(conn, task)

    @staticmethod
    def _write_task(conn: psycopg.Connection, task: ProactiveTask) -> ProactiveTask | None:
        assignments = ", ".join(f"{f} = %({f})s" for f in _TASK_FIELDS if f not in ("id", "created_at"))
        row = conn.execute(
            f"UPDATE proactive_tasks SET {assignments} WHERE id = %(id)s RETURNING {_TASK_COLUMNS}", _task_params(task)
        ).fetchone()
        return ProactiveTask.model_validate(row) if row else None

    async def update_task_fields(self, task_id: str, **fields: Any) -> ProactiveTask | None:
        """Change only runtime bookkeeping columns, leaving anything the user edited meanwhile intact."""
        unknown = set(fields) - TASK_RUNTIME_FIELDS
        if unknown:
            raise ValueError(f"Not runtime fields: {sorted(unknown)}")
        return await self._call(self._update_fields, task_id, fields)

    def _update_fields(self, task_id: str, fields: dict[str, Any]) -> ProactiveTask | None:
        if not fields:
            return self._get_task(task_id)
        assignments = ", ".join(f"{name} = %({name})s" for name in fields)
        params = {name: _field_value(name, value) for name, value in fields.items()}
        with self._db.transaction() as conn:
            row = conn.execute(
                f"UPDATE proactive_tasks SET {assignments} WHERE id = %(__id)s RETURNING {_TASK_COLUMNS}",
                {**params, "__id": task_id},
            ).fetchone()
        return ProactiveTask.model_validate(row) if row else None

    async def get_task(self, task_id: str) -> ProactiveTask | None:
        return await self._call(self._get_task, task_id)

    def _get_task(self, task_id: str) -> ProactiveTask | None:
        with self._db.connection() as conn:
            row = conn.execute(f"SELECT {_TASK_COLUMNS} FROM proactive_tasks WHERE id = %s", (task_id,)).fetchone()
        return ProactiveTask.model_validate(row) if row else None

    async def list_tasks(self, *, kind: str | None = None, limit: int = 100) -> list[ProactiveTask]:
        return await self._call(self._list_tasks, kind, limit)

    def _list_tasks(self, kind: str | None, limit: int) -> list[ProactiveTask]:
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_TASK_COLUMNS} FROM proactive_tasks WHERE (%(kind)s::text IS NULL OR kind = %(kind)s) "
                "ORDER BY enabled DESC, next_run_at ASC NULLS LAST, created_at DESC LIMIT %(limit)s",
                {"kind": kind, "limit": limit},
            ).fetchall()
        return [ProactiveTask.model_validate(r) for r in rows]

    async def count_tasks(self) -> int:
        return await self._call(self._count_tasks)

    def _count_tasks(self) -> int:
        with self._db.connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM proactive_tasks").fetchone()["n"]

    async def delete_task(self, task_id: str) -> bool:
        return await self._call(self._delete_task, task_id)

    def _delete_task(self, task_id: str) -> bool:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM proactive_tasks WHERE id = %s", (task_id,)).rowcount > 0

    # ---- scheduling -----------------------------------------------------------------------------------------
    async def claim_due(self, now: datetime, limit: int, decide: Decide) -> list[Claimed]:
        return await self._call(self._claim_due, now, limit, decide)

    def _claim_due(self, now: datetime, limit: int, decide: Decide) -> list[Claimed]:
        claimed: list[Claimed] = []
        with self._db.transaction() as conn:
            rows = conn.execute(
                f"SELECT {_TASK_COLUMNS} FROM proactive_tasks "
                "WHERE enabled AND state = 'active' AND next_run_at IS NOT NULL AND next_run_at <= %s "
                "ORDER BY next_run_at LIMIT %s FOR UPDATE SKIP LOCKED",
                (now, limit),
            ).fetchall()
            for row in rows:
                task = ProactiveTask.model_validate(row)
                claim = decide(task, self._has_active(conn, task.id))
                execution = self._insert(conn, task.id, claim.execution) if claim.execution else None
                saved = self._write_task(conn, claim.task) or claim.task
                claimed.append(Claimed(task=saved, execution=execution, evaluate=claim.evaluate))
        return claimed

    @staticmethod
    def _has_active(conn: psycopg.Connection, task_id: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM proactive_executions WHERE task_id = %s AND status = ANY(%s) LIMIT 1", (task_id, _ACTIVE)
        ).fetchone() is not None

    @staticmethod
    def _insert(conn: psycopg.Connection, task_id: str, draft: ExecutionDraft) -> Execution | None:
        """Insert inside a savepoint: a duplicate trigger or a second active run is refused, not an error."""
        conn.execute("SAVEPOINT proactive_insert")
        try:
            row = conn.execute(
                f"""
                INSERT INTO proactive_executions (task_id, trigger, trigger_key, scheduled_for, status, detail,
                                                  started_at, finished_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (task_id, trigger_key) DO NOTHING
                RETURNING {_EXECUTION_COLUMNS}
                """,
                (task_id, draft.trigger.value, draft.trigger_key, draft.scheduled_for, draft.status.value,
                 draft.detail, draft.started_at, draft.finished_at),
            ).fetchone()
        except psycopg.errors.UniqueViolation:
            conn.execute("ROLLBACK TO SAVEPOINT proactive_insert")
            return None
        conn.execute("RELEASE SAVEPOINT proactive_insert")
        return Execution.model_validate(row) if row else None

    async def insert_execution(self, task_id: str, draft: ExecutionDraft) -> Execution | None:
        """Record an execution outside a claim (manual runs, fired conditions). None when refused."""
        return await self._call(self._insert_execution, task_id, draft)

    def _insert_execution(self, task_id: str, draft: ExecutionDraft) -> Execution | None:
        with self._db.transaction() as conn:
            # Serialise with claim_due on the task row; a deleted task records nothing.
            if conn.execute("SELECT 1 FROM proactive_tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone() is None:
                return None
            if draft.status.value in _ACTIVE and self._has_active(conn, task_id):
                return None
            return self._insert(conn, task_id, draft)

    async def update_execution(self, execution_id: int, **fields: Any) -> Execution | None:
        unknown = set(fields) - EXECUTION_FIELDS
        if unknown:
            raise ValueError(f"Not execution fields: {sorted(unknown)}")
        return await self._call(self._update_execution, execution_id, fields)

    def _update_execution(self, execution_id: int, fields: dict[str, Any]) -> Execution | None:
        with self._db.transaction() as conn:
            if not fields:
                row = conn.execute(f"SELECT {_EXECUTION_COLUMNS} FROM proactive_executions WHERE id = %s", (execution_id,)).fetchone()
            else:
                assignments = ", ".join(f"{name} = %({name})s" for name in fields)
                row = conn.execute(
                    f"UPDATE proactive_executions SET {assignments} WHERE id = %(__id)s RETURNING {_EXECUTION_COLUMNS}",
                    {**{k: getattr(v, "value", v) for k, v in fields.items()}, "__id": execution_id},
                ).fetchone()
        return Execution.model_validate(row) if row else None

    async def get_execution(self, execution_id: int) -> Execution | None:
        return await self._call(self._update_execution, execution_id, {})

    async def list_executions(self, *, task_id: str | None = None, status: str | None = None, limit: int = 20) -> list[Execution]:
        return await self._call(self._list_executions, task_id, status, limit)

    def _list_executions(self, task_id: str | None, status: str | None, limit: int) -> list[Execution]:
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_EXECUTION_COLUMNS} FROM proactive_executions "
                "WHERE (%(task)s::text IS NULL OR task_id = %(task)s) AND (%(status)s::text IS NULL OR status = %(status)s) "
                "ORDER BY id DESC LIMIT %(limit)s",
                {"task": task_id, "status": status, "limit": limit},
            ).fetchall()
        return [Execution.model_validate(r) for r in rows]

    async def active_executions(self) -> list[Execution]:
        return await self._call(self._active_executions)

    def _active_executions(self) -> list[Execution]:
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_EXECUTION_COLUMNS} FROM proactive_executions WHERE status = ANY(%s) ORDER BY id", (_ACTIVE,)
            ).fetchall()
        return [Execution.model_validate(r) for r in rows]

    # ---- notifications ----------------------------------------------------------------------------------------
    async def add_notification(self, draft: NotificationDraft) -> Notification | None:
        return await self._call(self._add_notification, draft)

    def _add_notification(self, draft: NotificationDraft) -> Notification | None:
        with self._db.transaction() as conn:
            row = conn.execute(
                f"""
                INSERT INTO notifications (kind, severity, title, body, task_id, execution_id, workflow_id, dedupe_key, speak)
                SELECT %(kind)s, %(severity)s, %(title)s, %(body)s,
                       (SELECT id FROM proactive_tasks WHERE id = %(task_id)s),
                       (SELECT id FROM proactive_executions WHERE id = %(execution_id)s),
                       %(workflow_id)s, %(dedupe_key)s, %(speak)s
                ON CONFLICT (dedupe_key) DO NOTHING
                RETURNING {_NOTIFICATION_COLUMNS}
                """,
                draft.model_dump(),
            ).fetchone()
        return Notification.model_validate(row) if row else None

    async def list_notifications(
        self, *, unread_only: bool = False, limit: int = 20, after_id: int | None = None
    ) -> list[Notification]:
        """Newest first; with `after_id`, only notifications with a larger id, oldest first (a delivery cursor)."""
        return await self._call(self._list_notifications, unread_only, limit, after_id)

    def _list_notifications(self, unread_only: bool, limit: int, after_id: int | None = None) -> list[Notification]:
        order = "id ASC" if after_id is not None else "created_at DESC, id DESC"
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_NOTIFICATION_COLUMNS} FROM notifications "
                "WHERE (NOT %(unread)s OR acknowledged_at IS NULL) AND (%(after)s::bigint IS NULL OR id > %(after)s) "
                f"ORDER BY {order} LIMIT %(limit)s",
                {"unread": unread_only, "limit": limit, "after": after_id},
            ).fetchall()
        return [Notification.model_validate(r) for r in rows]

    async def acknowledge(self, ids: list[int] | None, now: datetime) -> int:
        return await self._call(self._acknowledge, ids, now)

    def _acknowledge(self, ids: list[int] | None, now: datetime) -> int:
        with self._db.transaction() as conn:
            return conn.execute(
                "UPDATE notifications SET acknowledged_at = %(now)s "
                "WHERE acknowledged_at IS NULL AND (%(all)s OR id = ANY(%(ids)s))",
                {"now": now, "all": ids is None, "ids": ids or []},
            ).rowcount

    async def counts(self) -> dict[str, int]:
        return await self._call(self._counts)

    def _counts(self) -> dict[str, int]:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT
                  (SELECT count(*) FROM proactive_tasks) AS tasks,
                  (SELECT count(*) FROM proactive_tasks WHERE enabled AND state = 'active') AS enabled,
                  (SELECT count(*) FROM proactive_tasks WHERE kind = 'monitor') AS monitors,
                  (SELECT count(*) FROM proactive_executions WHERE status IN ('pending', 'running')) AS running,
                  (SELECT count(*) FROM proactive_executions WHERE status = 'waiting_for_approval') AS waiting,
                  (SELECT count(*) FROM notifications WHERE acknowledged_at IS NULL) AS unread,
                  (SELECT coalesce(max(id), 0) FROM notifications) AS latest_notification
                """
            ).fetchone()
        return {k: int(v) for k, v in row.items()}

"""
ProactiveService: manages proactive tasks and turns due schedules and fired conditions into workflow runs.

How a trigger becomes work (one `tick()`, called by `ProactiveScheduler` every PROACTIVE_TICK_SECONDS):

1. `reconcile()` brings unfinished executions up to date with their workflows (completed, failed, approved and
   running again, waiting too long for approval, or interrupted by a restart).
2. `claim_due()` locks due, enabled tasks in PostgreSQL and, in the same transaction, records one execution per
   occurrence and advances the next run -- so an occurrence is never run twice, even across restarts.
3. A scheduled execution (or a fired monitor) is dispatched: notify-only tasks just notify; everything else becomes
   a workflow in the EXISTING engine (`create_from_plan` for one agent step, `create` for a planned workflow),
   tagged with a `WorkflowOrigin` that makes every action above LOW ask the user and removes the tools the task's
   permissions do not allow. Approvals, retries, persistence and the Activity trace are the engine's.
4. The outcome is recorded on the execution and the task (with consecutive-failure limits), and the user is
   notified when it matters.

Nothing here approves anything: a run that needs approval waits (and is cancelled after
PROACTIVE_APPROVAL_TIMEOUT_HOURS), and only the user's own answer in the workflow panel continues it.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.proactive.conditions import (
    ConditionConfigError,
    ConditionContext,
    ConditionError,
    condition_types,
    get_condition,
)
from app.proactive.models import (
    Condition,
    Execution,
    ExecutionDraft,
    ExecutionStatus,
    Notification,
    NotificationDraft,
    ProactiveTask,
    RunMode,
    Schedule,
    ScheduleKind,
    TaskKind,
    TaskPatch,
    TaskSpec,
    TaskState,
    Trigger,
    utcnow,
)
from app.proactive.schedule import ScheduleError, describe_schedule, next_run, normalize_schedule, resolve_zone
from app.proactive.store import Claim, Claimed, ProactiveStore
from app.tools.base import PermissionLevel
from app.workflow.engine import WorkflowEngine, WorkflowError, WorkflowNotFound, WorkflowStateError
from app.workflow.models import Plan, PlannedTask, TaskStatus, Workflow, WorkflowOrigin, WorkflowStatus
from app.workflow.planner import PlanningError
from app.workflow.validation import PlanValidationError

if TYPE_CHECKING:  # pragma: no cover
    from app.database.sqlite_store import SQLiteStore
    from app.memory.coordinator import MemoryCoordinator
    from app.tools.registry import ToolRegistry

logger = logging.getLogger("alfred.proactive")

S = ExecutionStatus
MAX_RESULT_CHARS = 4000
MAX_BODY_CHARS = 600
CHECK_TIMEOUT_SECONDS = 60
#: Tools an unattended run may never use, whatever its permissions (no run can start or schedule further runs).
ALWAYS_EXCLUDED = ("workflow", "proactive")


class ProactiveError(RuntimeError):
    """Base class; messages are safe to show."""


class ProactiveValidationError(ProactiveError):
    pass


class ProactiveNotFound(ProactiveError):
    pass


class ProactiveConflict(ProactiveError):
    pass


@dataclass
class ProactiveConfig:
    tick_seconds: int = 30
    max_concurrent: int = 2
    execution_timeout: int = 900
    min_interval_minutes: int = 5
    misfire_grace_minutes: int = 60
    approval_timeout_hours: int = 24
    max_failures: int = 3
    max_tasks: int = 50
    default_timezone: str = "UTC"
    computer_enabled: bool = False


def _clip(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class ProactiveService:
    def __init__(
        self,
        store: ProactiveStore,
        engine: WorkflowEngine,
        tools: "ToolRegistry",
        config: ProactiveConfig | None = None,
        *,
        memory: "MemoryCoordinator | None" = None,
        sqlite: "SQLiteStore | None" = None,
        clock: Callable[[], datetime] = utcnow,
    ):
        self._store = store
        self._engine = engine
        self._tools = tools
        self.config = config or ProactiveConfig()
        self._memory = memory
        self._clock = clock
        self._ctx = ConditionContext(tools=tools, engine=engine, memory=memory, store=sqlite)
        #: execution id -> the asyncio task driving it in this process.
        self._running: dict[int, asyncio.Task] = {}
        self._on_change: Callable[[], None] | None = None

    def now(self) -> datetime:
        return self._clock().replace(microsecond=0)

    def set_wakeup(self, callback: Callable[[], None] | None) -> None:
        """The scheduler's wake-up, so a task created or run now starts without waiting for the next tick."""
        self._on_change = callback

    def _wake(self) -> None:
        if self._on_change is not None:
            self._on_change()

    @property
    def running_count(self) -> int:
        return sum(1 for t in self._running.values() if not t.done())

    # ================================================================== validation
    def _zone_name(self, name: str | None) -> str:
        name = (name or self.config.default_timezone or "UTC").strip()
        try:
            resolve_zone(name)
        except ScheduleError as exc:
            raise ProactiveValidationError(str(exc)) from exc
        return name

    def _check_schedule(self, schedule: Schedule, tz: str, now: datetime, *, require_future: bool) -> Schedule:
        try:
            return normalize_schedule(
                schedule, tz, now=now, min_interval_minutes=self.config.min_interval_minutes, require_future=require_future
            )
        except ScheduleError as exc:
            raise ProactiveValidationError(str(exc)) from exc

    def _check_condition(self, condition: Condition, interval_minutes: int | None) -> tuple[Condition, int]:
        try:
            evaluator = get_condition(condition.type)
            params = evaluator.parse(condition.params)
        except ConditionConfigError as exc:
            raise ProactiveValidationError(str(exc)) from exc
        floor = self.config.min_interval_minutes if evaluator.external else 1
        minutes = interval_minutes if interval_minutes is not None else max(floor, 15 if evaluator.external else 1)
        if minutes < floor:
            raise ProactiveValidationError(
                f"'{condition.type}' calls an outside service, so it can be checked at most every {floor} minutes."
            )
        return Condition(type=condition.type, params=params.model_dump(mode="json")), minutes * 60

    def _check_common(self, task: ProactiveTask) -> None:
        task.name = " ".join(task.name.split())[:120]
        if not task.name:
            raise ProactiveValidationError("A task needs a name.")
        task.instructions = task.instructions.strip()
        if task.mode != RunMode.NOTIFY and not task.instructions:
            raise ProactiveValidationError("Tell ALFRED what to do (instructions), or choose 'notify only'.")
        if task.permissions.read_only and task.permissions.allow_computer:
            raise ProactiveValidationError("A read-only task cannot use the computer; turn off read-only to allow it.")

    def _first_run(self, task: ProactiveTask, now: datetime) -> datetime | None:
        if task.kind == TaskKind.MONITOR:
            return now
        assert task.schedule is not None
        if task.schedule.kind == ScheduleKind.ONCE:
            return task.schedule.at
        return next_run(task.schedule, task.timezone, after=now)

    # ================================================================== management
    async def create_task(self, spec: TaskSpec) -> ProactiveTask:
        now = self.now()
        if await self._store.count_tasks() >= self.config.max_tasks:
            raise ProactiveValidationError(f"You already have {self.config.max_tasks} proactive tasks (PROACTIVE_MAX_TASKS).")
        tz = self._zone_name(spec.timezone)
        task = ProactiveTask(
            name=spec.name, kind=spec.kind, instructions=spec.instructions, mode=spec.mode, timezone=tz,
            permissions=spec.permissions, enabled=spec.enabled, max_runs=spec.max_runs,
            cooldown_seconds=spec.cooldown_minutes * 60, max_failures=spec.max_failures or self.config.max_failures,
            created_at=now, updated_at=now,
        )
        if spec.kind == TaskKind.SCHEDULED:
            if spec.schedule is None or spec.condition is not None:
                raise ProactiveValidationError("A scheduled task needs a schedule (and no condition).")
            task.schedule = self._check_schedule(spec.schedule, tz, now, require_future=True)
        else:
            if spec.condition is None or spec.schedule is not None:
                raise ProactiveValidationError("A monitoring task needs a condition (and no schedule).")
            task.condition, task.check_interval_seconds = self._check_condition(spec.condition, spec.check_interval_minutes)
        self._check_common(task)
        task.next_run_at = self._first_run(task, now)
        created = await self._store.create_task(task)
        logger.info("Proactive task %s created (%s, %s); next run %s", created.id, created.kind.value, created.mode.value,
                    created.next_run_at.isoformat() if created.next_run_at else "-")
        self._wake()
        return created

    async def get_task(self, task_id: str) -> ProactiveTask:
        task = await self._store.get_task(task_id)
        if task is None:
            raise ProactiveNotFound("No proactive task with that id.")
        return task

    async def list_tasks(self, *, kind: str | None = None, limit: int = 100) -> list[ProactiveTask]:
        return await self._store.list_tasks(kind=kind, limit=limit)

    async def update_task(self, task_id: str, patch: TaskPatch) -> ProactiveTask:
        task = await self.get_task(task_id)
        now = self.now()
        changes = patch.model_fields_set
        for name in ("name", "instructions", "mode", "permissions", "max_runs", "max_failures"):
            if name in changes and (getattr(patch, name) is not None or name == "max_runs"):
                setattr(task, name, getattr(patch, name))
        if "cooldown_minutes" in changes and patch.cooldown_minutes is not None:
            task.cooldown_seconds = patch.cooldown_minutes * 60
        if "timezone" in changes and patch.timezone:
            task.timezone = self._zone_name(patch.timezone)
        reschedule = bool(changes & {"schedule", "timezone", "condition", "check_interval_minutes"})
        if task.kind == TaskKind.SCHEDULED:
            if "condition" in changes and patch.condition is not None:
                raise ProactiveValidationError("A scheduled task has no condition.")
            schedule = patch.schedule if "schedule" in changes and patch.schedule is not None else task.schedule
            assert schedule is not None
            if reschedule:
                task.schedule = self._check_schedule(
                    schedule, task.timezone, now, require_future="schedule" in changes
                )
        else:
            if "schedule" in changes and patch.schedule is not None:
                raise ProactiveValidationError("A monitoring task has no schedule.")
            if reschedule:
                condition = patch.condition if "condition" in changes and patch.condition is not None else task.condition
                assert condition is not None
                minutes = patch.check_interval_minutes if patch.check_interval_minutes is not None else (
                    (task.check_interval_seconds or 60) // 60
                )
                if condition != task.condition:
                    task.condition_state = {}
                task.condition, task.check_interval_seconds = self._check_condition(condition, minutes)
        self._check_common(task)
        if "enabled" in changes and patch.enabled is not None:
            task.enabled = patch.enabled
        if reschedule or ("enabled" in changes and task.enabled):
            self._reactivate(task, now)
        task.updated_at = now
        saved = await self._store.save_task(task)
        if saved is None:
            raise ProactiveNotFound("No proactive task with that id.")
        logger.info("Proactive task %s updated (%s)", task_id, ", ".join(sorted(changes)) or "no change")
        self._wake()
        return saved

    def _reactivate(self, task: ProactiveTask, now: datetime) -> None:
        """After an edit or re-enabling: the next run comes from now; runs missed while disabled are not made up."""
        if task.kind == TaskKind.SCHEDULED and task.schedule and task.schedule.kind == ScheduleKind.ONCE:
            at = task.schedule.at
            if at is None or at < now - timedelta(minutes=1):
                if task.enabled and task.state == TaskState.ACTIVE:
                    raise ProactiveValidationError("This one-time task's time has passed; set a new time to run it again.")
                return
        task.state = TaskState.ACTIVE
        task.failure_count = 0
        if task.max_runs is not None and task.run_count >= task.max_runs:
            task.run_count = 0
        task.next_run_at = self._first_run(task, now)

    async def set_enabled(self, task_id: str, enabled: bool) -> ProactiveTask:
        task = await self.update_task(task_id, TaskPatch(enabled=enabled))
        logger.info("Proactive task %s %s", task_id, "enabled" if enabled else "disabled")
        return task

    async def delete_task(self, task_id: str) -> None:
        await self.get_task(task_id)
        try:
            await self.cancel(task_id)
        except ProactiveConflict:
            pass
        if not await self._store.delete_task(task_id):
            raise ProactiveNotFound("No proactive task with that id.")
        logger.info("Proactive task %s deleted", task_id)

    async def executions(self, task_id: str | None = None, *, status: str | None = None, limit: int = 20) -> list[Execution]:
        return await self._store.list_executions(task_id=task_id, status=status, limit=limit)

    async def active_executions(self) -> list[Execution]:
        return await self._store.active_executions()

    async def active_execution(self, task_id: str) -> Execution | None:
        found = [e for e in await self._store.list_executions(task_id=task_id, limit=5) if e.active]
        return found[0] if found else None

    async def notifications(self, *, unread_only: bool = False, limit: int = 20, after_id: int | None = None) -> list[Notification]:
        return await self._store.list_notifications(unread_only=unread_only, limit=limit, after_id=after_id)

    async def acknowledge(self, ids: list[int] | None) -> int:
        return await self._store.acknowledge(ids, self.now())

    async def status(self) -> dict[str, Any]:
        counts = await self._store.counts()
        return {
            "enabled": True,
            "tick_seconds": self.config.tick_seconds,
            "default_timezone": self.config.default_timezone,
            "computer_enabled": self.config.computer_enabled,
            "limits": {
                "max_concurrent_runs": self.config.max_concurrent,
                "execution_timeout_seconds": self.config.execution_timeout,
                "min_interval_minutes": self.config.min_interval_minutes,
                "misfire_grace_minutes": self.config.misfire_grace_minutes,
                "approval_timeout_hours": self.config.approval_timeout_hours,
                "max_failures": self.config.max_failures,
                "max_tasks": self.config.max_tasks,
            },
            "counts": counts,
            "conditions": [e.info() for e in condition_types()],
        }

    def describe(self, task: ProactiveTask) -> str:
        """One line, e.g. 'Daily at 08:00 (Asia/Kolkata)' or 'Temperature in Pune below 5, checked every 15 minutes'."""
        try:
            if task.kind == TaskKind.SCHEDULED and task.schedule:
                return describe_schedule(task.schedule, task.timezone)
            if task.condition:
                evaluator = get_condition(task.condition.type)
                minutes = (task.check_interval_seconds or 60) // 60
                return f"{evaluator.describe(evaluator.parse(task.condition.params))}, checked every {minutes} minute{'s' if minutes != 1 else ''}"
        except (ScheduleError, ConditionConfigError):
            pass
        return task.kind.value

    # ================================================================== manual control
    async def run_now(self, task_id: str) -> Execution | None:
        """Run a scheduled task now, or check a monitor now (it runs only if its condition fires)."""
        task = await self.get_task(task_id)
        now = self.now()
        if task.kind == TaskKind.MONITOR:
            return await self._check_monitor(task, now, manual=True)
        draft = ExecutionDraft(trigger=Trigger.MANUAL, trigger_key=f"manual:{uuid.uuid4().hex}", status=S.PENDING,
                               detail="Run now (requested by you)")
        execution = await self._store.insert_execution(task.id, draft)
        if execution is None:
            raise ProactiveConflict("This task is already running; wait for it or cancel it first.")
        task = await self._store.update_task_fields(
            task.id, run_count=task.run_count + 1, last_run_at=now, last_status=S.PENDING.value, updated_at=now
        ) or task
        logger.info("Proactive task %s run manually (execution %s)", task.id, execution.id)
        self._start(task, execution)
        return execution

    async def cancel(self, task_id: str) -> Execution:
        """Stop the task's unfinished execution (running, or waiting for approval). Nothing pending is run."""
        task = await self.get_task(task_id)
        active = await self.active_execution(task_id)
        if active is None:
            raise ProactiveConflict("Nothing is running for this task.")
        driver = self._running.pop(active.id, None)
        if driver is not None and not driver.done():
            driver.cancel()
        if active.workflow_id:
            try:
                await self._engine.cancel(active.workflow_id)
            except (WorkflowStateError, WorkflowNotFound):
                pass
        logger.info("Proactive execution %s of task %s cancelled by the user", active.id, task_id)
        return await self._finish(task, active, S.CANCELLED, error="Cancelled by you.", notify=False)

    async def shutdown(self) -> None:
        """Stop driving runs in this process. Unfinished executions are reconciled at the next start."""
        for run in list(self._running.values()):
            run.cancel()
        if self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)
        self._running.clear()

    # ================================================================== the tick
    async def tick(self) -> dict[str, int]:
        now = self.now()
        report = {"reconciled": await self.reconcile(now), "claimed": 0, "started": 0, "checked": 0}
        report["reminders"] = await self.deliver_due_reminders(now)
        capacity = self.config.max_concurrent - self.running_count
        if capacity <= 0:
            return report
        claimed = await self._store.claim_due(now, capacity, lambda task, active: self._decide(task, active, now))
        report["claimed"] = len(claimed)
        checks = []
        for item in claimed:
            if item.evaluate:
                checks.append(self._check_monitor(item.task, now))
            elif item.execution is not None:
                await self._after_claim(item)
                if item.execution.status == S.PENDING:
                    report["started"] += 1
        if checks:
            report["checked"] = len(checks)
            await asyncio.gather(*checks, return_exceptions=True)
        return report

    async def deliver_due_reminders(self, now: datetime) -> int:
        """Notify (and speak) for plain reminders (the `reminders` tool / POST /api/reminders) that have come due.

        Those reminders live in SQLite and, before this, nothing ever looked at them when they came due: only a
        notify-only proactive task produced a notification. Each reminder gets exactly one notification (the
        dedupe key is its id, so repeated ticks, restarts and several workers never repeat it). Reminders that
        were already overdue by more than the misfire grace (ALFRED was not running) are left alone, like a
        skipped scheduled run: a stale alarm is noise, and the reminder stays listed.
        """
        sqlite = self._ctx.store
        if sqlite is None:
            return 0
        try:
            now_utc = now.astimezone(timezone.utc)
            floor = (now_utc - timedelta(minutes=self.config.misfire_grace_minutes)).isoformat(timespec="seconds")
            rows = await sqlite.run(sqlite.list_reminders, "past", now_utc.isoformat(timespec="seconds"), 100)
        except Exception:  # noqa: BLE001 - reminders must never break the tick
            logger.exception("Could not read due reminders")
            return 0
        created = 0
        for row in sorted(rows, key=lambda r: (r["due_at"], r["id"])):
            if row["due_at"] < floor:
                continue
            title = str(row["title"]).strip()
            notes = str(row.get("notes") or "").strip()
            made = await self._notify(
                "task_notice", "info", title or "Reminder", notes or "", None, None,
                dedupe=f"reminder:{row['id']}", speak=True,
            )
            if made is not None:
                created += 1
                logger.info("Reminder %s came due; notification %s created", row["id"], made.id)
        return created

    def _decide(self, task: ProactiveTask, active: bool, now: datetime) -> Claim:
        """What one due task does now. Pure: runs inside the claim transaction."""
        task = task.model_copy(deep=True)
        task.updated_at = now
        if task.kind == TaskKind.MONITOR:
            task.next_run_at = now + timedelta(seconds=task.check_interval_seconds or 60)
            task.last_checked_at = now
            return Claim(task=task, evaluate=True)

        assert task.schedule is not None and task.next_run_at is not None
        due = task.next_run_at.astimezone(timezone.utc)
        key = f"schedule:{due.isoformat()}"  # always UTC: the same occurrence always has the same key
        late = now - due > timedelta(minutes=self.config.misfire_grace_minutes)
        if late:
            draft = ExecutionDraft(
                trigger=Trigger.SCHEDULE, trigger_key=key, scheduled_for=due, status=S.SKIPPED, finished_at=now,
                detail=(
                    f"Missed: the scheduled time passed more than {self.config.misfire_grace_minutes} minutes ago "
                    "(ALFRED was not running or was busy), so this run was skipped rather than run late."
                ),
            )
            task.last_status = S.SKIPPED.value
        elif active:
            draft = ExecutionDraft(
                trigger=Trigger.SCHEDULE, trigger_key=key, scheduled_for=due, status=S.SKIPPED, finished_at=now,
                detail="Skipped: the previous run of this task was still in progress.",
            )
            task.last_status = S.SKIPPED.value
        else:
            draft = ExecutionDraft(trigger=Trigger.SCHEDULE, trigger_key=key, scheduled_for=due, status=S.PENDING,
                                   detail="Scheduled run")
            task.run_count += 1
            task.last_run_at = now
            task.last_triggered_at = now
            task.last_status = S.PENDING.value
        task.next_run_at = next_run(task.schedule, task.timezone, after=max(due, now))
        if task.next_run_at is None or (task.max_runs is not None and task.run_count >= task.max_runs):
            task.next_run_at = None
            task.state = TaskState.COMPLETED
        return Claim(task=task, execution=draft)

    async def _after_claim(self, item: Claimed) -> None:
        execution = item.execution
        assert execution is not None
        if execution.status == S.PENDING:
            logger.info("Proactive task %s triggered by its schedule (execution %s)", item.task.id, execution.id)
            self._start(item.task, execution)
        elif execution.detail and execution.detail.startswith("Missed"):
            logger.info("Proactive task %s missed a run at %s", item.task.id, execution.scheduled_for)
            await self._notify(
                "task_missed", "warning", f"Missed: {item.task.name}",
                f"Not run at {execution.scheduled_for:%Y-%m-%d %H:%M} UTC because ALFRED was not running (or was busy); "
                "skipped rather than run late.",
                item.task, execution, dedupe=f"exec:{execution.id}:missed",
            )
        else:
            logger.info("Proactive task %s skipped a run: previous run still in progress", item.task.id)

    # ================================================================== monitors
    async def _check_monitor(self, task: ProactiveTask, now: datetime, *, manual: bool = False) -> Execution | None:
        """Evaluate a monitor's condition once and fire it if it newly holds. Returns the execution it started, if any."""
        assert task.condition is not None
        previous = task.condition_state or {}
        try:
            evaluator = get_condition(task.condition.type)
            params = evaluator.parse(task.condition.params)
            result = await asyncio.wait_for(
                evaluator.evaluate(params, previous.get("data") or {}, self._ctx, now), CHECK_TIMEOUT_SECONDS
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - any check failure counts against the task, never crashes the tick
            message = str(exc) if isinstance(exc, (ConditionError, ConditionConfigError)) else (
                "The check took too long." if isinstance(exc, TimeoutError) else "The check failed unexpectedly."
            )
            if not isinstance(exc, (ConditionError, ConditionConfigError, TimeoutError)):
                logger.exception("Check of proactive task %s failed unexpectedly", task.id)
            await self._check_failed(task, now, message)
            return None

        fields: dict[str, Any] = {"failure_count": 0, "last_error": None, "last_checked_at": now, "updated_at": now}
        was_met = bool(previous.get("met"))
        fresh = result.met and (
            evaluator.one_shot or not was_met or (result.fingerprint is not None and result.fingerprint != previous.get("fingerprint"))
        )
        cooling = bool(
            fresh and task.cooldown_seconds and task.last_triggered_at
            and now - task.last_triggered_at < timedelta(seconds=task.cooldown_seconds)
        )
        if not cooling:  # during a cooldown the old state is kept, so the occurrence fires once the cooldown ends
            fields["condition_state"] = {
                "met": result.met, "fingerprint": result.fingerprint, "data": result.data,
                "summary": result.summary, "checked_at": now.isoformat(),
            }
        fields["last_status"] = "condition_met" if result.met else "condition_not_met"
        execution: Execution | None = None
        if fresh and not cooling:
            draft = ExecutionDraft(trigger=Trigger.CONDITION, trigger_key=f"condition:{now.isoformat()}:{uuid.uuid4().hex[:8]}",
                                   status=S.PENDING, detail=_clip(result.summary, 300))
            execution = await self._store.insert_execution(task.id, draft)
            if execution is None:
                logger.info("Proactive task %s fired but a previous run is still in progress; skipped", task.id)
                await self._store.insert_execution(task.id, draft.model_copy(update={
                    "trigger_key": draft.trigger_key + ":skipped", "status": S.SKIPPED, "finished_at": now,
                    "detail": f"Skipped: {result.summary} -- the previous run was still in progress.",
                }))
                fields["last_status"] = S.SKIPPED.value
            else:
                runs = task.run_count + 1
                fields.update(run_count=runs, last_run_at=now, last_triggered_at=now, last_status=S.PENDING.value)
                if evaluator.one_shot or (task.max_runs is not None and runs >= task.max_runs):
                    fields.update(state=TaskState.COMPLETED, next_run_at=None)
                logger.info("Proactive task %s: condition triggered (execution %s)", task.id, execution.id)
        if manual:
            logger.info("Proactive task %s checked on request: %s", task.id, fields["last_status"])
        updated = await self._store.update_task_fields(task.id, **fields)
        if execution is not None:
            self._start(updated or task, execution, trigger_summary=result.summary, details=result.details)
        return execution

    async def _check_failed(self, task: ProactiveTask, now: datetime, message: str) -> None:
        failures = task.failure_count + 1
        fields: dict[str, Any] = {
            "failure_count": failures, "last_error": _clip(message, 500), "last_status": "check_failed",
            "last_checked_at": now, "updated_at": now,
        }
        logger.warning("Check of proactive task %s failed (%s of %s): %s", task.id, failures, task.max_failures, message)
        if failures >= task.max_failures:
            fields.update(enabled=False, state=TaskState.FAILED, next_run_at=None)
        await self._store.update_task_fields(task.id, **fields)
        if failures >= task.max_failures:
            await self._notify(
                "monitor_disabled", "error", f"Monitoring stopped: {task.name}",
                f"The check failed {failures} times in a row and the task was disabled. Last error: {message}",
                task, None, dedupe=f"task:{task.id}:disabled:{now.isoformat()}",
            )
        elif failures == 1:
            await self._notify(
                "monitor_check_failed", "warning", f"Check failed: {task.name}",
                f"{message} It will be retried at the next check (up to {task.max_failures} failures in a row).",
                task, None, dedupe=f"task:{task.id}:checkfail:{now.isoformat()}",
            )

    # ================================================================== execution
    def _start(self, task: ProactiveTask, execution: Execution, *, trigger_summary: str | None = None, details: str = "") -> None:
        driver = asyncio.create_task(self._execute(task, execution, trigger_summary, details), name=f"proactive-{execution.id}")
        self._track(execution.id, driver)

    def _track(self, execution_id: int, driver: asyncio.Task) -> None:
        self._running[execution_id] = driver
        driver.add_done_callback(
            lambda t, eid=execution_id: self._running.pop(eid, None) if self._running.get(eid) is t else None
        )

    def excluded_tools(self, task: ProactiveTask) -> list[str]:
        """Tools this task's runs never see: always workflow/proactive; the computer unless allowed; with
        read-only, every tool that can do more than read."""
        excluded = set(ALWAYS_EXCLUDED)
        if not task.permissions.allow_computer or task.permissions.read_only:
            excluded.add("computer")
        if task.permissions.read_only:
            excluded |= {t.name for t in self._tools.list_tools() if t.permission_level != PermissionLevel.LOW}
        return sorted(excluded)

    @staticmethod
    def _request(task: ProactiveTask, trigger_summary: str | None) -> str:
        request = task.instructions
        if trigger_summary:
            request += f" (This run was started because a monitored condition was met: {trigger_summary}.)"
        return request

    async def _execute(self, task: ProactiveTask, execution: Execution, trigger_summary: str | None, details: str) -> None:
        started = self.now()
        execution = await self._store.update_execution(execution.id, status=S.RUNNING, started_at=started) or execution
        await self._store.update_task_fields(task.id, last_status=S.RUNNING.value, updated_at=started)
        logger.info("Proactive execution %s of task %s started (%s, %s)", execution.id, task.id, task.mode.value, execution.trigger.value)
        try:
            if task.mode == RunMode.NOTIFY:
                body = "; ".join(p for p in (trigger_summary, details) if p) or task.instructions or task.name
                kind = "condition_triggered" if execution.trigger == Trigger.CONDITION else "task_notice"
                # A notify-only task is a reminder or an alert the user asked for: it is also spoken aloud.
                await self._notify(kind, "info", task.name, body, task, execution, dedupe=f"exec:{execution.id}:notice", speak=True)
                await self._finish(task, execution, S.COMPLETED, result=body, notify=False)
                return
            if execution.trigger == Trigger.CONDITION and details:
                await self._notify(
                    "condition_triggered", "info", f"Condition met: {task.name}", "; ".join(p for p in (trigger_summary, details) if p),
                    task, execution, dedupe=f"exec:{execution.id}:triggered",
                )
            origin = WorkflowOrigin(
                kind="proactive", task_id=task.id, task_name=task.name, trigger=execution.trigger.value,
                execution_id=execution.id, strict=True, excluded_tools=self.excluded_tools(task),
            )
            request = self._request(task, trigger_summary)
            if task.mode == RunMode.WORKFLOW:
                wf = await self._engine.create(request, origin=origin)
            else:
                plan = Plan(title=task.name, tasks=[PlannedTask(id="t1", description=request)])
                wf = await self._engine.create_from_plan(request, plan, origin=origin)
            execution = await self._store.update_execution(execution.id, workflow_id=wf.id) or execution
            logger.info("Proactive execution %s started workflow %s", execution.id, wf.id)
            await self._follow(task, execution, wf.id)
        except asyncio.CancelledError:
            raise
        except (PlanningError, PlanValidationError, WorkflowError) as exc:
            await self._finish(task, execution, S.FAILED, error=str(exc))
        except Exception:  # noqa: BLE001 - a broken run must end in a clear, recorded state
            logger.exception("Proactive execution %s failed unexpectedly", execution.id)
            await self._finish(task, execution, S.FAILED, error="An unexpected error stopped this run.")

    async def _follow(self, task: ProactiveTask, execution: Execution, workflow_id: str) -> None:
        """Wait (bounded) for the workflow's next stopping point and record it."""
        run = self._engine.spawn(workflow_id)
        try:
            await asyncio.wait_for(asyncio.shield(run), self.config.execution_timeout)
        except TimeoutError:
            try:
                await self._engine.cancel(workflow_id)
            except (WorkflowStateError, WorkflowNotFound):
                pass
            await self._finish(task, execution, S.TIMED_OUT,
                               error=f"Stopped after {self.config.execution_timeout} seconds (PROACTIVE_EXECUTION_TIMEOUT_SECONDS).")
            return
        await self._settle(task, execution, await self._engine.get(workflow_id))

    async def _settle(self, task: ProactiveTask | None, execution: Execution, wf: Workflow) -> None:
        if wf.status == WorkflowStatus.WAITING_FOR_APPROVAL:
            if execution.status != S.WAITING_FOR_APPROVAL:
                await self._store.update_execution(execution.id, status=S.WAITING_FOR_APPROVAL)
                if task is not None:
                    await self._store.update_task_fields(task.id, last_status=S.WAITING_FOR_APPROVAL.value, updated_at=self.now())
            waiting = [t for t in wf.tasks if t.status == TaskStatus.WAITING_FOR_APPROVAL and t.pending_approval]
            for item in waiting:
                approval = item.pending_approval
                assert approval is not None
                if approval.decision is None:
                    logger.info("Proactive execution %s waits for approval of '%s'", execution.id, approval.tool_name)
                    await self._notify(
                        "approval_required", "warning", f"Approval needed: {task.name if task else wf.title}",
                        f"{approval.description}. Open Activity to approve or reject it; nothing runs until you do.",
                        task, execution, dedupe=f"exec:{execution.id}:approval:{approval.call_id}", workflow_id=wf.id,
                    )
            return
        if wf.status == WorkflowStatus.COMPLETED:
            await self._finish(task, execution, S.COMPLETED, result=wf.result or wf.summary)
        elif wf.status == WorkflowStatus.FAILED:
            await self._finish(task, execution, S.FAILED, error=wf.failure or "The workflow failed.")
        elif wf.status == WorkflowStatus.CANCELLED:
            await self._finish(task, execution, S.CANCELLED, error="The workflow was cancelled.", notify=False)
        # Anything else is still in progress; reconcile() follows it.

    async def _finish(
        self, task: ProactiveTask | None, execution: Execution, status: ExecutionStatus, *,
        result: str | None = None, error: str | None = None, notify: bool = True,
    ) -> Execution:
        now = self.now()
        started = execution.started_at or execution.created_at
        updated = await self._store.update_execution(
            execution.id, status=status, result=_clip(result, MAX_RESULT_CHARS), error=_clip(error, 1000),
            finished_at=now, duration_ms=max(0, int((now - started).total_seconds() * 1000)) if started else None,
        ) or execution
        logger.info("Proactive execution %s finished: %s", execution.id, status.value)
        fresh = await self._store.get_task(execution.task_id) if task is not None else None
        if fresh is None:
            return updated
        fields: dict[str, Any] = {"last_status": status.value, "last_error": _clip(error, 500), "updated_at": now}
        failed = status in (S.FAILED, S.TIMED_OUT)
        if status == S.COMPLETED:
            fields["failure_count"] = 0
        elif failed:
            fields["failure_count"] = fresh.failure_count + 1
            if fields["failure_count"] >= fresh.max_failures:
                fields.update(enabled=False, state=TaskState.FAILED, next_run_at=None)
        await self._store.update_task_fields(fresh.id, **fields)
        if notify and status == S.COMPLETED:
            await self._notify("task_completed", "success", f"Done: {fresh.name}", _clip(result, MAX_BODY_CHARS) or "Completed.",
                               fresh, updated, dedupe=f"exec:{execution.id}:completed", workflow_id=updated.workflow_id)
        elif notify and failed:
            await self._notify("task_failed", "error", f"Failed: {fresh.name}", error or "The run failed.",
                               fresh, updated, dedupe=f"exec:{execution.id}:failed", workflow_id=updated.workflow_id)
        elif notify and status in (S.INTERRUPTED, S.CANCELLED):
            await self._notify("task_stopped", "warning", f"Stopped: {fresh.name}", error or "The run was stopped.",
                               fresh, updated, dedupe=f"exec:{execution.id}:stopped", workflow_id=updated.workflow_id)
        if failed and fields.get("state") == TaskState.FAILED:
            logger.warning("Proactive task %s disabled after %s consecutive failures", fresh.id, fields["failure_count"])
            await self._notify(
                "task_disabled", "error", f"Disabled: {fresh.name}",
                f"It failed {fields['failure_count']} times in a row, so it will not run again until you re-enable it.",
                fresh, updated, dedupe=f"exec:{execution.id}:disabled",
            )
        return updated

    # ================================================================== reconciliation
    async def reconcile(self, now: datetime | None = None) -> int:
        """Bring unfinished executions this process is not driving up to date. Returns how many changed."""
        now = now or self.now()
        changed = 0
        for execution in await self._store.active_executions():
            if execution.id in self._running:
                continue
            task = await self._store.get_task(execution.task_id)
            try:
                changed += await self._reconcile_one(task, execution, now)
            except Exception:  # noqa: BLE001 - one bad record must not stop the others
                logger.exception("Could not reconcile proactive execution %s", execution.id)
        return changed

    async def _reconcile_one(self, task: ProactiveTask | None, execution: Execution, now: datetime) -> int:
        if execution.workflow_id is None:
            if task is not None and task.mode == RunMode.NOTIFY and execution.status == S.PENDING:
                self._start(task, execution)  # claimed but not yet delivered (e.g. a restart in between)
                return 1
            await self._finish(task, execution, S.INTERRUPTED,
                               error="ALFRED stopped before this run could start; it was not run. Run it again if needed.")
            return 1
        try:
            wf = await self._engine.get(execution.workflow_id)
        except WorkflowNotFound:
            await self._finish(task, execution, S.INTERRUPTED, error="Its workflow no longer exists.")
            return 1
        if wf.is_terminal:
            await self._settle(task, execution, wf)
            return 1
        if wf.status == WorkflowStatus.WAITING_FOR_APPROVAL:
            requested = [t.pending_approval.requested_at for t in wf.tasks if t.pending_approval and t.pending_approval.decision is None]
            if requested and now - min(requested) > timedelta(hours=self.config.approval_timeout_hours):
                try:
                    await self._engine.cancel(wf.id)
                except (WorkflowStateError, WorkflowNotFound):
                    pass
                await self._finish(
                    task, execution, S.CANCELLED,
                    error=f"No approval within {self.config.approval_timeout_hours} hours, so the action was not run.",
                )
                return 1
            await self._settle(task, execution, wf)
            return 0
        if self._engine.is_running(wf.id):  # approved by the user and running again: follow it to the end
            if execution.status != S.RUNNING:
                execution = await self._store.update_execution(execution.id, status=S.RUNNING) or execution
            if task is not None:
                follower = asyncio.create_task(self._follow(task, execution, wf.id), name=f"proactive-follow-{execution.id}")
                self._track(execution.id, follower)
            return 1
        if now - wf.updated_at < timedelta(seconds=max(60, 2 * self.config.tick_seconds)):
            return 0  # just resumed by the user; give the run a moment to start
        # Stored as in progress but nothing runs it: ALFRED restarted mid-run. Stop it rather than repeat side effects.
        try:
            await self._engine.resume(wf.id)
        except (WorkflowStateError, WorkflowError):
            pass
        try:
            await self._engine.cancel(wf.id)
        except (WorkflowStateError, WorkflowNotFound):
            pass
        await self._finish(
            task, execution, S.INTERRUPTED,
            error="ALFRED restarted while this was running; it was stopped rather than repeated. Run it again if needed.",
        )
        return 1

    # ================================================================== notifications
    async def _notify(
        self, kind: str, severity: str, title: str, body: str, task: ProactiveTask | None, execution: Execution | None,
        *, dedupe: str, workflow_id: str | None = None, speak: bool = False,
    ) -> Notification | None:
        try:
            created = await self._store.add_notification(NotificationDraft(
                kind=kind, severity=severity, title=_clip(title, 200) or kind, body=_clip(body, MAX_BODY_CHARS) or "",
                task_id=task.id if task else None, execution_id=execution.id if execution else None,
                workflow_id=workflow_id or (execution.workflow_id if execution else None), dedupe_key=dedupe,
                speak=speak,
            ))
        except Exception:  # noqa: BLE001 - a notification must never break the run it reports on
            logger.exception("Could not store a notification (%s)", kind)
            return None
        if created is not None:
            logger.info("Notification %s created (%s) for task %s", created.id, kind, task.id if task else "-")
        return created

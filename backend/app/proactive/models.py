"""
Proactive task data models (Phase 8).

A `ProactiveTask` is a user-configured piece of work ALFRED starts on its own: on a schedule (`scheduled`) or when
a monitored condition becomes true (`monitor`). Every start is an `Execution` (one per trigger occurrence, never
two), and anything the user should know about becomes a `Notification`. Running the work itself is delegated to
the Phase 5 workflow engine; these models only describe what to run, when, under which permissions, and what
happened.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_task_id() -> str:
    return uuid.uuid4().hex


class TaskKind(str, Enum):
    SCHEDULED = "scheduled"
    MONITOR = "monitor"


class RunMode(str, Enum):
    #: One agent step (the existing orchestrator, run as a single-task workflow).
    AGENT = "agent"
    #: The workflow planner breaks the instructions into dependent tasks first.
    WORKFLOW = "workflow"
    #: Only tell the user (no model call, no tools): a reminder or an alert.
    NOTIFY = "notify"


class ScheduleKind(str, Enum):
    ONCE = "once"
    DAILY = "daily"
    WEEKLY = "weekly"
    INTERVAL = "interval"


class TaskState(str, Enum):
    ACTIVE = "active"
    #: A one-time task ran, a one-shot condition fired, or `max_runs` was reached.
    COMPLETED = "completed"
    #: Disabled after `max_failures` consecutive failures.
    FAILED = "failed"


class Trigger(str, Enum):
    SCHEDULE = "schedule"
    CONDITION = "condition"
    MANUAL = "manual"


class ExecutionStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"
    TIMED_OUT = "timed_out"
    INTERRUPTED = "interrupted"


E = ExecutionStatus
ACTIVE_EXECUTION_STATUSES = frozenset({E.PENDING, E.RUNNING, E.WAITING_FOR_APPROVAL})
FINISHED_EXECUTION_STATUSES = frozenset(set(E) - ACTIVE_EXECUTION_STATUSES)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class Schedule(BaseModel):
    """When a scheduled task runs. Times of day are wall-clock times in the task's timezone."""

    kind: ScheduleKind
    #: once: the moment to run (an ISO time without an offset is read in the task's timezone).
    at: datetime | None = None
    #: daily / weekly: "HH:MM" (24-hour).
    time: str | None = Field(default=None, max_length=5)
    #: weekly: 0 = Monday ... 6 = Sunday.
    days: list[int] = Field(default_factory=list, max_length=7)
    #: interval: minutes between runs.
    every_minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 7)
    #: interval: the first run (defaults to one interval after creation).
    start_at: datetime | None = None
    #: optional: no run after this moment.
    end_at: datetime | None = None


class Condition(BaseModel):
    """A monitored condition: one of the registered condition types and its parameters."""

    type: str = Field(..., min_length=1, max_length=40)
    params: dict[str, Any] = Field(default_factory=dict)


class Permissions(BaseModel):
    """What an unattended run may use. Whatever is set here, every action above LOW still asks the user first."""

    #: Only read-only (LOW) tools are offered: the run can look things up but never change anything.
    read_only: bool = True
    #: Offer the Phase 7 `computer` tool (only when COMPUTER_ENABLED=true and not read-only).
    allow_computer: bool = False


class ProactiveTask(BaseModel):
    id: str = Field(default_factory=new_task_id)
    name: str
    kind: TaskKind
    instructions: str = ""
    mode: RunMode = RunMode.AGENT
    schedule: Schedule | None = None
    condition: Condition | None = None
    check_interval_seconds: int | None = None
    timezone: str = "UTC"
    permissions: Permissions = Field(default_factory=Permissions)
    enabled: bool = True
    state: TaskState = TaskState.ACTIVE
    max_runs: int | None = None
    cooldown_seconds: int = 0
    max_failures: int = 3
    run_count: int = 0
    failure_count: int = 0
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    last_checked_at: datetime | None = None
    last_triggered_at: datetime | None = None
    condition_state: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def schedulable(self) -> bool:
        return self.enabled and self.state == TaskState.ACTIVE


class Execution(BaseModel):
    id: int
    task_id: str
    trigger: Trigger
    trigger_key: str
    scheduled_for: datetime | None = None
    status: ExecutionStatus
    workflow_id: str | None = None
    detail: str | None = None
    result: str | None = None
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_EXECUTION_STATUSES


class ExecutionDraft(BaseModel):
    """An execution about to be recorded (the store assigns the id)."""

    trigger: Trigger
    trigger_key: str
    status: ExecutionStatus
    scheduled_for: datetime | None = None
    detail: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class Notification(BaseModel):
    id: int
    kind: str
    severity: str = "info"
    title: str
    body: str = ""
    task_id: str | None = None
    execution_id: int | None = None
    workflow_id: str | None = None
    dedupe_key: str
    #: A reminder the browser should also say aloud (never set for ordinary notifications or activity).
    speak: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    acknowledged_at: datetime | None = None


class NotificationDraft(BaseModel):
    kind: str
    severity: str = "info"
    title: str
    body: str = ""
    task_id: str | None = None
    execution_id: int | None = None
    workflow_id: str | None = None
    dedupe_key: str
    speak: bool = False


# ---- API / tool input ------------------------------------------------------------------------------------


class TaskSpec(BaseModel):
    """What the user configures when creating a task (validated further by the service)."""

    name: str = Field(..., min_length=1, max_length=120)
    kind: TaskKind = TaskKind.SCHEDULED
    instructions: str = Field(default="", max_length=4000)
    mode: RunMode = RunMode.AGENT
    schedule: Schedule | None = None
    condition: Condition | None = None
    check_interval_minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 7)
    timezone: str | None = Field(default=None, max_length=64)
    permissions: Permissions = Field(default_factory=Permissions)
    enabled: bool = True
    max_runs: int | None = Field(default=None, ge=1, le=10000)
    cooldown_minutes: int = Field(default=0, ge=0, le=60 * 24 * 7)
    max_failures: int | None = Field(default=None, ge=1, le=20)


class TaskPatch(BaseModel):
    """A partial edit. The kind of a task cannot change (create a new task instead)."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    instructions: str | None = Field(default=None, max_length=4000)
    mode: RunMode | None = None
    schedule: Schedule | None = None
    condition: Condition | None = None
    check_interval_minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 7)
    timezone: str | None = Field(default=None, max_length=64)
    permissions: Permissions | None = None
    enabled: bool | None = None
    max_runs: int | None = Field(default=None, ge=1, le=10000)
    cooldown_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 7)
    max_failures: int | None = Field(default=None, ge=1, le=20)

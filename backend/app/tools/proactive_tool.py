"""proactive: schedule, list, enable, disable, run or delete proactive tasks from chat or voice (Phase 8).

Creating a task here makes a read-only scheduled task (it can look things up and report, never change anything);
monitors, write permissions and computer access are configured in the Proactive tasks panel or the API. Whatever a
task is allowed, every action above LOW still asks the user when it runs.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, model_validator

from app.database.postgres import DatabaseUnavailable
from app.proactive.models import WEEKDAYS, Permissions, ProactiveTask, RunMode, Schedule, ScheduleKind, TaskKind, TaskSpec
from app.proactive.service import ProactiveError, ProactiveService
from app.scheduling import task_confirmation
from app.tools.base import BaseTool, PermissionLevel, ToolResult


class ProactiveAction(str, Enum):
    CREATE = "create"
    LIST = "list"
    ENABLE = "enable"
    DISABLE = "disable"
    RUN_NOW = "run_now"
    DELETE = "delete"


class Weekday(str, Enum):
    MON = "mon"
    TUE = "tue"
    WED = "wed"
    THU = "thu"
    FRI = "fri"
    SAT = "sat"
    SUN = "sun"


class ProactiveInput(BaseModel):
    action: ProactiveAction = Field(
        ..., description="create a scheduled task, list tasks, enable / disable / run_now / delete one."
    )
    name: str | None = Field(default=None, max_length=120, description="create: a short name, e.g. 'Morning briefing'.")
    instructions: str | None = Field(
        default=None, max_length=2000,
        description="create: what ALFRED should do each time, in the user's words (e.g. 'tell me the weather in Pune').",
    )
    schedule: ScheduleKind | None = Field(default=None, description="create: once, daily, weekly or interval.")
    at: str | None = Field(default=None, max_length=40, description="once: ISO 8601 date-time, e.g. 2026-12-01T09:00:00.")
    time: str | None = Field(default=None, max_length=5, description="daily / weekly: time of day HH:MM (24-hour).")
    days: list[Weekday] | None = Field(default=None, description="weekly: days, e.g. ['mon', 'wed', 'fri'].")
    every_minutes: int | None = Field(default=None, ge=1, le=10080, description="interval: minutes between runs.")
    timezone: str | None = Field(default=None, max_length=64, description="IANA timezone; defaults to the user's.")
    notify_only: bool = Field(default=False, description="create: just tell the user (a notification that is also spoken; no lookups), like an alarm.")
    task_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", description="enable / disable / run_now / delete.")

    @model_validator(mode="after")
    def _check(self) -> "ProactiveInput":
        if self.action == ProactiveAction.CREATE:
            if not (self.name and self.name.strip()) or self.schedule is None:
                raise ValueError("'name' and 'schedule' are required to create a task.")
            if not self.notify_only and not (self.instructions and self.instructions.strip()):
                raise ValueError("'instructions' are required unless notify_only is true.")
        elif self.action != ProactiveAction.LIST and not self.task_id:
            raise ValueError("'task_id' is required for this action (list the tasks to find it).")
        return self


def task_view(task: ProactiveTask, description: str) -> dict:
    view = {
        "task_id": task.id, "name": task.name, "kind": task.kind.value, "when": description,
        "enabled": task.enabled, "state": task.state.value, "mode": task.mode.value,
        "next_run_at": task.next_run_at.isoformat() if task.next_run_at else None,
        "last_run_at": task.last_run_at.isoformat() if task.last_run_at else None,
        "last_status": task.last_status,
    }
    if task.last_error:
        view["last_error"] = task.last_error
    return view


class ProactiveTool(BaseTool):
    name = "proactive"
    description = (
        "Schedule work ALFRED does on its own later or repeatedly (a daily briefing, a weekly check, a one-time "
        "reminder at a given time), and list, enable, disable, run or delete such tasks. Tasks created here are "
        "read-only: they look things up and report back. Resolve relative times ('tomorrow at 9') before calling. "
        "For a plain 'remind me at ... to ...' use the reminders tool; if a reminder must repeat, create it here with "
        "notify_only=true and the reminder text in instructions."
    )
    permission_level = PermissionLevel.HIGH
    input_model = ProactiveInput

    def __init__(self, service: ProactiveService):
        self._service = service

    def permission_for(self, arguments: ProactiveInput) -> PermissionLevel:
        if arguments.action in (ProactiveAction.LIST, ProactiveAction.DISABLE):
            return PermissionLevel.LOW  # reading, or stopping future runs, never starts anything
        if arguments.action == ProactiveAction.DELETE:
            return PermissionLevel.HIGH
        return PermissionLevel.MEDIUM

    def describe_call(self, arguments: ProactiveInput) -> str:
        if arguments.action == ProactiveAction.CREATE:
            when = {
                ScheduleKind.ONCE: f"once at {arguments.at}",
                ScheduleKind.DAILY: f"every day at {arguments.time}",
                ScheduleKind.WEEKLY: f"every {', '.join(d.value for d in arguments.days or [])} at {arguments.time}",
                ScheduleKind.INTERVAL: f"every {arguments.every_minutes} minutes",
            }.get(arguments.schedule, "on a schedule")  # type: ignore[arg-type]
            return f"I can schedule '{arguments.name}' to run {when}"
        verb = {ProactiveAction.ENABLE: "enable", ProactiveAction.RUN_NOW: "run now", ProactiveAction.DELETE: "delete",
                ProactiveAction.DISABLE: "disable"}.get(arguments.action, "list")
        return f"I can {verb} that proactive task" if arguments.task_id else "I can list your proactive tasks"

    async def execute(self, arguments: ProactiveInput) -> ToolResult:
        args = ProactiveInput.model_validate(arguments)
        service = self._service
        try:
            if args.action == ProactiveAction.LIST:
                tasks = await service.list_tasks(limit=50)
                return ToolResult.ok({"count": len(tasks), "tasks": [task_view(t, service.describe(t)) for t in tasks]})
            if args.action == ProactiveAction.CREATE:
                schedule = Schedule(
                    kind=args.schedule, at=args.at, time=args.time,  # type: ignore[arg-type]
                    days=[WEEKDAYS.index(d.value) for d in args.days or []], every_minutes=args.every_minutes,
                )
                task = await service.create_task(TaskSpec(
                    name=args.name or "", kind=TaskKind.SCHEDULED, instructions=(args.instructions or "").strip(),
                    mode=RunMode.NOTIFY if args.notify_only else RunMode.AGENT, schedule=schedule,
                    timezone=args.timezone, permissions=Permissions(read_only=True, allow_computer=False),
                ))
                return ToolResult.ok(
                    {"created": task_view(task, service.describe(task))}, scheduled=task_confirmation(task)
                )
            assert args.task_id is not None
            if args.action in (ProactiveAction.ENABLE, ProactiveAction.DISABLE):
                task = await service.set_enabled(args.task_id, args.action == ProactiveAction.ENABLE)
                return ToolResult.ok({"task": task_view(task, service.describe(task))})
            if args.action == ProactiveAction.RUN_NOW:
                execution = await service.run_now(args.task_id)
                return ToolResult.ok({
                    "started": execution is not None,
                    "note": "It runs in the background; the result appears in Activity and as a notification.",
                })
            await service.delete_task(args.task_id)
            return ToolResult.ok({"deleted_task_id": args.task_id})
        except ProactiveError as exc:
            return ToolResult.fail(str(exc))
        except ValueError as exc:
            return ToolResult.fail(f"That schedule is not valid: {exc}")
        except DatabaseUnavailable:
            return ToolResult.fail("Proactive task storage is unavailable right now.")

"""
Proactive tasks API (Phase 8). Needs PostgreSQL; without it every endpoint but /status and /conditions answers 503.

GET    /api/proactive/status                       scheduler state, limits, counts, condition types
GET    /api/proactive/conditions                   the condition types monitors can use (with parameter schemas)
GET    /api/proactive/tasks?kind=                  tasks (scheduled | monitor), each with its unfinished execution
POST   /api/proactive/tasks                        create a task
GET    /api/proactive/tasks/{id}                   one task with its recent executions
PATCH  /api/proactive/tasks/{id}                   edit a task (partial)
DELETE /api/proactive/tasks/{id}                   delete it (an unfinished execution is cancelled first)
POST   /api/proactive/tasks/{id}/enable|disable    switch future runs on or off
POST   /api/proactive/tasks/{id}/run               run now (a monitor: check now)
POST   /api/proactive/tasks/{id}/cancel            cancel the unfinished execution
GET    /api/proactive/tasks/{id}/executions        execution history
GET    /api/proactive/executions?status=           recent executions of all tasks (e.g. status=failed)
GET    /api/proactive/notifications?unread=        notifications, newest first (with after_id=N: newer than N, oldest first)
POST   /api/proactive/notifications/{id}/ack       acknowledge one
POST   /api/proactive/notifications/ack-all        acknowledge all

Approving a run's action is not here: it is the existing workflow approval (POST /api/workflows/{id}/approve),
answered by the user in the Activity panel. Nothing in this API can approve anything.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel

from app.api.deps import get_proactive, get_proactive_scheduler
from app.api.schedule_schema import ScheduledConfirmation
from app.database.postgres import DatabaseUnavailable
from app.proactive.conditions import condition_types
from app.proactive.models import Execution, ExecutionStatus, Notification, ProactiveTask, TaskKind, TaskPatch, TaskSpec
from app.proactive.service import (
    ProactiveConflict,
    ProactiveError,
    ProactiveNotFound,
    ProactiveService,
    ProactiveValidationError,
)
from app.scheduling import task_confirmation

logger = logging.getLogger("alfred.api.proactive")

router = APIRouter(prefix="/api/proactive", tags=["proactive"])

TaskId = Path(..., pattern=r"^[0-9a-f]{32}$", description="Proactive task id.")
T = TypeVar("T")
_DISABLED = "Proactive tasks need PostgreSQL: set DATABASE_URL (see .env.example) and keep PROACTIVE_ENABLED=true."


class TaskView(ProactiveTask):
    description: str = ""
    active_execution: Execution | None = None


class TaskCreated(TaskView):
    """A saved task plus the sentence ALFRED says for it (only returned once the task is stored)."""

    confirmation: ScheduledConfirmation | None = None


class TaskDetail(TaskView):
    executions: list[Execution] = []


class RunResponse(BaseModel):
    task: TaskView
    execution: Execution | None = None


class AckResponse(BaseModel):
    acknowledged: int


def require_proactive() -> ProactiveService:
    service = get_proactive()
    if service is None:
        raise HTTPException(status_code=503, detail=_DISABLED)
    return service


async def _guard(action: Awaitable[T]) -> T:
    try:
        return await action
    except ProactiveNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProactiveConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProactiveValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ProactiveError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (HTTPException, DatabaseUnavailable):
        raise
    except Exception as exc:  # noqa: BLE001 - never leak internals to the client
        logger.exception("Unexpected error in proactive API")
        raise HTTPException(status_code=500, detail="ALFRED hit an unexpected internal error processing that request.") from exc


async def _view(service: ProactiveService, task: ProactiveTask, active: Execution | None = None, *, lookup: bool = True) -> TaskView:
    if active is None and lookup:
        active = await service.active_execution(task.id)
    return TaskView(**task.model_dump(), description=service.describe(task), active_execution=active)


_reported_latest: int | None = None


def _log_latest(latest: int | None) -> None:
    """Log when the status starts reporting a new latest notification id (not on every poll)."""
    global _reported_latest
    if latest is not None and latest != _reported_latest:
        logger.info("Status reports latest notification %s (was %s)", latest, _reported_latest)
        _reported_latest = latest


@router.get("/status")
async def proactive_status() -> dict[str, Any]:
    service = get_proactive()
    if service is None:
        return {"enabled": False, "detail": _DISABLED}
    scheduler = get_proactive_scheduler()
    status = await _guard(service.status())
    _log_latest(status.get("counts", {}).get("latest_notification"))
    status["scheduler_running"] = bool(scheduler and scheduler.running)
    status["scheduler_error"] = scheduler.last_error if scheduler else None
    return status


@router.get("/conditions")
async def list_conditions() -> list[dict[str, Any]]:
    return [evaluator.info() for evaluator in condition_types()]


@router.get("/tasks", response_model=list[TaskView])
async def list_tasks(
    kind: TaskKind | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    service: ProactiveService = Depends(require_proactive),
) -> list[TaskView]:
    async def go() -> list[TaskView]:
        tasks = await service.list_tasks(kind=kind.value if kind else None, limit=limit)
        active = {e.task_id: e for e in await service.active_executions()}
        return [await _view(service, t, active.get(t.id), lookup=False) for t in tasks]

    return await _guard(go())


@router.post("/tasks", response_model=TaskCreated, status_code=201)
async def create_task(spec: TaskSpec, service: ProactiveService = Depends(require_proactive)) -> TaskCreated:
    async def go() -> TaskCreated:
        task = await service.create_task(spec)  # saved and scheduled; only now is it confirmed
        view = await _view(service, task, lookup=False)
        return TaskCreated(**view.model_dump(), confirmation=ScheduledConfirmation(**task_confirmation(task)))

    return await _guard(go())


@router.get("/tasks/{task_id}", response_model=TaskDetail)
async def get_task(task_id: str = TaskId, service: ProactiveService = Depends(require_proactive)) -> TaskDetail:
    async def go() -> TaskDetail:
        task = await service.get_task(task_id)
        executions = await service.executions(task_id, limit=20)
        active = next((e for e in executions if e.active), None)
        view = await _view(service, task, active, lookup=False)
        return TaskDetail(**view.model_dump(), executions=executions)

    return await _guard(go())


@router.patch("/tasks/{task_id}", response_model=TaskView)
async def update_task(patch: TaskPatch, task_id: str = TaskId, service: ProactiveService = Depends(require_proactive)) -> TaskView:
    async def go() -> TaskView:
        return await _view(service, await service.update_task(task_id, patch))

    return await _guard(go())


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: str = TaskId, service: ProactiveService = Depends(require_proactive)) -> Response:
    await _guard(service.delete_task(task_id))
    return Response(status_code=204)


@router.post("/tasks/{task_id}/enable", response_model=TaskView)
async def enable_task(task_id: str = TaskId, service: ProactiveService = Depends(require_proactive)) -> TaskView:
    async def go() -> TaskView:
        return await _view(service, await service.set_enabled(task_id, True))

    return await _guard(go())


@router.post("/tasks/{task_id}/disable", response_model=TaskView)
async def disable_task(task_id: str = TaskId, service: ProactiveService = Depends(require_proactive)) -> TaskView:
    async def go() -> TaskView:
        return await _view(service, await service.set_enabled(task_id, False))

    return await _guard(go())


@router.post("/tasks/{task_id}/run", response_model=RunResponse)
async def run_task(task_id: str = TaskId, service: ProactiveService = Depends(require_proactive)) -> RunResponse:
    async def go() -> RunResponse:
        execution = await service.run_now(task_id)
        return RunResponse(task=await _view(service, await service.get_task(task_id)), execution=execution)

    return await _guard(go())


@router.post("/tasks/{task_id}/cancel", response_model=Execution)
async def cancel_task_run(task_id: str = TaskId, service: ProactiveService = Depends(require_proactive)) -> Execution:
    return await _guard(service.cancel(task_id))


@router.get("/tasks/{task_id}/executions", response_model=list[Execution])
async def task_executions(
    task_id: str = TaskId, limit: int = Query(default=20, ge=1, le=200), service: ProactiveService = Depends(require_proactive)
) -> list[Execution]:
    async def go() -> list[Execution]:
        await service.get_task(task_id)
        return await service.executions(task_id, limit=limit)

    return await _guard(go())


@router.get("/executions", response_model=list[Execution])
async def recent_executions(
    status: ExecutionStatus | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    service: ProactiveService = Depends(require_proactive),
) -> list[Execution]:
    return await _guard(service.executions(status=status.value if status else None, limit=limit))


@router.get("/notifications", response_model=list[Notification])
async def list_notifications(
    unread: bool = Query(default=False, description="Only notifications not yet acknowledged."),
    limit: int = Query(default=20, ge=1, le=100),
    after_id: int | None = Query(default=None, ge=0, description="Only notifications newer than this id, oldest first."),
    service: ProactiveService = Depends(require_proactive),
) -> list[Notification]:
    return await _guard(service.notifications(unread_only=unread, limit=limit, after_id=after_id))


@router.post("/notifications/ack-all", response_model=AckResponse)
async def acknowledge_all(service: ProactiveService = Depends(require_proactive)) -> AckResponse:
    return AckResponse(acknowledged=await _guard(service.acknowledge(None)))


@router.post("/notifications/{notification_id}/ack", response_model=AckResponse)
async def acknowledge_one(notification_id: int = Path(..., ge=1), service: ProactiveService = Depends(require_proactive)) -> AckResponse:
    return AckResponse(acknowledged=await _guard(service.acknowledge([notification_id])))

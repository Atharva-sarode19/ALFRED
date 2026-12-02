"""
Computer interaction API (Phase 7).

GET  /api/computer/status  -- whether computer interaction is enabled, the provider, permitted sites and apps
POST /api/computer/cancel  -- stop the computer actions in progress (the UI calls it when the user cancels)

There is deliberately no endpoint that performs an action: actions only run through the agent's `computer`
tool, with its validation, permission checks and confirmations.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.chat import TraceStepResponse
from app.api.deps import get_computer, get_workflow_engine
from app.computer.controller import ComputerController
from app.workflow.engine import WorkflowEngine, WorkflowError

logger = logging.getLogger("alfred.api.computer")

router = APIRouter(prefix="/api/computer", tags=["computer"])


class CancelComputerResponse(BaseModel):
    cancelled: bool
    trace: list[TraceStepResponse]


@router.get("/status")
async def computer_status(computer: ComputerController | None = Depends(get_computer)) -> dict:
    if computer is None:
        return {"enabled": False, "detail": "Computer interaction is off. Set COMPUTER_ENABLED=true to turn it on."}
    return computer.status()


@router.post("/cancel", response_model=CancelComputerResponse)
async def cancel_computer(
    computer: ComputerController | None = Depends(get_computer),
    engine: WorkflowEngine = Depends(get_workflow_engine),
) -> CancelComputerResponse:
    """Stop the action in flight and every further action of the requests using the computer right now.

    A workflow that was using the computer is cancelled through the existing workflow cancellation."""
    if computer is None:
        return CancelComputerResponse(cancelled=False, trace=[])
    owners = computer.cancel()
    trace: list[TraceStepResponse] = []
    if owners:
        trace.append(TraceStepResponse(stage="computer_cancelled", detail="Computer actions stopped at your request"))
    workflow_ids = sorted({o.split(":")[1] for o in owners if o.startswith("workflow:") and o.count(":") >= 2})
    for workflow_id in workflow_ids:
        try:
            await engine.cancel(workflow_id)
        except WorkflowError:
            continue  # it finished (or was cancelled) in the meantime
        except Exception:  # noqa: BLE001 - the actions are stopped either way
            logger.exception("Could not cancel workflow %s after a computer cancel", workflow_id)
            continue
        trace.append(TraceStepResponse(stage="computer_cancelled", detail="The workflow using the computer was cancelled"))
    logger.info("Computer cancel: %s request(s) stopped", len(owners))
    return CancelComputerResponse(cancelled=bool(owners), trace=trace)

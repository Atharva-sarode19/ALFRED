"""
POST /api/chat          -- one user turn through the agent.
POST /api/chat/confirm  -- approve or decline the action the agent is waiting on.
POST /api/chat/cancel   -- drop that action without running it or calling the model.

Confirmation is server-side state: the client can only say yes or no to the
exact call the server is holding. It cannot pre-approve anything.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from app.agent.orchestrator import AgentOrchestrator, AgentRunResult, NoPendingActionError, TraceStep, new_session_id
from app.agent.state import ConversationState, SessionStore
from app.api.deps import (
    get_image_store,
    get_llm_provider,
    get_memory,
    get_session_store,
    get_tool_registry,
    get_workflow_engine,
)
from app.api.images import resolve_images, resolve_workspace_images
from app.config.settings import ConfigurationError, get_settings
from app.memory.coordinator import MemoryCoordinator
from app.services.llm import LLMProvider
from app.tools.registry import ToolRegistry
from app.vision.store import ImageStore
from app.vision.workspace import WorkspaceTurn, plan_workspace_turn
from app.workflow.engine import WorkflowEngine

logger = logging.getLogger("alfred.api.chat")

router = APIRouter(prefix="/api", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(default="", max_length=4000)
    session_id: str | None = Field(default=None, description="Omit to start a new conversation session.")
    image_ids: list[str] = Field(
        default_factory=list, max_length=10, description="Phase 6: ids from POST /api/images to attach to this message."
    )
    workspace_image_ids: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Workspace image ids to ask about. Without them, Workspace images the message refers to are found from its words.",
    )

    @model_validator(mode="after")
    def _has_content(self) -> "ChatRequest":
        # As before, a message is required -- unless the request carries images (an image-only question).
        if not self.message and not self.image_ids and not self.workspace_image_ids:
            raise ValueError("Send a message, an image, or both.")
        return self


class ConfirmRequest(BaseModel):
    session_id: str
    approve: bool


class CancelRequest(BaseModel):
    session_id: str


class CancelResponse(BaseModel):
    cancelled: bool


class TraceStepResponse(BaseModel):
    stage: str
    detail: str
    duration_ms: int | None = None


class ChatResponse(BaseModel):
    session_id: str
    response: str
    trace: list[TraceStepResponse]
    pending_confirmation: dict | None = None
    iterations_used: int


def get_orchestrator(
    llm: LLMProvider = Depends(get_llm_provider),
    tools: ToolRegistry = Depends(get_tool_registry),
    memory: MemoryCoordinator | None = Depends(get_memory),
    workflows: WorkflowEngine = Depends(get_workflow_engine),
) -> AgentOrchestrator:
    settings = get_settings()

    async def workflow_context(session_id: str) -> str | None:
        try:
            return await workflows.context_block(session_id)
        except Exception:  # noqa: BLE001 - workflow context is optional; chat must never fail because of it
            logger.warning("Could not load workflow context", exc_info=True)
            return None

    return AgentOrchestrator(
        llm,
        tools,
        max_iterations=settings.max_agent_iterations,
        confirm_medium=settings.require_medium_confirmation,
        default_timezone=settings.default_timezone,
        memory=memory,
        workflow_context=workflow_context,
    )


def _to_response(session_id: str, result: AgentRunResult) -> ChatResponse:
    return ChatResponse(
        session_id=session_id,
        response=result.response_text,
        trace=[TraceStepResponse(stage=s.stage, detail=s.detail, duration_ms=s.duration_ms) for s in result.trace],
        pending_confirmation=result.pending_confirmation,
        iterations_used=result.iterations_used,
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    sessions: SessionStore = Depends(get_session_store),
    image_store: ImageStore = Depends(get_image_store),
) -> ChatResponse:
    images = resolve_images(request.image_ids, image_store)
    explicit = resolve_workspace_images(request.workspace_image_ids, image_store, attached=images)
    session_id = request.session_id or new_session_id()
    state = sessions.get_or_create(session_id)
    # Workspace images the message refers to (typed or spoken) join it like composer images; see app/vision/workspace.py.
    workspace = plan_workspace_turn(
        state,
        request.message,
        image_store.workspace_images(),
        explicit=explicit,
        attached=bool(images),
        max_images=get_settings().max_images_per_message,
        retention_minutes=max(1, round(image_store.retention_seconds / 60)),
    )
    if workspace.reply is not None:
        return _workspace_reply(session_id, state, workspace, orchestrator)
    try:
        result = await orchestrator.process(
            state, workspace.message or request.message, images=(images + workspace.attach) or None
        )
    except ConfigurationError as exc:
        logger.error("Configuration error while handling chat request: %s", exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - never leak internals to the client
        logger.exception("Unexpected error while processing chat request")
        raise HTTPException(
            status_code=500, detail="ALFRED hit an unexpected internal error processing that request."
        ) from exc
    # The conversation now holds the images (until they expire); their upload ids stop resolving.
    # Workspace images are not consumed: they stay in the Workspace until removed or expired.
    image_store.consume(request.image_ids)
    if workspace.note:
        result.trace.insert(1, TraceStep(workspace.stage, workspace.note))
    return _to_response(session_id, result)


def _workspace_reply(
    session_id: str, state: ConversationState, turn: WorkspaceTurn, orchestrator: AgentOrchestrator
) -> ChatResponse:
    """ALFRED asks which Workspace image is meant (or says there is none) without calling the model."""
    trace = [TraceStep("input", "Request received")]
    if state.pending is not None:  # a new request: the unanswered action is closed out, never run
        name = state.pending.call.name
        orchestrator.cancel_pending(state)
        trace.append(TraceStep("abandoned", f"'{name}' was not confirmed and was skipped"))
    trace.append(TraceStep(turn.stage, turn.note or ""))
    state.image_choice = turn.choice
    return _to_response(session_id, AgentRunResult(response_text=turn.reply or "", trace=trace))


@router.post("/chat/confirm", response_model=ChatResponse)
async def confirm(
    request: ConfirmRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    sessions: SessionStore = Depends(get_session_store),
) -> ChatResponse:
    state = sessions.get(request.session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown session.")
    try:
        result = await orchestrator.resume(state, request.approve)
    except NoPendingActionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error while resuming after confirmation")
        raise HTTPException(
            status_code=500, detail="ALFRED hit an unexpected internal error processing that request."
        ) from exc
    return _to_response(request.session_id, result)


@router.post("/chat/cancel", response_model=CancelResponse)
async def cancel(
    request: CancelRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    sessions: SessionStore = Depends(get_session_store),
) -> CancelResponse:
    """Drop the action waiting for confirmation (silently: nothing runs, no model call)."""
    state = sessions.get(request.session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown session.")
    return CancelResponse(cancelled=orchestrator.cancel_pending(state))

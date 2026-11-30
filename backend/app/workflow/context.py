"""The conversation session a tool call is running for (set by the orchestrator, read by the workflow tool)."""

from __future__ import annotations

from contextvars import ContextVar

from app.services.llm import ImagePart

current_session_id: ContextVar[str | None] = ContextVar("alfred_current_session_id", default=None)

#: Phase 6: images attached to the message of the turn being processed (empty for text-only turns).
current_images: ContextVar[tuple[ImagePart, ...]] = ContextVar("alfred_current_images", default=())

"""Process-wide singletons shared by the API routers (override them in tests)."""

from __future__ import annotations

<<<<<<< HEAD
from typing import TYPE_CHECKING

=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
from app.agent.state import SessionStore
from app.computer.controller import ComputerController, build_computer_controller
from app.memory.coordinator import MemoryCoordinator, build_memory_coordinator
from app.config.settings import get_settings
from app.database.sqlite_store import SQLiteStore
from app.services.gemini import GeminiProvider
from app.services.llm import LLMProvider
from app.tools.registry import ToolRegistry, build_default_registry
from app.vision.store import ImageStore
from app.workflow.engine import EngineConfig, WorkflowEngine
from app.workflow.store import InMemoryWorkflowStore, PostgresWorkflowStore

<<<<<<< HEAD
if TYPE_CHECKING:  # pragma: no cover
    from app.proactive.scheduler import ProactiveScheduler
    from app.proactive.service import ProactiveService

=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
_store: SQLiteStore | None = None
_registry: ToolRegistry | None = None
_llm: LLMProvider | None = None
_sessions: SessionStore | None = None
_memory: MemoryCoordinator | None = None
_memory_built = False
_engine: WorkflowEngine | None = None
_images: ImageStore | None = None
_computer: ComputerController | None = None
_computer_built = False
<<<<<<< HEAD
_proactive: "ProactiveService | None" = None
_proactive_built = False
_scheduler: "ProactiveScheduler | None" = None
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc


def get_store() -> SQLiteStore:
    global _store
    if _store is None:
        _store = SQLiteStore(get_settings().sqlite_path)
    return _store


def get_memory() -> MemoryCoordinator | None:
    """The PostgreSQL memory system, or None when memory is disabled/unconfigured."""
    global _memory, _memory_built
    if not _memory_built:
        _memory = build_memory_coordinator(get_settings(), get_llm_provider())
        _memory_built = True
    return _memory


def get_tool_registry() -> ToolRegistry:
    global _registry
    if _registry is None:
        _registry = build_default_registry(get_settings(), get_store(), get_memory())
        get_workflow_engine()  # registers the `workflow` tool on this registry
        get_computer()  # Phase 7: registers the `computer` tool when COMPUTER_ENABLED=true
<<<<<<< HEAD
        get_proactive()  # Phase 8: registers the `proactive` tool when PostgreSQL is configured
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    return _registry


def get_workflow_engine() -> WorkflowEngine:
    """The Phase 5 workflow engine; stores workflows in PostgreSQL when memory is configured, else in memory."""
    global _engine
    registry = get_tool_registry()
    if _engine is None:
        from app.tools.workflow_tool import WorkflowTool

        settings = get_settings()
        memory = get_memory()
        store = PostgresWorkflowStore(memory.db, memory.ready) if memory is not None else InMemoryWorkflowStore()
        _engine = WorkflowEngine(
            get_llm_provider(),
            registry,
            store,
            EngineConfig(
                max_tasks=settings.max_workflow_tasks,
                max_task_retries=settings.max_task_retries,
                max_iterations=settings.max_agent_iterations,
                confirm_medium=settings.require_medium_confirmation,
                timezone=settings.default_timezone,
                timeout_seconds=settings.workflow_execution_timeout,
                concurrency=settings.workflow_concurrency,
                retry_delay=settings.workflow_retry_delay,
            ),
        )
        if not registry.is_allowed("workflow"):
            registry.register(WorkflowTool(_engine, wait_seconds=settings.workflow_tool_wait))
    return _engine


def get_llm_provider() -> LLMProvider:
    global _llm
    if _llm is None:
        _llm = GeminiProvider()
    return _llm


def get_session_store() -> SessionStore:
    global _sessions
    if _sessions is None:
        settings = get_settings()
        _sessions = SessionStore(
            max_context_messages=settings.max_context_messages, max_context_chars=settings.max_context_chars
        )
    return _sessions


def get_image_store() -> ImageStore:
    """Phase 6: uploaded images, held in memory for a limited time and never written to disk."""
    global _images
    if _images is None:
        _images = ImageStore(retention_seconds=get_settings().image_retention_seconds)
    return _images


def _approval_pending() -> bool:
    """Phase 7: computer actions pause while ANY approval is waiting, so none can click or type an approval."""
    if _sessions is not None and _sessions.any_pending():
        return True
    return _engine is not None and _engine.has_pending_approvals()


def get_computer() -> ComputerController | None:
    """Phase 7: the computer controller, or None when COMPUTER_ENABLED is not set (the default)."""
    global _computer, _computer_built
    registry = get_tool_registry()
    if not _computer_built:
        _computer_built = True
        settings = get_settings()
        if settings.computer_enabled:
            from app.tools.computer_tool import ComputerTool

            _computer = build_computer_controller(settings, get_llm_provider(), approval_pending=_approval_pending)
            if not registry.is_allowed("computer"):
                registry.register(ComputerTool(_computer))
    return _computer


async def close_computer() -> None:
    """Phase 7: release the controlled browser (if one was started) when the server stops."""
    if _computer is not None:
        await _computer.close()
<<<<<<< HEAD


def get_proactive() -> "ProactiveService | None":
    """Phase 8: proactive tasks, or None without PostgreSQL (schedules must survive restarts) or with PROACTIVE_ENABLED=false."""
    global _proactive, _proactive_built
    registry = get_tool_registry()
    if not _proactive_built:
        _proactive_built = True
        settings = get_settings()
        memory = get_memory()
        if settings.proactive_enabled and memory is not None:
            from app.proactive.service import ProactiveConfig, ProactiveService
            from app.proactive.store import PostgresProactiveStore
            from app.tools.proactive_tool import ProactiveTool

            _proactive = ProactiveService(
                PostgresProactiveStore(memory.db, memory.ready),
                get_workflow_engine(),
                registry,
                ProactiveConfig(
                    tick_seconds=settings.proactive_tick_seconds,
                    max_concurrent=settings.proactive_max_concurrent_runs,
                    execution_timeout=settings.proactive_execution_timeout,
                    min_interval_minutes=settings.proactive_min_interval_minutes,
                    misfire_grace_minutes=settings.proactive_misfire_grace_minutes,
                    approval_timeout_hours=settings.proactive_approval_timeout_hours,
                    max_failures=settings.proactive_max_failures,
                    max_tasks=settings.proactive_max_tasks,
                    default_timezone=settings.default_timezone,
                    computer_enabled=settings.computer_enabled,
                ),
                memory=memory,
                sqlite=get_store(),
            )
            if not registry.is_allowed("proactive"):
                registry.register(ProactiveTool(_proactive))
    return _proactive


def get_proactive_scheduler() -> "ProactiveScheduler | None":
    return _scheduler


async def start_proactive() -> None:
    """Phase 8: start the background scheduler (lifespan startup). A no-op without proactive tasks."""
    global _scheduler
    service = get_proactive()
    if service is None or (_scheduler is not None and _scheduler.running):
        return
    from app.proactive.scheduler import ProactiveScheduler

    _scheduler = ProactiveScheduler(service, tick_seconds=service.config.tick_seconds)
    _scheduler.start()


async def stop_proactive() -> None:
    """Phase 8: stop the scheduler (lifespan shutdown). Unfinished runs are reconciled at the next start."""
    if _scheduler is not None:
        await _scheduler.stop()
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc

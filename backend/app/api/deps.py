"""Process-wide singletons shared by the API routers (override them in tests)."""

from __future__ import annotations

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

"""Phase 8: the `proactive` tool -- permissions, confirmation in the real orchestrator, and exclusion from workflows."""

import pytest
from pydantic import ValidationError

from app.agent.orchestrator import AgentOrchestrator
from app.agent.state import ConversationState
from app.proactive.models import RunMode
from app.services.llm import GenerationResult, LLMProvider, ToolCallRequest
from app.tools.base import PermissionLevel
from app.tools.proactive_tool import ProactiveInput, ProactiveTool
from app.tools.registry import ToolRegistry
from tests.proactive_helpers import make_service
from tests.workflow_helpers import make_engine


class ScriptedLLM(LLMProvider):
    def __init__(self, replies):
        self.replies = list(replies)

    async def generate(self, messages, *, system_instruction=None):
        return self.replies.pop(0)

    async def generate_with_tools(self, messages, tools, *, system_instruction=None):
        return self.replies.pop(0)


def tool_call(**arguments) -> GenerationResult:
    return GenerationResult(text=None, tool_calls=[ToolCallRequest(id="p1", name="proactive", arguments=arguments)])


CREATE = {"action": "create", "name": "Morning brief", "instructions": "tell me the weather in Pune",
          "schedule": "daily", "time": "08:00", "timezone": "Asia/Kolkata"}


@pytest.fixture
def setup():
    service, store, clock = make_service()
    tool = ProactiveTool(service)
    registry = ToolRegistry()
    registry.register(tool)
    return service, store, tool, registry


def test_permission_levels(setup):
    _, _, tool, registry = setup
    level = lambda **a: registry.permission_for_call("proactive", a)  # noqa: E731
    assert level(action="list") == PermissionLevel.LOW
    assert level(action="disable", task_id="a" * 32) == PermissionLevel.LOW
    assert level(**CREATE) == PermissionLevel.MEDIUM
    assert level(action="enable", task_id="a" * 32) == PermissionLevel.MEDIUM
    assert level(action="run_now", task_id="a" * 32) == PermissionLevel.MEDIUM
    assert level(action="delete", task_id="a" * 32) == PermissionLevel.HIGH
    assert registry.requires_confirmation("proactive", CREATE, confirm_medium=True)
    assert registry.requires_confirmation("proactive", {"action": "delete", "task_id": "a" * 32}, confirm_medium=False)
    assert tool.permission_level == PermissionLevel.HIGH  # its highest level, for listings
    assert registry.describe_call("proactive", CREATE) == "I can schedule 'Morning brief' to run every day at 08:00"


def test_input_validation():
    with pytest.raises(ValidationError, match="'name' and 'schedule'"):
        ProactiveInput(action="create", name="x")
    with pytest.raises(ValidationError, match="instructions"):
        ProactiveInput(action="create", name="x", schedule="daily", time="08:00")
    with pytest.raises(ValidationError, match="task_id"):
        ProactiveInput(action="delete")
    ProactiveInput(action="create", name="Stretch", schedule="once", at="2030-01-01T09:00:00", notify_only=True)


async def test_create_list_and_delete(setup):
    service, _, _, registry = setup
    created = await registry.execute("proactive", CREATE)
    assert created.success, created.error
    view = created.data["created"]
    assert view["when"] == "Daily at 08:00 (Asia/Kolkata)" and view["mode"] == "agent"
    task = await service.get_task(view["task_id"])
    assert task.permissions.read_only and not task.permissions.allow_computer  # chat-created tasks are read-only

    note = await registry.execute("proactive", {"action": "create", "name": "Stretch", "schedule": "interval",
                                                "every_minutes": 60, "notify_only": True})
    assert note.success and (await service.get_task(note.data["created"]["task_id"])).mode == RunMode.NOTIFY

    listed = await registry.execute("proactive", {"action": "list"})
    assert listed.data["count"] == 2
    off = await registry.execute("proactive", {"action": "disable", "task_id": view["task_id"]})
    assert off.data["task"]["enabled"] is False
    gone = await registry.execute("proactive", {"action": "delete", "task_id": view["task_id"]})
    assert gone.success and (await registry.execute("proactive", {"action": "list"})).data["count"] == 1


async def test_errors_are_tool_failures(setup):
    _, _, _, registry = setup
    too_long = await registry.execute("proactive", {**CREATE, "time": "8 in the morning"})
    assert not too_long.success and "Invalid arguments" in too_long.error  # rejected by the schema, nothing runs
    bad_time = await registry.execute("proactive", {**CREATE, "time": "25:99"})
    assert not bad_time.success and "08:30" in bad_time.error
    bad_at = await registry.execute("proactive", {"action": "create", "name": "x", "schedule": "once", "at": "soon", "notify_only": True})
    assert not bad_at.success and "not valid" in bad_at.error
    missing = await registry.execute("proactive", {"action": "run_now", "task_id": "0" * 32})
    assert not missing.success and "No proactive task" in missing.error


async def test_creating_from_chat_asks_first_and_only_the_users_yes_creates_it(setup):
    service, _, _, registry = setup
    llm = ScriptedLLM([tool_call(**CREATE), GenerationResult(text="Scheduled, Sir.")])
    orchestrator = AgentOrchestrator(llm, registry)
    state = ConversationState(session_id="s")
    paused = await orchestrator.process(state, "Every morning at 8, tell me the weather in Pune")
    assert paused.pending_confirmation["tool_name"] == "proactive"
    assert await service.list_tasks() == []
    done = await orchestrator.resume(state, True)
    assert done.response_text == "Scheduled, Sir." and len(await service.list_tasks()) == 1


def test_workflow_tasks_never_get_the_proactive_tool(setup):
    _, _, tool, _ = setup
    registry = ToolRegistry()
    registry.register(tool)
    engine = make_engine(ScriptedLLM([]), registry)
    assert not engine._task_registry().is_allowed("proactive")  # noqa: SLF001 - no run can schedule further runs

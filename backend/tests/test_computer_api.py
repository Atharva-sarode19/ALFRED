"""Phase 7: configuration defaults, dependency wiring, and the additive /api/computer endpoints."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.api import deps
from app.api.computer import cancel_computer
from app.config.settings import ConfigurationError, Settings
from app.database.sqlite_store import SQLiteStore
from app.main import app
from app.workflow.models import WorkflowStatus
from tests.computer_helpers import FakeProvider, act, computer_registry, make_controller
from tests.vision_helpers import RecordingLLM
from tests.workflow_helpers import FakeLLM, call, chain_plan, make_engine


# ---------------------------------------------------------------- configuration
def test_computer_interaction_is_off_and_restricted_by_default(monkeypatch):
    for name in ("COMPUTER_ENABLED", "COMPUTER_PROVIDER", "COMPUTER_ALLOWED_DOMAINS", "COMPUTER_ALLOWED_APPS",
                 "COMPUTER_CONFIRM_ALL_ACTIONS", "COMPUTER_VIEWPORT", "COMPUTER_BROWSER_HEADLESS"):
        monkeypatch.delenv(name, raising=False)
    s = Settings()
    assert s.computer_enabled is False and s.computer_provider == "browser"
    assert s.computer_allowed_domains == [] and s.computer_allowed_apps == []
    assert s.computer_confirm_all_actions is False and s.computer_browser_headless is False
    assert s.computer_viewport == (1280, 800) and s.computer_max_actions_per_turn == 20
    assert s.computer_max_retries == 1 and s.computer_observation_vision == "auto"


def test_computer_settings_are_parsed_and_validated(monkeypatch):
    monkeypatch.setenv("COMPUTER_ALLOWED_DOMAINS", " example.com, *.wikipedia.org ,, ")
    monkeypatch.setenv("COMPUTER_VIEWPORT", "1440x900")
    monkeypatch.setenv("COMPUTER_MAX_ELEMENTS", "500")
    s = Settings()
    assert s.computer_allowed_domains == ["example.com", "*.wikipedia.org"]
    assert s.computer_viewport == (1440, 900) and s.computer_max_elements == 150
    for name, bad in (("COMPUTER_PROVIDER", "shell"), ("COMPUTER_VIEWPORT", "big"), ("COMPUTER_OBSERVATION_VISION", "maybe")):
        monkeypatch.setenv(name, bad)
        with pytest.raises(ConfigurationError):
            getattr(s, name.lower())
        monkeypatch.delenv(name)


# ---------------------------------------------------------------- wiring (app.api.deps)
@pytest.fixture
def fresh_deps(monkeypatch, tmp_path):
    """Rebuild the process-wide singletons from scratch, without PostgreSQL or a Gemini key."""
    for name, value in (("_registry", None), ("_engine", None), ("_computer", None), ("_computer_built", False),
                        ("_memory", None), ("_memory_built", True), ("_llm", RecordingLLM()), ("_sessions", None),
                        ("_store", SQLiteStore(tmp_path / "alfred.db"))):
        monkeypatch.setattr(deps, name, value)
    return monkeypatch


def test_without_computer_enabled_nothing_is_registered(fresh_deps):
    fresh_deps.delenv("COMPUTER_ENABLED", raising=False)
    assert deps.get_computer() is None and not deps.get_tool_registry().is_allowed("computer")


def test_enabling_it_registers_one_computer_tool_for_chat_and_workflows(fresh_deps):
    fresh_deps.setenv("COMPUTER_ENABLED", "true")
    fresh_deps.setenv("COMPUTER_ALLOWED_DOMAINS", "example.com")
    computer = deps.get_computer()
    registry = deps.get_tool_registry()
    assert computer is not None and registry.is_allowed("computer") and registry.is_allowed("workflow")
    assert computer.environment == "browser" and computer.domains.patterns == ("example.com",)
    assert deps.get_computer() is computer  # built once
    assert computer.provider.status()["started"] is False  # nothing is launched until the first action


def test_the_approval_hook_sees_pending_chat_confirmations(fresh_deps):
    from app.agent.state import PendingAction
    from app.services.llm import ToolCallRequest

    sessions = deps.get_session_store()
    assert deps._approval_pending() is False  # noqa: SLF001
    sessions.get_or_create("s").pending = PendingAction(call=ToolCallRequest(id="1", name="notes", arguments={}), remaining=[], iteration=1)
    assert deps._approval_pending() is True  # noqa: SLF001


async def test_shutdown_closes_the_provider(monkeypatch):
    controller, provider = make_controller()
    monkeypatch.setattr(deps, "_computer", controller)
    await deps.close_computer()
    assert provider.closed


# ---------------------------------------------------------------- HTTP
@pytest.fixture
def client():
    app.dependency_overrides[deps.get_workflow_engine] = lambda: make_engine(FakeLLM())
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_status_when_disabled(client):
    app.dependency_overrides[deps.get_computer] = lambda: None
    assert client.get("/api/computer/status").json()["enabled"] is False
    assert client.post("/api/computer/cancel").json() == {"cancelled": False, "trace": []}


def test_status_when_enabled(client):
    controller, _ = make_controller(allowed_apps=("Safari",))
    app.dependency_overrides[deps.get_computer] = lambda: controller
    status = client.get("/api/computer/status").json()
    assert status["enabled"] and status["provider"] == "fake" and status["allowed_domains"] == ["shop.example.com"]
    assert status["allowed_apps"] == ["Safari"] and status["busy"] is False and status["last_observation"] is None


def test_the_tool_is_listed_at_its_highest_permission_level():
    controller, _ = make_controller()
    (tool,) = computer_registry(controller).list_tools()
    assert tool.name == "computer" and tool.permission_level.value == "high"


def test_there_is_no_endpoint_that_performs_actions():
    from app.api.computer import router

    assert {route.path for route in router.routes} == {"/api/computer/status", "/api/computer/cancel"}


def test_chat_end_to_end_a_purchase_waits_for_the_users_confirmation(client):
    from app.agent.state import SessionStore
    from app.services.llm import GenerationResult, ToolCallRequest
    from app.vision.store import ImageStore
    from tests.computer_helpers import CART, DONE

    def computer(call_id, **arguments):
        return GenerationResult(text=None, tool_calls=[ToolCallRequest(id=call_id, name="computer", arguments=arguments)])

    controller, provider = make_controller()
    llm = RecordingLLM([
        computer("a", action="observe"),
        computer("b", action="click", target="Cart", observation_id="o1"),
        computer("c", action="click", target="Place order", observation_id="o2"),
        GenerationResult(text="Your order has been placed, Sir."),
    ])
    sessions = SessionStore()
    app.dependency_overrides.update({
        deps.get_llm_provider: lambda: llm,
        deps.get_tool_registry: lambda: computer_registry(controller),
        deps.get_memory: lambda: None,
        deps.get_session_store: lambda: sessions,
        deps.get_image_store: lambda: ImageStore(retention_seconds=60),
    })
    first = client.post("/api/chat", json={"message": "Open my cart and place the order"}).json()
    assert first["pending_confirmation"]["tool_name"] == "computer" and provider.url == CART
    assert first["response"].startswith("I can click 'Place order' (button) on shop.example.com")
    assert [s["detail"] for s in first["trace"] if s["stage"] == "tool_activity"] == [
        "'computer' Observe shop.example.com · 8 elements",
        "'computer' Click 'Cart' (link) · shop.example.com · low risk · Probably succeeded",
    ]
    done = client.post("/api/chat/confirm", json={"session_id": first["session_id"], "approve": True}).json()
    assert provider.url == DONE and done["response"] == "Your order has been placed, Sir."
    assert any("high risk" in s["detail"] for s in done["trace"] if s["stage"] == "tool_activity")


async def test_cancel_stops_chat_actions_and_cancels_a_workflow_that_uses_the_computer():
    provider = FakeProvider()
    provider.gate = asyncio.Event()
    controller, _ = make_controller(provider, action_timeout=30)
    llm = FakeLLM(scripts={"t1": [call("computer", action="observe"), call("computer", "c2", action="click", target="Help", observation_id="o1")]})
    engine = make_engine(llm, computer_registry(controller))
    wf = await engine.create_from_plan("open help", chain_plan(1, {"t1": ["computer"]}))
    engine.spawn(wf.id)
    await asyncio.wait_for(provider.started_action.wait(), 5)

    response = await cancel_computer(computer=controller, engine=engine)
    assert response.cancelled and [s.stage for s in response.trace] == ["computer_cancelled", "computer_cancelled"]
    assert (await engine.get(wf.id)).status == WorkflowStatus.CANCELLED and not controller.busy
    idle = await cancel_computer(computer=controller, engine=engine)
    assert not idle.cancelled and idle.trace == []


async def test_after_a_cancel_new_requests_work_normally():
    controller, _ = make_controller()
    controller.cancel()
    assert (await act(controller, action="observe")).success

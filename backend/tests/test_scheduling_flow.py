"""A spoken confirmation exists only for something that was really saved: through the agent (text and voice
requests both reach the same orchestrator) and through POST /api/reminders. Nothing here needs a network or key."""

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.orchestrator import AgentOrchestrator
from app.agent.state import ConversationState, SessionStore
from app.api import deps
from app.api.chat import scheduled_confirmations
from app.database.sqlite_store import SQLiteStore
from app.main import app
from app.services.llm import GenerationResult, LLMProvider, ToolCallRequest
from app.tools.reminders import RemindersTool
from app.tools.registry import ToolRegistry
from app.vision.store import ImageStore


class Scripted(LLMProvider):
    def __init__(self, script):
        self.script, self.calls = list(script), 0

    async def generate(self, messages, *, system_instruction=None):
        return await self._next()

    async def generate_with_tools(self, messages, tools, *, system_instruction=None):
        return await self._next()

    async def _next(self):
        result = self.script[self.calls]
        self.calls += 1
        return result


def create_call(due="2099-12-03T19:00:00", title="Call the doctor", cid="r1", **extra):
    args = {"action": "create", "title": title, "due_at": due, **extra}
    return GenerationResult(text=None, tool_calls=[ToolCallRequest(id=cid, name="reminders", arguments=args)])


def say(text):
    return GenerationResult(text=text, tool_calls=[])


class SchedulingFlowCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = SQLiteStore(Path(self._tmp.name) / "t.db")
        self.registry = ToolRegistry()
        self.registry.register(RemindersTool(self.store, default_timezone="Asia/Kolkata"))
        self.state = ConversationState(session_id="s")

    def orch(self, llm):
        return AgentOrchestrator(llm, self.registry, default_timezone="Asia/Kolkata")

    async def test_nothing_is_confirmed_before_the_user_approves_and_nothing_is_saved(self):
        paused = await self.orch(Scripted([create_call(), say("Done.")])).process(self.state, "remind me")
        assert paused.pending_confirmation is not None
        assert [s for s in paused.trace if s.stage == "scheduled"] == []
        assert self.store.list_reminders("all", "0000-01-01T00:00:00+00:00") == []

    async def test_an_approved_reminder_is_confirmed_after_it_is_saved(self):
        orch = self.orch(Scripted([create_call(), say("All set, Sir.")]))
        await orch.process(self.state, "remind me at 7 pm to call the doctor")
        done = await orch.resume(self.state, True)
        saved = self.store.list_reminders("all", "0000-01-01T00:00:00+00:00")
        assert len(saved) == 1
        [item] = scheduled_confirmations(done.trace)
        assert item.key == f"reminder:{saved[0]['id']}" and item.kind == "reminder"
        # 19:00 Kolkata time on a far-off date, spoken in the configured timezone.
        assert item.text == "Certainly. I've set a reminder for 3 December 2099 at 7 PM to call the doctor."
        assert done.response_text == "All set, Sir."  # the normal reply is untouched

    async def test_a_declined_reminder_is_never_confirmed(self):
        orch = self.orch(Scripted([create_call(), say("Understood.")]))
        await orch.process(self.state, "remind me")
        done = await orch.resume(self.state, False)
        assert scheduled_confirmations(done.trace) == []
        assert self.store.list_reminders("all", "0000-01-01T00:00:00+00:00") == []

    async def test_a_failed_create_is_not_confirmed(self):
        past = create_call(due="2001-01-01T09:00:00")
        orch = self.orch(Scripted([past, say("That time has passed.")]))
        await orch.process(self.state, "remind me")
        done = await orch.resume(self.state, True)
        assert scheduled_confirmations(done.trace) == []
        assert any(s.stage == "tool_result" and "failed" in s.detail for s in done.trace)

    async def test_listing_reminders_confirms_nothing(self):
        listing = GenerationResult(text=None, tool_calls=[ToolCallRequest(id="l", name="reminders", arguments={"action": "list"})])
        result = await self.orch(Scripted([listing, say("None.")])).process(self.state, "what reminders do I have")
        assert scheduled_confirmations(result.trace) == []

    async def test_the_same_item_reported_twice_is_one_confirmation(self):
        orch = self.orch(Scripted([create_call(), say("ok")]))
        await orch.process(self.state, "remind me")
        done = await orch.resume(self.state, True)
        doubled = done.trace + [s for s in done.trace if s.stage == "scheduled"]
        assert len(scheduled_confirmations(doubled)) == 1

    async def test_confirm_cannot_be_replayed(self):
        orch = self.orch(Scripted([create_call(), say("ok")]))
        await orch.process(self.state, "remind me")
        await orch.resume(self.state, True)
        with self.assertRaises(Exception):  # NoPendingActionError: a retried approval creates nothing twice
            await orch.resume(self.state, True)
        assert len(self.store.list_reminders("all", "0000-01-01T00:00:00+00:00")) == 1


def test_post_reminders_returns_the_confirmation_in_the_configured_timezone(tmp_path):
    store = SQLiteStore(tmp_path / "r.db")
    app.dependency_overrides[deps.get_store] = lambda: store
    try:
        client = TestClient(app)
        body = {"title": "Call the doctor", "due_at": "2099-12-03T19:00:00", "timezone": "UTC"}
        response = client.post("/api/reminders", json=body)
        assert response.status_code == 201
        data = response.json()
        assert data["id"] == int(data["confirmation"]["id"]) and data["confirmation"]["key"] == f"reminder:{data['id']}"
        assert "to call the doctor" in data["confirmation"]["text"]
        assert client.post("/api/reminders", json={**body, "due_at": "2001-01-01T09:00:00"}).status_code == 422
        assert len(client.get("/api/reminders?scope=all").json()) == 1  # the failed one saved nothing
    finally:
        app.dependency_overrides.clear()


def test_chat_response_carries_the_confirmation_and_approval_is_server_side(tmp_path):
    store = SQLiteStore(tmp_path / "c.db")
    registry = ToolRegistry()
    registry.register(RemindersTool(store, default_timezone="Asia/Kolkata"))
    sessions = SessionStore()
    llm = Scripted([create_call(), say("All set, Sir.")])
    app.dependency_overrides.update({
        deps.get_llm_provider: lambda: llm,
        deps.get_tool_registry: lambda: registry,
        deps.get_memory: lambda: None,
        deps.get_session_store: lambda: sessions,
        deps.get_image_store: lambda: ImageStore(retention_seconds=60),
    })
    try:
        client = TestClient(app)
        first = client.post("/api/chat", json={"message": "remind me at 7 pm to call the doctor"}).json()
        assert first["pending_confirmation"]["tool_name"] == "reminders" and first["scheduled"] == []
        assert first["response"].endswith("Shall I go ahead, Sir?") and "{" not in first["response"]
        sid, call_id = first["session_id"], first["pending_confirmation"]["call_id"]
        stale = client.post("/api/chat/confirm", json={"session_id": sid, "approve": True, "call_id": "not-the-call"})
        assert stale.status_code == 409  # an answer to some other prompt runs nothing...
        assert store.list_reminders("all", "0000-01-01T00:00:00+00:00") == []
        assert sessions.get(sid).pending is not None  # ...and the real prompt is still waiting
        done = client.post("/api/chat/confirm", json={"session_id": sid, "approve": True, "call_id": call_id}).json()
        assert len(done["scheduled"]) == 1 and done["scheduled"][0]["key"].startswith("reminder:")
        assert done["response"] == "All set, Sir."
        again = client.post("/api/chat/confirm", json={"session_id": first["session_id"], "approve": True})
        assert again.status_code == 409  # a retried approval neither re-runs the action nor re-confirms it
    finally:
        app.dependency_overrides.clear()

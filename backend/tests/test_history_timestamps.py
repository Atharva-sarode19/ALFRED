"""Phase 8 (History): the submission time and model of each user message are recorded, not the reply time."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.agent.state import SessionStore
from app.api import deps
from app.api.chat import model_name, submission_time
from app.main import app
from app.memory.coordinator import MemoryCoordinator
from app.services.llm import GenerationResult, LLMProvider
from app.tools.registry import ToolRegistry
from tests.workflow_helpers import make_engine

UTC = timezone.utc
RECEIVED = datetime(2026, 11, 30, 18, 42, 5, tzinfo=UTC)


def test_submission_time_trusts_the_client_only_within_bounds():
    assert submission_time(None, RECEIVED) == RECEIVED
    spoken = RECEIVED - timedelta(seconds=40)  # recorded, then transcribed, then sent
    assert submission_time(spoken, RECEIVED) == spoken
    ist = spoken.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert submission_time(ist, RECEIVED) == spoken and submission_time(ist, RECEIVED).tzinfo == UTC
    assert submission_time(RECEIVED - timedelta(hours=2), RECEIVED) == RECEIVED  # implausibly old
    assert submission_time(RECEIVED + timedelta(minutes=10), RECEIVED) == RECEIVED  # client clock far ahead
    assert submission_time(RECEIVED.replace(tzinfo=None), RECEIVED) == RECEIVED  # unknown timezone


class ReplyLLM(LLMProvider):
    def __init__(self, model: str | None = "claude-opus-5.5"):
        self.model_name = model
        self.calls = 0

    async def generate(self, messages, *, system_instruction=None):
        return GenerationResult(text="unused")

    async def generate_with_tools(self, messages, tools, *, system_instruction=None):
        self.calls += 1
        return GenerationResult(text="Good evening, Sir.")


def test_model_name_is_read_from_the_provider_when_it_reports_one():
    assert model_name(ReplyLLM("gemini-2.0-flash")) == "gemini-2.0-flash"
    assert model_name(ReplyLLM(None)) is None


class FakeDB:
    async def run(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)


@dataclass
class RecordingConversations:
    added: list[dict] = field(default_factory=list)

    def add_message(self, conversation_id, role, content, *, submitted_at=None, model=None):
        self.added.append({"conversation": conversation_id, "role": role, "content": content,
                           "submitted_at": submitted_at, "model": model})

    def load_history(self, conversation_id, *, limit):
        return []


class EmptyResult:
    empty = True
    memories: list = []
    tasks: list = []


class NoRetrieval:
    def retrieve(self, text):
        return EmptyResult()

    def format_context(self, result):
        return None


@pytest.fixture
def chat():
    memory = MemoryCoordinator(FakeDB(), auto_migrate=False)
    memory.conversations = RecordingConversations()
    memory.retriever = NoRetrieval()
    llm = ReplyLLM()
    registry = ToolRegistry()
    app.dependency_overrides.update({
        deps.get_memory: lambda: memory,
        deps.get_llm_provider: lambda: llm,
        deps.get_tool_registry: lambda: registry,
        deps.get_workflow_engine: lambda: make_engine(llm, registry),
        deps.get_session_store: lambda: sessions,
    })
    sessions = SessionStore()
    yield TestClient(app), memory.conversations, llm
    app.dependency_overrides.clear()


def test_chat_records_the_submission_time_and_model_with_the_user_message(chat):
    client, conversations, _ = chat
    submitted = (datetime.now(UTC) - timedelta(seconds=30)).replace(microsecond=0)
    res = client.post("/api/chat", json={"message": "Good evening", "submitted_at": submitted.isoformat()})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["model"] == "claude-opus-5.5"
    assert datetime.fromisoformat(body["submitted_at"]) == submitted
    user, reply = conversations.added
    assert (user["role"], user["content"], user["submitted_at"], user["model"]) == ("user", "Good evening", submitted, "claude-opus-5.5")
    assert reply["role"] == "assistant" and reply["submitted_at"] is None and reply["model"] == "claude-opus-5.5"


def test_without_a_plausible_client_time_the_server_receive_time_is_recorded(chat):
    client, conversations, _ = chat
    before = datetime.now(UTC)
    res = client.post("/api/chat", json={"message": "hello there", "submitted_at": "2001-01-01T00:00:00Z"})
    after = datetime.now(UTC)
    recorded = conversations.added[0]["submitted_at"]
    assert before <= recorded <= after
    assert datetime.fromisoformat(res.json()["submitted_at"]) == recorded
    # an old client that sends no time keeps working, and the time is still recorded
    plain = client.post("/api/chat", json={"message": "and again"})
    assert plain.status_code == 200 and conversations.added[2]["submitted_at"] is not None


def test_each_turn_keeps_its_own_submission_time(chat):
    client, conversations, _ = chat
    now = datetime.now(UTC).replace(microsecond=0)
    first = client.post("/api/chat", json={"message": "first", "submitted_at": (now - timedelta(seconds=50)).isoformat()}).json()
    client.post("/api/chat", json={"message": "second", "session_id": first["session_id"],
                                   "submitted_at": (now - timedelta(seconds=10)).isoformat()})
    users = [m for m in conversations.added if m["role"] == "user"]
    assert [u["content"] for u in users] == ["first", "second"]
    assert users[0]["submitted_at"] < users[1]["submitted_at"]  # chronological, never the reply time

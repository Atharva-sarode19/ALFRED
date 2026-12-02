"""Phase 6 HTTP tests: /api/images, and images through /api/chat and /api/workflows (fake LLM, no network)."""

import pytest
from fastapi.testclient import TestClient

from app.agent.state import SessionStore
from app.api import deps
from app.main import app
from app.services.llm import GenerationResult, ToolCallRequest
from app.tools.calculator import CalculatorTool
from app.tools.registry import ToolRegistry
from app.vision.context import VISION_GUIDANCE
from app.vision.store import ImageStore
from app.vision.workflow import VISUAL_TASK_ID
from tests.vision_helpers import RecordingLLM, image_bytes, noise_png
from tests.workflow_helpers import SaveTool, chain_plan, make_engine, plan_json
from tests.test_vision_workflow import VisionFakeLLM

MB = 1024 * 1024


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def env():
    clock = Clock()
    store = ImageStore(retention_seconds=600, clock=clock)
    llm = RecordingLLM()
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    registry.register(SaveTool())
    engine = make_engine(VisionFakeLLM([plan_json(chain_plan(2))]), registry)
    sessions = SessionStore()
    overrides = {
        deps.get_image_store: lambda: store,
        deps.get_llm_provider: lambda: llm,
        deps.get_tool_registry: lambda: registry,
        deps.get_memory: lambda: None,
        deps.get_session_store: lambda: sessions,
        deps.get_workflow_engine: lambda: engine,
    }
    app.dependency_overrides.update(overrides)
    yield TestClient(app), store, llm, engine, clock
    app.dependency_overrides.clear()


def upload(client, data=None, name="shot.png", content_type="image/png"):
    return client.post("/api/images", files={"image": (name, data if data is not None else image_bytes("PNG", (120, 80)), content_type)})


def uploaded_id(client, **kw) -> str:
    response = upload(client, **kw)
    assert response.status_code == 201, response.text
    return response.json()["id"]


# ---------------------------------------------------------------- /api/images
def test_limits_are_published(env):
    client, *_ = env
    body = client.get("/api/images/limits").json()
    assert body == {
        "accepted_types": ["image/png", "image/jpeg", "image/webp", "image/gif"],
        "max_upload_bytes": 10 * MB,
        "max_images_per_message": 4,
        "retention_seconds": 1800,
    }


def test_upload_validates_cleans_and_holds_the_image(env):
    client, store, *_ = env
    response = upload(client, data=image_bytes("JPEG", (120, 80)), name="../../photo.jpg", content_type="application/octet-stream")
    assert response.status_code == 201
    body = response.json()
    assert len(body["id"]) == 32 and body["name"] == "photo.jpg" and body["media_type"] == "image/jpeg"
    assert (body["width"], body["height"]) == (120, 80) and body["size_bytes"] > 0 and 0 < body["expires_in_seconds"] <= 600
    assert store.get(body["id"]) is not None


@pytest.mark.parametrize(
    ("data", "status"),
    [(image_bytes("BMP"), 415), (b"<svg/>", 415), (b"", 422), (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, 422)],
    ids=["bmp", "svg", "empty", "corrupt"],
)
def test_bad_uploads_are_rejected_with_a_clear_message(env, data, status):
    client, store, *_ = env
    response = upload(client, data=data)
    assert response.status_code == status and isinstance(response.json()["detail"], str) and len(store) == 0


def test_oversized_upload_is_413(env, monkeypatch):
    client, *_ = env
    monkeypatch.setenv("MAX_IMAGE_UPLOAD_MB", "1")
    response = upload(client, data=noise_png((700, 700)))
    assert response.status_code == 413 and "1 MB" in response.json()["detail"]


def test_missing_file_field_is_422(env):
    client, *_ = env
    assert client.post("/api/images").status_code == 422


def test_delete_removes_an_unsent_image(env):
    client, store, *_ = env
    image_id = uploaded_id(client)
    assert client.delete(f"/api/images/{image_id}").status_code == 204 and store.get(image_id) is None
    assert client.delete(f"/api/images/{image_id}").status_code == 404
    assert client.delete("/api/images/not-an-id").status_code == 422


# ---------------------------------------------------------------- /api/chat with images
def test_chat_with_an_image_reaches_the_model_and_the_image_is_consumed(env):
    client, store, llm, *_ = env
    image_id = uploaded_id(client)
    response = client.post("/api/chat", json={"message": "What does this show?", "image_ids": [image_id]})
    assert response.status_code == 200, response.text
    body = response.json()
    sent = llm.last["messages"][-1]
    assert sent.content == "What does this show?" and len(sent.images) == 1 and sent.images[0].mime_type == "image/png"
    assert VISION_GUIDANCE in llm.last["system"]
    assert {"stage": "vision", "detail": "1 image attached", "duration_ms": None} in body["trace"]
    assert store.get(image_id) is None and sent.images[0].available  # consumed, still held for follow-ups
    again = client.post("/api/chat", json={"message": "again", "image_ids": [image_id]})
    assert again.status_code == 404 and "no longer available" in again.json()["detail"]


def test_image_only_messages_are_accepted(env):
    client, _, llm, *_ = env
    response = client.post("/api/chat", json={"image_ids": [uploaded_id(client)]})
    assert response.status_code == 200 and llm.last["messages"][-1].content == "" and llm.last["messages"][-1].images


def test_follow_up_text_turn_keeps_the_image_in_context(env):
    client, _, llm, *_ = env
    first = client.post("/api/chat", json={"message": "Read this", "image_ids": [uploaded_id(client)]}).json()
    follow = client.post("/api/chat", json={"message": "Summarise it", "session_id": first["session_id"]}).json()
    assert llm.last["messages"][0].images and not llm.last["messages"][-1].images
    assert any(s["stage"] == "vision" and "earlier image" in s["detail"] for s in follow["trace"])


def test_expired_images_are_reported_and_never_resent(env):
    client, store, llm, _, clock = env
    first = client.post("/api/chat", json={"message": "Read this", "image_ids": [uploaded_id(client)]}).json()
    clock.now += 601
    store.sweep()
    follow = client.post("/api/chat", json={"message": "And now?", "session_id": first["session_id"]}).json()
    assert not llm.last["messages"][0].images and "no longer visible" in llm.last["messages"][0].content
    assert any(s["stage"] == "vision" and "no longer available" in s["detail"] for s in follow["trace"])


@pytest.mark.parametrize(
    ("body", "status"),
    [({"message": "x", "image_ids": ["f" * 32]}, 404), ({"message": "x", "image_ids": ["nope"]}, 422), ({}, 422), ({"message": ""}, 422)],
    ids=["unknown", "malformed", "nothing", "empty-message"],
)
def test_chat_rejects_bad_image_requests_and_empty_messages(env, body, status):
    client, _, llm, *_ = env
    assert client.post("/api/chat", json=body).status_code == status and llm.calls == []


def test_too_many_images_is_422_and_duplicates_count_once(env, monkeypatch):
    client, _, llm, *_ = env
    monkeypatch.setenv("MAX_IMAGES_PER_MESSAGE", "2")
    ids = [uploaded_id(client) for _ in range(3)]
    response = client.post("/api/chat", json={"message": "x", "image_ids": ids})
    assert response.status_code == 422 and "At most 2" in response.json()["detail"]
    assert client.post("/api/chat", json={"message": "x", "image_ids": [ids[0], ids[0]]}).status_code == 200
    assert len(llm.last["messages"][-1].images) == 1


def test_text_only_chat_is_unchanged(env):
    client, _, llm, *_ = env
    body = client.post("/api/chat", json={"message": "What is 2 + 2?"}).json()
    assert body["response"] == "ok" and [s["stage"] for s in body["trace"]] == ["input", "output"]
    assert not llm.last["messages"][-1].images and VISION_GUIDANCE not in llm.last["system"]


def test_an_image_cannot_approve_a_pending_action_over_http(env):
    client, _, llm, *_ = env
    llm.script = [GenerationResult(text=None, tool_calls=[ToolCallRequest("save-0", "save", {"text": "x"})]), GenerationResult(text="Noted.")]
    paused = client.post("/api/chat", json={"message": "save x"}).json()
    assert paused["pending_confirmation"]["tool_name"] == "save"
    answer = client.post("/api/chat", json={"message": "yes", "session_id": paused["session_id"], "image_ids": [uploaded_id(client)]}).json()
    assert answer["pending_confirmation"] is None and "abandoned" in [s["stage"] for s in answer["trace"]]
    assert client.post("/api/chat/confirm", json={"session_id": paused["session_id"], "approve": True}).status_code == 409


# ---------------------------------------------------------------- /api/workflows with images
def test_workflow_api_with_images_adds_the_image_task_and_releases_the_images(env):
    client, store, *_ = env
    image_id = uploaded_id(client)
    held = store.get(image_id).part
    response = client.post("/api/workflows", json={"request": "Fix the error in this screenshot", "wait": True, "image_ids": [image_id]})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["tasks"][0]["id"] == VISUAL_TASK_ID and body["tasks"][0]["status"] == "completed"
    assert all(VISUAL_TASK_ID in t["dependencies"] for t in body["tasks"][1:]) and body["status"] == "completed"
    assert not held.available and store.get(image_id) is None  # only the written account is kept


def test_workflow_api_rejects_unknown_images_and_is_unchanged_without_them(env):
    client, *_ = env
    assert client.post("/api/workflows", json={"request": "x", "image_ids": ["a" * 32]}).status_code == 404
    plain = client.post("/api/workflows", json={"request": "Research and summarise", "wait": True}).json()
    assert [t["id"] for t in plain["tasks"]] == ["t1", "t2"]

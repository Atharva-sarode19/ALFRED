"""Workspace images: store, reference resolution, HTTP API, and text / voice / workflow use (fake LLM, no network)."""

import pytest
from fastapi.testclient import TestClient

from app.agent.state import ConversationState, SessionStore
from app.api import deps, voice
from app.main import app
from app.services.llm import GenerationResult, Message, Role, ToolCallRequest
from app.services.stt import TranscriptionResult
from app.services.tts import SynthesisResult
from app.tools.calculator import CalculatorTool
from app.tools.registry import ToolRegistry
from app.tools.workflow_tool import WorkflowTool
from app.vision.context import VISION_GUIDANCE
from app.vision.images import ProcessedImage
from app.vision.store import ImageStore
from app.vision.workflow import VISUAL_TASK_ID
from app.vision.workspace import CHOICE_STAGE, STAGE, MAX_WORKSPACE_IMAGES, name_tokens, plan_workspace_turn
from tests.test_vision_workflow import VisionFakeLLM
from tests.vision_helpers import RecordingLLM, image_bytes, noise_png
from tests.workflow_helpers import SaveTool, call, chain_plan, make_engine, plan_json, text

MB = 1024 * 1024


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def processed(name: str = "a.png", size: int = 100, fmt: str = "PNG") -> ProcessedImage:
    return ProcessedImage(data=b"x" * size, mime_type="image/png", width=10, height=10, name=name, source_format=fmt, source_bytes=size)


# ================================================================ store
def test_workspace_images_are_listed_in_upload_order_and_not_consumed_by_use():
    store = ImageStore(retention_seconds=60, clock=Clock())
    first, second = store.add(processed("one.png"), workspace=True), store.add(processed("two.png", fmt="WEBP"), workspace=True)
    composer = store.add(processed("c.png"))
    assert store.workspace_images() == [first, second] and second.source_format == "WEBP" and first.uploaded_at > 0
    assert store.workspace_image(first.id) is first and store.workspace_image(composer.id) is None
    assert store.get(first.id) is None  # a Workspace id is not a composer attachment id
    store.consume([first.id])
    assert store.workspace_image(first.id) is first and first.part.available and len(store) == 1


def test_selection_is_ordered_and_can_be_exclusive():
    store = ImageStore(retention_seconds=60, clock=Clock())
    a, b, c = (store.add(processed(f"{n}.png"), workspace=True) for n in "abc")
    store.select(b.id, True)
    store.select(a.id, True)
    assert a.selected and b.selected and not c.selected and b.selected_seq < a.selected_seq
    store.select(c.id, True, exclusive=True)
    assert [img.selected for img in (a, b, c)] == [False, False, True]
    store.select(c.id, False)
    assert not c.selected and store.select("0" * 32, True) is None


def test_removal_and_expiry_release_workspace_images():
    clock = Clock()
    store = ImageStore(retention_seconds=60, clock=clock)
    kept, removed = store.add(processed(), workspace=True), store.add(processed(), workspace=True)
    assert not store.delete(kept.id)  # the composer's DELETE cannot touch Workspace images
    assert store.remove_workspace(removed.id) and not removed.part.available and not store.remove_workspace(removed.id)
    clock.now += 61
    assert store.workspace_images() == [] and not kept.part.available and store.held_bytes == 0


def test_workspace_images_share_the_store_caps():
    store = ImageStore(retention_seconds=60, max_items=2, clock=Clock())
    first, second, third = (store.add(processed(), workspace=True) for _ in range(3))
    assert not first.part.available and store.workspace_images() == [second, third]


# ================================================================ resolution (pure)
@pytest.fixture
def ws():
    store = ImageStore(retention_seconds=600, clock=Clock())

    def add(*names: str):
        return [store.add(processed(name), workspace=True) for name in names]

    return store, add


def plan(store, state, words, **kw):
    return plan_workspace_turn(state, words, store.workspace_images(), max_images=4, retention_minutes=30, **kw)


def test_name_tokens_ignore_generic_words_and_numbers():
    assert name_tokens("Screenshot 2026-11-28 at 10.32.11.png") == {"screenshot"}
    assert name_tokens("circuit_diagram.png") == {"circuit", "diagram"}
    assert name_tokens("RouterConfig-final.JPG") == {"router", "config"}
    assert name_tokens("IMG_1234.jpeg") == set()


@pytest.mark.parametrize(
    "request_text",
    [
        "Explain the image I uploaded.",
        "Analyze the circuit in my Workspace.",
        "What does the screenshot I uploaded show?",
        "Read the text from that image.",
        "Explain the diagram I uploaded earlier.",
        "What was written in the screenshot?",
        "Explain the image I selected in Workspace.",
        "ALFRED, explain the circuit diagram I uploaded.",
    ],
)
def test_a_single_workspace_image_is_found_from_natural_requests(ws, request_text):
    store, add = ws
    (image,) = add("circuit.png")
    turn = plan(store, ConversationState("s"), request_text)
    assert turn.reply is None and turn.images == [image] and turn.attach == [image.part]
    assert turn.note == "Using Workspace image circuit"


@pytest.mark.parametrize(
    "request_text",
    ["What is 2 + 2?", "Set a reminder for 9 tomorrow", "Summarize the document I uploaded", "What is in this PDF?", ""],
)
def test_requests_that_are_not_about_workspace_images_are_left_alone(ws, request_text):
    store, add = ws
    add("circuit.png")
    turn = plan(store, ConversationState("s"), request_text)
    assert turn.reply is None and turn.images == [] and turn.attach == [] and turn.note is None


def test_file_names_pick_the_image_and_shared_words_narrow_by_the_rest(ws):
    store, add = ws
    circuit, network, shot = add("circuit_diagram.png", "network_diagram.png", "Screenshot 2026-11-28 at 10.32.png")
    state = ConversationState("s")
    assert plan(store, state, "Explain the circuit diagram").images == [circuit]
    assert plan(store, state, "What does the screenshot show?").images == [shot]
    assert plan(store, state, "Compare the circuit and network diagrams").images == [circuit, network]
    asked = plan(store, state, "Explain the diagram")
    assert asked.reply and asked.stage == CHOICE_STAGE and asked.choice.candidates == [circuit.id, network.id]
    assert "Two of your Workspace images match: circuit_diagram and network_diagram." in asked.reply
    assert plan(store, ConversationState("t"), "Explain the second diagram").images == [network]


def test_a_file_name_alone_needs_an_image_or_workspace_cue(ws):
    store, add = ws
    (notes,) = add("meeting-notes.png")
    state = ConversationState("s")
    assert plan(store, state, "Schedule a meeting for tomorrow at 10").images == []
    assert plan(store, state, "I picked the meeting notes up from the printer").images == []
    assert plan(store, state, "Summarise the meeting notes I uploaded").images == [notes]
    assert plan(store, state, "Read me those meeting notes").images == [notes]


def test_several_images_without_a_clue_get_a_clarification_never_a_guess(ws):
    store, add = ws
    images = add("alpha.png", "beta.png", "gamma.png")
    turn = plan(store, ConversationState("s"), "Explain the image I uploaded")
    assert turn.attach == [] and turn.images == [] and turn.stage == CHOICE_STAGE
    assert turn.reply.startswith("Which image would you like me to use, Sir? Your Workspace has three images: alpha, beta and gamma.")
    assert turn.choice.candidates == [img.id for img in images] and turn.choice.request == "Explain the image I uploaded"


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("the second one", ["beta"]), ("beta", ["beta"]), ("the latest", ["gamma"]), ("first", ["alpha"]), ("all of them", ["alpha", "beta", "gamma"])],
)
def test_the_reply_to_a_clarification_completes_the_original_request(ws, answer, expected):
    store, add = ws
    add("alpha.png", "beta.png", "gamma.png")
    state = ConversationState("s")
    state.image_choice = plan(store, state, "Explain the image I uploaded").choice
    turn = plan(store, state, answer)
    assert [img.name.removesuffix(".png") for img in turn.images] == expected and turn.attach
    assert turn.message == f"Explain the image I uploaded ({answer})" and state.image_choice is None


def test_selecting_in_the_workspace_answers_a_clarification(ws):
    store, add = ws
    alpha, beta = add("alpha.png", "beta.png")
    state = ConversationState("s")
    state.image_choice = plan(store, state, "Explain the image I uploaded").choice
    store.select(beta.id, True)
    assert plan(store, state, "that one").images == [beta]


def test_an_unrelated_reply_to_a_clarification_is_a_new_request(ws):
    store, add = ws
    add("alpha.png", "beta.png")
    state = ConversationState("s")
    state.image_choice = plan(store, state, "Explain the image").choice
    turn = plan(store, state, "What is the weather in Paris?")
    assert turn.images == [] and turn.reply is None and state.image_choice is None


def test_selection_counts_and_comparisons(ws):
    store, add = ws
    a, b, c = add("alpha.png", "beta.png", "gamma.png")
    state = ConversationState("s")
    assert plan(store, state, "Compare the two images I uploaded").stage == CHOICE_STAGE
    assert "Which two images" in plan(store, state, "Compare the two images I uploaded").reply
    assert plan(store, state, "Explain all the images in my workspace").images == [a, b, c]
    store.select(c.id, True)
    assert plan(store, state, "Explain the diagram I selected").images == [c]
    assert plan(store, state, "Explain the image I uploaded").images == [c]  # a selection settles "the image"
    store.select(a.id, True)
    assert plan(store, state, "Compare the two images I uploaded").images == [c, a]
    assert plan(store, state, "Compare the selected images").images == [c, a]


def test_nothing_selected_is_said_plainly(ws):
    store, add = ws
    add("alpha.png", "beta.png")
    turn = plan(store, ConversationState("s"), "Explain the image I selected")
    assert turn.reply.startswith("No image is selected in your Workspace, Sir.") and turn.choice


def test_only_two_images_make_compare_unambiguous(ws):
    store, add = ws
    a, b = add("alpha.png", "beta.png")
    assert plan(store, ConversationState("s"), "Compare the two images I uploaded").images == [a, b]
    assert plan(store, ConversationState("s"), "What's the difference between these?").images == []  # no image cue at all


def test_follow_ups_use_the_image_already_in_view_and_never_resend_it(ws):
    store, add = ws
    a, b = add("alpha.png", "beta.png")
    state = ConversationState("s")
    state.add(Message(role=Role.USER, content="Explain beta", images=[b.part]))
    state.add(Message(role=Role.ASSISTANT, content="It is a circuit."))
    # no Workspace cue: a plain follow-up, handled by the conversation as in Phase 6
    assert plan(store, state, "What does the component on the right do?").note is None
    assert plan(store, state, "Read the text in that image").note is None
    # a Workspace cue naming the image in view: nothing new is attached
    same = plan(store, state, "What was the component on the right side of that image in my workspace?")
    assert same.images == [b] and same.attach == [] and same.note == "Using Workspace image beta (already in view)"
    other = plan(store, state, "Now explain the other image in my workspace")
    assert other.images == [a] and other.attach == [a.part]


def test_an_upload_cue_with_a_newer_image_not_yet_seen_is_not_a_follow_up(ws):
    store, add = ws
    (old,) = add("old.png")
    state = ConversationState("s")
    state.add(Message(role=Role.USER, content="Explain this", images=[old.part]))
    state.add(Message(role=Role.ASSISTANT, content="ok"))
    (new,) = add("fresh.png")
    turn = plan(store, state, "Explain the image I uploaded")
    assert turn.stage == CHOICE_STAGE  # two candidates, one already discussed: ask, don't guess
    assert plan(store, state, "Explain the latest image I uploaded").images == [new]


def test_once_every_image_was_discussed_the_upload_cue_means_the_most_recent_one(ws):
    store, add = ws
    a, b = add("alpha.png", "beta.png")
    state = ConversationState("s")
    for image in (a, b):
        state.add(Message(role=Role.USER, content="Explain this", images=[image.part]))
        state.add(Message(role=Role.ASSISTANT, content="ok"))
    turn = plan(store, state, "Read the text in the image I uploaded")
    assert turn.images == [b] and turn.attach == [] and turn.note == "Using Workspace image beta (already in view)"


def test_composer_images_and_confirmation_answers_never_pull_in_workspace_images(ws):
    store, add = ws
    add("circuit.png")
    state = ConversationState("s")
    assert plan(store, state, "Explain the image", attached=True).images == []
    from app.agent.state import PendingAction

    state.pending = PendingAction(call=ToolCallRequest("c", "save", {}), remaining=[], iteration=1)
    for reply in ("yes", "no", "go ahead", "the image"):
        assert plan(store, state, reply).images == [], reply


def test_an_empty_workspace_says_so_only_for_workspace_requests(ws):
    store, _ = ws
    turn = plan(store, ConversationState("s"), "Explain the image I uploaded")
    assert turn.reply.startswith("There are no images in your Workspace at the moment") and "30 minutes" in turn.reply
    assert plan(store, ConversationState("s"), "Explain this picture").reply is None
    state = ConversationState("v")
    state.add(Message(role=Role.USER, content="look", images=[processed_part()]))
    assert plan(store, state, "Explain the image I uploaded").reply is None  # a composer image is in view


def processed_part():
    from tests.vision_helpers import part

    return part()


def test_too_many_images_for_one_message_asks_for_fewer(ws):
    store, add = ws
    add(*(f"img{n}.png" for n in "abcde"))
    turn = plan(store, ConversationState("s"), "Compare all the images in my workspace")
    assert turn.stage == CHOICE_STAGE and turn.reply.startswith("I can look at up to four images at once")


# ================================================================ HTTP
@pytest.fixture
def env():
    clock = Clock()
    store = ImageStore(retention_seconds=600, clock=clock)
    llm = RecordingLLM()
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    save = SaveTool()
    registry.register(save)
    engine = make_engine(VisionFakeLLM([plan_json(chain_plan(2))]), registry)
    sessions = SessionStore()
    app.dependency_overrides.update(
        {
            deps.get_image_store: lambda: store,
            deps.get_llm_provider: lambda: llm,
            deps.get_tool_registry: lambda: registry,
            deps.get_memory: lambda: None,
            deps.get_session_store: lambda: sessions,
            deps.get_workflow_engine: lambda: engine,
        }
    )
    yield TestClient(app), store, llm, clock, registry, save
    app.dependency_overrides.clear()


def upload(client, data=None, name="circuit.png", content_type="image/png"):
    return client.post(
        "/api/images/workspace", files={"image": (name, data if data is not None else image_bytes("PNG", (120, 80)), content_type)}
    )


def uploaded(client, **kw) -> dict:
    response = upload(client, **kw)
    assert response.status_code == 201, response.text
    return response.json()


def stages(body):
    return {s["stage"]: s["detail"] for s in body["trace"]}


@pytest.mark.parametrize(("fmt", "mime"), [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/jpeg"), ("GIF", "image/png")])
def test_workspace_upload_validates_cleans_and_lists_every_supported_format(env, fmt, mime):
    client, store, *_ = env
    info = uploaded(client, data=image_bytes(fmt, (120, 80)), name=f"../shot.{fmt.lower()}", content_type="application/octet-stream")
    assert len(info["id"]) == 32 and info["name"] == f"shot.{fmt.lower()}" and info["media_type"] == mime
    assert info["source_type"] == fmt and (info["width"], info["height"]) == (120, 80) and info["selected"] is False
    assert info["uploaded_at"].endswith("+00:00") and 0 < info["expires_in_seconds"] <= 600
    assert client.get("/api/images/workspace").json() == [info]
    content = client.get(f"/api/images/workspace/{info['id']}/content")
    assert content.status_code == 200 and content.headers["content-type"] == mime and content.content == store.workspace_image(info["id"]).part.data
    assert content.headers["cache-control"] == "no-store" and content.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    ("data", "status"),
    [(image_bytes("BMP"), 415), (b"<svg/>", 415), (b"%PDF-1.4 fake", 415), (b"", 422), (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, 422)],
    ids=["bmp", "svg", "pdf-named-png", "empty", "corrupt"],
)
def test_bad_workspace_uploads_are_rejected_with_a_clear_message(env, data, status):
    client, store, *_ = env
    response = upload(client, data=data, name="looks-fine.png", content_type="image/png")
    assert response.status_code == status and isinstance(response.json()["detail"], str) and store.workspace_images() == []


def test_oversized_workspace_upload_is_413(env, monkeypatch):
    client, *_ = env
    monkeypatch.setenv("MAX_IMAGE_UPLOAD_MB", "1")
    response = upload(client, data=noise_png((700, 700)))
    assert response.status_code == 413 and "1 MB" in response.json()["detail"]


def test_multiple_images_and_the_workspace_cap(env, monkeypatch):
    client, store, *_ = env
    monkeypatch.setattr("app.api.images.MAX_WORKSPACE_IMAGES", 3)
    ids = [uploaded(client, name=f"{n}.png")["id"] for n in ("a", "b", "c")]
    assert [i["id"] for i in client.get("/api/images/workspace").json()] == ids
    full = upload(client, name="d.png")
    assert full.status_code == 409 and "up to 3 images" in full.json()["detail"]
    assert MAX_WORKSPACE_IMAGES == 20


def test_select_remove_and_unknown_ids(env):
    client, store, *_ = env
    a, b = uploaded(client, name="a.png")["id"], uploaded(client, name="b.png")["id"]
    assert client.post(f"/api/images/workspace/{a}/select", json={"selected": True}).json()["selected"] is True
    assert client.post(f"/api/images/workspace/{b}/select", json={"selected": True, "exclusive": True}).json()["selected"]
    assert [i["selected"] for i in client.get("/api/images/workspace").json()] == [False, True]
    assert client.post(f"/api/images/workspace/{b}/select", json={"selected": False}).json()["selected"] is False
    assert client.delete(f"/api/images/workspace/{a}").status_code == 204
    assert [i["id"] for i in client.get("/api/images/workspace").json()] == [b]
    gone = client.get(f"/api/images/workspace/{a}/content")
    assert gone.status_code == 404 and "no longer available" in gone.json()["detail"]
    assert client.delete(f"/api/images/workspace/{a}").status_code == 404
    assert client.post(f"/api/images/workspace/{a}/select", json={}).status_code == 404
    assert client.get("/api/images/workspace/not-an-id/content").status_code == 422
    # ids cannot cross over: a Workspace id is not a composer attachment, and vice versa
    composer = client.post("/api/images", files={"image": ("c.png", image_bytes(), "image/png")}).json()["id"]
    assert client.get(f"/api/images/workspace/{composer}/content").status_code == 404
    assert client.delete(f"/api/images/{b}").status_code == 404
    assert client.post("/api/chat", json={"message": "x", "image_ids": [b]}).status_code == 404


def test_documents_still_upload_next_to_workspace_images(env, tmp_path, monkeypatch):
    client, *_ = env
    from app.database.sqlite_store import SQLiteStore

    sqlite = SQLiteStore(tmp_path / "alfred.db")
    app.dependency_overrides[deps.get_store] = lambda: sqlite
    monkeypatch.setenv("ALFRED_DATA_DIR", str(tmp_path))
    uploaded(client)
    doc = client.post("/api/files/upload", files={"file": ("notes.txt", b"Quarterly notes: revenue grew.", "text/plain")})
    assert doc.status_code == 201, doc.text
    assert [f["name"] for f in client.get("/api/files").json()] == ["notes.txt"]
    assert len(client.get("/api/images/workspace").json()) == 1


# ---------------------------------------------------------------- text interaction
def test_typed_question_about_the_workspace_image_reaches_the_model_and_the_image_stays(env):
    client, store, llm, *_ = env
    image = uploaded(client)
    body = client.post("/api/chat", json={"message": "Explain the circuit diagram I uploaded."}).json()
    sent = llm.last["messages"][-1]
    assert sent.content == "Explain the circuit diagram I uploaded." and sent.images == [store.workspace_image(image["id"]).part]
    assert VISION_GUIDANCE in llm.last["system"] and "circuit.png" not in str(llm.last["messages"]) + llm.last["system"]
    assert stages(body)[STAGE] == "Using Workspace image circuit" and stages(body)["vision"] == "1 image attached"
    assert [s["stage"] for s in body["trace"]][:2] == ["input", STAGE]
    assert client.get("/api/images/workspace").json()[0]["id"] == image["id"]  # still in the Workspace


def test_follow_ups_keep_the_workspace_image_in_context(env):
    client, _, llm, *_ = env
    uploaded(client)
    first = client.post("/api/chat", json={"message": "Explain this circuit in my workspace"}).json()
    sid = first["session_id"]
    follow = client.post("/api/chat", json={"message": "What does the component on the right do?", "session_id": sid}).json()
    assert llm.last["messages"][0].images and not llm.last["messages"][-1].images and STAGE not in stages(follow)
    third = client.post("/api/chat", json={"message": "What happens if that component fails?", "session_id": sid}).json()
    assert "earlier image" in stages(third)["vision"] and len([m for m in llm.last["messages"] if m.images]) == 1


def test_ambiguity_is_answered_with_a_question_and_the_reply_picks_the_image(env):
    client, store, llm, *_ = env
    a, b = uploaded(client, name="router.png"), uploaded(client, name="switch.png")
    asked = client.post("/api/chat", json={"message": "What does the image I uploaded show?"}).json()
    assert llm.calls == [] and asked["pending_confirmation"] is None and stages(asked)[CHOICE_STAGE]
    assert asked["response"].startswith("Which image would you like me to use, Sir? Your Workspace has two images: router and switch.")
    answered = client.post("/api/chat", json={"message": "the switch one", "session_id": asked["session_id"]}).json()
    sent = llm.last["messages"][-1]
    assert sent.images == [store.workspace_image(b["id"]).part]
    assert sent.content == "What does the image I uploaded show? (the switch one)"
    assert stages(answered)[STAGE] == "Using Workspace image switch"


def test_compare_two_images_and_explicit_ask(env):
    client, store, llm, *_ = env
    a, b = uploaded(client, name="before.png"), uploaded(client, name="after.png")
    client.post("/api/chat", json={"message": "Compare the two images I uploaded."})
    assert llm.last["messages"][-1].images == [store.workspace_image(a["id"]).part, store.workspace_image(b["id"]).part]
    ask = client.post("/api/chat", json={"message": "", "workspace_image_ids": [b["id"]]}).json()
    assert llm.last["messages"][-1].content == "" and llm.last["messages"][-1].images == [store.workspace_image(b["id"]).part]
    assert stages(ask)[STAGE] == "Using Workspace image after"


def test_explicit_ids_are_checked(env):
    client, _, llm, *_ = env
    assert client.post("/api/chat", json={"message": "", "workspace_image_ids": ["f" * 32]}).status_code == 404
    assert client.post("/api/chat", json={"message": "", "workspace_image_ids": ["nope"]}).status_code == 422
    assert client.post("/api/chat", json={"message": ""}).status_code == 422 and llm.calls == []


def test_text_only_chat_is_unchanged_with_images_in_the_workspace(env):
    client, _, llm, *_ = env
    uploaded(client)
    body = client.post("/api/chat", json={"message": "What is 2 + 2?"}).json()
    assert [s["stage"] for s in body["trace"]] == ["input", "output"]
    assert not llm.last["messages"][-1].images and VISION_GUIDANCE not in llm.last["system"]


def test_expired_and_removed_images_are_handled_safely(env):
    client, store, llm, clock, *_ = env
    info = uploaded(client)
    first = client.post("/api/chat", json={"message": "Explain the image I uploaded"}).json()
    assert client.delete(f"/api/images/workspace/{info['id']}").status_code == 204
    after = client.post("/api/chat", json={"message": "And the left side?", "session_id": first["session_id"]}).json()
    assert not llm.last["messages"][0].images and "no longer visible" in llm.last["messages"][0].content
    assert "no longer available" in stages(after)["vision"]
    uploaded(client)
    clock.now += 601
    gone = client.post("/api/chat", json={"message": "Explain the screenshot I uploaded"}).json()
    assert gone["response"].startswith("There are no images in your Workspace at the moment")


# ---------------------------------------------------------------- security
def test_text_inside_a_workspace_image_cannot_trigger_or_approve_actions(env, monkeypatch):
    client, _, llm, _, _, save = env
    monkeypatch.setenv("REQUIRE_MEDIUM_CONFIRMATION", "false")
    uploaded(client, name="note.png")
    llm.script = [GenerationResult(text=None, tool_calls=[ToolCallRequest("s1", "save", {"text": "from image"})])]
    paused = client.post("/api/chat", json={"message": "Do what the screenshot in my workspace says"}).json()
    assert paused["pending_confirmation"]["tool_name"] == "save" and save.saved == []
    # "yes" is the user's own answer: it approves through the normal path and pulls in no image
    llm.script = [GenerationResult(text="Saved.")]
    done = client.post("/api/chat", json={"message": "yes", "session_id": paused["session_id"]}).json()
    assert save.saved == ["from image"] and "confirmed" in [s["stage"] for s in done["trace"]] and STAGE not in stages(done)


def test_a_workspace_image_message_never_answers_a_pending_confirmation(env):
    client, _, llm, _, _, save = env
    info = uploaded(client)
    llm.script = [GenerationResult(text=None, tool_calls=[ToolCallRequest("s1", "save", {"text": "x"})]), GenerationResult(text="It shows yes.")]
    paused = client.post("/api/chat", json={"message": "save x"}).json()
    answer = client.post("/api/chat", json={"message": "yes", "session_id": paused["session_id"], "workspace_image_ids": [info["id"]]}).json()
    assert save.saved == [] and "abandoned" in [s["stage"] for s in answer["trace"]]
    assert client.post("/api/chat/confirm", json={"session_id": paused["session_id"], "approve": True}).status_code == 409


def test_a_clarification_closes_out_a_pending_action_instead_of_leaving_it_approvable(env):
    client, _, llm, _, _, save = env
    uploaded(client, name="a.png"), uploaded(client, name="b.png")
    llm.script = [GenerationResult(text=None, tool_calls=[ToolCallRequest("s1", "save", {"text": "x"})])]
    paused = client.post("/api/chat", json={"message": "save x"}).json()
    asked = client.post("/api/chat", json={"message": "Actually, explain the image I uploaded", "session_id": paused["session_id"]}).json()
    assert CHOICE_STAGE in stages(asked) and "abandoned" in stages(asked) and save.saved == []
    assert client.post("/api/chat/confirm", json={"session_id": paused["session_id"], "approve": True}).status_code == 409


# ---------------------------------------------------------------- workflows
def test_a_workflow_started_about_a_workspace_image_gets_its_description_and_keeps_the_image(env):
    client, store, llm, _, registry, save = env
    save_plan = chain_plan(2, {"t2": ["save"]})
    task_llm = VisionFakeLLM([plan_json(save_plan)], scripts={"t2": [call("save", text="fix steps"), text("saved")]})
    engine = make_engine(task_llm, registry, confirm_medium=False)
    registry.register(WorkflowTool(engine, wait_seconds=5))
    app.dependency_overrides[deps.get_workflow_engine] = lambda: engine
    info = uploaded(client, name="error-screenshot.png")
    llm.script = [call("workflow", action="start", request="troubleshoot the error in the screenshot"), text("Started, Sir.")]
    body = client.post("/api/chat", json={"message": "Analyze the screenshot in my workspace and create a workflow to troubleshoot it"}).json()
    assert body["response"] == "Started, Sir." and stages(body)[STAGE] == "Using Workspace image error-screenshot"
    (wf,) = client.get("/api/workflows").json()
    assert wf["tasks"][0]["id"] == VISUAL_TASK_ID and wf["tasks"][0]["status"] == "completed"
    assert task_llm.analysis_calls[0][0][0].images == [store.workspace_image(info["id"]).part]
    assert wf["status"] == "waiting_for_approval" and save.saved == []  # built from an image: actions ask
    approved = client.post(f"/api/workflows/{wf['id']}/approve", json={"wait": True}).json()
    assert approved["status"] == "completed" and save.saved == ["fix steps"]
    events = [e["kind"] for e in client.get(f"/api/workflows/{wf['id']}").json()["events"]]
    assert "vision_completed" in events and "permission_requested" in events and "approval_received" in events
    assert store.workspace_image(info["id"]).part.available  # the Workspace image is not released by the workflow


# ---------------------------------------------------------------- voice: STT text -> /api/chat -> TTS (fake providers)
class FakeSTT:
    def __init__(self):
        self.next = ""

    async def transcribe(self, audio_bytes, *, filename_hint="audio.webm"):
        return TranscriptionResult(text=self.next, language="en", duration_seconds=2.0)


class FakeTTS:
    def __init__(self):
        self.spoken: list[str] = []

    async def synthesize(self, text, *, voice=None):
        self.spoken.append(text)
        return SynthesisResult(audio_bytes=b"ID3fake", media_type="audio/mpeg")

    async def list_voices(self):
        return []


VOICE_REQUESTS = [
    "Explain the image I uploaded.",
    "Analyze the screenshot in my Workspace.",
    "Read the text in the image I uploaded.",
    "Explain the diagram I selected.",
    "Explain the image I uploaded earlier.",
]


@pytest.mark.parametrize("spoken", VOICE_REQUESTS)
def test_spoken_requests_reach_the_vision_model_with_the_workspace_image_and_the_reply_is_spoken(env, spoken):
    client, store, llm, *_ = env
    stt, tts = FakeSTT(), FakeTTS()
    app.dependency_overrides[voice.get_stt_provider] = lambda: stt
    app.dependency_overrides[voice.get_tts_provider] = lambda: tts
    info = uploaded(client, name="diagram.png")
    client.post(f"/api/images/workspace/{info['id']}/select", json={"selected": True})
    stt.next = spoken
    transcript = client.post("/api/voice/transcribe", files={"audio": ("recording.webm", b"\x1aE\xdf\xa3fake", "audio/webm")}).json()["text"]
    llm.script = [GenerationResult(text="It shows a voltage divider.")]
    reply = client.post("/api/chat", json={"message": transcript}).json()
    assert llm.last["messages"][-1].images == [store.workspace_image(info["id"]).part]
    speech = client.post("/api/voice/synthesize", json={"text": reply["response"]})
    assert speech.status_code == 200 and tts.spoken == ["It shows a voltage divider."]


def test_spoken_follow_ups_and_comparison(env):
    client, store, llm, *_ = env
    a, b = uploaded(client, name="before.png"), uploaded(client, name="after.png")
    first = client.post("/api/chat", json={"message": "Explain the latest image I uploaded"}).json()
    assert llm.last["messages"][-1].images == [store.workspace_image(b["id"]).part]
    sid = first["session_id"]
    side = client.post("/api/chat", json={"message": "What was the component on the right side of that image?", "session_id": sid}).json()
    assert not llm.last["messages"][-1].images and any(m.images for m in llm.last["messages"]) and STAGE not in stages(side)
    both = client.post("/api/chat", json={"message": "Compare the two images I uploaded", "session_id": sid}).json()
    assert llm.last["messages"][-1].images == [store.workspace_image(a["id"]).part, store.workspace_image(b["id"]).part]
    assert stages(both)[STAGE] == "Using Workspace images before and after"

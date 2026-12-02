"""Phase 6: images through the Gemini provider (translation, SDK acceptance, wire format). No key, no network."""

import base64
from types import SimpleNamespace

import pytest
from google.genai import types

from app.config.settings import Settings
from app.services.gemini import GeminiProvider, _to_gemini_contents
from app.services.llm import ImagePart, Message, Role, ToolCallRequest
from tests.vision_helpers import image_bytes


def test_text_only_contents_are_exactly_as_before():
    call = ToolCallRequest("calculator-0", "calculator", {"expression": "1+1"})
    contents = _to_gemini_contents(
        [
            Message(role=Role.USER, content="hi"),
            Message(role=Role.ASSISTANT, tool_calls=[call]),
            Message(role=Role.TOOL, content="2", name="calculator"),
            Message(role=Role.ASSISTANT, content="Two."),
        ]
    )
    assert contents == [
        {"role": "user", "parts": [{"text": "hi"}]},
        {"role": "model", "parts": [{"function_call": {"name": "calculator", "args": {"expression": "1+1"}}}]},
        {"role": "user", "parts": [{"function_response": {"name": "calculator", "response": {"result": "2"}}}]},
        {"role": "model", "parts": [{"text": "Two."}]},
    ]


def test_one_image_goes_before_the_question_as_inline_data():
    png = image_bytes("PNG")
    (content,) = _to_gemini_contents([Message(role=Role.USER, content="What is this?", images=[ImagePart("image/png", png)])])
    assert content["role"] == "user"
    assert content["parts"] == [{"inline_data": {"mime_type": "image/png", "data": png}}, {"text": "What is this?"}]


def test_several_images_are_labelled_in_order_and_image_only_turns_work():
    a, b = ImagePart("image/png", b"A"), ImagePart("image/jpeg", b"B")
    (content,) = _to_gemini_contents([Message(role=Role.USER, content="", images=[a, b])])
    assert content["parts"] == [
        {"text": "Image 1:"},
        {"inline_data": {"mime_type": "image/png", "data": b"A"}},
        {"text": "Image 2:"},
        {"inline_data": {"mime_type": "image/jpeg", "data": b"B"}},
    ]


def test_released_images_are_never_sent():
    gone = ImagePart("image/png", b"x")
    gone.release()
    (content,) = _to_gemini_contents([Message(role=Role.USER, content="and now?", images=[gone])])
    assert content["parts"] == [{"text": "and now?"}]


def test_the_sdk_accepts_the_multimodal_contents():
    png = image_bytes("PNG")
    contents = _to_gemini_contents([Message(role=Role.USER, content="Describe", images=[ImagePart("image/png", png)])])
    parsed = types.Content.model_validate(contents[0])
    assert parsed.parts[0].inline_data.data == png and parsed.parts[0].inline_data.mime_type == "image/png"


class _FakeModels:
    def __init__(self):
        self.kwargs = None

    async def generate_content(self, **kwargs):
        self.kwargs = kwargs
        part = SimpleNamespace(function_call=None, text="A red square.")
        return SimpleNamespace(candidates=[SimpleNamespace(finish_reason="STOP", content=SimpleNamespace(parts=[part]))])


async def test_provider_sends_images_and_returns_the_answer(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test-model")
    models = _FakeModels()
    provider = GeminiProvider(settings=Settings(), client=SimpleNamespace(aio=SimpleNamespace(models=models)))
    png = image_bytes("PNG")
    result = await provider.generate_with_tools(
        [Message(role=Role.USER, content="What is it?", images=[ImagePart("image/png", png)])], [], system_instruction="sys"
    )
    assert result.text == "A red square."
    assert models.kwargs["model"] == "gemini-test-model"
    assert models.kwargs["contents"][0]["parts"][0] == {"inline_data": {"mime_type": "image/png", "data": png}}


async def test_real_sdk_serialises_the_image_as_base64_inline_data(monkeypatch):
    genai = pytest.importorskip("google.genai")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test-model")
    client = genai.Client(api_key="test-key-not-real")
    captured: dict = {}

    async def capture(http_method, path, request_dict, http_options=None):
        captured.update(path=path, body=request_dict)
        raise RuntimeError("stop before any network call")

    monkeypatch.setattr(client._api_client, "async_request", capture)
    provider = GeminiProvider(settings=Settings(), client=client)
    png = image_bytes("PNG")
    from app.services.llm import LLMProviderError

    with pytest.raises(LLMProviderError):
        await provider.generate([Message(role=Role.USER, content="What is it?", images=[ImagePart("image/png", png)])])
    assert captured["path"].endswith(":generateContent")
    parts = captured["body"]["contents"][0]["parts"]
    inline = parts[0].get("inlineData") or parts[0].get("inline_data")
    assert base64.urlsafe_b64decode(inline["data"]) == png and parts[1] == {"text": "What is it?"}  # SDK uses URL-safe base64

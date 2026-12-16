"""Tests for the ChatModel seam and the Ollama adapter.

Covers: FR7, FR7.1, NFR1, NFR2
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
import pytest
from fakes import FakeChatModel

from fehlerheft import doctor
from fehlerheft.models import DEFAULT_OLLAMA_URL, ChatMessage, ModelError, OllamaChatModel

# region Test helpers

_MESSAGES: list[ChatMessage] = [{"role": "user", "content": "Hallo"}]


def _model(handler: Any) -> OllamaChatModel:
    return OllamaChatModel(client=httpx.Client(transport=httpx.MockTransport(handler)))


def _reply(content: str = "Hi") -> Any:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"role": "assistant", "content": content}})

    return respond


# endregion

# region OllamaChatModel

# region chat


def test_chat_success_returns_content_and_posts_non_streaming() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _reply("Guten Tag")(request)

    assert _model(respond).chat(_MESSAGES, model="m") == "Guten Tag"
    assert seen[0].url == f"{DEFAULT_OLLAMA_URL}/api/chat"
    body = json.loads(seen[0].content)
    assert body == {"model": "m", "messages": _MESSAGES, "stream": False}


def test_chat_schema_and_keep_alive_in_request_body() -> None:
    seen: list[httpx.Request] = []
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _reply("{}")(request)

    _model(respond).chat(_MESSAGES, model="m", schema=schema, keep_alive="10m")
    body = json.loads(seen[0].content)
    assert body["format"] == schema
    assert body["keep_alive"] == "10m"


def test_chat_custom_base_url_trailing_slash_stripped() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _reply()(request)

    client = httpx.Client(transport=httpx.MockTransport(respond))
    OllamaChatModel("http://host:1/", client=client).chat(_MESSAGES, model="m")
    assert str(seen[0].url) == "http://host:1/api/chat"


def test_chat_connection_refused_raises_model_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ModelError, match="Cannot reach Ollama"):
        _model(refuse).chat(_MESSAGES, model="m")


def test_chat_timeout_raises_model_error() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ModelError, match="did not answer in time"):
        _model(slow).chat(_MESSAGES, model="m")


def test_chat_non_200_raises_model_error_with_status_and_text() -> None:
    def missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="model 'm' not found")

    with pytest.raises(ModelError, match=r"HTTP 404.*not found"):
        _model(missing).chat(_MESSAGES, model="m")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["a list"]),
        httpx.Response(200, json={"no": "message"}),
        httpx.Response(200, json={"message": {"content": 3}}),
    ],
)
def test_chat_malformed_response_raises_model_error(response: httpx.Response) -> None:
    with pytest.raises(ModelError):
        _model(lambda request: response).chat(_MESSAGES, model="m")


# endregion

# region unload


def test_unload_sends_empty_chat_with_keep_alive_zero() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"done": True})

    _model(respond).unload("m")
    assert json.loads(seen[0].content) == {"model": "m", "messages": [], "stream": False, "keep_alive": 0}


def test_unload_error_raises_model_error() -> None:
    with pytest.raises(ModelError):
        _model(lambda request: httpx.Response(500, text="boom")).unload("m")


# endregion

# endregion

# region Constants


def test_default_url_shared_with_doctor_and_loopback() -> None:
    assert doctor.DEFAULT_OLLAMA_URL is DEFAULT_OLLAMA_URL
    assert "127.0.0.1" in DEFAULT_OLLAMA_URL


# endregion

# region FakeChatModel


def test_fake_chat_model_replays_queue_and_records_calls() -> None:
    fake = FakeChatModel()
    fake.queue("one", ModelError("bad"))
    assert fake.chat(_MESSAGES, model="m", schema={"type": "object"}, keep_alive=0) == "one"
    with pytest.raises(ModelError):
        fake.chat(_MESSAGES, model="m")
    with pytest.raises(ModelError, match="no queued reply"):
        fake.chat(_MESSAGES, model="m")
    fake.unload("m")
    assert fake.calls[0].schema == {"type": "object"}
    assert fake.calls[0].keep_alive == 0
    assert fake.unloaded == ["m"]


# endregion

# region Real Ollama


@pytest.mark.ollama
def test_ollama_smoke_structured_reply_and_unload() -> None:
    name = os.environ.get("FEHLERHEFT_TEST_MODEL")
    if not name:
        pytest.skip("FEHLERHEFT_TEST_MODEL is not set; name an Ollama model already pulled")
    ollama = OllamaChatModel()
    schema = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}
    text = ollama.chat([{"role": "user", "content": 'Reply as JSON with "word": "Hallo".'}], model=name, schema=schema)
    assert isinstance(json.loads(text)["word"], str)
    ollama.unload(name)


# endregion

"""Tests for the ChatModel seam and the Ollama adapter.

Covers: FR7, FR7.1, NFR1, NFR2
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
import pytest

from fehlerheft import doctor
from fehlerheft.models import DEFAULT_OLLAMA_URL, ChatMessage, ModelError, OllamaChatModel
from fehlerheft.models.chat import DEFAULT_TIMEOUT_S

# region Test helpers

_MESSAGES: list[ChatMessage] = [{"role": "user", "content": "Hallo"}]


def _model(handler: Any) -> OllamaChatModel:
    return OllamaChatModel(client=httpx.Client(transport=httpx.MockTransport(handler)))


def _reply(content: str = "Hi") -> Any:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"role": "assistant", "content": content}})

    return respond


# endregion

# region Constants and types


def test_default_ollama_url_is_loopback_and_shared_with_doctor() -> None:
    assert DEFAULT_OLLAMA_URL == "http://127.0.0.1:11434"
    assert doctor.DEFAULT_OLLAMA_URL == DEFAULT_OLLAMA_URL


# endregion

# region Public API

# region OllamaChatModel

# region constructor


def test_init_default_timeout_covers_model_load(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[dict[str, Any]] = []
    real_client = httpx.Client

    def fake_client(**kwargs: Any) -> httpx.Client:
        made.append(kwargs)
        return real_client(**kwargs)

    monkeypatch.setattr(httpx, "Client", fake_client)
    OllamaChatModel()
    assert made == [{"timeout": DEFAULT_TIMEOUT_S}]
    assert DEFAULT_TIMEOUT_S >= 120.0


# endregion

# region chat


def test_chat_success_returns_content_and_posts_non_streaming() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _reply("Guten Tag")(request)

    assert _model(respond).chat(_MESSAGES, model="m") == "Guten Tag"
    assert seen[0].url == f"{DEFAULT_OLLAMA_URL}/api/chat"
    body = json.loads(seen[0].content)
    assert body == {"model": "m", "messages": _MESSAGES, "stream": False, "think": False}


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


@pytest.mark.parametrize("think", [True, "low"])
def test_chat_think_value_sent_in_request_body(think: bool | str) -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _reply()(request)

    _model(respond).chat(_MESSAGES, model="m", think=think)
    assert json.loads(seen[0].content)["think"] == think


def test_chat_reply_excludes_thinking_trace() -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        message = {"role": "assistant", "content": "Hallo", "thinking": "The user said hello."}
        return httpx.Response(200, json={"message": message})

    assert _model(respond).chat(_MESSAGES, model="m", think=True) == "Hallo"


def test_chat_think_unsupported_retried_without_field() -> None:
    seen: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if "think" in body:
            return httpx.Response(400, json={"error": '"m" does not support thinking'})
        return _reply("ok")(request)

    assert _model(respond).chat(_MESSAGES, model="m", think=True) == "ok"
    assert ["think" in body for body in seen] == [True, False]


def test_chat_think_unsupported_remembered_per_model() -> None:
    seen: list[tuple[str, bool]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((body["model"], "think" in body))
        if "think" in body and body["model"] == "m":
            return httpx.Response(400, json={"error": '"m" does not support thinking'})
        return _reply("ok")(request)

    model = _model(respond)
    model.chat(_MESSAGES, model="m", think=True)
    model.chat(_MESSAGES, model="m", think=True)
    model.chat(_MESSAGES, model="other", think=True)

    assert seen == [("m", True), ("m", False), ("m", False), ("other", True)]


def test_chat_think_retry_failing_raises_after_two_calls() -> None:
    calls: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "think" in body:
            return httpx.Response(400, json={"error": '"m" does not support thinking'})
        return httpx.Response(500, text="boom")

    with pytest.raises(ModelError, match="HTTP 500"):
        _model(respond).chat(_MESSAGES, model="m", think=True)
    assert len(calls) == 2


def test_chat_think_false_unsupported_not_retried() -> None:
    calls: list[int] = []

    def respond(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, json={"error": '"m" does not support thinking'})

    with pytest.raises(ModelError, match="does not support thinking"):
        _model(respond).chat(_MESSAGES, model="m")
    assert len(calls) == 1


def test_chat_other_bad_request_not_retried() -> None:
    calls: list[int] = []

    def respond(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, text="bad format")

    with pytest.raises(ModelError, match="HTTP 400"):
        _model(respond).chat(_MESSAGES, model="m")
    assert len(calls) == 1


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

# region load


def test_load_sends_empty_chat_with_keep_alive() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"done": True})

    _model(respond).load("m", "30m")
    assert json.loads(seen[0].content) == {"model": "m", "messages": [], "stream": False, "keep_alive": "30m"}


def test_load_error_raises_model_error() -> None:
    with pytest.raises(ModelError):
        _model(lambda request: httpx.Response(500, text="boom")).load("m", "30m")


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

# region close


def test_close_closes_own_client() -> None:
    model = OllamaChatModel()
    model.close()
    assert model._client.is_closed


def test_close_leaves_injected_client_open() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    OllamaChatModel(client=client).close()
    assert not client.is_closed
    client.close()


def test_context_manager_closes_on_exit() -> None:
    with OllamaChatModel() as model:
        assert not model._client.is_closed
    assert model._client.is_closed


# endregion

# region smoke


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

# endregion

# endregion

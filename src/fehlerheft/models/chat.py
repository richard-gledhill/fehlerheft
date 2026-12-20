"""The ``ChatModel`` seam and its Ollama adapter.

Serves FR7 (local defaults), FR7.1 (swappable model), NFR1 and NFR2 (nothing leaves the machine: the default base
URL is the loopback address).

Evidence for structured output (the SPEC.md [Inf] claim, checked against Ollama's current API reference at
https://docs.ollama.com/api/chat on 2026-12-16): the ``format`` parameter of ``/api/chat`` is described as "Format to
return a response in. Can be ``json`` or a JSON schema", and its OpenAPI type is ``oneOf`` the string ``json`` or an
object. So a full JSON schema goes in ``format`` as an object. The same page describes ``keep_alive`` as "``5m`` or
``0`` to unload immediately"; :meth:`OllamaChatModel.unload` relies on that (NFR4). It documents no error body, so
non-200 replies are reported by status code and raw text.

Evidence for thinking mode (checked 2026-12-19 against https://docs.ollama.com/api/chat and
https://docs.ollama.com/capabilities/thinking, and against the local Ollama server): the ``think`` field of
``/api/chat`` is a boolean, a string or null. "``true`` requests thinking, ``false`` requests no thinking output, and
``null`` uses the model default"; a string names a model-defined level (gpt-oss: ``low``, ``medium``, ``high``). The
trace comes back in ``message.thinking``, separate from ``message.content``; this adapter returns only the content.
"Models that cannot disable thinking use their lowest supported level instead." Local checks: ``think: false``
gives HTTP 200 and no ``thinking`` for gemma4:12b, qwen3.5:9b and mistral-small3.2; ``think: true`` on
mistral-small3.2 gives HTTP 400 ``"mistral-small3.2:latest" does not support thinking``; gpt-oss:20b with
``think: false`` still returns a short ``thinking`` trace (lowest level) and accepts ``"low"``. The docs do not say
what a model without thinking does with ``think``, so :meth:`OllamaChatModel.chat` retries once without the field
when Ollama answers 400 "does not support thinking". Without a ``think`` field qwen3.5:9b reasoned at length: its
live turns took about 18 s, against well under a second with ``think: false``.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol, Self, TypedDict

import httpx

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_TIMEOUT_S = 120.0
_ERROR_BODY_CHARS = 200
_NO_THINKING_TEXT = "does not support thinking"
_HTTP_BAD_REQUEST = 400

Think = bool | str
"""Thinking mode: ``False`` (off), ``True`` (on) or a model-defined level such as ``"low"`` (gpt-oss)."""


class ChatMessage(TypedDict):
    """One message of a chat: ``role`` is ``system``, ``user`` or ``assistant``."""

    role: str
    content: str


class ChatModel(Protocol):
    """A language model that answers a list of messages with text."""

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        schema: dict[str, Any] | None = None,
        keep_alive: str | int | None = None,
        think: Think = False,
    ) -> str:
        """Send messages and return the reply text.

        Args:
            messages: The conversation so far, oldest first.
            model: Model name, as the backend knows it.
            schema: JSON schema the reply must follow (structured output); ``None`` for free text.
            keep_alive: How long the backend keeps the model loaded afterwards (``"5m"``, or ``0`` to unload).
            think: Thinking mode; off by default. Any reasoning trace is not part of the reply.

        Returns:
            The reply text; JSON text when ``schema`` is given.
        """
        ...

    def load(self, model: str, keep_alive: str | int) -> None:
        """Ask the backend to load the model now (warm-up), so the first turn does not pay for it.

        Args:
            model: Model name to load.
            keep_alive: How long the backend keeps the model loaded (``"30m"``).
        """
        ...

    def unload(self, model: str) -> None:
        """Ask the backend to free the model's memory (NFR4).

        Args:
            model: Model name to unload.
        """
        ...


# endregion

# region Errors


class ModelError(Exception):
    """A model backend could not give a usable answer; the message says why in plain words."""


class _ThinkingUnsupportedError(ModelError):
    """Ollama refused the ``think`` field because the model has no thinking mode."""


# endregion

# region Public API


class OllamaChatModel:
    """:class:`ChatModel` backed by a local Ollama server's ``/api/chat`` (non-streaming)."""

    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_URL,
        *,
        client: httpx.Client | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        """Create the adapter.

        Args:
            base_url: Ollama base URL.
            client: HTTP client to use; tests inject one with ``httpx.MockTransport``.
            timeout: Seconds to wait for a reply when no client is injected.
        """
        self._base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)
        self._no_thinking: set[str] = set()

    def __enter__(self) -> Self:
        """Use the adapter in a ``with`` block; :meth:`close` runs on exit."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the adapter."""
        self.close()

    def close(self) -> None:
        """Close the HTTP client the adapter created; an injected client belongs to its caller and stays open.

        Not part of the :class:`ChatModel` protocol: a fake holds nothing to release, and a caller that was handed a
        model leaves closing it to whoever made it.
        """
        if self._owns_client:
            self._client.close()

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        schema: dict[str, Any] | None = None,
        keep_alive: str | int | None = None,
        think: Think = False,
    ) -> str:
        """Send messages to Ollama and return the reply text.

        Args:
            messages: The conversation so far, oldest first.
            model: Ollama model name.
            schema: JSON schema placed in ``format`` for structured output; ``None`` for free text.
            keep_alive: Passed through as Ollama's ``keep_alive``; omitted when ``None``.
            think: Sent as Ollama's ``think`` (``False`` by default). If Ollama says the model does not support
                thinking, a request that asked for thinking (not ``False``) is repeated once without the field, and
                the model is remembered so later calls omit the field at once. With ``think=False`` there is
                nothing to drop, so that answer is an error.

        Returns:
            The assistant message content, without any ``message.thinking`` trace.

        Raises:
            ModelError: Ollama is unreachable, times out, answers non-200, or sends an unusable body.
        """
        body: dict[str, Any] = {"model": model, "messages": messages, "stream": False}
        if schema is not None:
            body["format"] = schema
        if keep_alive is not None:
            body["keep_alive"] = keep_alive
        if model not in self._no_thinking:
            body["think"] = think
        try:
            data = self._post(body)
        except _ThinkingUnsupportedError:
            if think is False:
                raise
            _logger.warning("%s does not support thinking; retrying without the think field.", model)
            self._no_thinking.add(model)
            del body["think"]
            data = self._post(body)
        message = data.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            msg = "Ollama's reply has no message content."
            raise ModelError(msg)
        return content

    def load(self, model: str, keep_alive: str | int) -> None:
        """Load a model by sending an empty chat with ``keep_alive`` (Ollama loads the model and answers at once).

        Args:
            model: Ollama model name.
            keep_alive: Passed through as Ollama's ``keep_alive``.

        Raises:
            ModelError: Ollama is unreachable, times out, answers non-200, or sends an unusable body.
        """
        self._post({"model": model, "messages": [], "stream": False, "keep_alive": keep_alive})

    def unload(self, model: str) -> None:
        """Unload a model by sending an empty chat with ``keep_alive: 0``.

        Args:
            model: Ollama model name.

        Raises:
            ModelError: Ollama is unreachable, times out, answers non-200, or sends an unusable body.
        """
        self._post({"model": model, "messages": [], "stream": False, "keep_alive": 0})

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}/api/chat"
        try:
            response = self._client.post(url, json=body)
        except httpx.TimeoutException as exc:
            msg = f"Ollama at {self._base_url} did not answer in time. Try a smaller model."
            raise ModelError(msg) from exc
        except httpx.HTTPError as exc:
            msg = f"Cannot reach Ollama at {self._base_url}. Is it running? ({exc})"
            raise ModelError(msg) from exc
        if response.status_code != 200:
            text = response.text[:_ERROR_BODY_CHARS]
            msg = f"Ollama answered HTTP {response.status_code}: {text}"
            if response.status_code == _HTTP_BAD_REQUEST and _NO_THINKING_TEXT in response.text:
                raise _ThinkingUnsupportedError(msg)
            raise ModelError(msg)
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            msg = "Ollama sent a reply that is not valid JSON."
            raise ModelError(msg) from exc
        if not isinstance(data, dict):
            msg = "Ollama sent a reply that is not a JSON object."
            raise ModelError(msg)
        return data


# endregion

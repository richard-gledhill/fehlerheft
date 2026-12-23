"""The ``Synthesizer`` seam and its adapter for a Piper HTTP server.

Serves FR1 (spoken replies), FR7 (local defaults), NFR1 and NFR2 (the partner's text goes only to a server on this
machine; the settings accept only a loopback ``tts_url``). Piper is GPL-3.0-or-later, so Fehlerheft never imports it
(ADR-003): it runs as a separate process and this adapter talks to it over HTTP.

Evidence for Piper's HTTP API (**[Doc]**, fetched 2026-12-20 from ``OHF-Voice/piper1-gpl``, ``docs/API_HTTP.md``):
``POST /synthesize`` takes JSON with ``text`` and optional ``voice``, ``length_scale`` and others, and returns a WAV
body; ``GET /health`` returns ``{"status": "healthy"}``. The module is ``piper_tts.http_server`` (piper-tts 1.9.2),
and the default port is 5000. ``--help`` of that module (checked 2026-12-20) lists ``--host``, ``--port``, ``-m``,
``--data-dir`` and ``--cuda``. The docs describe ``length_scale`` only as "speaking speed; defaults to 1", so the
direction was **[Inf]** (larger means slower) until it was measured.

**[Test]** 2026-12-20, piper-tts 1.9.2, voice ``de_DE-thorsten-high``, CPU, on the owner's machine: both ``tts``-marked
tests passed (``test_http_synthesizer_real_server_returns_wav``, ``test_http_synthesizer_larger_length_scale_longer``).
For "Guten Tag, wie geht es Ihnen heute?" the WAV lasted 1.59 s at ``length_scale`` 0.7, 1.85 s at 1.0 and 2.55 s at
1.5, so a larger value is slower, as inferred (1.5 is about 1.4 times as long as 1.0). The request took 145, 158 and
215 ms. The JSON ``voice`` field was accepted by a server started with ``-m de_DE-thorsten-high``.

**[Src]** 2026-12-23, ``http_server.py`` of piper-tts 1.9.2: one process serves several voices. ``/synthesize`` takes
the ``voice`` name, loads ``<data dir>/<voice>.onnx`` the first time it is asked for and keeps it. A name it cannot find
gets the ``-m`` voice, with only a warning in the server's log and HTTP 200.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Protocol, Self

import httpx

from fehlerheft.models.chat import ModelError

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_TTS_TIMEOUT_S = 10.0
_MS_PER_S = 1000.0
_MARKDOWN_CHARS = re.compile(r"[*_#]")
_RIFF_HEADER_BYTES = 12
_ERROR_BODY_CHARS = 200
_HTTP_OK = 200


@dataclass(frozen=True)
class Synthesis:
    """The result of speaking one text: a WAV file's bytes and the time it took in milliseconds."""

    audio: bytes
    elapsed_ms: float


class Synthesizer(Protocol):
    """A text-to-speech model that turns text into a WAV file."""

    def synthesize(self, text: str, *, length_scale: float = 1.0, voice: str | None = None) -> Synthesis:
        """Speak a text.

        Args:
            text: The text to speak.
            length_scale: Speaking speed; 1.0 is normal and larger is slower.
            voice: Voice name; ``None`` for the synthesizer's own voice.

        Returns:
            A complete WAV file and the time it took in milliseconds.

        Raises:
            ModelError: The voice could not be produced.
        """
        ...


# endregion

# region Public API


class HttpSynthesizer:
    """:class:`Synthesizer` backed by a Piper HTTP server's ``POST /synthesize``."""

    def __init__(
        self,
        base_url: str,
        voice: str,
        *,
        client: httpx.Client | None = None,
        timeout: float = DEFAULT_TTS_TIMEOUT_S,
    ) -> None:
        """Create the adapter.

        Args:
            base_url: Base URL of the Piper server (a loopback address, NFR1).
            voice: Voice name sent with a request that names none, for example ``de_DE-thorsten-high``.
            client: HTTP client to use; tests inject one with ``httpx.MockTransport``.
            timeout: Seconds to wait for audio when no client is injected.
        """
        self._base_url = base_url.rstrip("/")
        self._voice = voice
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    def __enter__(self) -> Self:
        """Use the adapter in a ``with`` block; :meth:`close` runs on exit."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the adapter."""
        self.close()

    def close(self) -> None:
        """Close the HTTP client the adapter created; an injected client belongs to its caller and stays open."""
        if self._owns_client:
            self._client.close()

    def synthesize(self, text: str, *, length_scale: float = 1.0, voice: str | None = None) -> Synthesis:
        """Ask the Piper server to speak ``text``.

        Markdown emphasis characters (``*``, ``_``, ``#``) are removed first, because the language model sometimes
        adds them and the voice would read them out.

        Args:
            text: The text to speak.
            length_scale: Sent as Piper's ``length_scale``; larger is slower.
            voice: Sent as Piper's ``voice`` instead of the adapter's own.

        Returns:
            The WAV bytes and the time the request took in milliseconds.

        Raises:
            ModelError: The server is unreachable, times out, answers non-200, or sends something that is not a WAV.
        """
        body = {"text": _MARKDOWN_CHARS.sub("", text), "voice": voice or self._voice, "length_scale": length_scale}
        url = f"{self._base_url}/synthesize"
        started = time.perf_counter()
        try:
            response = self._client.post(url, json=body)
        except httpx.TimeoutException as exc:
            msg = f"The TTS server at {self._base_url} did not answer in time."
            raise ModelError(msg) from exc
        except httpx.HTTPError as exc:
            msg = f"Cannot reach the TTS server at {self._base_url}. Is it running? ({exc})"
            raise ModelError(msg) from exc
        elapsed_ms = (time.perf_counter() - started) * _MS_PER_S
        if response.status_code != _HTTP_OK:
            msg = f"The TTS server answered HTTP {response.status_code}: {response.text[:_ERROR_BODY_CHARS]}"
            raise ModelError(msg)
        audio = response.content
        if len(audio) < _RIFF_HEADER_BYTES or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
            msg = "The TTS server sent audio that is not a WAV file."
            raise ModelError(msg)
        return Synthesis(audio, elapsed_ms)


# endregion

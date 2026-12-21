"""Tests for the Synthesizer seam and the Piper HTTP adapter.

Covers: FR1, FR7, NFR1, NFR2
"""

from __future__ import annotations

import io
import json
import socket
import wave
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fakes import silent_wav

from fehlerheft.config import DEFAULT_TTS_URL, DEFAULT_TTS_VOICE, Settings, load_settings
from fehlerheft.models import HttpSynthesizer, ModelError
from fehlerheft.services import start_tts

# region Test helpers

_URL = "http://127.0.0.1:5000"
_VOICE = "de_DE-thorsten-high"


def _synth(handler: Any) -> HttpSynthesizer:
    return HttpSynthesizer(_URL, _VOICE, client=httpx.Client(transport=httpx.MockTransport(handler)))


def _wav_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=silent_wav())


def _wav_seconds(audio: bytes) -> float:
    with wave.open(io.BytesIO(audio)) as wav:
        return wav.getnframes() / wav.getframerate()


# endregion

# region Public API

# region HttpSynthesizer


def test_http_synthesizer_posts_text_voice_length_scale() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _wav_response(request)

    result = _synth(handler).synthesize("Guten Tag", length_scale=1.5)
    assert seen[0].method == "POST"
    assert str(seen[0].url) == f"{_URL}/synthesize"
    assert json.loads(seen[0].content) == {"text": "Guten Tag", "voice": _VOICE, "length_scale": 1.5}
    assert result.audio == silent_wav()
    assert result.elapsed_ms >= 0


def test_http_synthesizer_default_length_scale_is_one() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _wav_response(request)

    _synth(handler).synthesize("Hallo")
    assert json.loads(seen[0].content)["length_scale"] == 1.0


def test_http_synthesizer_strips_markdown_emphasis() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _wav_response(request)

    _synth(handler).synthesize("**Hallo** _Welt_ # Titel")
    sent = json.loads(seen[0].content)["text"]
    assert not set("*_#") & set(sent)
    assert sent.split() == ["Hallo", "Welt", "Titel"]


@pytest.mark.parametrize("body", [b"not audio", b"RIFF\x00\x00\x00\x00AVI LIST", b"RIFF"])
def test_http_synthesizer_non_wav_body_raises(body: bytes) -> None:
    with pytest.raises(ModelError, match="not a WAV"):
        _synth(lambda request: httpx.Response(200, content=body)).synthesize("Hallo")


def test_http_synthesizer_unreachable_raises() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ModelError, match="Cannot reach the TTS server"):
        _synth(refuse).synthesize("Hallo")


def test_http_synthesizer_timeout_raises() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ModelError, match="did not answer in time"):
        _synth(slow).synthesize("Hallo")


def test_http_synthesizer_non_200_raises() -> None:
    with pytest.raises(ModelError, match="HTTP 500: boom"):
        _synth(lambda request: httpx.Response(500, text="boom")).synthesize("Hallo")


def test_http_synthesizer_closes_only_own_client() -> None:
    client = httpx.Client(transport=httpx.MockTransport(_wav_response))
    HttpSynthesizer(_URL, _VOICE, client=client).close()
    assert not client.is_closed
    with HttpSynthesizer(_URL, _VOICE) as owned:
        inner = owned._client
    assert inner.is_closed


# endregion

# endregion

# region Constants and types


def test_default_tts_url_is_loopback() -> None:
    assert DEFAULT_TTS_URL == "http://127.0.0.1:5000"
    assert DEFAULT_TTS_VOICE == "de_DE-thorsten-high"


# endregion

# region Hardware tests (marked tts: each run starts its own Piper on a free port, so none needs to be running)


@pytest.fixture(scope="module")
def piper_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Start a Piper server through ``services.start_tts`` on a free port and stop it after the module's tests."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    root = tmp_path_factory.mktemp("piper")
    voices = load_settings().voice_dir  # the owner's installed voices, wherever platformdirs puts them
    settings = Settings(
        tts_url=f"http://127.0.0.1:{port}",
        data_dir=root / "data",
        cache_dir=root / "cache",
        voice_dir=voices if voices is not None and voices.exists() else None,
        tts_start_timeout_s=60,
    )
    server = start_tts(settings)
    try:
        yield settings.tts_url
    finally:
        server.stop()


@pytest.mark.tts
def test_http_synthesizer_real_server_returns_wav(piper_url: str) -> None:
    with HttpSynthesizer(piper_url, DEFAULT_TTS_VOICE) as synth:
        result = synth.synthesize("Guten Tag, wie geht es Ihnen?")
    assert result.audio[:4] == b"RIFF"
    assert _wav_seconds(result.audio) > 0.5
    assert result.elapsed_ms > 0


@pytest.mark.tts
def test_http_synthesizer_larger_length_scale_longer(piper_url: str) -> None:
    text = "Guten Tag, wie geht es Ihnen heute?"
    with HttpSynthesizer(piper_url, DEFAULT_TTS_VOICE) as synth:
        normal = _wav_seconds(synth.synthesize(text, length_scale=1.0).audio)
        slow = _wav_seconds(synth.synthesize(text, length_scale=1.5).audio)
    assert slow > normal * 1.2


# endregion

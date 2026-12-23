"""Tests for the Synthesizer seam and the Piper HTTP adapter.

Covers: FR1, FR7, FR7.3, NFR1, NFR2
"""

from __future__ import annotations

import io
import json
import socket
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import silent_wav

from fehlerheft.config import DEFAULT_TTS_URL, DEFAULT_TTS_VOICE, Settings, load_settings
from fehlerheft.models import HttpSynthesizer, ModelError
from fehlerheft.services import start_tts, voice_download_command, voice_installed

# region Test helpers

_URL = "http://127.0.0.1:5000"
_VOICE = "de_DE-thorsten-high"


def _synth(handler: Any) -> HttpSynthesizer:
    return HttpSynthesizer(_URL, _VOICE, client=httpx.Client(transport=httpx.MockTransport(handler)))


def _wav_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=silent_wav())


def _pitch_hz(audio: bytes) -> float:
    """The median fundamental frequency of the voiced parts of a mono 16-bit WAV, by autocorrelation."""
    np = pytest.importorskip("numpy", reason="numpy comes with faster-whisper, which Python 3.15 does not have yet")
    with wave.open(io.BytesIO(audio)) as wav:
        rate = wav.getframerate()
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float64)
    size, lowest, highest = int(rate * 0.04), rate // 400, rate // 60
    pitches = []
    for start in range(0, len(samples) - size, size // 2):
        frame = samples[start : start + size] - samples[start : start + size].mean()
        energy = float(frame @ frame)
        if energy / size < 500**2:  # silence
            continue
        correlation = np.correlate(frame, frame, "full")[size - 1 :]
        lag = lowest + int(correlation[lowest:highest].argmax())
        if correlation[lag] > 0.5 * energy:  # voiced
            pitches.append(rate / lag)
    assert pitches, "no voiced sound"
    return float(np.median(pitches))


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


@pytest.mark.parametrize(("voice", "sent"), [("de_DE-kerstin-medium", "de_DE-kerstin-medium"), (None, _VOICE)])
def test_http_synthesizer_voice_replaces_own_voice(voice: str | None, sent: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _wav_response(request)

    synth = _synth(handler)
    synth.synthesize("Hallo", voice=voice)
    synth.synthesize("Hallo")

    assert [json.loads(r.content)["voice"] for r in seen] == [sent, _VOICE]  # one call's voice is not remembered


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
def voice_dir() -> Path:
    """The folder of the owner's installed voices. Module scope: found before ``conftest`` hides the user folders."""
    settings = load_settings()
    return settings.voice_dir or settings.data_dir / "voices"


@pytest.fixture(scope="module")
def piper_url(tmp_path_factory: pytest.TempPathFactory, voice_dir: Path) -> Iterator[str]:
    """Start a Piper server through ``services.start_tts`` on a free port and stop it after the module's tests."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    root = tmp_path_factory.mktemp("piper")
    settings = Settings(
        tts_url=f"http://127.0.0.1:{port}",
        data_dir=root / "data",
        cache_dir=root / "cache",
        voice_dir=voice_dir if voice_dir.exists() else None,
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


@pytest.mark.tts
def test_http_synthesizer_second_voice_differs_from_default(piper_url: str, voice_dir: Path) -> None:
    # Piper answers an unknown name with its default voice, and two takes of one voice differ too, so compare the
    # pitch: the second voice is a woman's, the default a man's.
    name = "de_DE-kerstin-medium"
    if not voice_installed(voice_dir, name):
        pytest.skip(f"{name} is not installed; download it with: {voice_download_command(name, voice_dir)}")
    text = "Guten Tag, wie geht es Ihnen heute? Ich freue mich, Sie zu sehen."
    with HttpSynthesizer(piper_url, DEFAULT_TTS_VOICE) as synth:
        default = _pitch_hz(synth.synthesize(text).audio)
        second = _pitch_hz(synth.synthesize(text, voice=name).audio)
    assert second > default * 1.3, f"{second:.0f} Hz against the default voice's {default:.0f} Hz"


# endregion

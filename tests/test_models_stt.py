"""Tests for the Transcriber seam and the faster-whisper adapter.

Covers: FR1, FR7, NFR2, NFR4, NFR7
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeTranscriber

from fehlerheft.models import FasterWhisperTranscriber, ModelError, Transcription

# region Test helpers


class _StandInModel:
    """Stands in for ``faster_whisper.WhisperModel``."""

    def __init__(self, texts: list[str] | Exception) -> None:
        self.texts = texts
        self.calls: list[tuple[str, str | None]] = []

    def transcribe(self, audio: str, language: str | None = None) -> tuple[Iterable[Any], Any]:
        self.calls.append((audio, language))
        if isinstance(self.texts, Exception):
            raise self.texts
        return iter(SimpleNamespace(text=t) for t in self.texts), SimpleNamespace(language=language)


def _audio(tmp_path: Path) -> Path:
    path = tmp_path / "clip.wav"
    path.write_bytes(b"RIFF")
    return path


# endregion

# region FasterWhisperTranscriber


def test_transcribe_segments_joined_and_trimmed(tmp_path: Path) -> None:
    model = _StandInModel([" Ich habe", " einen Hund. "])
    result = FasterWhisperTranscriber(model_factory=lambda: model).transcribe(_audio(tmp_path))
    assert result.text == "Ich habe einen Hund."
    assert result.elapsed_ms >= 0
    assert model.calls == [(str(tmp_path / "clip.wav"), "de")]


def test_transcribe_model_created_lazily_and_once(tmp_path: Path) -> None:
    built: list[int] = []

    def factory() -> _StandInModel:
        built.append(1)
        return _StandInModel(["a"])

    transcriber = FasterWhisperTranscriber(model_factory=factory)
    assert built == []
    transcriber.transcribe(_audio(tmp_path))
    transcriber.transcribe(_audio(tmp_path))
    assert built == [1]


def test_unload_drops_model_so_next_call_reloads(tmp_path: Path) -> None:
    built: list[int] = []

    def factory() -> _StandInModel:
        built.append(1)
        return _StandInModel(["a"])

    transcriber = FasterWhisperTranscriber(model_factory=factory)
    transcriber.transcribe(_audio(tmp_path))
    transcriber.unload()
    transcriber.transcribe(_audio(tmp_path))
    assert built == [1, 1]


def test_transcribe_missing_file_raises_model_error(tmp_path: Path) -> None:
    with pytest.raises(ModelError, match="not found"):
        FasterWhisperTranscriber(model_factory=lambda: _StandInModel([])).transcribe(tmp_path / "none.wav")


def test_transcribe_backend_failure_raises_model_error(tmp_path: Path) -> None:
    transcriber = FasterWhisperTranscriber(model_factory=lambda: _StandInModel(RuntimeError("cuda oom")))
    with pytest.raises(ModelError, match="cuda oom"):
        transcriber.transcribe(_audio(tmp_path))


def test_transcribe_factory_model_error_passes_through(tmp_path: Path) -> None:
    def factory() -> _StandInModel:
        msg = "not installed"
        raise ModelError(msg)

    with pytest.raises(ModelError, match="not installed"):
        FasterWhisperTranscriber(model_factory=factory).transcribe(_audio(tmp_path))


def test_transcribe_default_factory_without_package_raises_model_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # makes ``import faster_whisper`` raise ImportError
    with pytest.raises(ModelError, match="not installed"):
        FasterWhisperTranscriber().transcribe(_audio(tmp_path))


def test_transcribe_default_factory_builds_whisper_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[tuple[str, str, str]] = []

    class _Whisper(_StandInModel):
        def __init__(self, name: str, device: str, compute_type: str) -> None:
            super().__init__(["ok"])
            made.append((name, device, compute_type))

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=_Whisper))
    assert FasterWhisperTranscriber().transcribe(_audio(tmp_path)).text == "ok"
    assert made == [("large-v3-turbo", "cuda", "float16")]


# endregion

# region FakeTranscriber


def test_fake_transcriber_returns_queued_text_and_records_path(tmp_path: Path) -> None:
    fake = FakeTranscriber()
    fake.queue("Hallo")
    assert fake.transcribe(tmp_path / "x.wav") == Transcription("Hallo", 1.0)
    assert fake.paths == [tmp_path / "x.wav"]


def test_fake_transcriber_queued_error_raised_and_empty_queue_raises(tmp_path: Path) -> None:
    fake = FakeTranscriber()
    fake.queue(ModelError("boom"))
    with pytest.raises(ModelError, match="boom"):
        fake.transcribe(tmp_path / "x.wav")
    with pytest.raises(ModelError, match="no queued reply"):
        fake.transcribe(tmp_path / "x.wav")


# endregion

# region gpu


@pytest.mark.gpu
def test_faster_whisper_gpu_transcribes_recording() -> None:
    audio = os.environ.get("FEHLERHEFT_TEST_AUDIO")
    if not audio:
        pytest.skip("set FEHLERHEFT_TEST_AUDIO to a recording of German speech to run this test")
    result = FasterWhisperTranscriber().transcribe(Path(audio))
    assert result.text
    assert result.elapsed_ms > 0


# endregion

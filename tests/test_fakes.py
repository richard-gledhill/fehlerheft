"""Tests for the scriptable fakes in ``tests/fakes.py``.

Covers: test infrastructure for the ``ChatModel``, ``Transcriber`` and ``Synthesizer`` seams (FR1, FR7.1)
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes import FakeChatModel, FakeSynthesizer, FakeTranscriber, silent_wav

from fehlerheft.models import ChatMessage, ModelError, Transcription

# region Test helpers

_MESSAGES: list[ChatMessage] = [{"role": "user", "content": "Hallo"}]

# endregion

# region FakeChatModel


def test_fake_chat_model_replays_queue_in_order() -> None:
    fake = FakeChatModel()
    fake.queue("one", "two")
    assert [fake.chat(_MESSAGES, model="m"), fake.chat(_MESSAGES, model="m")] == ["one", "two"]


def test_fake_chat_model_queued_error_raised() -> None:
    fake = FakeChatModel()
    fake.queue(ModelError("bad"))
    with pytest.raises(ModelError, match="bad"):
        fake.chat(_MESSAGES, model="m")


def test_fake_chat_model_empty_queue_raises() -> None:
    with pytest.raises(ModelError, match="no queued reply"):
        FakeChatModel().chat(_MESSAGES, model="m")


def test_fake_chat_model_records_calls_and_unloads() -> None:
    fake = FakeChatModel()
    fake.queue("one")
    fake.chat(_MESSAGES, model="m", schema={"type": "object"}, keep_alive=0)
    fake.unload("m")
    assert fake.calls[0].schema == {"type": "object"}
    assert fake.calls[0].keep_alive == 0
    assert fake.unloaded == ["m"]


# endregion

# region FakeTranscriber


def test_fake_transcriber_returns_queued_text_and_records_path(tmp_path: Path) -> None:
    fake = FakeTranscriber()
    fake.queue("Hallo")
    assert fake.transcribe(tmp_path / "x.wav") == Transcription("Hallo", 1.0)
    assert fake.paths == [tmp_path / "x.wav"]


def test_fake_transcriber_queued_error_raised(tmp_path: Path) -> None:
    fake = FakeTranscriber()
    fake.queue(ModelError("boom"))
    with pytest.raises(ModelError, match="boom"):
        fake.transcribe(tmp_path / "x.wav")


def test_fake_transcriber_records_load_and_unload() -> None:
    fake = FakeTranscriber()
    fake.load()
    fake.load()
    fake.unload()
    assert (fake.loads, fake.unloads) == (2, 1)


def test_fake_transcriber_empty_queue_raises(tmp_path: Path) -> None:
    with pytest.raises(ModelError, match="no queued reply"):
        FakeTranscriber().transcribe(tmp_path / "x.wav")


# endregion

# region FakeSynthesizer


def test_fake_synthesizer_returns_wav_and_records_call() -> None:
    fake = FakeSynthesizer()
    result = fake.synthesize("Hallo", length_scale=1.5)
    assert result.audio == silent_wav()
    assert result.audio[:4] == b"RIFF"
    assert result.audio[8:12] == b"WAVE"
    assert fake.calls == [("Hallo", 1.5)]


def test_fake_synthesizer_queued_error_raised_once() -> None:
    fake = FakeSynthesizer()
    fake.queue(ModelError("voice down"))
    with pytest.raises(ModelError, match="voice down"):
        fake.synthesize("Hallo")
    assert fake.synthesize("Hallo").elapsed_ms == 1.0


# endregion

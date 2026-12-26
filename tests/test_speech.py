"""Tests for fehlerheft.speech."""

from __future__ import annotations

import io
import wave

import pytest

from fehlerheft.models import ModelError, Synthesis
from fehlerheft.speech import plain_text, speak

GERMAN, ENGLISH = "de_DE-a", "en_GB-b"
LINE = "Rechnung heißt auf Englisch [en]the bill[/en]. Möchten Sie zahlen?"


def _wav(sample: int, *, rate: int = 22050) -> bytes:
    file = io.BytesIO()
    with wave.open(file, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(sample.to_bytes(2, "little") * 4)
    return file.getvalue()


class _TwoVoices:
    """A synthesizer whose audio tells its voices apart: samples of 1 for German, 2 for English."""

    def __init__(self, english: bytes | None = None) -> None:
        self.calls: list[tuple[str, str | None, float]] = []
        self._english = english or _wav(2)

    def synthesize(self, text: str, *, length_scale: float = 1.0, voice: str | None = None) -> Synthesis:
        self.calls.append((text, voice, length_scale))
        return Synthesis(self._english if voice == ENGLISH else _wav(1), 10.0)


def _samples(audio: bytes) -> list[int]:
    with wave.open(io.BytesIO(audio), "rb") as reader:
        frames = reader.readframes(reader.getnframes())
    return [int.from_bytes(frames[i : i + 2], "little") for i in range(0, len(frames), 2)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (LINE, "Rechnung heißt auf Englisch the bill. Möchten Sie zahlen?"),
        ("Guten Tag!", "Guten Tag!"),
        ("Das heißt [EN]bill", "Das heißt bill"),
        ("bill[/en] heißt es", "bill heißt es"),
    ],
)
def test_plain_text_removes_markers(text: str, expected: str) -> None:
    assert plain_text(text) == expected


def test_speak_english_part_uses_english_voice() -> None:
    synthesizer = _TwoVoices()

    result = speak(synthesizer, LINE, voice=GERMAN, english_voice=ENGLISH, length_scale=1.5)

    assert synthesizer.calls == [
        ("Rechnung heißt auf Englisch", GERMAN, 1.5),
        ("the bill.", ENGLISH, 1.5),
        ("Möchten Sie zahlen?", GERMAN, 1.5),
    ]
    assert _samples(result.audio) == [1] * 4 + [2] * 4 + [1] * 4
    assert result.elapsed_ms == 30.0


@pytest.mark.parametrize(
    ("text", "english_voice"),
    [
        (LINE, None),
        ("Guten Tag!", ENGLISH),
        ("Das heißt [en]bill", ENGLISH),  # an unclosed marker does not say where the English ends
        ("Guten Tag [en] [/en]!", ENGLISH),
    ],
)
def test_speak_nothing_for_english_voice_is_one_call(text: str, english_voice: str | None) -> None:
    synthesizer = _TwoVoices()

    speak(synthesizer, text, voice=GERMAN, english_voice=english_voice)

    assert synthesizer.calls == [(plain_text(text), GERMAN, 1.0)]


def test_speak_other_audio_format_falls_back_to_partner_voice() -> None:
    synthesizer = _TwoVoices(english=_wav(2, rate=16000))

    result = speak(synthesizer, LINE, voice=GERMAN, english_voice=ENGLISH)

    assert synthesizer.calls[-1] == (plain_text(LINE), GERMAN, 1.0)
    assert _samples(result.audio) == [1] * 4
    assert result.elapsed_ms == 40.0


def test_speak_unreadable_audio_raises() -> None:
    with pytest.raises(ModelError, match="cannot be read"):
        speak(_TwoVoices(english=b"RIFF0000WAVE"), LINE, voice=GERMAN, english_voice=ENGLISH)

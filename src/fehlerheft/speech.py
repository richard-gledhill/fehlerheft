"""Speak a partner line that holds some English (FR1, FR1.4).

A German voice reads English words with German sounds. The partner's prompt therefore puts English between ``[en]`` and
``[/en]``. :func:`speak` gives those parts to an English voice and joins the audio; :func:`plain_text` is the line as the
learner reads it.
"""

from __future__ import annotations

import io
import logging
import re
import wave

from fehlerheft.models import ModelError, Synthesis, Synthesizer

__all__ = ["plain_text", "speak"]

_logger = logging.getLogger(__name__)

# The punctuation after a marked part is spoken with it, so that no part starts with a full stop.
_ENGLISH = re.compile(r"\[en\](.*?)\[/en\]([.,;:!?…]*)", re.DOTALL | re.IGNORECASE)
_MARKER = re.compile(r"\[/?en\]", re.IGNORECASE)
_WORD = re.compile(r"\w")


def plain_text(text: str) -> str:
    """Return ``text`` without its English markers, matched or not.

    Examples:
        >>> plain_text("Der Löffel heißt [en]the spoon[/en].")
        'Der Löffel heißt the spoon.'
    """
    return _MARKER.sub("", text)


def speak(
    synthesizer: Synthesizer,
    text: str,
    *,
    voice: str | None = None,
    english_voice: str | None = None,
    length_scale: float = 1.0,
) -> Synthesis:
    """Speak a line, its marked English parts with ``english_voice``.

    Args:
        synthesizer: The text-to-speech model.
        text: The line, with any English between ``[en]`` and ``[/en]``.
        voice: The partner voice; ``None`` for the synthesizer's own.
        english_voice: The voice for the English parts; ``None`` to speak the whole line with ``voice``.
        length_scale: Speaking speed; larger is slower.

    Returns:
        One WAV file and the total time it took. If the two voices' audio formats differ, the whole line is spoken
        with ``voice``.

    Raises:
        ModelError: The voice failed or sent audio that cannot be read.
    """
    parts = _parts(text) if english_voice is not None else []
    if not any(english for _part, english in parts):
        return synthesizer.synthesize(plain_text(text), length_scale=length_scale, voice=voice)
    spoken = [
        synthesizer.synthesize(part, length_scale=length_scale, voice=english_voice if english else voice)
        for part, english in parts
    ]
    elapsed_ms = sum(s.elapsed_ms for s in spoken)
    joined = _join([s.audio for s in spoken])
    if joined is None:
        _logger.warning("The English voice %s has another audio format, so it was not used", english_voice)
        whole = synthesizer.synthesize(plain_text(text), length_scale=length_scale, voice=voice)
        return Synthesis(whole.audio, elapsed_ms + whole.elapsed_ms)
    return Synthesis(joined, elapsed_ms)


def _parts(text: str) -> list[tuple[str, bool]]:
    """Split a line into ``(text, is English)`` parts, leaving out those without a word."""
    parts = []
    end = 0
    for match in _ENGLISH.finditer(text):
        parts += [(text[end : match.start()], False), (match[1] + match[2], True)]
        end = match.end()
    parts.append((text[end:], False))
    return [(plain_text(part).strip(), english) for part, english in parts if _WORD.search(plain_text(part))]


def _join(files: list[bytes]) -> bytes | None:
    """Join WAV files into one, or return ``None`` if their formats differ."""
    formats = set()
    frames = []
    try:
        for file in files:
            with wave.open(io.BytesIO(file), "rb") as reader:
                formats.add((reader.getnchannels(), reader.getsampwidth(), reader.getframerate()))
                frames.append(reader.readframes(reader.getnframes()))
    except (wave.Error, EOFError) as exc:
        msg = f"The voice sent audio that cannot be read: {exc}"
        raise ModelError(msg) from exc
    if len(formats) != 1:
        return None
    channels, width, rate = formats.pop()
    joined = io.BytesIO()
    with wave.open(joined, "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(width)
        writer.setframerate(rate)
        writer.writeframes(b"".join(frames))
    return joined.getvalue()

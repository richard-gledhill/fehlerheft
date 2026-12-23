"""Scriptable stand-ins for the model seams, shared by tests."""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fehlerheft.models import ChatMessage, ModelError, Synthesis, Think, Transcription


@dataclass
class ChatCall:
    """One recorded call to :meth:`FakeChatModel.chat`."""

    messages: list[ChatMessage]
    model: str
    schema: dict[str, Any] | None
    keep_alive: str | int | None
    think: Think = False


@dataclass
class FakeChatModel:
    """A :class:`~fehlerheft.models.ChatModel` that returns queued replies and records what it was sent.

    A queued ``str`` is returned; a queued ``Exception`` is raised.
    """

    replies: list[str | Exception] = field(default_factory=list)
    calls: list[ChatCall] = field(default_factory=list)
    unloaded: list[str] = field(default_factory=list)
    loaded: list[tuple[str, str | int]] = field(default_factory=list)
    """``(model, keep_alive)`` of each :meth:`load`, in order."""
    before_reply: Callable[[], object] | None = None
    """Called once, then cleared, at the start of the next ``chat`` (to simulate something happening mid-call)."""

    def queue(self, *replies: str | Exception) -> None:
        """Append replies to return, in order, on later calls."""
        self.replies.extend(replies)

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        schema: dict[str, Any] | None = None,
        keep_alive: str | int | None = None,
        think: Think = False,
    ) -> str:
        """Record the call and return or raise the next queued reply."""
        self.calls.append(ChatCall(list(messages), model, schema, keep_alive, think))
        if self.before_reply is not None:
            hook, self.before_reply = self.before_reply, None
            hook()
        if not self.replies:
            msg = "FakeChatModel has no queued reply."
            raise ModelError(msg)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def load(self, model: str, keep_alive: str | int) -> None:
        """Record the load."""
        self.loaded.append((model, keep_alive))

    def unload(self, model: str) -> None:
        """Record the unload."""
        self.unloaded.append(model)


@dataclass
class FakeTranscriber:
    """A :class:`~fehlerheft.models.Transcriber` that returns queued texts and records the paths it was given.

    A queued ``str`` becomes the text; a queued ``Exception`` is raised.
    """

    replies: list[str | Exception] = field(default_factory=list)
    paths: list[Path] = field(default_factory=list)
    elapsed_ms: float = 1.0
    loads: int = 0
    unloads: int = 0

    def queue(self, *replies: str | Exception) -> None:
        """Append replies to return, in order, on later calls."""
        self.replies.extend(replies)

    def load(self) -> None:
        """Record a warm-up."""
        self.loads += 1

    def unload(self) -> None:
        """Record an unload."""
        self.unloads += 1

    def transcribe(self, audio_path: Path) -> Transcription:
        """Record the path and return or raise the next queued reply."""
        self.paths.append(audio_path)
        if not self.replies:
            msg = "FakeTranscriber has no queued reply."
            raise ModelError(msg)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Transcription(reply, self.elapsed_ms)


def silent_wav(frames: int = 8) -> bytes:
    """Return a minimal valid mono 16-bit 22050 Hz WAV file of silence, for tests."""
    data = b"\x00\x00" * frames
    header = b"RIFF" + (36 + len(data)).to_bytes(4, "little") + b"WAVE"
    fmt = b"fmt " + (16).to_bytes(4, "little") + struct.pack("<HHIIHH", 1, 1, 22050, 44100, 2, 16)
    return header + fmt + b"data" + len(data).to_bytes(4, "little") + data


@dataclass
class FakeSynthesizer:
    """A :class:`~fehlerheft.models.Synthesizer` that returns a minimal WAV and records ``(text, length_scale)``.

    The voice of each call is in ``voices``, in the same order.

    A queued ``Exception`` is raised by the next call, then discarded.
    """

    calls: list[tuple[str, float]] = field(default_factory=list)
    voices: list[str | None] = field(default_factory=list)
    errors: list[Exception] = field(default_factory=list)
    elapsed_ms: float = 1.0
    on_call: Callable[[str, float], None] | None = None

    def queue(self, *errors: Exception) -> None:
        """Append errors to raise, in order, on later calls."""
        self.errors.extend(errors)

    def synthesize(self, text: str, *, length_scale: float = 1.0, voice: str | None = None) -> Synthesis:
        """Record the call, run ``on_call`` if set, and return a short silent WAV, or raise the next queued error."""
        self.calls.append((text, length_scale))
        self.voices.append(voice)
        if self.on_call is not None:
            self.on_call(text, length_scale)
        if self.errors:
            raise self.errors.pop(0)
        return Synthesis(silent_wav(), self.elapsed_ms)

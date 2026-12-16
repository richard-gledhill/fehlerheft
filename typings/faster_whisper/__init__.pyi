"""Minimal stubs for the parts of faster-whisper that Fehlerheft uses."""

from collections.abc import Iterable

class Segment:
    text: str

class TranscriptionInfo:
    language: str

class WhisperModel:
    def __init__(self, model_size_or_path: str, device: str = ..., compute_type: str = ...) -> None: ...
    def transcribe(self, audio: str, language: str | None = ...) -> tuple[Iterable[Segment], TranscriptionInfo]: ...

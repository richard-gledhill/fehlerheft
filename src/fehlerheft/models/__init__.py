"""Seams to the three kinds of model Fehlerheft talks to, with their adapters."""

from __future__ import annotations

from fehlerheft.models.chat import DEFAULT_OLLAMA_URL, ChatMessage, ChatModel, ModelError, OllamaChatModel
from fehlerheft.models.stt import FasterWhisperTranscriber, Transcriber, Transcription

__all__ = [
    "DEFAULT_OLLAMA_URL",
    "ChatMessage",
    "ChatModel",
    "FasterWhisperTranscriber",
    "ModelError",
    "OllamaChatModel",
    "Transcriber",
    "Transcription",
]

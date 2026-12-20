"""Seams to the three kinds of model Fehlerheft talks to, with their adapters."""

from __future__ import annotations

from fehlerheft.models.chat import DEFAULT_OLLAMA_URL, ChatMessage, ChatModel, ModelError, OllamaChatModel, Think
from fehlerheft.models.stt import FasterWhisperTranscriber, Transcriber, Transcription
from fehlerheft.models.tts import HttpSynthesizer, Synthesis, Synthesizer

__all__ = [
    "DEFAULT_OLLAMA_URL",
    "ChatMessage",
    "ChatModel",
    "FasterWhisperTranscriber",
    "HttpSynthesizer",
    "ModelError",
    "OllamaChatModel",
    "Synthesis",
    "Synthesizer",
    "Think",
    "Transcriber",
    "Transcription",
]

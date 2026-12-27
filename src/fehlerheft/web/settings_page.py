"""The Settings screen: the settings in use, where each comes from, and whether the models are ready (FR7, FR7.1, FR9).

``GET /settings`` draws the page from what the app already knows, so a stopped Ollama never delays it. HTMX then loads
``GET /settings/status``, which asks Ollama; without JavaScript a link loads the page with the status in it. Nothing is
changed here: settings are edited in ``config.toml`` and read when the app starts (RFC-007).
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse

from fehlerheft import doctor, services
from fehlerheft.config import Origin, Settings
from fehlerheft.web.common import render, settings_of, store_of
from fehlerheft.web.sessions import session_voice

__all__ = ["NOT_SHOWN", "router"]

# region Constants and types

router = APIRouter()

NOT_SHOWN = frozenset({"host", "config_dir"})
"""Settings left out on purpose: the host cannot be changed, and the config folder is shown as the file's path."""

_LANGUAGE_MODELS = "Language models"
_VOICE = "Voice"
_FILES = "Files"
_CARDS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        _LANGUAGE_MODELS,
        (
            ("live_model", "Conversation"),
            ("review_model", "Review"),
            ("think", "Thinking"),
            ("live_keep_alive", "Stays loaded after a turn"),
            ("ollama_url", "Ollama address"),
        ),
    ),
    (
        "Speech to text",
        (
            ("whisper_model", "Whisper model"),
            ("whisper_device", "Runs on"),
            ("whisper_compute_type", "Compute type"),
            ("max_recording_seconds", "Longest recording"),
        ),
    ),
    (
        _VOICE,
        (
            ("tts_voice", "Default voice"),
            ("english_voice", "Voice for English words"),
            ("tts_url", "Piper address"),
            ("tts_command", "Piper start command"),
            ("tts_start_timeout_s", "Wait for Piper to start"),
        ),
    ),
    (
        "Learning",
        (
            ("language", "Language"),
            ("focus_count", "Focus patterns per session"),
            ("mastery_threshold", "Correct uses to master a pattern"),
            ("recency_half_life_days", "Half-life of a mistake's weight"),
            ("review_threshold", "Confidence a mistake needs to be shown"),
        ),
    ),
    (
        _FILES,
        (
            ("database_path", "Database"),
            ("data_dir", "Data folder"),
            ("cache_dir", "Temporary files"),
            ("voice_dir", "Voices"),
            ("port", "Web port"),
        ),
    ),
)
_UNITS = {
    "max_recording_seconds": "seconds",
    "tts_start_timeout_s": "seconds",
    "recency_half_life_days": "days",
}
_BYTES_PER_GB = 1e9


@dataclass(frozen=True)
class _Row:
    """One line of a card."""

    label: str
    value: str
    key: str | None = None
    """The setting's name in ``config.toml``; ``None`` for a line that is not a setting."""
    origin: Origin | None = None
    note: str = ""
    command: str = ""
    """What to run, if something is missing."""


@dataclass(frozen=True)
class _ModelStatus:
    """Whether a language model can be used."""

    name: str
    ready: bool
    detail: str
    command: str = ""


# endregion

# region Public API


@router.get("/settings", response_class=HTMLResponse, name="show_settings")
def show_settings(request: Request, status: bool = False) -> Response:
    """Show the settings in use; ``status`` also asks Ollama, for a browser without JavaScript."""
    settings = settings_of(request)
    cards = [(title, [_row(settings, key, label) for key, label in fields]) for title, fields in _CARDS]
    extra = {_VOICE: _voice_rows(request), _FILES: _file_rows(settings)}
    context = {
        "cards": [(title, extra.get(title, []) + rows) for title, rows in cards],
        "models_card": _LANGUAGE_MODELS,
        "profile": store_of(request).get_profile(),
        "config_file": settings.config_file,
        "config_exists": settings.config_file.is_file(),
        "config_changed": settings.config_file_changed(),
        **(_status(request) if status else {}),
    }
    return render(request, "settings.html", context)


@router.get("/settings/status", response_class=HTMLResponse, name="settings_status")
def settings_status(request: Request) -> Response:
    """Return whether Ollama answers and has the language models, for the page to swap in."""
    return render(request, "_settings_status.html", _status(request))


# endregion

# region Helpers


def _row(settings: Settings, key: str, label: str) -> _Row:
    row = _Row(label, _value(key, getattr(settings, key)), key, settings.origin(key))
    if key == "review_model" and settings.review_model == settings.live_model:
        return replace(row, note="The same model as the conversation.")
    if key in ("tts_voice", "english_voice"):
        voice_dir = _voice_dir(settings)
        if services.voice_installed(voice_dir, row.value):
            return replace(row, note="Installed.")
        return replace(row, note="Not installed.", command=services.voice_download_command(row.value, voice_dir))
    return row


def _value(key: str, value: object) -> str:
    """A setting's value in words."""
    if key == "live_keep_alive" and isinstance(value, int):
        return "always" if value < 0 else f"{value} seconds"
    if isinstance(value, bool):
        return "on" if value else "off"
    if value is None:  # only tts_command: the paths are filled in
        return "the built-in one"
    if isinstance(value, list):
        return subprocess.list2cmdline(value)
    if isinstance(value, float):
        value = f"{value:g}"
    return f"{value} {_UNITS[key]}" if key in _UNITS else str(value)


def _voice_rows(request: Request) -> list[_Row]:
    on = request.app.state.synthesizer is not None
    return [
        _Row("Spoken replies", "on" if on else "off", note="" if on else "Replies are shown as text only."),
        _Row("Partner voice", session_voice(request) or settings_of(request).tts_voice, note="Chosen on Home."),
    ]


def _file_rows(settings: Settings) -> list[_Row]:
    return [
        _Row("Settings file", str(settings.config_file), note="" if settings.config_file.is_file() else "Not created."),
        _Row("Language files of your own", str(settings.language_override_dir)),
        _Row("Recordings you keep", str(settings.audio_keep_dir)),
    ]


def _voice_dir(settings: Settings) -> Path:
    return settings.voice_dir or settings.data_dir / "voices"


def _status(request: Request) -> dict[str, object]:
    """Ask Ollama about the language models: the template context of the status."""
    settings = settings_of(request)
    names = list(dict.fromkeys([settings.live_model, settings.review_model]))
    loaded: list[services.LoadedModel] = []
    with request.app.state.status_client() as client:
        server, *checks = doctor.check_ollama(client, settings.ollama_url, names)
        if checks:
            try:
                loaded = services.loaded_models(client, settings.ollama_url)
            except services.ServiceError:  # the models are there; only what is loaded is unknown
                loaded = []
    models = [_model_status(name, check, loaded) for name, check in zip(names, checks, strict=False)]
    now = request.app.state.clock().astimezone(request.app.state.timezone)
    return {"models": models, "problem": "" if checks else server.detail, "checked_at": f"{now:%H:%M:%S}"}


def _model_status(name: str, check: doctor.CheckResult, loaded: list[services.LoadedModel]) -> _ModelStatus:
    if check.status is not doctor.Status.OK:
        return _ModelStatus(name, False, "Not downloaded.", check.fix)
    full_name = name if ":" in name else f"{name}:latest"  # as Ollama lists it
    in_use = next((m for m in loaded if m.name in (name, full_name)), None)
    if in_use is None:
        return _ModelStatus(name, True, "Ready, not loaded now.")
    return _ModelStatus(name, True, f"Loaded now, {in_use.size_vram / _BYTES_PER_GB:.1f} GB in GPU memory.")


# endregion

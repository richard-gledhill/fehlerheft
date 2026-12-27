"""Settings: defaults, the ``config.toml`` file and ``FEHLERHEFT_*`` environment variables (FR7, FR7.1, NFR1).

Precedence, highest first: environment variables, the file, the defaults. A missing file means defaults. The Phase 0
commands take their option defaults from here; an explicit option still wins.
"""

from __future__ import annotations

import os
import re
import tomllib
from importlib import resources
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import platformdirs
from pydantic import Field, PrivateAttr, ValidationError, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from fehlerheft.models import DEFAULT_OLLAMA_URL, Think
from fehlerheft.models.stt import DEFAULT_COMPUTE_TYPE, DEFAULT_WHISPER_MODEL

__all__ = [
    "CONFIG_FILE",
    "DEFAULT_TTS_URL",
    "ConfigError",
    "Origin",
    "Settings",
    "check_local_url",
    "init_config",
    "load_settings",
]

# region Constants and types

APP_NAME = "fehlerheft"
CONFIG_FILE = "config.toml"
DATABASE_FILE = "fehlerheft.db"
LOCAL_HOST: Literal["127.0.0.1"] = "127.0.0.1"
DEFAULT_TTS_URL = "http://127.0.0.1:5000"
DEFAULT_TTS_VOICE = "de_DE-thorsten-high"
# Public domain (LibriVox) and trained from scratch: MODEL_CARD of rhasspy/piper-voices en/en_GB/cori/high, 2026-12-27.
DEFAULT_ENGLISH_VOICE = "en_GB-cori-high"
Origin = Literal["default", "config.toml", "environment"]
"""Where a setting's value comes from."""
_ENV_PREFIX = "FEHLERHEFT_"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost")
_LANGUAGE_FILES = ("categories.toml", "scenarios.toml", "voices.toml", "cues.toml")
_LANGUAGE_PATTERN = re.compile(r"[a-z]{2,3}")
_BARE_INTEGER = re.compile(r"-?\d+")
_DURATION_PATTERN = re.compile(r"\d+[smh]")

_TEMPLATE = """\
# Fehlerheft settings. Every line is optional: a missing setting uses the default shown.
# An environment variable FEHLERHEFT_<SETTING> (for example FEHLERHEFT_LIVE_MODEL) overrides this file.

# Ollama server.
# ollama_url = "{ollama_url}"

# Model for the conversation partner and for the review; thinking is off, a level is "low", "medium" or "high".
# live_model = "{live_model}"
# review_model = "{review_model}"
# think = false

# How long Ollama keeps the live model loaded after a turn, so a long pause does not unload it: a duration with a
# unit ("30m", "1h", "90s"), or -1 (a number, not a string) for always.
# live_keep_alive = "30m"

# Minimum confidence (0 to 1) for a proposed mistake to be shown.
# review_threshold = 0.7

# Focus patterns per session, correct uses to master a pattern, and the half-life of a mistake's weight in days.
# focus_count = 3
# mastery_threshold = 3
# recency_half_life_days = 14

# The local server. The host is always 127.0.0.1: the app never listens on the network.
# port = 8765

# Longest push-to-talk recording in seconds (5 to 300); the browser stops it by itself.
# max_recording_seconds = 60

# Speech-to-text (faster-whisper): the model, "cuda" or "cpu", and the CTranslate2 compute type.
# whisper_model = "large-v3-turbo"
# whisper_device = "cuda"
# whisper_compute_type = "float16"

# Text-to-speech: the Piper server (its host must be 127.0.0.1 or localhost), the default voice (Home offers the other
# installed voices of voices.toml), the folder holding the voice
# files (default: voices in the user data folder), an optional command that starts the server, and the seconds to wait.
# tts_url = "{tts_url}"
# tts_voice = "{tts_voice}"
# The voice for English words the partner says; without its files the partner voice says them.
# english_voice = "{english_voice}"
# voice_dir = "C:/Users/you/AppData/Local/fehlerheft/voices"
# tts_command = ["C:/path/to/python.exe", "-m", "piper_tts.http_server", "-m", "de_DE-thorsten-high"]
# tts_start_timeout_s = 30

# Where the learner's data is kept (default: the user data folder).
# database_path = "C:/Users/you/AppData/Local/fehlerheft/fehlerheft.db"

# Target language, a folder name under languages/.
# language = "de"
"""


class Settings(BaseSettings):
    """The effective settings.

    Attributes:
        ollama_url: Ollama base URL; the host must be ``127.0.0.1`` or ``localhost`` (NFR1).
        live_model: Model that plays the conversation partner.
        review_model: Model that reviews a finished session.
        think: Thinking mode for both models (ADR-005: off).
        live_keep_alive: How long Ollama keeps the live model loaded after a call, so a long pause does
            not unload it: a duration with a unit (``"30m"``) or ``-1`` for always. A bare number is seconds and is
            sent to Ollama as a number, because Ollama rejects a number inside a string.
        review_threshold: Minimum confidence for a proposed mistake.
        focus_count: Focus patterns given to each session.
        mastery_threshold: Correct uses since the last mistake that master a pattern.
        recency_half_life_days: Half-life of a mistake's weight when ranking focus patterns.
        host: Always ``127.0.0.1`` (NFR1).
        port: Port of the local web server.
        database_path: The SQLite file; defaults to the user data folder.
        language: Target language code.
        config_dir: Folder holding ``config.toml`` and the language overrides.
        data_dir: Folder for learner data.
        cache_dir: Folder for files that can be deleted, such as session audio before the review starts.
        max_recording_seconds: Longest push-to-talk recording, 5 to 300 seconds; the browser stops it by itself.
        whisper_model: faster-whisper model name or path for speech-to-text.
        whisper_device: ``cuda`` or ``cpu``; use ``cpu`` where there is no NVIDIA GPU.
        whisper_compute_type: CTranslate2 compute type, such as ``float16``.
        tts_url: Base URL of the Piper server; the host must be ``127.0.0.1`` or ``localhost`` (NFR1).
        tts_voice: Piper voice name.
        english_voice: Piper voice for the English in a partner line; the partner voice speaks it when not installed.
        voice_dir: Folder holding the voice files; defaults to ``voices`` in the data folder.
        tts_command: Command that starts the Piper server, replacing the default; ``None`` for the default.
        tts_start_timeout_s: Seconds to wait for a started Piper server to answer.
    """

    model_config = SettingsConfigDict(env_prefix=_ENV_PREFIX, extra="forbid")

    _origins: dict[str, Origin] = PrivateAttr(default_factory=dict)
    _file_stamp: int | None = PrivateAttr(default=None)

    ollama_url: str = DEFAULT_OLLAMA_URL
    live_model: str = "gemma4:12b"
    review_model: str = "gemma4:12b"
    think: Think = False
    live_keep_alive: str | int = "30m"
    review_threshold: float = Field(default=0.7, ge=0, le=1)
    focus_count: int = Field(default=3, ge=0)
    mastery_threshold: int = Field(default=3, ge=1)
    recency_half_life_days: float = Field(default=14, gt=0)
    host: Literal["127.0.0.1"] = LOCAL_HOST
    port: int = Field(default=8765, ge=1, le=65535)
    database_path: Path | None = None
    language: str = "de"
    config_dir: Path = Path(platformdirs.user_config_dir(APP_NAME, appauthor=False))
    data_dir: Path = Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))
    cache_dir: Path = Path(platformdirs.user_cache_dir(APP_NAME, appauthor=False))
    max_recording_seconds: int = Field(default=60, ge=5, le=300)
    whisper_model: str = DEFAULT_WHISPER_MODEL
    whisper_device: Literal["cuda", "cpu"] = "cuda"
    whisper_compute_type: str = DEFAULT_COMPUTE_TYPE
    tts_url: str = DEFAULT_TTS_URL
    tts_voice: str = DEFAULT_TTS_VOICE
    english_voice: str = DEFAULT_ENGLISH_VOICE
    voice_dir: Path | None = None
    tts_command: list[str] | None = None
    tts_start_timeout_s: float = Field(default=30, gt=0)

    @field_validator("ollama_url", "tts_url")
    @classmethod
    def _check_local_url(cls, value: str) -> str:
        return check_local_url(value)

    @field_validator("live_keep_alive", mode="before")
    @classmethod
    def _reject_bool_keep_alive(cls, value: object) -> object:
        if value is True or value is False:  # not isinstance: pydantic turns a TypeError into a crash, not an error
            msg = "must be a duration such as 30m, a number of seconds or -1, not true or false"
            raise ValueError(msg)
        return value

    @field_validator("live_keep_alive")
    @classmethod
    def _check_keep_alive(cls, value: str | int) -> str | int:
        if isinstance(value, str) and _BARE_INTEGER.fullmatch(value):
            value = int(value)  # An environment variable is always text; Ollama rejects "-1" as a string.
        if isinstance(value, int):
            if value < -1:
                msg = "must be -1 (always) or a number of seconds"
                raise ValueError(msg)
            return value
        if not _DURATION_PATTERN.fullmatch(value):
            msg = "must be a duration with a unit such as 30m, 1h or 90s, or -1"
            raise ValueError(msg)
        return value

    @field_validator("language")
    @classmethod
    def _check_language(cls, value: str) -> str:
        if not _LANGUAGE_PATTERN.fullmatch(value):
            msg = "must be a language code of two or three lowercase letters"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _default_paths(self) -> Settings:
        if self.database_path is None:
            self.database_path = self.data_dir / DATABASE_FILE
        if self.voice_dir is None:
            self.voice_dir = self.data_dir / "voices"
        return self

    @property
    def config_file(self) -> Path:
        """Path of ``config.toml`` (it may not exist)."""
        return self.config_dir / CONFIG_FILE

    def origin(self, name: str) -> Origin:
        """Where :func:`load_settings` found the value of the setting ``name``."""
        return self._origins.get(name, "default")

    def config_file_changed(self) -> bool:
        """Whether ``config.toml`` was written, created or deleted since :func:`load_settings` read it."""
        return _file_stamp(self.config_file) != self._file_stamp

    @property
    def audio_work_dir(self) -> Path:
        """Folder for session audio until the review starts (the cache folder)."""
        return self.cache_dir / "audio"

    @property
    def audio_keep_dir(self) -> Path:
        """Folder for recordings the learner keeps (the data folder)."""
        return self.data_dir / "audio"

    @property
    def language_override_dir(self) -> Path:
        """Folder whose language files replace the packaged ones."""
        return self.config_dir / "languages" / self.language

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Order the sources: init arguments, environment, then the TOML file (set by :func:`load_settings`)."""
        return (init_settings, env_settings, TomlConfigSettingsSource(settings_cls))


# endregion

# region Errors


class ConfigError(Exception):
    """The settings file or an environment variable is invalid; the message says which setting and why."""


# endregion

# region Public API


def check_local_url(value: str) -> str:
    """Check that a service URL points at this computer (NFR1).

    Args:
        value: An http or https URL, such as ``http://127.0.0.1:11434``.

    Returns:
        ``value`` unchanged.

    Raises:
        ValueError: The URL is malformed, not http or https, or its host is not ``127.0.0.1`` or ``localhost``.
    """
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError as exc:
        msg = "must be a valid URL"
        raise ValueError(msg) from exc
    if parts.scheme not in ("http", "https") or host not in _LOOPBACK_HOSTS:
        msg = "must be an http or https URL whose host is 127.0.0.1 or localhost (learner data stays on this computer)"
        raise ValueError(msg)
    return value


def load_settings(config_dir: Path | None = None) -> Settings:
    """Load the settings.

    Args:
        config_dir: Folder holding ``config.toml``; defaults to the user config folder.

    Returns:
        The effective settings.

    Raises:
        ConfigError: The file is not valid TOML or a value is invalid.
    """
    folder = config_dir if config_dir is not None else Path(platformdirs.user_config_dir(APP_NAME, appauthor=False))

    class _Loaded(Settings):
        model_config = SettingsConfigDict(toml_file=folder / CONFIG_FILE)

    stamp = _file_stamp(folder / CONFIG_FILE)  # before reading, so that a write in between counts as a change
    try:
        loaded = _Loaded(config_dir=folder)
        loaded._origins = _origins(folder / CONFIG_FILE)
        loaded._file_stamp = stamp
    except (ValidationError, ValueError) as exc:
        msg = f"Invalid settings ({folder / CONFIG_FILE} or FEHLERHEFT_* variables): {exc}"
        raise ConfigError(msg) from exc
    return loaded


def init_config(settings: Settings, *, languages: bool = False) -> list[Path]:
    """Write a commented ``config.toml``, and optionally the packaged language files, for editing.

    Existing files are never overwritten.

    Args:
        settings: Settings naming the config folder and language.
        languages: Also copy the packaged ``categories.toml``, ``scenarios.toml``, ``voices.toml`` and ``cues.toml``
            (those that exist) to the language override folder. A copy no longer follows package updates.

    Returns:
        The files written, in order; empty when everything already existed.
    """
    written: list[Path] = []
    # Field defaults, not Settings(): the template must not echo FEHLERHEFT_* variables of the current shell.
    fields = Settings.model_fields
    template = _TEMPLATE.format(
        ollama_url=fields["ollama_url"].default,
        live_model=fields["live_model"].default,
        review_model=fields["review_model"].default,
        tts_url=fields["tts_url"].default,
        tts_voice=fields["tts_voice"].default,
        english_voice=fields["english_voice"].default,
    )
    if _write_new(settings.config_file, template):
        written.append(settings.config_file)
    if languages:
        source = resources.files("fehlerheft.languages").joinpath(settings.language)
        for name in _LANGUAGE_FILES:
            packaged = source.joinpath(name)
            if packaged.is_file() and _write_new(
                settings.language_override_dir / name, packaged.read_text(encoding="utf-8")
            ):
                written.append(settings.language_override_dir / name)
    return written


# endregion

# region Helpers


def _file_stamp(path: Path) -> int | None:
    """When the file was last written, or ``None`` without one."""
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _origins(path: Path) -> dict[str, Origin]:
    """The settings that the file or an environment variable sets; the variable wins, as in :class:`Settings`."""
    in_file = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    variables = {name.upper() for name in os.environ}
    origins: dict[str, Origin] = {}
    for name in Settings.model_fields:
        if f"{_ENV_PREFIX}{name.upper()}" in variables:
            origins[name] = "environment"
        elif name in in_file:
            origins[name] = "config.toml"
    return origins


def _write_new(path: Path, text: str) -> bool:
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return True


# endregion

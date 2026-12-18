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

from fehlerheft.models import FasterWhisperTranscriber, ModelError, stt
from fehlerheft.models.stt import register_cublas_dll_dir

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

# region Public API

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


@pytest.mark.gpu
def test_faster_whisper_gpu_transcribes_recording() -> None:
    audio = os.environ.get("FEHLERHEFT_TEST_AUDIO")
    if not audio:
        pytest.skip("set FEHLERHEFT_TEST_AUDIO to a recording of German speech to run this test")
    result = FasterWhisperTranscriber().transcribe(Path(audio))
    assert result.text
    assert result.elapsed_ms > 0


# endregion

# region register_cublas_dll_dir


def test_register_cublas_dll_dir_windows_registers_found_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handles: dict[Path, object] = {}
    monkeypatch.setattr(stt, "_dll_dir_handles", handles)
    added: list[Path] = []

    def add_dir(folder: Path) -> object:
        added.append(folder)
        return "handle"

    assert register_cublas_dll_dir(system="win32", locate=lambda: tmp_path, add_dir=add_dir) == tmp_path
    assert added == [tmp_path]
    assert handles == {tmp_path: "handle"}


def test_register_cublas_dll_dir_second_call_does_not_register_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stt, "_dll_dir_handles", {})
    added: list[Path] = []

    def add_dir(folder: Path) -> object:
        added.append(folder)
        return object()

    register_cublas_dll_dir(system="win32", locate=lambda: tmp_path, add_dir=add_dir)
    assert register_cublas_dll_dir(system="win32", locate=lambda: tmp_path, add_dir=add_dir) == tmp_path
    assert added == [tmp_path]


def test_register_cublas_dll_dir_wheel_not_installed_returns_none() -> None:
    def never(folder: Path) -> None:
        raise AssertionError(folder)

    assert register_cublas_dll_dir(system="win32", locate=lambda: None, add_dir=never) is None


def test_register_cublas_dll_dir_non_windows_is_noop() -> None:
    def never() -> Path:
        msg = "locate must not run off Windows"
        raise AssertionError(msg)

    assert register_cublas_dll_dir(system="linux", locate=never) is None


# endregion

# endregion

# region Helpers

# region _locate_cublas_dir


def test_locate_cublas_dir_finds_bin_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "bin").mkdir()
    package = SimpleNamespace(__path__=[str(tmp_path / "missing"), str(tmp_path)])
    monkeypatch.setitem(sys.modules, "nvidia", SimpleNamespace(cublas=package))
    monkeypatch.setitem(sys.modules, "nvidia.cublas", package)
    assert stt._locate_cublas_dir() == tmp_path / "bin"


def test_locate_cublas_dir_without_bin_folder_returns_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = SimpleNamespace(__path__=[str(tmp_path)])
    monkeypatch.setitem(sys.modules, "nvidia", SimpleNamespace(cublas=package))
    monkeypatch.setitem(sys.modules, "nvidia.cublas", package)
    assert stt._locate_cublas_dir() is None


def test_locate_cublas_dir_wheel_not_installed_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "nvidia.cublas", None)  # makes the import raise ImportError
    assert stt._locate_cublas_dir() is None


# endregion

# region _add_dll_directory


def test_add_dll_directory_windows_delegates_to_os(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "add_dll_directory", lambda p: seen.append(p) or "handle", raising=False)
    assert stt._add_dll_directory(tmp_path) == "handle"
    assert seen == [str(tmp_path)]


def test_add_dll_directory_elsewhere_raises_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="only on Windows"):
        stt._add_dll_directory(tmp_path)


# endregion

# region _load_whisper


def test_transcribe_default_factory_registers_dll_dir_before_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []

    class _Whisper(_StandInModel):
        def __init__(self, name: str, device: str, compute_type: str) -> None:
            super().__init__(["ok"])
            events.append("load")

    monkeypatch.setattr("fehlerheft.models.stt.register_cublas_dll_dir", lambda: events.append("register"))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=_Whisper))
    FasterWhisperTranscriber().transcribe(_audio(tmp_path))
    assert events == ["register", "load"]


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

# endregion

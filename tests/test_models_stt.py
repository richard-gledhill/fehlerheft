"""Tests for the Transcriber seam and the faster-whisper adapter.

Covers: FR1, FR7, NFR2, NFR4, NFR7 (``load``, ``unload``, the lock and the settings: FR1, FR7, NFR4)
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fehlerheft.config import Settings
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


class _OverlapModel:
    """Records whether two transcriptions ever ran at the same time."""

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0
        self._guard = threading.Lock()

    def transcribe(self, audio: str, language: str | None = None) -> tuple[Iterable[Any], Any]:
        with self._guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(0.05)
        with self._guard:
            self.active -= 1
        return iter([SimpleNamespace(text="a")]), SimpleNamespace(language=language)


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


def test_faster_whisper_load_lazy_and_idempotent(tmp_path: Path) -> None:
    built: list[int] = []

    def factory() -> _StandInModel:
        built.append(1)
        return _StandInModel(["a"])

    transcriber = FasterWhisperTranscriber(model_factory=factory)
    assert built == []  # constructing loads nothing
    transcriber.load()
    transcriber.load()
    transcriber.transcribe(_audio(tmp_path))
    assert built == [1]


def test_faster_whisper_load_failure_raises_model_error() -> None:
    def factory() -> _StandInModel:
        msg = "not installed"
        raise ModelError(msg)

    with pytest.raises(ModelError, match="not installed"):
        FasterWhisperTranscriber(model_factory=factory).load()


def test_faster_whisper_unload_then_transcribe_reloads(tmp_path: Path) -> None:
    built: list[int] = []

    def factory() -> _StandInModel:
        built.append(1)
        return _StandInModel(["a"])

    transcriber = FasterWhisperTranscriber(model_factory=factory)
    transcriber.load()
    transcriber.unload()
    assert transcriber.transcribe(_audio(tmp_path)).text == "a"
    assert built == [1, 1]


def test_faster_whisper_concurrent_transcribe_serialised(tmp_path: Path) -> None:
    model = _OverlapModel()
    transcriber = FasterWhisperTranscriber(model_factory=lambda: model)
    audio = _audio(tmp_path)
    threads = [threading.Thread(target=transcriber.transcribe, args=(audio,)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert model.max_active == 1


def test_faster_whisper_from_settings_passes_model_device_compute_type(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str, str]] = []

    def fake_load(model_name: str, device: str, compute_type: str) -> _StandInModel:
        seen.append((model_name, device, compute_type))
        return _StandInModel([])

    monkeypatch.setattr(stt, "_load_whisper", fake_load)
    settings = Settings(whisper_model="small", whisper_device="cpu", whisper_compute_type="int8")
    FasterWhisperTranscriber.from_settings(settings).load()
    assert seen == [("small", "cpu", "int8")]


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


def _encode_tone(path: Path, codec: str, container: str) -> None:
    """Write one second of a 440 Hz tone with PyAV, the way a browser would wrap Opus or AAC."""
    import av
    import numpy as np

    rate = 48000
    tone = (0.3 * np.sin(2 * np.pi * 440 * np.arange(rate) / rate)).astype(np.float32)
    with av.open(str(path), "w", format=container) as out:
        stream = out.add_stream(codec, rate=rate)
        stream.layout = "mono"
        frame_size = 960
        for pos in range(0, rate, frame_size):
            chunk = tone[pos : pos + frame_size].reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(chunk, format="flt", layout="mono")
            frame.sample_rate = rate
            frame.pts = pos
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)


@pytest.mark.gpu
@pytest.mark.parametrize(
    ("suffix", "codec", "container"),
    [(".webm", "libopus", "webm"), (".ogg", "libopus", "ogg"), (".mp4", "aac", "mp4")],
)
def test_faster_whisper_decodes_browser_formats(tmp_path: Path, suffix: str, codec: str, container: str) -> None:
    # Shows the decoder reads these containers; it is not evidence for real MediaRecorder output (plan Decisions).
    path = tmp_path / f"tone{suffix}"
    _encode_tone(path, codec, container)
    result = FasterWhisperTranscriber.from_settings(Settings()).transcribe(path)
    assert result.elapsed_ms > 0  # a pure tone may transcribe to empty text; the point is that decoding succeeds


# endregion

# region register_cublas_dll_dir


def _cublas_folder(tmp_path: Path, *, skip: str | None = None) -> Path:
    for name in stt._CUBLAS_DLLS:
        if name != skip:
            (tmp_path / name).write_bytes(b"")
    return tmp_path


class _Handle:
    """Stands in for the handle ``os.add_dll_directory`` returns."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _fresh_registry(monkeypatch: pytest.MonkeyPatch) -> dict[Path, object]:
    handles: dict[Path, object] = {}
    monkeypatch.setattr(stt, "_dll_dir_handles", handles)
    monkeypatch.setattr(stt, "_preloaded_dlls", {})
    return handles


def test_register_cublas_dll_dir_windows_registers_found_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handles = _fresh_registry(monkeypatch)
    folder = _cublas_folder(tmp_path)
    added: list[Path] = []

    def add_dir(path: Path) -> object:
        added.append(path)
        return "handle"

    assert register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=add_dir, preload=str) == folder
    assert added == [folder]
    assert handles == {folder: "handle"}


def test_register_cublas_dll_dir_preloads_lt_first_by_full_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_registry(monkeypatch)
    folder = _cublas_folder(tmp_path)
    loaded: list[Path] = []

    def preload(path: Path) -> object:
        loaded.append(path)
        return path

    register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=lambda p: p, preload=preload)
    assert loaded == [folder / "cublasLt64_12.dll", folder / "cublas64_12.dll"]


def test_register_cublas_dll_dir_second_call_does_not_register_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_registry(monkeypatch)
    folder = _cublas_folder(tmp_path)
    calls: list[object] = []

    def add_dir(path: Path) -> object:
        calls.append(path)
        return object()

    def preload(path: Path) -> object:
        calls.append(path)
        return object()

    register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=add_dir, preload=preload)
    assert register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=add_dir, preload=preload) == folder
    assert len(calls) == 3  # the folder once, then two DLLs once


def test_register_cublas_dll_dir_missing_dll_raises_readable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handles = _fresh_registry(monkeypatch)
    folder = _cublas_folder(tmp_path, skip="cublas64_12.dll")
    handle = _Handle()
    with pytest.raises(ModelError, match=r"cublas64_12\.dll is missing.*uv sync"):
        register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=lambda p: handle, preload=str)
    assert handles == {}
    assert handle.closed


def test_register_cublas_dll_dir_load_failure_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handles = _fresh_registry(monkeypatch)
    folder = _cublas_folder(tmp_path)
    handle = _Handle()

    def broken(path: Path) -> object:
        msg = "bad image"
        raise OSError(msg)

    with pytest.raises(ModelError, match="bad image"):
        register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=lambda p: handle, preload=broken)
    assert handles == {}
    assert stt._preloaded_dlls == {}
    assert handle.closed


def test_register_cublas_dll_dir_handle_without_close_still_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handles = _fresh_registry(monkeypatch)
    folder = _cublas_folder(tmp_path, skip="cublas64_12.dll")
    with pytest.raises(ModelError, match="is missing"):
        register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=lambda p: "plain", preload=str)
    assert handles == {}


def test_register_cublas_dll_dir_second_dll_failure_retries_only_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handles = _fresh_registry(monkeypatch)
    folder = _cublas_folder(tmp_path)
    handle = _Handle()
    attempts: list[str] = []
    failures_left = [1]

    def flaky(path: Path) -> object:
        attempts.append(path.name)
        if path.name == "cublas64_12.dll" and failures_left[0]:
            failures_left[0] -= 1
            msg = "bad image"
            raise OSError(msg)
        return path.name

    with pytest.raises(ModelError, match="bad image"):
        register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=lambda p: handle, preload=flaky)
    assert stt._preloaded_dlls == {folder / "cublasLt64_12.dll": "cublasLt64_12.dll"}
    assert handles == {}
    assert handle.closed
    attempts.clear()
    assert register_cublas_dll_dir(system="win32", locate=lambda: folder, add_dir=lambda p: _Handle(), preload=flaky)
    assert attempts == ["cublas64_12.dll"]
    assert set(stt._preloaded_dlls) == {folder / name for name in stt._CUBLAS_DLLS}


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

# region _preload_dll


def test_preload_dll_elsewhere_raises_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="only on Windows"):
        stt._preload_dll(tmp_path / "x.dll")


def test_preload_dll_windows_missing_file_raises_os_error(tmp_path: Path) -> None:
    if sys.platform != "win32":
        pytest.skip("loads a DLL through ctypes.WinDLL")
    # A missing path, not a corrupt file: Windows shows a modal "Bad Image" dialog for the latter and hangs the run.
    with pytest.raises(OSError):
        stt._preload_dll(tmp_path / "missing.dll")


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

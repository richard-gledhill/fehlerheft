"""The ``Transcriber`` seam and its faster-whisper adapter.

Serves FR1 (speech in, text out), FR7 (local defaults), NFR2 (nothing leaves the machine once the model is cached)
and NFR4 (the model is loaded lazily and freed by :meth:`FasterWhisperTranscriber.unload`). ``faster_whisper`` is
imported inside the function that needs it, so the CLI starts fast and Python versions without CTranslate2 wheels
still import this module.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from fehlerheft.models.chat import ModelError

if TYPE_CHECKING:
    from fehlerheft.config import Settings

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_WHISPER_MODEL = "large-v3-turbo"
DEFAULT_DEVICE = "cuda"
DEFAULT_COMPUTE_TYPE = "float16"
DEFAULT_LANGUAGE = "de"
_MS_PER_S = 1000.0
_CUBLAS_DLLS = ("cublasLt64_12.dll", "cublas64_12.dll")  # cublas depends on cublasLt, so Lt loads first
_dll_dir_handles: dict[Path, object] = {}
_preloaded_dlls: dict[Path, object] = {}


@dataclass(frozen=True)
class Transcription:
    """The result of transcribing one audio file."""

    text: str
    elapsed_ms: float


class Transcriber(Protocol):
    """A speech-to-text model that turns an audio file into text."""

    def load(self) -> None:
        """Load the model now (warm-up), so the first turn does not pay for it. Does nothing if already loaded.

        Raises:
            ModelError: The model could not be loaded.
        """
        ...

    def unload(self) -> None:
        """Drop the model so its GPU memory can be freed (NFR4). A later :meth:`transcribe` loads it again."""
        ...

    def transcribe(self, audio_path: Path) -> Transcription:
        """Transcribe an audio file.

        Args:
            audio_path: File in any format faster-whisper's decoder reads (``.wav``, ``.m4a``, ``.mp3``, ``.ogg``,
                ``.webm``).

        Returns:
            The recognised text and the time it took in milliseconds.
        """
        ...


class _Segment(Protocol):
    text: str


class _WhisperModel(Protocol):
    def transcribe(self, audio: str, language: str | None = ...) -> tuple[Iterable[_Segment], Any]: ...


ModelFactory = Callable[[], _WhisperModel]
"""Builds the Whisper model; tests pass a stand-in."""

# endregion

# region Public API


def register_cublas_dll_dir(
    *,
    system: str | None = None,
    locate: Callable[[], Path | None] | None = None,
    add_dir: Callable[[Path], object] | None = None,
    preload: Callable[[Path], object] | None = None,
) -> Path | None:
    """Make the cuBLAS DLLs of the ``nvidia-cublas-cu12`` wheel loadable by CTranslate2 on Windows.

    CTranslate2's Windows wheel bundles cuDNN but loads ``cublas64_12.dll`` lazily, at the first encode, with a
    ``LoadLibrary`` call that ignores folders registered with ``os.add_dll_directory``. The ``nvidia-cublas-cu12``
    dependency supplies the DLLs in a folder that is not on the search path, so this also loads them into the
    process by full path (``cublasLt64_12.dll`` first); CTranslate2's by-name load then finds the loaded modules.
    Call this before CTranslate2 loads. Idempotent: a folder is registered and preloaded once, and the handles are
    kept for the life of the process.

    Args:
        system: ``sys.platform`` value; defaults to the real one. Only ``win32`` does anything.
        locate: Finds the wheel's DLL folder, or returns None if the wheel is not installed.
        add_dir: Registers a folder on the DLL search path; defaults to ``os.add_dll_directory``.
        preload: Loads one DLL by full path and returns its handle; defaults to ``ctypes.WinDLL``.

    Returns:
        The registered folder, or None off Windows or when the wheel is not installed.

    Raises:
        ModelError: A cuBLAS DLL is missing from the folder or cannot be loaded.
    """
    if (system or sys.platform) != "win32":
        return None
    folder = (locate or _locate_cublas_dir)()
    if folder is None:
        return None
    if folder in _dll_dir_handles:
        return folder
    # Keep the handle: the folder stays registered until the handle is closed, which only _forget_dll_dir does.
    _dll_dir_handles[folder] = (add_dir or _add_dll_directory)(folder)
    load = preload or _preload_dll
    for dll in _CUBLAS_DLLS:
        path = folder / dll
        if path in _preloaded_dlls:
            continue
        if not path.is_file():
            _forget_dll_dir(folder)  # not fully set up: let the next call try again
            msg = f"{dll} is missing from {folder}. Run `uv sync` to reinstall nvidia-cublas-cu12."
            raise ModelError(msg)
        try:
            _preloaded_dlls[path] = load(path)
        except OSError as exc:
            _forget_dll_dir(folder)
            msg = f"Cannot load {path}: {exc}"
            raise ModelError(msg) from exc
    return folder


class FasterWhisperTranscriber:
    """:class:`Transcriber` backed by faster-whisper, run on the local GPU."""

    def __init__(
        self,
        model_name: str = DEFAULT_WHISPER_MODEL,
        *,
        device: str = DEFAULT_DEVICE,
        compute_type: str = DEFAULT_COMPUTE_TYPE,
        language: str = DEFAULT_LANGUAGE,
        model_factory: ModelFactory | None = None,
    ) -> None:
        """Create the adapter without loading the model.

        Args:
            model_name: faster-whisper model name or path.
            device: ``cuda`` or ``cpu``.
            compute_type: CTranslate2 compute type, such as ``float16``.
            language: Language code the speech is in; skips language detection.
            model_factory: Builds the model on first use; tests inject a stand-in.
        """
        self._language = language
        self._factory = model_factory or (lambda: _load_whisper(model_name, device, compute_type))
        self._model: _WhisperModel | None = None
        # One lock for creating, using and dropping the model: requests run on worker threads, and CTranslate2
        # models are not safe to share between concurrent transcriptions.
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, settings: Settings) -> FasterWhisperTranscriber:
        """Build the adapter from ``whisper_model``, ``whisper_device`` and ``whisper_compute_type``.

        Args:
            settings: The effective settings.

        Returns:
            An adapter that has not loaded the model yet.
        """
        return cls(
            settings.whisper_model,
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
        )

    def load(self) -> None:
        """Build the model now if it is not loaded yet; calling it again does nothing.

        Raises:
            ModelError: faster-whisper is not installed or the model failed to load.
        """
        with self._lock:
            self._ensure_model()

    def transcribe(self, audio_path: Path) -> Transcription:
        """Transcribe an audio file, loading the model on first use.

        Args:
            audio_path: Audio file to read.

        Returns:
            The text (segments joined, whitespace trimmed) and the elapsed milliseconds, model load included.

        Raises:
            ModelError: The file is missing, faster-whisper is not installed, or loading or decoding failed.
        """
        if not audio_path.is_file():
            msg = f"Audio file not found: {audio_path}"
            raise ModelError(msg)
        try:
            with self._lock:  # segments are produced lazily, so the text is joined inside the lock
                start = time.perf_counter()  # after the wait for the lock, so a queued call is not billed for it
                model = self._ensure_model()
                segments, _info = model.transcribe(str(audio_path), language=self._language)
                text = "".join(segment.text for segment in segments).strip()
                elapsed_ms = (time.perf_counter() - start) * _MS_PER_S
        except ModelError:
            raise
        except Exception as exc:  # faster-whisper and CTranslate2 raise many unrelated types.
            msg = f"Transcription of {audio_path} failed: {exc}"
            raise ModelError(msg) from exc
        return Transcription(text=text, elapsed_ms=elapsed_ms)

    def unload(self) -> None:
        """Drop the model so its GPU memory can be freed (NFR4); waits for a running transcription to finish."""
        with self._lock:
            self._model = None

    def _ensure_model(self) -> _WhisperModel:
        """Return the model, building it first if needed. The caller holds the lock."""
        if self._model is None:
            self._model = self._factory()
        return self._model


# endregion

# region Helpers


def _locate_cublas_dir() -> Path | None:
    try:
        import nvidia.cublas  # namespace package from nvidia-cublas-cu12; its folders hold the DLLs
    except ImportError:
        return None
    for root in nvidia.cublas.__path__:
        candidate = Path(root) / "bin"
        if candidate.is_dir():
            return candidate
    return None


def _forget_dll_dir(folder: Path) -> None:
    """Unregister a folder: close its ``os.add_dll_directory`` handle (injected stand-ins may have no ``close``)."""
    handle = _dll_dir_handles.pop(folder)
    close = getattr(handle, "close", None)
    if callable(close):
        close()


def _add_dll_directory(folder: Path) -> object:
    if sys.platform == "win32":
        return os.add_dll_directory(str(folder))
    msg = "DLL directories exist only on Windows"
    raise OSError(msg)


def _preload_dll(path: Path) -> object:
    if sys.platform == "win32":
        import ctypes

        return ctypes.WinDLL(str(path))
    msg = "DLLs are preloaded only on Windows"
    raise OSError(msg)


def _load_whisper(model_name: str, device: str, compute_type: str) -> _WhisperModel:
    # Lazy: heavy import, and absent on Python 3.15. The DLL folder must be registered before it loads CTranslate2.
    register_cublas_dll_dir()
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        msg = "faster-whisper is not installed (it has no Python 3.15 support yet). Use Python 3.12."
        raise ModelError(msg) from exc
    return WhisperModel(model_name, device=device, compute_type=compute_type)


# endregion

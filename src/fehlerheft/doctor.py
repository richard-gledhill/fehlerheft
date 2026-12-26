"""Environment checks behind ``fehlerheft doctor``.

Each check is an independent function returning one :class:`CheckResult`; :func:`run_checks` runs them all and
:func:`format_report` renders them. Checks take their probes (HTTP client, platform name, disk usage) as parameters so
tests need no network. To add a check, write another function and append it in :func:`run_checks`.
"""

from __future__ import annotations

import enum
import logging
import os
import platform
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
import platformdirs

from fehlerheft.benchmark import recording_pairs, recordings_dir
from fehlerheft.config import DEFAULT_TTS_URL, Settings
from fehlerheft.languages import LanguageDataError, load_voices
from fehlerheft.models import DEFAULT_OLLAMA_URL
from fehlerheft.models.chat import ModelError
from fehlerheft.models.stt import DEFAULT_WHISPER_MODEL, register_cublas_dll_dir
from fehlerheft.services import (
    ServiceError,
    installed_piper_version,
    piper_too_old,
    tts_command,
    uv_tool_dir,
    voice_download_command,
    voice_installed,
)

_logger = logging.getLogger(__name__)

MIN_PYTHON = (3, 12)
MIN_FREE_GB = 10.0
_GB = 1024**3
_HTTP_TIMEOUT_S = 3.0
_WHISPER_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
# CTranslate2's Windows wheel bundles cuDNN; cuBLAS comes from the nvidia-cublas-cu12 dependency.
_CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll")
_CUDA_FIX = (
    "Run `uv sync`: the project depends on nvidia-cublas-cu12 on Windows. "
    "Alternatively install the CUDA 12 toolkit and put its bin folder on PATH."
)
_PIPER_INSTALL = 'uv tool install "piper-tts[http]"'


class Status(enum.Enum):
    """Outcome of one check."""

    OK = "ok"
    INFO = "info"  # something optional that is missing
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class CheckResult:
    """One line of the doctor report."""

    name: str
    status: Status
    detail: str
    fix: str = ""


DiskUsage = Callable[[Path], int]
"""Returns the free bytes on the volume holding the path."""


def check_python(
    version: tuple[int, int] | None = None, system: str | None = None, release: str | None = None
) -> CheckResult:
    """Check the Python version and that the platform is Windows 11 or Linux (NFR7).

    Args:
        version: ``(major, minor)``; defaults to the running interpreter.
        system: ``platform.system()`` value; defaults to the real one.
        release: ``platform.release()`` value; defaults to the real one.

    Returns:
        FAIL when Python is too old or the platform is unsupported, WARN for a Windows release other than 11.
    """
    version = version or (sys.version_info.major, sys.version_info.minor)
    system = system or platform.system()
    release = release or platform.release()
    name = "Python and platform"
    detail = f"Python {version[0]}.{version[1]} on {system} {release}"
    if version < MIN_PYTHON:
        return CheckResult(name, Status.FAIL, detail, f"Install Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer.")
    if system == "Windows":
        if release != "11":
            return CheckResult(name, Status.WARN, detail, "Windows 11 is the supported Windows release.")
        return CheckResult(name, Status.OK, detail)
    if system == "Linux":
        return CheckResult(name, Status.OK, detail)
    return CheckResult(name, Status.FAIL, detail, "Fehlerheft supports Windows 11 and Linux only.")


def check_ollama(client: httpx.Client, url: str, models: list[str]) -> list[CheckResult]:
    """Check that Ollama answers at ``url`` and that each model is pulled.

    Args:
        client: HTTP client used for ``GET /api/tags``.
        url: Base URL of the Ollama server.
        models: Model names that must be pulled, such as ``qwen3:8b``.

    Returns:
        One result for reachability, then one per model when the server answered.
    """
    name = "Ollama"
    start = f"Start Ollama (https://ollama.com) and check it listens at {url}."
    try:
        response = client.get(f"{url.rstrip('/')}/api/tags")
        response.raise_for_status()
        pulled = {str(m["name"]) for m in response.json()["models"]}
    except httpx.HTTPError as exc:
        return [CheckResult(name, Status.FAIL, f"not reachable at {url}: {exc}", start)]
    except (ValueError, KeyError, TypeError) as exc:
        return [CheckResult(name, Status.FAIL, f"unexpected reply from {url}: {exc!r}", start)]
    results = [CheckResult(name, Status.OK, f"reachable at {url}, {len(pulled)} model(s) pulled")]
    for model in models:
        # Ollama lists untagged names as ``name:latest``.
        found = model in pulled or (":" not in model and f"{model}:latest" in pulled)
        if found:
            results.append(CheckResult(f"Model {model}", Status.OK, "pulled"))
        else:
            results.append(CheckResult(f"Model {model}", Status.FAIL, "not pulled", f"ollama pull {model}"))
    return results


def check_tts(client: httpx.Client, url: str) -> CheckResult:
    """Check that the TTS server answers at ``url``. Only a warning: ``fehlerheft serve`` starts it.

    Args:
        client: HTTP client used for ``GET``.
        url: Base URL of the TTS server.

    Returns:
        OK when the server answers with any HTTP response, WARN otherwise.
    """
    name = "TTS server"
    try:
        client.get(url)
    except httpx.HTTPError as exc:
        return CheckResult(name, Status.WARN, f"not reachable at {url}: {exc}", "`fehlerheft serve` starts it.")
    return CheckResult(name, Status.OK, f"reachable at {url}")


def check_piper_tool(command: Callable[[], list[str]]) -> CheckResult:
    """Check that the Piper tool is installed, using the command ``fehlerheft serve`` would run (FR1, FR7).

    Args:
        command: Returns the TTS server command, as :func:`fehlerheft.services.tts_command` does; may raise
            :class:`~fehlerheft.services.ServiceError` when ``uv`` is missing.

    Returns:
        OK when the command's executable exists, FAIL with the install command otherwise.
    """
    name = "Piper tool"
    fix = f"Install it with: {_PIPER_INSTALL}"
    try:
        exe = command()[0]
    except ServiceError as exc:
        return CheckResult(name, Status.FAIL, str(exc), fix)
    if Path(exe).is_file() or shutil.which(exe):
        return CheckResult(name, Status.OK, exe)
    return CheckResult(name, Status.FAIL, f"not found: {exe}", fix)


def check_disk(
    path: Path | None = None, free_bytes: DiskUsage | None = None, min_gb: float = MIN_FREE_GB
) -> CheckResult:
    """Check free disk space where Fehlerheft keeps its data.

    Args:
        path: Folder to check; defaults to the user data folder. The nearest existing parent is measured.
        free_bytes: Probe returning free bytes for a path; defaults to :func:`shutil.disk_usage`.
        min_gb: Free space below which the check fails.

    Returns:
        OK or FAIL with the free space in the detail.
    """
    target = path or Path(platformdirs.user_data_dir("fehlerheft", appauthor=False))
    probe = free_bytes or (lambda p: shutil.disk_usage(p).free)
    existing = target
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    free_gb = probe(existing) / _GB
    detail = f"{free_gb:.1f} GB free for {target}"
    if free_gb < min_gb:
        return CheckResult("Disk space", Status.FAIL, detail, f"Free at least {min_gb:.0f} GB for models and audio.")
    return CheckResult("Disk space", Status.OK, detail)


def check_cuda(device_count: Callable[[], int] | None = None) -> CheckResult:
    """Check that CTranslate2 sees a CUDA device (needed for speech-to-text on the GPU).

    Args:
        device_count: Probe returning the CUDA device count; defaults to ``ctranslate2.get_cuda_device_count``.

    Returns:
        OK with the count, or FAIL when CTranslate2 is missing, errors, or sees no device.
    """
    name = "CUDA devices"
    try:
        count = device_count() if device_count else _ctranslate2_device_count()
    except ImportError as exc:
        return CheckResult(
            name,
            Status.FAIL,
            f"CTranslate2 is not installed: {exc}",
            "Use Python 3.12: CTranslate2 has no Python 3.15 wheels yet. Then run `uv sync`.",
        )
    except Exception as exc:  # CTranslate2 raises RuntimeError and others when the driver is broken.
        return CheckResult(name, Status.FAIL, f"CUDA query failed: {exc}", "Update the NVIDIA driver.")
    if count < 1:
        return CheckResult(
            name, Status.FAIL, "no CUDA device visible to CTranslate2", "Install or update the NVIDIA driver."
        )
    return CheckResult(name, Status.OK, f"{count} CUDA device(s) visible")


def check_cuda_dlls(
    load: Callable[[str], None] | None = None,
    system: str | None = None,
    register: Callable[[], object] | None = None,
) -> CheckResult:
    """Check on Windows that the CUDA runtime DLLs CTranslate2 needs can be loaded.

    Registers and preloads the ``nvidia-cublas-cu12`` wheel's DLLs first, as the transcriber does before it loads the
    model, then resolves each DLL by bare name with a plain ``LoadLibrary`` that searches no registered folders. That
    is how CTranslate2 loads cuBLAS at its first encode, so passing here means transcription can load it too. The
    bare-name probe adds value mainly when the wheel is absent: once the wheel's DLLs are preloaded, the modules
    resolve from the process.

    Args:
        load: Probe that loads a DLL by bare name and raises ``OSError`` when it cannot; defaults to a plain
            ``kernel32.LoadLibraryW``.
        system: ``platform.system()`` value; defaults to the real one.
        register: Registers the wheel's DLL folder; defaults to :func:`register_cublas_dll_dir`.

    Returns:
        OK (nothing to check) off Windows, otherwise FAIL naming the DLLs that did not load.
    """
    name = "CUDA runtime DLLs"
    if (system or platform.system()) != "Windows":
        return CheckResult(name, Status.OK, "only checked on Windows")
    try:
        (register or register_cublas_dll_dir)()
    except ModelError as exc:
        return CheckResult(name, Status.FAIL, str(exc), _CUDA_FIX)
    probe = load or _load_dll
    missing: list[str] = []
    for dll in _CUDA_DLLS:
        try:
            probe(dll)
        except OSError:
            missing.append(dll)
    if missing:
        return CheckResult(name, Status.FAIL, f"cannot load {', '.join(missing)}", _CUDA_FIX)
    return CheckResult(name, Status.OK, f"{', '.join(_CUDA_DLLS)} load")


def check_whisper_model(cache_dir: Path | None = None) -> CheckResult:
    """Check that the Whisper model is in the Hugging Face cache. Only a warning: the first run downloads it.

    Args:
        cache_dir: Hugging Face hub cache folder; defaults to ``HF_HUB_CACHE``, ``HF_HOME/hub`` or ``~/.cache``.

    Returns:
        OK when a snapshot is cached, WARN otherwise.
    """
    name = f"Whisper model {DEFAULT_WHISPER_MODEL}"
    root = cache_dir or _hf_cache_dir()
    snapshots = root / f"models--{_WHISPER_REPO.replace('/', '--')}" / "snapshots"
    if snapshots.is_dir() and any(snapshots.iterdir()):
        return CheckResult(name, Status.OK, f"cached in {root}")
    return CheckResult(
        name,
        Status.WARN,
        f"not cached in {root}",
        "The first transcription downloads about 1.5 GB; do it once while online, then NFR2 holds offline.",
    )


def check_voice_file(path: Path) -> CheckResult:
    """Check that the Piper voice file and its ``.json`` config exist (FR1, FR7).

    Args:
        path: The voice file, ``voice_dir/<tts_voice>.onnx`` unless ``--voice-file`` says otherwise.

    Returns:
        OK when both files exist, FAIL naming the missing one, with the download command, otherwise.
    """
    name = "Piper voice file"
    missing = [file for file in (path, path.with_name(f"{path.name}.json")) if not file.is_file()]
    if not missing:
        return CheckResult(name, Status.OK, str(path))
    download = voice_download_command(path.stem, path.parent)
    return CheckResult(name, Status.FAIL, f"not found: {missing[0]}", f"Download it with: {download}")


def check_offered_voices(
    settings: Settings, piper_version: Callable[[], str | None] | None = None
) -> list[CheckResult]:
    """Report the voices offered on Home: which are installed and whether Piper is new enough for them (FR7).

    Never a failure. Whether ``tts_voice`` is installed is left to :func:`check_voice_file`; it is listed here only
    when the installed Piper is too old for it, as a WARN.

    Args:
        settings: The settings, for the voice folder, the language and ``tts_voice``.
        piper_version: Returns the installed Piper version; defaults to :func:`installed_piper_version`.

    Returns:
        One result per other voice: OK when installed, INFO with the download command when not, or INFO naming the
        Piper version it needs; one WARN for a ``tts_voice`` that needs a newer Piper, or when the voices file cannot
        be read.
    """
    try:
        offered = load_voices(settings.language, settings.language_override_dir)
    except LanguageDataError as exc:
        return [CheckResult("Offered voices", Status.WARN, str(exc), "Fix or delete that voices.toml.")]
    voice_dir = default_voice_file(settings).parent
    version = (piper_version or (lambda: installed_piper_version(settings)))()
    results = []
    upgrade = "Stop Fehlerheft, run `uv tool upgrade piper-tts`, then start it again."
    for voice in offered:
        name = f"Voice {voice.name}"
        too_old = piper_too_old(version, voice.min_piper)
        needs = f"needs Piper {voice.min_piper} or newer, {version} is installed"
        if voice.name == settings.tts_voice:
            if too_old:
                results.append(CheckResult(name, Status.WARN, f"tts_voice {needs}", upgrade))
            continue
        installed = voice_installed(voice_dir, voice.name)
        status, detail = (Status.OK, "installed") if installed else (Status.INFO, "optional, not installed")
        fixes = [] if installed else [f"Download it with: {voice_download_command(voice.name, voice_dir)}"]
        if too_old:
            status = Status.INFO
            detail += f"; {needs}"
            fixes.insert(0, upgrade)
        results.append(CheckResult(name, status, detail, " ".join(fixes)))
    return results


def check_english_voice(settings: Settings) -> CheckResult:
    """Report whether the voice for English words is installed (FR1.4). Never a failure: the partner voice stands in.

    Args:
        settings: The settings, for ``english_voice`` and the voice folder.

    Returns:
        OK when installed, INFO with the download command when not.
    """
    name = f"English voice {settings.english_voice}"
    voice_dir = default_voice_file(settings).parent
    if voice_installed(voice_dir, settings.english_voice):
        return CheckResult(name, Status.OK, "installed")
    command = voice_download_command(settings.english_voice, voice_dir)
    detail = "optional, not installed: English words are spoken with the partner voice"
    return CheckResult(name, Status.INFO, detail, f"Download it with: {command}")


def check_benchmark_recordings(folder: Path) -> CheckResult:
    """Say whether there are private recordings for ``fehlerheft benchmark`` (FR7.4). Information only, always OK.

    Args:
        folder: Where the recordings go.

    Returns:
        OK with the number of usable recordings, or with where they would go.
    """
    name = "Benchmark recordings"
    count = recording_pairs(folder)
    if count:
        return CheckResult(name, Status.OK, f"{count} private recording(s) in {folder}")
    return CheckResult(name, Status.OK, f"none (optional); put NN.<audio> and NN.txt pairs in {folder}")


def run_checks(
    client: httpx.Client,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    tts_url: str = DEFAULT_TTS_URL,
    models: list[str] | None = None,
    voice_file: Path | None = None,
    piper_command: Callable[[], list[str]] | None = None,
    offered_voices_of: Settings | None = None,
    recordings: Path | None = None,
) -> list[CheckResult]:
    """Run every check in report order.

    Args:
        client: HTTP client for the network checks.
        ollama_url: Base URL of the Ollama server.
        tts_url: Base URL of the TTS server.
        models: Ollama models that must be pulled.
        voice_file: Piper voice file to look for; defaults to ``voice_dir/<tts_voice>.onnx`` from the settings.
        piper_command: Returns the TTS server command; defaults to the one ``serve`` runs for the default settings.
        offered_voices_of: Settings whose other offered voices and English voice are reported; ``None`` reports none.
        recordings: Private benchmark recordings folder; defaults to the one of the default settings.

    Returns:
        All results; append new checks here.
    """
    results = [check_python()]
    results.extend(check_ollama(client, ollama_url, models or []))
    results.append(check_piper_tool(piper_command or (lambda: tts_command(Settings(), uv_tool_dir()))))
    results.append(check_tts(client, tts_url))
    results.append(check_disk())
    results.append(check_cuda())
    results.append(check_cuda_dlls())
    results.append(check_whisper_model())
    results.append(check_benchmark_recordings(recordings or recordings_dir(Settings())))
    results.append(check_voice_file(voice_file or default_voice_file(Settings())))
    if offered_voices_of is not None:
        results.extend(check_offered_voices(offered_voices_of))
        results.append(check_english_voice(offered_voices_of))
    for r in results:
        _logger.debug("check %s: %s (%s)", r.name, r.status.value, r.detail)
    return results


def format_report(results: list[CheckResult]) -> str:
    """Render results as one line per check, with the fix on the next line when there is one.

    Args:
        results: Results from :func:`run_checks`.

    Returns:
        The report text, ending in a summary line.
    """
    lines: list[str] = []
    for r in results:
        lines.append(f"[{r.status.value.upper():<4}] {r.name}: {r.detail}")
        if r.fix and r.status is not Status.OK:
            lines.append(f"       fix: {r.fix}")
    failed = sum(r.status is Status.FAIL for r in results)
    warned = sum(r.status is Status.WARN for r in results)
    lines.append(f"{len(results)} checks: {failed} failed, {warned} warning(s).")
    return "\n".join(lines)


def has_failure(results: list[CheckResult]) -> bool:
    """Report whether any check failed.

    Args:
        results: Results from :func:`run_checks`.

    Returns:
        True when any check has status FAIL; warnings do not count.
    """
    return any(r.status is Status.FAIL for r in results)


def make_client() -> httpx.Client:
    """Build the HTTP client doctor uses, with a short timeout.

    Returns:
        A client whose requests time out after a few seconds.
    """
    return httpx.Client(timeout=_HTTP_TIMEOUT_S)


def _ctranslate2_device_count() -> int:
    register_cublas_dll_dir()
    import ctranslate2  # lazy: heavy import, and absent on Python 3.15

    return ctranslate2.get_cuda_device_count()


def _load_dll(name: str) -> None:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LoadLibraryW.restype = ctypes.c_void_p
        kernel32.LoadLibraryW.argtypes = [ctypes.c_wchar_p]
        # Plain LoadLibrary, as CTranslate2 does: it ignores os.add_dll_directory, so only a preloaded module resolves.
        if not kernel32.LoadLibraryW(name):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        msg = f"{name} is only loadable on Windows"
        raise OSError(msg)


def _hf_cache_dir() -> Path:
    if env := os.environ.get("HF_HUB_CACHE"):
        return Path(env)
    home = os.environ.get("HF_HOME")
    return Path(home) / "hub" if home else Path.home() / ".cache" / "huggingface" / "hub"


def default_voice_file(settings: Settings) -> Path:
    """Return the voice file the settings name: ``voice_dir/<tts_voice>.onnx``.

    Args:
        settings: The settings.

    Returns:
        The path, which need not exist.
    """
    return (settings.voice_dir or settings.data_dir / "voices") / f"{settings.tts_voice}.onnx"

"""Start, check and stop the Piper TTS server, and hand the GPU between the live and the review models.

Serves FR1 (spoken replies), FR7 and FR7.1 (``serve`` starts what the learner needs; the review model may differ from
the live one), NFR1 and NFR2 (the server listens on 127.0.0.1 only and runs on this machine), NFR3 (the models are
warm before the first turn), NFR4 (the live and review models never share VRAM) and NFR7 (native Windows 11, and
Linux). Piper is GPL-3.0-or-later, so Fehlerheft never imports it (ADR-003): ``start_tts`` runs it as a separate
process.

The VRAM handover is :class:`Handover`: warm-up threads load Whisper and the live model when a session starts, and
the review job calls ``before_review`` (which first stops and joins the warm-up threads, so a late load cannot put the
live model back beside the review model) and ``after_review``. :func:`loaded_models` reads Ollama's ``/api/ps``.

How the whole process tree is stopped:

- **Windows.** A ``uv tool`` ``Scripts\\python.exe`` is a launcher that starts the real interpreter as a child, so
  ``Popen.terminate()`` alone can leave the server running. ``start_tts`` creates a Job object with
  ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``, starts the launcher suspended (``CREATE_SUSPENDED``), assigns it to the job
  and only then resumes it with ``NtResumeProcess`` (``subprocess`` closes the main thread handle, so
  ``ResumeThread`` is not available). The child inherits the job. ``stop()`` closes the job handle, which kills the
  tree, and Windows closes the handle by itself if ``serve`` is hard-killed.
- **Linux.** The process starts in a new session and is stopped with ``os.killpg`` (SIGTERM, then SIGKILL after 5 s).
- **Pid file.** ``<cache dir>/tts.pid`` lists the launcher and the serving interpreter, each with its creation time
  (and on Linux the process group). If ``serve`` died without stopping the server, the next ``start_tts`` stops the
  listed processes whose creation time still matches; a PID reused by another process never matches. The file also
  names the ``serve`` process that started the server (pid and creation time). While that process is alive the server
  is its own, so a second ``serve`` leaves it running and never stops it as stale.

``stop()`` counts as done only once ``/health`` stops answering.

**[Test]** 2026-12-20, piper-tts 1.9.2 installed with ``uv tool`` (CPython 3.13 launcher), Windows 11, on the owner's
machine: the uv launcher already kills its child without our Job object. ``terminate()`` on the launcher alone made
``/health`` stop answering within 5 s although the launcher had a child (the serving interpreter)
(``test_uv_launcher_terminate_alone_ends_server``). The Job object stays anyway: it also covers a hard-killed ``serve``
and a launcher that does not do this. The other ``tts``-marked tests passed too: ``/health`` stops answering after
``stop()`` (``test_start_tts_real_piper_stop_ends_health``) and within 10 s of a hard-killed parent
(``test_start_tts_hard_killed_parent_leaves_no_server``).
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from fehlerheft.config import Settings
from fehlerheft.models import ChatModel, Transcriber

_logger = logging.getLogger(__name__)

# region Constants and types

PID_FILE_NAME = "tts.pid"
LOG_FILE_NAME = "tts.log"
_DEFAULT_PORT = 5000
_HEALTH_TIMEOUT_S = 1.0
_POLL_INTERVAL_S = 0.25
_STOP_WAIT_S = 5.0
_UV_TIMEOUT_S = 10.0
_WARM_UP_JOIN_S = 60.0
_PS_TIMEOUT_S = 10.0
_WIN32 = "win32"
_SIGTERM = 15
_SIGKILL = 9
_INSTALL_FIX = 'install it with: uv tool install "piper-tts[http]"'

_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_SUSPENDED = 0x00000004
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_SUSPEND_RESUME = 0x0800
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_TH32CS_SNAPPROCESS = 0x00000002
_MAX_PATH = 260
# Fields of /proc/<pid>/stat, counted after the closing bracket of the command name.
_STAT_PARENT = 1
_STAT_START = 19


SessionIsActive = Callable[[], bool]
"""Tells whether the session that started a warm-up is still ``active``."""


@dataclass(frozen=True)
class LoadedModel:
    """One entry of Ollama's ``/api/ps``: a model in memory, in bytes."""

    name: str
    size: int
    """All the memory the model takes (GPU and CPU)."""
    size_vram: int
    """The part on the GPU; less than ``size`` when Ollama offloaded some layers to the CPU."""


class ProcessHandle(Protocol):
    """The part of ``subprocess.Popen`` that ``services`` uses."""

    pid: int

    def poll(self) -> int | None:
        """Return the exit code, or ``None`` while the process runs."""
        ...

    def wait(self, timeout: float | None = None) -> int:
        """Wait for the process to end and return its exit code."""
        ...

    def kill(self) -> None:
        """Kill the process."""
        ...


class Win32(Protocol):
    """The Windows calls that start a process inside a kill-on-close Job object (``kernel32`` and ``ntdll``)."""

    def create_kill_on_close_job(self) -> int:
        """Create a Job object that kills its processes when the last handle to it closes."""
        ...

    def open_process(self, pid: int) -> int:
        """Open a process with the rights to assign it to a job and resume it."""
        ...

    def assign_to_job(self, job: int, process: int) -> None:
        """Put a process in a job. Raises ``OSError`` on failure."""
        ...

    def resume_process(self, process: int) -> None:
        """Resume every thread of a suspended process (``NtResumeProcess``). Raises ``OSError`` on failure."""
        ...

    def close_handle(self, handle: int) -> None:
        """Close a handle."""
        ...


class ProcessProbe(Protocol):
    """Looks at, and stops, processes that this program did not start itself."""

    def creation_time(self, pid: int) -> int | None:
        """Return the process's creation time (an opaque number), or ``None`` if it is not running."""
        ...

    def child_pids(self, pid: int) -> list[int]:
        """Return the PIDs of the process's direct children."""
        ...

    def terminate(self, pid: int) -> None:
        """Terminate one process at once (Windows ``TerminateProcess``)."""
        ...

    def signal_group(self, pgid: int, sig: int) -> None:
        """Send a signal to a process group (Linux ``killpg``)."""
        ...


class Clock(Protocol):
    """Time, so that tests do not wait."""

    def now(self) -> float:
        """Return a monotonic time in seconds."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait."""
        ...


PopenFactory = Callable[..., ProcessHandle]
Health = Callable[[str], bool]

# endregion

# region Errors


class ServiceError(Exception):
    """A local service could not be started or stopped; the message says what to do."""


# endregion

# region Public API


def tts_command(settings: Settings, uv_tool_dir: Path, *, platform: str = sys.platform) -> list[str]:
    """Return the command that starts the Piper HTTP server.

    Args:
        settings: The settings; ``tts_command`` replaces the default when set.
        uv_tool_dir: The folder printed by ``uv tool dir``.
        platform: ``sys.platform``, so tests can ask for either layout.

    Returns:
        The argument list. The default always passes ``--host 127.0.0.1`` (NFR1).
    """
    if settings.tts_command:
        return list(settings.tts_command)
    tool = uv_tool_dir / "piper-tts"
    python = tool / "Scripts" / "python.exe" if platform == _WIN32 else tool / "bin" / "python"
    voice_dir = settings.voice_dir or settings.data_dir / "voices"
    return [
        str(python),
        "-m",
        "piper_tts.http_server",
        "-m",
        settings.tts_voice,
        "--data-dir",
        str(voice_dir),
        "--host",
        "127.0.0.1",
        "--port",
        str(urlsplit(settings.tts_url).port or _DEFAULT_PORT),
    ]


def voice_installed(voice_dir: Path, name: str) -> bool:
    """Whether both files of a voice, ``<name>.onnx`` and ``<name>.onnx.json``, are in ``voice_dir`` (FR7).

    Args:
        voice_dir: The folder holding the voice files.
        name: A voice name from the offered list or the settings, never one as a browser sent it.
    """
    return all((voice_dir / f"{name}{suffix}").is_file() for suffix in (".onnx", ".onnx.json"))


def voice_download_command(name: str, voice_dir: Path) -> str:
    """The command that downloads a Piper voice into ``voice_dir``, for the learner to run.

    A folder ending in a backslash (a drive root) gets a ``.``, so the backslash does not escape the closing quote.
    A folder holding ``$`` or a backtick is single-quoted, which PowerShell and POSIX shells take literally.
    """
    folder = str(voice_dir)
    if folder.endswith("\\"):
        folder += "."
    literal = "$" in folder or "`" in folder
    quoted = "'" + folder.replace("'", "''") + "'" if literal else f'"{folder}"'
    return f'uv tool run --from "piper-tts[http]" python -m piper_tts.download_voices {name} --download-dir {quoted}'


def installed_piper_version(settings: Settings, *, tool_dir: Callable[[], Path] | None = None) -> str | None:
    """The version of the Piper tool ``serve`` would start, read from its environment without importing it (ADR-003).

    Args:
        settings: The settings; with their own ``tts_command``, which Piper runs is unknown.
        tool_dir: Returns the ``uv tool dir`` folder; default :func:`uv_tool_dir`.

    Returns:
        The version such as ``1.9.2``, or ``None`` when it cannot be told.
    """
    if settings.tts_command:
        return None
    try:
        tool = (tool_dir or uv_tool_dir)() / "piper-tts"
    except ServiceError:
        return None
    for pattern in ("Lib/site-packages", "lib/python*/site-packages"):  # Windows, Linux
        for folder in tool.glob(f"{pattern}/piper_tts-*.dist-info"):
            return folder.name.removeprefix("piper_tts-").removesuffix(".dist-info")
    return None


def piper_too_old(version: str | None, minimum: str | None) -> bool:
    """Whether Piper ``version`` is older than ``minimum``; ``False`` when either is unknown."""
    if version is None or minimum is None:
        return False
    found, needed = ([int(part) for part in re.findall(r"\d+", v)] for v in (version, minimum))
    length = max(len(found), len(needed))  # 1.5 and 1.5.0 are the same version
    return found + [0] * (length - len(found)) < needed + [0] * (length - len(needed))


class TtsServer:
    """A Piper server that ``start_tts`` started, or found already running.

    Only a server this object started is ever stopped: an external server is left alone.
    """

    def __init__(
        self,
        url: str,
        *,
        process: ProcessHandle | None = None,
        job: int | None = None,
        pgid: int | None = None,
        pid_file: Path,
        health: Health,
        win32: Win32 | None,
        probe: ProcessProbe,
        clock: Clock,
        platform: str,
    ) -> None:
        """Hold the pieces needed to stop the server later; ``start_tts`` calls this."""
        self.url = url
        self._process = process
        self._job = job
        self._pgid = pgid
        self._pid_file = pid_file
        self._health = health
        self._win32 = win32
        self._probe = probe
        self._clock = clock
        self._platform = platform

    @property
    def started_by_us(self) -> bool:
        """Whether this object started the server (and will stop it)."""
        return self._process is not None

    def stop(self) -> None:
        """Stop the whole process tree, delete the pid file and wait until ``/health`` stops answering.

        Does nothing for an external server.

        Raises:
            ServiceError: If the server still answers after the tree was killed.
        """
        process = self._process
        if process is None:
            return
        if self._platform == _WIN32:
            self._close_job()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=_STOP_WAIT_S)
        elif self._pgid is not None:
            self._probe.signal_group(self._pgid, _SIGTERM)
            if not _wait_until_down(self._health, self.url, self._clock, _STOP_WAIT_S):
                _logger.warning("The TTS server ignored SIGTERM; sending SIGKILL")
                self._probe.signal_group(self._pgid, _SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=_STOP_WAIT_S)
        if not _wait_until_down(self._health, self.url, self._clock, _STOP_WAIT_S):
            msg = f"The TTS server at {self.url} still answers after it was stopped. End its process by hand."
            raise ServiceError(msg)
        self._process = None
        self._pid_file.unlink(missing_ok=True)

    def _close_job(self) -> None:
        job, self._job = self._job, None
        if job is not None and self._win32 is not None:
            self._win32.close_handle(job)


def start_tts(
    settings: Settings,
    *,
    health: Health | None = None,
    popen: PopenFactory = subprocess.Popen,
    win32: Win32 | None = None,
    tool_dir: Path | None = None,
    process_probe: ProcessProbe | None = None,
    pid_file: Path | None = None,
    clock: Clock | None = None,
    platform: str = sys.platform,
) -> TtsServer:
    """Make sure a Piper server is answering, starting one if needed.

    In order: stop a stale server of ours listed in the pid file; reuse a server that already answers (never
    stopped by us); otherwise start the process, wait for ``/health`` and write the pid file. A pid file whose
    ``serve`` process is still alive is never stale: its server belongs to that other run and is reused, not stopped.

    Args:
        settings: The settings (URL, voice, folders, command and timeout).
        health: Returns whether ``/health`` answers at a base URL; default is a real HTTP request.
        popen: Starts a process; default ``subprocess.Popen``.
        win32: The Windows job and resume calls; default the real ones on Windows.
        tool_dir: The ``uv tool dir`` folder; default asks ``uv``.
        process_probe: Looks at and stops processes by PID; default the real one.
        pid_file: Where the pid file lives; default ``<cache dir>/tts.pid``.
        clock: Time source; default the real one.
        platform: ``sys.platform``, so tests can ask for either start-up path.

    Returns:
        The server handle; call ``stop()`` on exit.

    Raises:
        ServiceError: If Piper is not installed, cannot be started, exits early or does not answer in time, or if
            another running ``serve`` has started a server that does not answer yet.
    """
    url = settings.tts_url.rstrip("/")
    health = health or _http_health
    probe = process_probe or SystemProbe()
    clock = clock or _SystemClock()
    pid_file = pid_file or settings.cache_dir / PID_FILE_NAME
    if win32 is None and platform == _WIN32:
        win32 = RealWin32()

    def external() -> TtsServer:
        return TtsServer(
            url, pid_file=pid_file, health=health, win32=win32, probe=probe, clock=clock, platform=platform
        )

    owner_alive = _clear_stale(pid_file, url, health, probe, clock)
    if health(url):
        _logger.info("Using the TTS server already answering at %s", url)
        return external()
    if owner_alive:
        msg = (
            f"Another Fehlerheft is running and has started a TTS server at {url} that does not answer yet. "
            "Wait a moment and start again, or stop the other Fehlerheft first."
        )
        raise ServiceError(msg)

    command = _resolve_command(settings, tool_dir, platform)
    log_path = settings.data_dir / "logs" / LOG_FILE_NAME
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    job = _create_job(win32) if platform == _WIN32 and win32 is not None else None
    process = _spawn(command, log_path, popen, platform, win32, job)
    server = TtsServer(
        url,
        process=process,
        job=job,
        pgid=None if platform == _WIN32 else process.pid,
        pid_file=pid_file,
        health=health,
        win32=win32,
        probe=probe,
        clock=clock,
        platform=platform,
    )
    try:
        if win32 is not None and job is not None:
            _assign_and_resume(win32, job, process)
        _write_pid_file(pid_file, platform, [process.pid], probe)
        _wait_for_health(process, url, health, clock, settings.tts_start_timeout_s, log_path)
        children = probe.child_pids(process.pid) if platform == _WIN32 else []
        _write_pid_file(pid_file, platform, [process.pid, *children[:1]], probe)
    except (ServiceError, KeyboardInterrupt):  # Ctrl+C during the health wait must not leave Piper running
        _abort(server, process)
        raise
    _logger.info("Started the TTS server at %s (log: %s)", url, log_path)
    return server


def uv_tool_dir(
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> Path:
    """Return the folder ``uv tool dir`` prints, where ``uv tool install`` puts tool environments.

    Args:
        run: Runs the command (``subprocess.run``); tests pass a fake.
        which: Finds ``uv`` on ``PATH`` (``shutil.which``); tests pass a fake.

    Raises:
        ServiceError: If ``uv`` is missing or fails.
    """
    exe = which("uv")
    if exe is None:
        msg = "uv was not found on PATH, so Piper cannot be located. Install uv from https://docs.astral.sh/uv/."
        raise ServiceError(msg)
    try:
        # ``executable`` is the absolute path found by which(); every argument is a literal and there is no shell.
        done = run(
            ["./uv", "tool", "dir"],
            executable=exe,
            capture_output=True,
            text=True,
            timeout=_UV_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        msg = f"Could not run 'uv tool dir': {exc}"
        raise ServiceError(msg) from exc
    if done.returncode != 0 or not done.stdout.strip():
        msg = f"'uv tool dir' failed: {done.stderr.strip() or 'no output'}"
        raise ServiceError(msg)
    return Path(done.stdout.strip())


class Handover:
    """Loads and unloads the models so the live and review models never share VRAM (NFR4).

    The warm-up threads and their cancel events live here; ``start_warm_up`` cancels and joins earlier warm-ups first. ``before_review`` and ``after_review`` never raise: unloading is
    housekeeping and must not stop a review.
    """

    def __init__(
        self,
        transcriber: Transcriber | None,
        chat_model: ChatModel,
        settings: Settings,
        *,
        join_timeout_s: float = _WARM_UP_JOIN_S,
    ) -> None:
        """Create the handover.

        Args:
            transcriber: The speech-to-text model; ``None`` when voice turns are off.
            chat_model: The language model backend.
            settings: Names the live and review models and the live ``keep_alive``.
            join_timeout_s: How long ``start_warm_up`` and ``before_review`` wait for each running warm-up.
        """
        self._transcriber = transcriber
        self._chat_model = chat_model
        self._settings = settings
        self._join_timeout_s = join_timeout_s
        self._lock = threading.Lock()
        self._warm_ups: list[tuple[threading.Thread, threading.Event]] = []

    def start_warm_up(self, session_is_active: SessionIsActive) -> None:
        """Warm up Whisper and the live model on a background thread.

        Every warm-up still running is cancelled and joined first (up to the join timeout each), so two warm-ups never
        load at once.

        Args:
            session_is_active: Tells whether the session that is starting is still ``active``.
        """
        self._stop_warm_ups()
        cancel = threading.Event()
        thread = threading.Thread(
            target=self.warm_up, args=(session_is_active, cancel), name="fehlerheft-warm-up", daemon=True
        )
        with self._lock:
            self._warm_ups.append((thread, cancel))
        thread.start()

    def warm_up(self, session_is_active: SessionIsActive, cancel: threading.Event | None = None) -> None:
        """Load Whisper, then the live model, on this thread.

        Before and after each load it checks the cancel event and that the session is still active. A cancelled or
        ended session skips the loads that remain; if it ended during a load, what that load brought in is unloaded
        again. A failed load is only logged: the first turn then pays for it.

        Args:
            session_is_active: Tells whether the session is still ``active``.
            cancel: Set by ``before_review``; a fresh event if ``None``.
        """
        stop = cancel or threading.Event()
        live = self._settings.live_model
        loads: list[tuple[str, Callable[[], None], Callable[[], None]]] = []
        if self._transcriber is not None:
            loads.append(("Whisper", self._transcriber.load, self._transcriber.unload))
        loads.append((
            live,
            lambda: self._chat_model.load(live, self._settings.live_keep_alive),
            lambda: self._chat_model.unload(live),
        ))
        for name, load, unload in loads:
            if _stopped(stop, session_is_active):
                _logger.info("Warm-up stopped before loading %s", name)
                return
            try:
                load()
            except Exception as error:  # a failed warm-up only costs the first turn its load time
                _logger.warning("Could not warm up %s: %s", name, error)
                continue
            if _stopped(stop, session_is_active):
                _logger.info("The session ended while %s loaded; unloading it", name)
                _quietly(unload, name)
                return

    def before_review(self) -> None:
        """Stop the warm-up and, when the review model differs from the live one, free the GPU for it.

        Cancels and joins every unfinished warm-up thread (up to the join timeout each; on a timeout it logs a warning
        and goes on) before it unloads anything, so no late load follows the unloads. Only when the review model
        differs does it then unload the live model and Whisper.
        """
        self._stop_warm_ups()
        if self._settings.review_model == self._settings.live_model:
            return
        _quietly(lambda: self._chat_model.unload(self._settings.live_model), self._settings.live_model)
        if self._transcriber is not None:
            _quietly(self._transcriber.unload, "Whisper")

    def after_review(self) -> None:
        """Unload the review model when it differs from the live one (Whisper loads again at the next warm-up)."""
        review = self._settings.review_model
        if review != self._settings.live_model:
            _quietly(lambda: self._chat_model.unload(review), review)

    def _stop_warm_ups(self) -> None:
        with self._lock:
            pending = [(thread, cancel) for thread, cancel in self._warm_ups if thread.is_alive()]
            self._warm_ups = pending
        for _, cancel in pending:
            cancel.set()
        for thread, _ in pending:
            if thread is threading.current_thread():
                continue
            thread.join(self._join_timeout_s)
            if thread.is_alive():
                _logger.warning("The warm-up did not stop within %s s; going on anyway", self._join_timeout_s)


def loaded_models(client: httpx.Client, ollama_url: str) -> list[LoadedModel]:
    """Read the models Ollama holds in memory (``GET /api/ps``).

    Args:
        client: HTTP client; tests pass one with ``httpx.MockTransport``.
        ollama_url: Ollama base URL.

    Returns:
        The loaded models; entries without a name or sizes are left out.

    Raises:
        ServiceError: Ollama is unreachable or sends something that is not the expected JSON.
    """
    url = f"{ollama_url.rstrip('/')}/api/ps"
    try:
        response = client.get(url, timeout=_PS_TIMEOUT_S)
        response.raise_for_status()
        entries = response.json()["models"]
        return [
            LoadedModel(str(entry["name"]), int(entry["size"]), int(entry["size_vram"]))
            for entry in entries
            if isinstance(entry, dict) and {"name", "size", "size_vram"} <= entry.keys()
        ]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        msg = f"Cannot read the loaded models from Ollama at {ollama_url}: {error}"
        raise ServiceError(msg) from error


# endregion

# region Helpers


def _stopped(cancel: threading.Event, session_is_active: SessionIsActive) -> bool:
    if cancel.is_set():
        return True
    try:
        return not session_is_active()
    except Exception:  # the store could not say: do not load on a guess
        _logger.exception("Could not tell whether the session is still active")
        return True


def _quietly(action: Callable[[], None], name: str) -> None:
    try:
        action()
    except Exception as error:  # unloading is housekeeping: it must never stop a review
        _logger.warning("Could not unload %s: %s", name, error)


class _SystemClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def _http_health(url: str) -> bool:
    try:
        response = httpx.get(f"{url}/health", timeout=_HEALTH_TIMEOUT_S, trust_env=False)
    except httpx.HTTPError:
        return False
    return response.status_code == httpx.codes.OK


def _wait_until_down(health: Health, url: str, clock: Clock, seconds: float) -> bool:
    deadline = clock.now() + seconds
    while health(url):
        if clock.now() >= deadline:
            return False
        clock.sleep(_POLL_INTERVAL_S)
    return True


def _resolve_command(settings: Settings, tool_dir: Path | None, platform: str) -> list[str]:
    if settings.tts_command:
        return tts_command(settings, Path(), platform=platform)
    command = tts_command(settings, tool_dir or uv_tool_dir(), platform=platform)
    if not Path(command[0]).exists():
        msg = f"Piper is not installed (no {command[0]}). To use spoken replies, {_INSTALL_FIX}."
        raise ServiceError(msg)
    return command


def _spawn(
    command: list[str], log_path: Path, popen: PopenFactory, platform: str, win32: Win32 | None, job: int | None
) -> ProcessHandle:
    """Start the process: suspended on Windows (so it can be put in the job first), in a new session elsewhere."""
    kwargs: dict[str, Any] = (
        {"creationflags": _CREATE_SUSPENDED | _CREATE_NEW_PROCESS_GROUP}
        if platform == _WIN32
        else {"start_new_session": True}
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with log_path.open("ab") as log:
            return popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **kwargs)
    except OSError as exc:
        if win32 is not None and job is not None:
            win32.close_handle(job)
        msg = f"Could not start the TTS server ({command[0]}): {exc}. To use spoken replies, {_INSTALL_FIX}."
        raise ServiceError(msg) from exc


def _create_job(win32: Win32) -> int:
    try:
        return win32.create_kill_on_close_job()
    except OSError as exc:
        msg = f"Could not create the Windows job that keeps the TTS server from outliving this program: {exc}"
        raise ServiceError(msg) from exc


def _assign_and_resume(win32: Win32, job: int, process: ProcessHandle) -> None:
    handle: int | None = None
    try:
        handle = win32.open_process(process.pid)
        win32.assign_to_job(job, handle)
        win32.resume_process(handle)
    except OSError as exc:
        msg = f"Could not put the TTS server in its job and resume it: {exc}"
        raise ServiceError(msg) from exc
    finally:
        if handle is not None:
            win32.close_handle(handle)


def _wait_for_health(
    process: ProcessHandle,
    url: str,
    health: Health,
    clock: Clock,
    timeout_s: float,
    log_path: Path,
) -> None:
    deadline = clock.now() + timeout_s
    while True:
        if process.poll() is not None:
            msg = f"The TTS server exited right after starting (code {process.poll()}). See the log: {log_path}"
            raise ServiceError(msg)
        if health(url):
            return
        if clock.now() >= deadline:
            msg = f"The TTS server did not answer at {url} within {timeout_s:g} s. See the log: {log_path}"
            raise ServiceError(msg)
        clock.sleep(_POLL_INTERVAL_S)


def _abort(server: TtsServer, process: ProcessHandle) -> None:
    if process.poll() is None:  # kill first: a failed start has nothing to shut down gracefully
        with contextlib.suppress(OSError):
            process.kill()
    try:
        server.stop()
    except ServiceError:
        _logger.warning("The TTS server could not be stopped after a failed start")


def _write_pid_file(path: Path, platform: str, pids: list[int], probe: ProcessProbe) -> None:
    processes = []
    for pid in pids:
        created = probe.creation_time(pid)
        if created is not None:
            processes.append({"pid": pid, "created": created})
    data: dict[str, Any] = {
        "platform": platform,
        "pgid": None if platform == _WIN32 else pids[0],
        "processes": processes,
    }
    serve_created = probe.creation_time(os.getpid())
    if serve_created is not None:
        data["serve"] = {"pid": os.getpid(), "created": serve_created}
    path.write_text(json.dumps(data), encoding="utf-8")


def _read_pid_file(path: Path) -> tuple[int | None, list[tuple[int, int]], tuple[int, int] | None]:
    """Return the process group, the (pid, creation time) pairs and the owning ``serve``, or nothing if unusable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pgid = data["pgid"]
        entries = [(int(item["pid"]), int(item["created"])) for item in data["processes"]]
        owner = data.get("serve")
        serve = None if owner is None else (int(owner["pid"]), int(owner["created"]))
        return (int(pgid) if pgid is not None else None), entries, serve
    except (OSError, ValueError, KeyError, TypeError):
        return None, [], None


def _clear_stale(pid_file: Path, url: str, health: Health, probe: ProcessProbe, clock: Clock) -> bool:
    """Stop the processes a dead ``serve`` left behind (matched by creation time), then delete the pid file.

    Returns:
        ``True`` if the pid file belongs to another ``serve`` that is still alive: nothing was stopped or deleted.
    """
    if not pid_file.exists():
        return False
    pgid, entries, serve = _read_pid_file(pid_file)
    if serve is not None and serve[0] != os.getpid() and probe.creation_time(serve[0]) == serve[1]:
        _logger.info("The TTS server belongs to a running Fehlerheft (pid %s); leaving it alone", serve[0])
        return True
    ours = [(pid, created) for pid, created in entries if probe.creation_time(pid) == created]
    if ours:
        _logger.warning("A TTS server from an earlier run is still running; stopping it")
        if pgid is not None:
            probe.signal_group(pgid, _SIGTERM)
            if not _wait_until_down(health, url, clock, _STOP_WAIT_S):
                probe.signal_group(pgid, _SIGKILL)
        else:
            for pid, _created in reversed(ours):  # the serving interpreter first, then the launcher
                try:
                    probe.terminate(pid)
                except OSError as error:  # the launcher has usually exited already
                    _logger.warning("Could not stop process %s of the earlier TTS server: %s", pid, error)
        if not _wait_until_down(health, url, clock, _STOP_WAIT_S):
            _logger.warning("Something still answers at %s after stopping our old server; treating it as external", url)
    pid_file.unlink(missing_ok=True)
    return False


# endregion

# region Real system calls


class _FileTime(ctypes.Structure):
    _fields_ = (("low", ctypes.c_uint32), ("high", ctypes.c_uint32))


class _BasicLimits(ctypes.Structure):
    _fields_ = (
        ("per_process_user_time", ctypes.c_int64),
        ("per_job_user_time", ctypes.c_int64),
        ("limit_flags", ctypes.c_uint32),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_process_limit", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority_class", ctypes.c_uint32),
        ("scheduling_class", ctypes.c_uint32),
    )


class _IoCounters(ctypes.Structure):
    _fields_ = tuple((name, ctypes.c_uint64) for name in ("rd_ops", "wr_ops", "other_ops", "rd_b", "wr_b", "other_b"))


class _ExtendedLimits(ctypes.Structure):
    _fields_ = (
        ("basic", _BasicLimits),
        ("io", _IoCounters),
        ("process_memory_limit", ctypes.c_size_t),
        ("job_memory_limit", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    )


class _ProcessEntry(ctypes.Structure):
    _fields_ = (
        ("size", ctypes.c_uint32),
        ("usage", ctypes.c_uint32),
        ("pid", ctypes.c_uint32),
        ("default_heap", ctypes.c_size_t),
        ("module", ctypes.c_uint32),
        ("threads", ctypes.c_uint32),
        ("parent_pid", ctypes.c_uint32),
        ("priority", ctypes.c_int32),
        ("flags", ctypes.c_uint32),
        ("exe", ctypes.c_wchar * _MAX_PATH),
    )


class RealWin32:
    """The Windows job and resume calls, through ``ctypes``."""

    def create_kill_on_close_job(self) -> int:
        """Create a Job object that kills its processes when the last handle to it closes."""
        if sys.platform != "win32":
            msg = "Job objects exist only on Windows."
            raise OSError(msg)
        kernel32 = _kernel32()
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _ExtendedLimits()
        info.basic.limit_flags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        )
        if not ok:
            error = ctypes.WinError(ctypes.get_last_error())
            kernel32.CloseHandle(job)
            raise error
        return int(job)

    def open_process(self, pid: int) -> int:
        """Open a process with the rights to assign it to a job and resume it."""
        return _open_process(pid, _PROCESS_SET_QUOTA | _PROCESS_TERMINATE | _PROCESS_SUSPEND_RESUME)

    def assign_to_job(self, job: int, process: int) -> None:
        """Put a process in a job. Raises ``OSError`` on failure."""
        if sys.platform != "win32":
            msg = "Job objects exist only on Windows."
            raise OSError(msg)
        if not _kernel32().AssignProcessToJobObject(job, process):
            raise ctypes.WinError(ctypes.get_last_error())

    def resume_process(self, process: int) -> None:
        """Resume every thread of a suspended process with ``NtResumeProcess``."""
        if sys.platform != "win32":
            msg = "NtResumeProcess exists only on Windows."
            raise OSError(msg)
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
        ntdll.NtResumeProcess.restype = ctypes.c_int32
        status = int(ntdll.NtResumeProcess(process))
        if status < 0:
            msg = f"NtResumeProcess failed with status {status & 0xFFFFFFFF:#010x}"
            raise OSError(msg)

    def close_handle(self, handle: int) -> None:
        """Close a handle."""
        if sys.platform == "win32":
            _kernel32().CloseHandle(handle)


class SystemProbe:
    """Looks at processes through ``kernel32`` on Windows and ``/proc`` on Linux."""

    def creation_time(self, pid: int) -> int | None:
        """Return the process's creation time (Windows FILETIME, Linux start ticks), or ``None`` if not running."""
        if sys.platform == "win32":
            return _windows_creation_time(pid)
        return _linux_stat(pid, _STAT_START)

    def child_pids(self, pid: int) -> list[int]:
        """Return the PIDs of the process's direct children."""
        if sys.platform == "win32":
            return _windows_children(pid)
        children = []
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit() and _linux_stat(int(entry.name), _STAT_PARENT) == pid:
                children.append(int(entry.name))
        return children

    def terminate(self, pid: int) -> None:
        """Terminate one process at once (Windows ``TerminateProcess``; ``SIGKILL`` elsewhere)."""
        if sys.platform == "win32":
            handle = _open_process(pid, _PROCESS_TERMINATE)
            try:
                if not _kernel32().TerminateProcess(handle, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _kernel32().CloseHandle(handle)
        else:
            os.kill(pid, _SIGKILL)

    def signal_group(self, pgid: int, sig: int) -> None:
        """Send a signal to a process group (Linux ``killpg``); a group that is gone is not an error."""
        if sys.platform == "win32":
            msg = "Process groups are not used on Windows."
            raise OSError(msg)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, sig)


def _linux_stat(pid: int, field: int) -> int | None:
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    rest = text.rpartition(")")[2].split()
    if len(rest) <= field or rest[0] == "Z":
        return None
    return int(rest[field])


def _kernel32() -> Any:
    if sys.platform != "win32":
        msg = "kernel32 exists only on Windows."
        raise OSError(msg)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = handle
    kernel32.SetInformationJobObject.argtypes = [handle, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.AssignProcessToJobObject.argtypes = [handle, handle]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = handle
    kernel32.CloseHandle.argtypes = [handle]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.TerminateProcess.argtypes = [handle, ctypes.c_uint32]
    kernel32.TerminateProcess.restype = ctypes.c_int
    kernel32.GetExitCodeProcess.argtypes = [handle, ctypes.POINTER(ctypes.c_uint32)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.GetProcessTimes.argtypes = [handle, *([ctypes.POINTER(_FileTime)] * 4)]
    kernel32.GetProcessTimes.restype = ctypes.c_int
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    kernel32.CreateToolhelp32Snapshot.restype = handle
    kernel32.Process32FirstW.argtypes = [handle, ctypes.POINTER(_ProcessEntry)]
    kernel32.Process32FirstW.restype = ctypes.c_int
    kernel32.Process32NextW.argtypes = [handle, ctypes.POINTER(_ProcessEntry)]
    kernel32.Process32NextW.restype = ctypes.c_int
    return kernel32


def _open_process(pid: int, access: int) -> int:
    if sys.platform != "win32":
        msg = "OpenProcess exists only on Windows."
        raise OSError(msg)
    handle = _kernel32().OpenProcess(access, 0, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return int(handle)


def _windows_creation_time(pid: int) -> int | None:
    if sys.platform != "win32":
        return None
    try:
        handle = _open_process(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    except OSError:
        return None
    kernel32 = _kernel32()
    try:
        code = ctypes.c_uint32()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != _STILL_ACTIVE:
            return None
        created, exited, kernel, user = _FileTime(), _FileTime(), _FileTime(), _FileTime()
        ok = kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
        )
        return (created.high << 32) | created.low if ok else None
    finally:
        kernel32.CloseHandle(handle)


def _windows_children(pid: int) -> list[int]:
    if sys.platform != "win32":
        return []
    kernel32 = _kernel32()
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return []
    children: list[int] = []
    try:
        entry = _ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.parent_pid == pid:
                children.append(int(entry.pid))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return children


# endregion

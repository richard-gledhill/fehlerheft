"""Tests for ``services``: starting, checking and stopping the Piper server and its whole process tree.

Covers: FR1, FR7, FR7.1, NFR1, NFR2, NFR3, NFR4, NFR7

Everything is injected (``popen``, health, clock, process probe, ``win32`` stand-in, pid file), so nothing real is
started. The VRAM handover (``Handover``, ``loaded_models``) runs on ``FakeChatModel`` and ``FakeTranscriber``. The
``tts``-marked tests at the end start the real Piper server; the ``gpu`` and ``ollama`` one loads the real models. All
are excluded by default.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fakes import FakeChatModel, FakeTranscriber

from fehlerheft import services
from fehlerheft.config import Settings
from fehlerheft.eval_live import GPU_BUDGET_MB, probe_nvidia_smi
from fehlerheft.models import FasterWhisperTranscriber, ModelError, OllamaChatModel
from fehlerheft.services import Handover, ServiceError, SystemProbe, TtsServer, start_tts, tts_command

# region Test helpers

_URL = "http://127.0.0.1:5000"
_WIN = "win32"
_LINUX = "linux"
_CREATE_SUSPENDED = 0x4
_SIGTERM = 15
_SIGKILL = 9


class _Clock:
    """A clock whose ``sleep`` only moves the time forward."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class _Health:
    """``/health`` answers while ``up`` is true."""

    def __init__(self, up: bool = False) -> None:
        self.up = up
        self.calls = 0

    def __call__(self, url: str) -> bool:
        self.calls += 1
        return self.up


class _InterruptOnce(_Health):
    """Raises ``KeyboardInterrupt`` on the first health check after the process was started (Ctrl+C mid-wait)."""

    def __init__(self, events: list[str]) -> None:
        super().__init__()
        self.events = events
        self.fired = False

    def __call__(self, url: str) -> bool:
        if "popen" in self.events and not self.fired:
            self.fired = True
            raise KeyboardInterrupt
        return super().__call__(url)


class _Process:
    def __init__(self, pid: int, events: list[str], exit_code: int | None = None) -> None:
        self.pid = pid
        self.events = events
        self.exit_code = exit_code
        self.killed = False

    def poll(self) -> int | None:
        return self.exit_code

    def wait(self, timeout: float | None = None) -> int:
        self.events.append("wait")
        return 0

    def kill(self) -> None:
        self.events.append("kill")
        self.killed = True
        self.exit_code = -9


class _Popen:
    """Records the command and keyword arguments, and brings the fake server up like a real start would."""

    def __init__(self, events: list[str], health: _Health, *, pid: int = 100, exit_code: int | None = None) -> None:
        self.events = events
        self.health = health
        self.process = _Process(pid, events, exit_code)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.bring_up = False  # on Linux there is no resume call, so the server comes up when the process starts
        self.error: OSError | None = None

    def __call__(self, command: list[str], **kwargs: Any) -> _Process:
        self.events.append("popen")
        self.calls.append((command, kwargs))
        if self.error is not None:
            raise self.error
        if self.bring_up:
            self.health.up = True
        return self.process


class _Win32:
    def __init__(self, events: list[str], health: _Health, *, fail_assign: bool = False) -> None:
        self.events = events
        self.health = health
        self.fail_assign = fail_assign
        self.job_kills_server = True

    def create_kill_on_close_job(self) -> int:
        self.events.append("create_job")
        return 7

    def open_process(self, pid: int) -> int:
        self.events.append(f"open:{pid}")
        return 8

    def assign_to_job(self, job: int, process: int) -> None:
        self.events.append(f"assign:{job}:{process}")
        if self.fail_assign:
            msg = "access denied"
            raise OSError(msg)

    def resume_process(self, process: int) -> None:
        self.events.append("resume")
        self.health.up = True

    def close_handle(self, handle: int) -> None:
        self.events.append(f"close:{handle}")
        if handle == 7 and self.job_kills_server:
            self.health.up = False


class _Probe:
    def __init__(self, health: _Health, created: dict[int, int] | None = None) -> None:
        self.health = health
        self.created = created or {}
        self.children: dict[int, list[int]] = {}
        self.terminated: list[int] = []
        self.signals: list[tuple[int, int]] = []
        self.down_on_signal: int | None = None
        self.down_on_terminate = True
        self.terminate_error: OSError | None = None

    def creation_time(self, pid: int) -> int | None:
        return self.created.get(pid)

    def child_pids(self, pid: int) -> list[int]:
        return self.children.get(pid, [])

    def terminate(self, pid: int) -> None:
        self.terminated.append(pid)
        if self.terminate_error is not None:
            raise self.terminate_error
        if self.down_on_terminate:
            self.health.up = False

    def signal_group(self, pgid: int, sig: int) -> None:
        self.signals.append((pgid, sig))
        if sig == self.down_on_signal:
            self.health.up = False


class _Rig:
    """One start-up with every collaborator faked; keyword arguments tune the pieces."""

    def __init__(self, tmp_path: Path, platform: str, *, health_up: bool = False, **settings: Any) -> None:
        self.platform = platform
        self.events: list[str] = []
        self.health = _Health(health_up)
        self.clock = _Clock()
        self.popen = _Popen(self.events, self.health)
        self.popen.bring_up = platform != _WIN
        self.win32 = _Win32(self.events, self.health)
        self.probe = _Probe(self.health, {100: 1000, 101: 1001})
        self.pid_file = tmp_path / "cache" / "tts.pid"
        self.tool_dir = tmp_path / "tools"
        python = (
            self.tool_dir / "piper-tts" / "Scripts" / "python.exe"
            if platform == _WIN
            else self.tool_dir / "piper-tts" / "bin" / "python"
        )
        python.parent.mkdir(parents=True)
        python.write_text("", encoding="utf-8")
        self.settings = Settings(data_dir=tmp_path / "data", tts_start_timeout_s=3, **settings)

    def start(self) -> TtsServer:
        return start_tts(
            self.settings,
            health=self.health,
            popen=self.popen,
            win32=self.win32,
            tool_dir=self.tool_dir,
            process_probe=self.probe,
            pid_file=self.pid_file,
            clock=self.clock,
            platform=self.platform,
        )


def _write_pid(rig: _Rig, *, pgid: int | None, processes: list[tuple[int, int]]) -> None:
    rig.pid_file.parent.mkdir(parents=True, exist_ok=True)
    data = {"platform": rig.platform, "pgid": pgid, "processes": [{"pid": p, "created": c} for p, c in processes]}
    rig.pid_file.write_text(json.dumps(data), encoding="utf-8")


@dataclass
class _Ordered(FakeChatModel):
    """Shares one event list with a ``_OrderedTranscriber`` and can run a hook inside ``load``."""

    events: list[str] = field(default_factory=list)
    on_load: Callable[[], None] | None = None

    def load(self, model: str, keep_alive: str | int) -> None:
        self.events.append(f"load:{model}")
        if self.on_load is not None:
            self.on_load()
        super().load(model, keep_alive)

    def unload(self, model: str) -> None:
        self.events.append(f"unload:{model}")
        super().unload(model)


@dataclass
class _OrderedTranscriber(FakeTranscriber):
    events: list[str] = field(default_factory=list)
    on_load: Callable[[], None] | None = None

    def load(self) -> None:
        self.events.append("load:whisper")
        if self.on_load is not None:
            self.on_load()
        super().load()

    def unload(self) -> None:
        self.events.append("unload:whisper")
        super().unload()


class _UnloadFails(FakeChatModel):
    def unload(self, model: str) -> None:
        msg = "cannot unload"
        raise ModelError(msg)


class _BusyTranscriber(FakeTranscriber):
    def unload(self) -> None:
        raise RuntimeError("busy")


def _handover(
    tmp_path: Path, *, live: str = "live-m", review: str = "live-m", join_timeout_s: float = 60.0
) -> tuple[Handover, _Ordered, _OrderedTranscriber]:
    events: list[str] = []
    chat = _Ordered(events=events)
    transcriber = _OrderedTranscriber(events=events)
    settings = Settings(config_dir=tmp_path, live_model=live, review_model=review)
    return Handover(transcriber, chat, settings, join_timeout_s=join_timeout_s), chat, transcriber


# endregion

# region Public API

# region tts_command


def test_tts_command_windows_and_linux_layout(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path, tts_voice="v", voice_dir=tmp_path / "voices", tts_url="http://localhost:5055"
    )
    win = tts_command(settings, Path("T"), platform=_WIN)
    linux = tts_command(settings, Path("T"), platform=_LINUX)
    assert win[0] == str(Path("T") / "piper-tts" / "Scripts" / "python.exe")
    assert linux[0] == str(Path("T") / "piper-tts" / "bin" / "python")
    expected_tail = [
        "-m",
        "piper_tts.http_server",
        "-m",
        "v",
        "--data-dir",
        str(tmp_path / "voices"),
        "--host",
        "127.0.0.1",
        "--port",
        "5055",
    ]
    assert win[1:] == expected_tail
    assert linux[1:] == expected_tail


def test_tts_command_config_override(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, tts_command=["x", "--y"])
    assert tts_command(settings, Path("T")) == ["x", "--y"]


# endregion

# region Voices


@pytest.mark.parametrize(
    ("files", "installed"),
    [(("v.onnx", "v.onnx.json"), True), (("v.onnx",), False), (("v.onnx.json",), False), ((), False)],
)
def test_voice_installed_needs_model_and_config(tmp_path: Path, files: tuple[str, ...], installed: bool) -> None:
    for name in files:
        (tmp_path / name).write_bytes(b"x")
    assert services.voice_installed(tmp_path, "v") is installed


def test_voice_download_command_names_voice_and_folder(tmp_path: Path) -> None:
    assert services.voice_download_command("de_DE-x", tmp_path) == (
        f'uv tool run --from "piper-tts[http]" python -m piper_tts.download_voices de_DE-x --download-dir "{tmp_path}"'
    )


@pytest.mark.parametrize(
    ("folder", "quoted"),
    [
        ("D:\\", '"D:\\."'),
        ("C:\\a$b\\voices", "'C:\\a$b\\voices'"),
        ("C:\\it's $x\\", "'C:\\it''s $x\\.'"),
        ("C:\\a`b", "'C:\\a`b'"),
    ],
)
def test_voice_download_command_quotes_folder(folder: str, quoted: str) -> None:
    # A string, not a Path: a Windows path keeps its backslashes on Linux too.
    command = services.voice_download_command("v", cast("Path", folder))

    assert command.endswith(f" v --download-dir {quoted}")


@pytest.mark.parametrize("site", ["Lib/site-packages", "lib/python3.12/site-packages"])
def test_installed_piper_version_reads_tool_folder(tmp_path: Path, site: str) -> None:
    (tmp_path / "piper-tts" / site / "piper_tts-1.4.2.dist-info").mkdir(parents=True)

    assert services.installed_piper_version(Settings(), tool_dir=lambda: tmp_path) == "1.4.2"


def test_installed_piper_version_unknown_is_none(tmp_path: Path) -> None:
    def no_uv() -> Path:
        msg = "no uv"
        raise services.ServiceError(msg)

    assert services.installed_piper_version(Settings(), tool_dir=lambda: tmp_path) is None  # not installed
    assert services.installed_piper_version(Settings(), tool_dir=no_uv) is None
    # With the learner's own command, which Piper runs is unknown.
    (tmp_path / "piper-tts" / "Lib" / "site-packages" / "piper_tts-1.4.2.dist-info").mkdir(parents=True)
    own = Settings(tts_command=["piper"])
    assert services.installed_piper_version(own, tool_dir=lambda: tmp_path) is None


@pytest.mark.parametrize(
    ("version", "minimum", "old"),
    [
        ("1.4.2", "1.5", True),
        ("1.5.0", "1.5", False),
        ("1.9.2", "1.5", False),
        ("1.10.0", "1.5", False),
        ("1.5", "1.5.0", False),
        ("1.5", "1.5.1", True),
        ("1.5.1", "1.5", False),
        (None, "1.5", False),
        ("1.4.2", None, False),
    ],
)
def test_piper_too_old(version: str | None, minimum: str | None, old: bool) -> None:
    assert services.piper_too_old(version, minimum) is old


# endregion

# region start_tts


def test_start_tts_windows_assigns_job_before_resume(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    server = rig.start()
    assert server.started_by_us
    # The job exists first, the process starts suspended, is assigned to the job, and only then resumed.
    assert rig.events[:5] == ["create_job", "popen", "open:100", "assign:7:8", "resume"]
    assert rig.events[5] == "close:8"
    flags = rig.popen.calls[0][1]["creationflags"]
    assert flags & _CREATE_SUSPENDED
    assert flags & 0x200  # CREATE_NEW_PROCESS_GROUP


def test_start_tts_windows_assign_failure_kills_process(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.win32.fail_assign = True
    with pytest.raises(ServiceError, match="job"):
        rig.start()
    assert "resume" not in rig.events
    assert "close:7" in rig.events  # the job is closed, which kills the tree
    assert rig.popen.process.killed
    assert rig.events.index("kill") < rig.events.index("close:7")  # killed first, no graceful wait
    assert not rig.pid_file.exists()


def test_start_tts_reuses_healthy_server_never_stops_it(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX, health_up=True)
    server = rig.start()
    server.stop()
    assert not server.started_by_us
    assert rig.popen.calls == []
    assert rig.probe.signals == []
    assert rig.health.up


def test_start_tts_starts_process_with_loopback_host(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX)
    rig.start()
    command = rig.popen.calls[0][0]
    assert command[command.index("--host") + 1] == "127.0.0.1"
    assert command[1:4] == ["-m", "piper_tts.http_server", "-m"]
    assert rig.popen.calls[0][1]["stdin"] == subprocess.DEVNULL


def test_start_tts_writes_pid_file_with_launcher_and_child(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.probe.children[100] = [101]
    rig.start()
    data = json.loads(rig.pid_file.read_text(encoding="utf-8"))
    assert data["processes"] == [{"pid": 100, "created": 1000}, {"pid": 101, "created": 1001}]
    assert data["pgid"] is None


def test_start_tts_launcher_without_child_is_the_interpreter(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.start()
    data = json.loads(rig.pid_file.read_text(encoding="utf-8"))
    assert data["processes"] == [{"pid": 100, "created": 1000}]


def test_start_tts_linux_new_session_and_group_in_pid_file(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX)
    rig.start()
    kwargs = rig.popen.calls[0][1]
    assert kwargs["start_new_session"] is True
    assert "creationflags" not in kwargs
    data = json.loads(rig.pid_file.read_text(encoding="utf-8"))
    assert data["pgid"] == 100
    assert data["processes"] == [{"pid": 100, "created": 1000}]


def test_start_tts_stale_pids_ours_terminated_first(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.health.up = True  # the old server still answers
    rig.probe.created.update({200: 5, 201: 6})
    _write_pid(rig, pgid=None, processes=[(200, 5), (201, 6)])  # launcher, then interpreter
    server = rig.start()
    assert rig.probe.terminated == [201, 200]  # interpreter first, then launcher
    assert server.started_by_us  # the port was free afterwards, so a new one was started
    assert rig.popen.calls


def test_start_tts_stale_terminate_oserror_still_starts(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.health.up = True
    rig.probe.created.update({200: 5, 201: 6})
    rig.probe.terminate_error = OSError("the launcher has already exited")
    _write_pid(rig, pgid=None, processes=[(200, 5), (201, 6)])
    rig.start()  # raises nothing: both processes were tried
    assert rig.probe.terminated == [201, 200]
    assert not rig.pid_file.exists()


def test_start_tts_stale_pid_reused_by_other_process_untouched(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, health_up=True)
    rig.probe.created.update({200: 999})  # same PID, other creation time
    _write_pid(rig, pgid=None, processes=[(200, 5)])
    server = rig.start()
    assert rig.probe.terminated == []
    assert not server.started_by_us
    assert not rig.pid_file.exists()


def test_start_tts_stale_dead_process_ignored(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, health_up=True)
    _write_pid(rig, pgid=None, processes=[(300, 5)])  # no such process any more
    rig.start()
    assert rig.probe.terminated == []
    assert not rig.pid_file.exists()


def test_start_tts_stale_server_still_healthy_reused_as_external(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, health_up=True)
    rig.probe.created.update({200: 5})
    rig.probe.down_on_terminate = False  # killing our old process does not stop whatever answers
    _write_pid(rig, pgid=None, processes=[(200, 5)])
    server = rig.start()
    assert rig.probe.terminated == [200]
    assert not server.started_by_us
    assert rig.popen.calls == []
    assert not rig.pid_file.exists()


def _write_owned_pid(rig: _Rig, serve: tuple[int, int]) -> None:
    """Write a pid file owning two server processes and naming ``serve`` (pid, created) as the running serve."""
    rig.probe.created.update({200: 5, 201: 6})
    _write_pid(rig, pgid=None, processes=[(200, 5), (201, 6)])
    data = json.loads(rig.pid_file.read_text(encoding="utf-8"))
    data["serve"] = {"pid": serve[0], "created": serve[1]}
    rig.pid_file.write_text(json.dumps(data), encoding="utf-8")


def test_start_tts_server_of_running_serve_left_alone_and_reused(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, health_up=True)
    rig.probe.created[4242] = 77  # the other serve is alive
    _write_owned_pid(rig, (4242, 77))
    server = rig.start()
    assert rig.probe.terminated == []
    assert rig.probe.signals == []
    assert not server.started_by_us  # an external server: this serve never stops it
    assert rig.popen.calls == []
    assert rig.pid_file.exists()  # still the other serve's file


def test_start_tts_server_serve_not_answering_raises(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.probe.created[4242] = 77
    _write_owned_pid(rig, (4242, 77))
    with pytest.raises(ServiceError, match="Another Fehlerheft is running"):
        rig.start()
    assert rig.probe.terminated == []
    assert rig.popen.calls == []
    assert rig.pid_file.exists()


def test_start_tts_server_of_dead_serve_stopped_as_stale(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, health_up=True)
    rig.probe.created[4242] = 99  # the pid exists but is another process now
    _write_owned_pid(rig, (4242, 77))
    rig.start()
    assert rig.probe.terminated == [201, 200]


def test_start_tts_server_of_serve_with_this_pid_treated_as_stale(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, health_up=True)
    rig.probe.created[os.getpid()] = 77
    _write_owned_pid(rig, (os.getpid(), 77))
    rig.start()
    assert rig.probe.terminated == [201, 200]


def test_start_tts_pid_file_records_the_serve_process(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.probe.created[os.getpid()] = 55
    rig.start()
    data = json.loads(rig.pid_file.read_text(encoding="utf-8"))
    assert data["serve"] == {"pid": os.getpid(), "created": 55}


def test_start_tts_stale_linux_group_killed(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX, health_up=True)
    rig.probe.created.update({200: 5})
    rig.probe.down_on_signal = _SIGKILL
    _write_pid(rig, pgid=200, processes=[(200, 5)])
    rig.start()
    assert rig.probe.signals[:2] == [(200, _SIGTERM), (200, _SIGKILL)]  # SIGTERM was ignored


def test_start_tts_corrupt_pid_file_ignored(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, health_up=True)
    rig.pid_file.parent.mkdir(parents=True)
    rig.pid_file.write_text("not json", encoding="utf-8")
    rig.start()
    assert not rig.pid_file.exists()


def test_start_tts_timeout_raises_and_stops_process(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX)
    rig.popen.bring_up = False  # the server never answers
    with pytest.raises(ServiceError, match=r"did not answer.*tts\.log"):
        rig.start()
    assert (100, _SIGTERM) in rig.probe.signals
    assert not rig.pid_file.exists()


def test_start_tts_keyboard_interrupt_during_health_wait_stops_process(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX)
    rig.popen.bring_up = False
    rig.health = _InterruptOnce(rig.events)
    with pytest.raises(KeyboardInterrupt):
        rig.start()
    assert (100, _SIGTERM) in rig.probe.signals or rig.popen.process.killed
    assert not rig.pid_file.exists()


def test_start_tts_early_exit_raises_with_log_path(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX)
    rig.popen.bring_up = False
    rig.popen.process.exit_code = 1
    with pytest.raises(ServiceError, match=r"exited.*tts\.log"):
        rig.start()


def test_start_tts_piper_missing_raises_with_install_fix(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX)
    (rig.tool_dir / "piper-tts" / "bin" / "python").unlink()
    with pytest.raises(ServiceError, match="uv tool install"):
        rig.start()
    assert rig.popen.calls == []


def test_start_tts_popen_oserror_raises(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    rig.popen.error = OSError("no such file")
    with pytest.raises(ServiceError, match="Could not start"):
        rig.start()
    assert "close:7" in rig.events


def test_start_tts_config_override_command_used(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN, tts_command=["my-piper", "--go"])
    rig.start()
    assert rig.popen.calls[0][0] == ["my-piper", "--go"]


# endregion

# region TtsServer


def test_tts_server_stop_kills_tree_after_timeout(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _LINUX)
    rig.probe.down_on_signal = _SIGKILL  # the server ignores SIGTERM
    server = rig.start()
    server.stop()
    assert rig.probe.signals == [(100, _SIGTERM), (100, _SIGKILL)]
    assert not rig.health.up
    assert rig.clock.t >= 5  # waited the full grace period before SIGKILL


def test_tts_server_stop_removes_pid_file(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    server = rig.start()
    assert rig.pid_file.exists()
    server.stop()
    assert "close:7" in rig.events  # closing the job kills the tree
    assert not rig.pid_file.exists()
    assert not rig.health.up


def test_tts_server_stop_still_answering_raises_and_keeps_pid_file(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, _WIN)
    server = rig.start()
    rig.win32.job_kills_server = False  # closing the job does not silence /health
    with pytest.raises(ServiceError, match="still answers"):
        server.stop()
    assert rig.pid_file.exists()


# endregion

# region Handover


def test_warm_up_loads_whisper_and_live_model(tmp_path: Path) -> None:
    handover, chat, transcriber = _handover(tmp_path)

    handover.warm_up(lambda: True)

    assert chat.events == ["load:whisper", "load:live-m"]
    assert chat.loaded == [("live-m", "30m")]
    assert transcriber.loads == 1


def test_warm_up_failure_only_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    handover, chat, transcriber = _handover(tmp_path)
    transcriber.on_load = lambda: (_ for _ in ()).throw(ModelError("no GPU"))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.services"):
        handover.warm_up(lambda: True)

    assert chat.loaded == [("live-m", "30m")]  # the live model still loads
    assert "no GPU" in caplog.text


def test_warm_up_cancelled_skips_remaining_loads(tmp_path: Path) -> None:
    handover, chat, _transcriber = _handover(tmp_path)
    cancel = threading.Event()
    _transcriber.on_load = cancel.set

    handover.warm_up(lambda: True, cancel)

    # Whisper was loading when the cancel came: it is unloaded again and the live model is never loaded.
    assert chat.events == ["load:whisper", "unload:whisper"]


def test_warm_up_session_ended_before_start_loads_nothing(tmp_path: Path) -> None:
    handover, chat, _transcriber = _handover(tmp_path)

    handover.warm_up(lambda: False)

    assert chat.events == []


def test_warm_up_session_ended_during_load_unloads(tmp_path: Path) -> None:
    handover, chat, _transcriber = _handover(tmp_path)
    active = [True]
    chat.on_load = lambda: active.__setitem__(0, False)

    handover.warm_up(lambda: active[0])

    assert chat.events == ["load:whisper", "load:live-m", "unload:live-m"]


def test_warm_up_session_check_failure_loads_nothing(tmp_path: Path) -> None:
    handover, chat, _transcriber = _handover(tmp_path)

    def broken() -> bool:
        msg = "database is locked"
        raise RuntimeError(msg)

    handover.warm_up(broken)

    assert chat.events == []


def test_warm_up_without_transcriber_loads_only_live_model(tmp_path: Path) -> None:
    chat = FakeChatModel()
    Handover(None, chat, Settings(config_dir=tmp_path)).warm_up(lambda: True)

    assert chat.loaded == [("gemma4:12b", "30m")]


def test_before_review_waits_for_running_warm_up(tmp_path: Path) -> None:
    handover, chat, transcriber = _handover(tmp_path, live="live-m", review="review-m")
    entered, release = threading.Event(), threading.Event()

    def block() -> None:
        entered.set()
        release.wait(5)

    transcriber.on_load = block
    handover.start_warm_up(lambda: True)
    assert entered.wait(5)
    done = threading.Event()

    def review_start() -> None:
        handover.before_review()
        done.set()

    threading.Thread(target=review_start, daemon=True).start()
    assert not done.wait(0.2)  # still joined on the blocked warm-up, nothing unloaded yet
    assert chat.unloaded == []
    release.set()
    assert done.wait(5)

    # The cancel stopped the warm-up after Whisper: its load is undone, and the review's unloads all come after it.
    assert chat.events == ["load:whisper", "unload:whisper", "unload:live-m", "unload:whisper"]
    assert chat.loaded == []


def _warm_up_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "fehlerheft-warm-up"]


def test_before_review_joins_every_unfinished_warm_up(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # A newer warm-up must not hide an older, stuck one from before_review.
    handover, chat, transcriber = _handover(tmp_path, live="live-m", review="review-m", join_timeout_s=0.05)
    release = threading.Event()
    transcriber.on_load = lambda: release.wait(5)
    handover.start_warm_up(lambda: True)
    handover.start_warm_up(lambda: True)  # the first is stuck: cancelled, join times out, a second one starts
    assert len(_warm_up_threads()) == 2

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="fehlerheft.services"):
        handover.before_review()
    assert caplog.text.count("did not stop") == 2  # both were cancelled and joined, not only the newest

    release.set()
    for thread in _warm_up_threads():
        thread.join(5)
    assert chat.loaded == []  # neither warm-up went on to load the live model


def test_start_warm_up_cancels_and_joins_earlier_warm_up(tmp_path: Path) -> None:
    handover, _, transcriber = _handover(tmp_path)
    entered, release = threading.Event(), threading.Event()
    transcriber.on_load = lambda: (entered.set(), release.wait(5))
    handover.start_warm_up(lambda: True)
    assert entered.wait(5)
    (first,) = _warm_up_threads()
    timer = threading.Timer(0.1, release.set)
    timer.start()

    handover.start_warm_up(lambda: True)  # waits for the first, which ends once released

    assert not first.is_alive()
    timer.join()
    for thread in _warm_up_threads():
        thread.join(5)


def test_before_review_join_timeout_logs_and_unloads_anyway(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    handover, chat, transcriber = _handover(tmp_path, review="review-m", join_timeout_s=0.05)
    entered, release = threading.Event(), threading.Event()
    transcriber.on_load = lambda: (entered.set(), release.wait(5))
    handover.start_warm_up(lambda: True)
    assert entered.wait(5)

    with caplog.at_level(logging.WARNING, logger="fehlerheft.services"):
        handover.before_review()
    release.set()

    assert "did not stop" in caplog.text
    assert "live-m" in chat.unloaded


def test_before_review_other_model_unloads_live_and_whisper(tmp_path: Path) -> None:
    handover, chat, transcriber = _handover(tmp_path, live="live-m", review="review-m")

    handover.before_review()

    assert chat.unloaded == ["live-m"]
    assert transcriber.unloads == 1


def test_before_review_same_model_unloads_nothing(tmp_path: Path) -> None:
    handover, chat, transcriber = _handover(tmp_path)

    handover.before_review()

    assert chat.unloaded == []
    assert transcriber.unloads == 0


def test_before_review_without_warm_up_or_transcriber_still_unloads_live(tmp_path: Path) -> None:
    chat = FakeChatModel()
    Handover(None, chat, Settings(config_dir=tmp_path, live_model="a", review_model="b")).before_review()

    assert chat.unloaded == ["a"]


def test_before_review_unload_failure_does_not_raise(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    settings = Settings(config_dir=tmp_path, live_model="live-m", review_model="review-m")
    handover = Handover(_BusyTranscriber(), _UnloadFails(), settings)

    with caplog.at_level(logging.WARNING, logger="fehlerheft.services"):
        handover.before_review()

    assert "cannot unload" in caplog.text
    assert "busy" in caplog.text


def test_start_warm_up_again_cancels_the_earlier_warm_up(tmp_path: Path) -> None:
    handover, chat, transcriber = _handover(tmp_path)
    entered, release = threading.Event(), threading.Event()
    transcriber.on_load = lambda: (entered.set(), release.wait(5))
    handover.start_warm_up(lambda: True)
    assert entered.wait(5)
    transcriber.on_load = None

    handover.start_warm_up(lambda: True)
    release.set()
    handover.before_review()

    assert chat.events.count("load:live-m") == 1  # the first warm-up stopped after Whisper


def test_after_review_unloads_review_model_when_different(tmp_path: Path) -> None:
    handover, chat, _transcriber = _handover(tmp_path, live="live-m", review="review-m")

    handover.after_review()

    assert chat.unloaded == ["review-m"]


def test_after_review_same_model_unloads_nothing(tmp_path: Path) -> None:
    handover, chat, _transcriber = _handover(tmp_path)

    handover.after_review()

    assert chat.unloaded == []


# endregion

# region loaded_models


def _ps(payload: object, status: int = 200) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(status, json=payload)))


def test_loaded_models_parses_api_ps() -> None:
    payload = {
        "models": [
            {"name": "gemma4:12b", "model": "gemma4:12b", "size": 100, "size_vram": 90},
            {"name": "broken"},
        ]
    }

    assert services.loaded_models(_ps(payload), "http://127.0.0.1:11434/") == [
        services.LoadedModel("gemma4:12b", 100, 90)
    ]


def test_loaded_models_empty_list() -> None:
    assert services.loaded_models(_ps({"models": []}), "http://127.0.0.1:11434") == []


@pytest.mark.parametrize(
    "payload", [{"unexpected": 1}, ["not", "an", "object"], {"models": [{"name": "m", "size": "x", "size_vram": 1}]}]
)
def test_loaded_models_unexpected_body_raises(payload: object) -> None:
    with pytest.raises(ServiceError):
        services.loaded_models(_ps(payload), "http://127.0.0.1:11434")


def test_loaded_models_http_error_raises() -> None:
    with pytest.raises(ServiceError, match="Ollama"):
        services.loaded_models(_ps({}, status=500), "http://127.0.0.1:11434")


# endregion

# endregion

# region Real system calls


def _spawn_sleeper(**kwargs: Any) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [
            "./python",
            "-c",
            "import os, time; m = os.environ.get('FEHLERHEFT_MARKER'); m and open(m, 'w').close(); time.sleep(60)",
        ],
        executable=sys.executable,
        **kwargs,
    )


def test_system_probe_creation_time_of_self_stable_and_dead_process_none() -> None:
    probe = SystemProbe()
    first = probe.creation_time(os.getpid())
    assert first is not None
    assert probe.creation_time(os.getpid()) == first
    done = subprocess.run(["./python", "-c", "pass"], executable=sys.executable, check=True)
    assert done.returncode == 0
    assert probe.creation_time(2**22 + 12345) is None


def test_system_probe_child_pids_and_creation_time_of_child() -> None:
    probe = SystemProbe()
    parent = subprocess.Popen(
        [
            "./python",
            "-c",
            "import os, subprocess, time; "
            "subprocess.Popen([os.environ['FEHLERHEFT_TEST_PYTHON'], '-c', 'import time; time.sleep(60)']); "
            "time.sleep(60)",
        ],
        executable=sys.executable,
        # The child's own sys.executable comes from argv[0] ("./python"), so pass the real path in.
        env={**os.environ, "FEHLERHEFT_TEST_PYTHON": sys.executable},
    )
    try:
        children: list[int] = []
        for _ in range(100):
            children = probe.child_pids(parent.pid)
            if children:
                break
            time.sleep(0.1)
        assert children
        assert probe.creation_time(children[0]) is not None
        for child in children:
            probe.terminate(child)
    finally:
        parent.kill()
        parent.wait()


@pytest.mark.skipif(sys.platform != "win32", reason="Job objects exist only on Windows")
def test_real_win32_job_kills_process_when_closed() -> None:
    api = services.RealWin32()
    job = api.create_kill_on_close_job()
    process = _spawn_sleeper()
    try:
        handle = api.open_process(process.pid)
        api.assign_to_job(job, handle)
        api.close_handle(handle)
        assert process.poll() is None
        api.close_handle(job)
        process.wait(timeout=10)
        assert process.poll() is not None
    finally:
        process.kill()
        process.wait()


@pytest.mark.skipif(sys.platform != "win32", reason="NtResumeProcess exists only on Windows")
def test_real_win32_resume_process_starts_suspended_process(tmp_path: Path) -> None:
    marker = tmp_path / "ran.txt"
    api = services.RealWin32()
    process = _spawn_sleeper(creationflags=_CREATE_SUSPENDED, env={**os.environ, "FEHLERHEFT_MARKER": str(marker)})
    try:
        time.sleep(1.0)
        assert not marker.exists()  # suspended: nothing has run yet
        handle = api.open_process(process.pid)
        api.resume_process(handle)
        api.close_handle(handle)
        deadline = time.monotonic() + 15
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert marker.exists()  # the resumed process really ran
    finally:
        process.kill()
        process.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="Process groups are not used on Windows")
def test_system_probe_signal_group_stops_new_session() -> None:
    process = _spawn_sleeper(start_new_session=True)
    try:
        SystemProbe().signal_group(process.pid, _SIGTERM)
        process.wait(timeout=10)
        SystemProbe().signal_group(process.pid, _SIGTERM)  # a group that is gone is not an error
    finally:
        process.kill()
        process.wait()


def _uv_runner(stdout: str, returncode: int = 0, stderr: str = "") -> Callable[..., subprocess.CompletedProcess[str]]:
    def run(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(["uv"], returncode, stdout, stderr)

    return run


def test_uv_tool_dir_reads_uv_output() -> None:
    folder = services.uv_tool_dir(run=_uv_runner("C:/uv/tools\n"), which=lambda _name: "uv.exe")
    assert folder == Path("C:/uv/tools")


def test_uv_tool_dir_uv_missing_raises() -> None:
    with pytest.raises(ServiceError, match="uv was not found"):
        services.uv_tool_dir(run=_uv_runner(""), which=lambda _name: None)


def test_uv_tool_dir_uv_fails_raises() -> None:
    with pytest.raises(ServiceError, match="failed: boom"):
        services.uv_tool_dir(run=_uv_runner("", 2, "boom"), which=lambda _name: "uv")


# endregion

# region tts-marked tests: the real Piper server


def _real_settings(tmp_path: Path) -> Settings:
    voices = Path.home() / "AppData" / "Local" / "fehlerheft" / "voices"
    return Settings(
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        voice_dir=voices if voices.exists() else None,
        tts_start_timeout_s=60,
    )


def _health_answers() -> bool:
    try:
        return httpx.get(f"{_URL}/health", timeout=1.0, trust_env=False).status_code == httpx.codes.OK
    except httpx.HTTPError:
        return False


def _wait_health_down(seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _health_answers():
            return True
        time.sleep(0.25)
    return not _health_answers()


@pytest.mark.tts
def test_start_tts_real_piper_stop_ends_health(tmp_path: Path) -> None:
    assert not _health_answers(), "port 5000 is already in use"
    server = start_tts(_real_settings(tmp_path))
    try:
        assert server.started_by_us
        assert _health_answers()
        assert (tmp_path / "cache" / "tts.pid").exists()
    finally:
        server.stop()
    assert not _health_answers()
    assert not (tmp_path / "cache" / "tts.pid").exists()


@pytest.mark.tts
def test_start_tts_hard_killed_parent_leaves_no_server(tmp_path: Path) -> None:
    assert not _health_answers(), "port 5000 is already in use"
    settings = _real_settings(tmp_path)
    env = {
        **os.environ,
        "FEHLERHEFT_DATA_DIR": str(settings.data_dir),
        "FEHLERHEFT_CACHE_DIR": str(settings.cache_dir),
        "FEHLERHEFT_TTS_START_TIMEOUT_S": "60",
    }
    if settings.voice_dir is not None:
        env["FEHLERHEFT_VOICE_DIR"] = str(settings.voice_dir)
    parent = subprocess.Popen(
        [
            "./python",
            "-c",
            "import time; from fehlerheft.config import Settings; from fehlerheft.services import start_tts; "
            "start_tts(Settings()); print('started', flush=True); time.sleep(600)",
        ],
        executable=sys.executable,
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert parent.stdout is not None
        assert parent.stdout.readline().strip() == "started"
        assert _health_answers()
        parent.kill()
        parent.wait()
        survived = not _wait_health_down(10)
        if survived:
            # Not killed with the parent: the next start must clear it through the pid file.
            server = start_tts(settings)
            server.stop()
        assert not _health_answers()
        assert not survived, "the server outlived a hard-killed parent"
    finally:
        parent.kill()
        parent.wait()


@pytest.mark.tts
def test_uv_launcher_terminate_alone_ends_server(tmp_path: Path) -> None:
    """Records the [Inf] result: does ``terminate()`` on the launcher alone end the server, without our job?"""
    assert not _health_answers(), "port 5000 is already in use"
    settings = _real_settings(tmp_path)
    command = tts_command(settings, services.uv_tool_dir())
    probe = SystemProbe()
    children: list[int] = []
    # The command is our own, built from the settings; ``launch`` is the same trusted start-up call ``services`` makes.
    launch: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen
    with (tmp_path / "launcher.log").open("wb") as log:
        process = launch(command, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(240):
                if _health_answers():
                    break
                time.sleep(0.25)
            assert _health_answers()
            children = probe.child_pids(process.pid)
            process.terminate()
            process.wait(timeout=10)
            ended = _wait_health_down(5)
            print(f"launcher children={children} terminate_alone_ends_server={ended}")
        finally:
            for pid in children:
                if probe.creation_time(pid) is not None:
                    probe.terminate(pid)
            process.kill()
            process.wait()
    assert _wait_health_down(10), "the server could not be stopped"


# endregion

# region gpu and ollama tests: the VRAM handover on the real models


@pytest.mark.gpu
@pytest.mark.ollama
def test_live_phase_fits_16_gb_review_frees_live() -> None:
    """NFR4: Whisper and the live model fit in 16 GB with the model fully on the GPU; a review model frees them.

    Set ``FEHLERHEFT_TEST_REVIEW_MODEL`` to a pulled model other than the live one to check the handover too.
    """
    smi = probe_nvidia_smi()
    if smi is None:
        pytest.skip("nvidia-smi is not available")
    settings = Settings()
    review_model = os.environ.get("FEHLERHEFT_TEST_REVIEW_MODEL", settings.live_model)
    settings = Settings(review_model=review_model)
    with (
        OllamaChatModel(settings.ollama_url) as chat,
        httpx.Client(trust_env=False) as client,
    ):
        handover = Handover(FasterWhisperTranscriber.from_settings(settings), chat, settings)
        try:
            handover.warm_up(lambda: True)
            loaded = {m.name: m for m in services.loaded_models(client, settings.ollama_url)}
            live = next((m for name, m in loaded.items() if _same_model(name, settings.live_model)), None)
            used = probe_nvidia_smi()
            assert live is not None, f"{settings.live_model} is not loaded after the warm-up: {sorted(loaded)}"
            assert used is not None
            print(f"live {live.name}: size={live.size} size_vram={live.size_vram}; gpu used {used.used_mb} MiB")
            assert used.used_mb <= GPU_BUDGET_MB
            assert live.size_vram == live.size, "Ollama offloaded part of the live model to the CPU"
            if review_model != settings.live_model:
                handover.before_review()
                after = {m.name for m in services.loaded_models(client, settings.ollama_url)}
                freed = probe_nvidia_smi()
                assert freed is not None
                print(f"after before_review: loaded {sorted(after)}; gpu used {freed.used_mb} MiB")
                assert not any(_same_model(name, settings.live_model) for name in after)
                assert freed.used_mb < used.used_mb
        finally:
            handover.before_review()
            chat.unload(settings.live_model)
            chat.unload(review_model)


def _same_model(name: str, wanted: str) -> bool:
    return (name if ":" in name else f"{name}:latest") == (wanted if ":" in wanted else f"{wanted}:latest")


# endregion

"""Tests for ``services``: starting, checking and stopping the Piper server and its whole process tree.

Covers: FR1, FR7, NFR1, NFR2, NFR7

Everything is injected (``popen``, health, clock, process probe, ``win32`` stand-in, pid file), so nothing real is
started. The ``tts``-marked tests at the end start the real Piper server and are excluded by default.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from fehlerheft import services
from fehlerheft.config import Settings
from fehlerheft.services import ServiceError, SystemProbe, TtsServer, start_tts, tts_command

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

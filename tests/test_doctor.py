"""Tests for the doctor checks.

Covers: FR1, FR7, FR7.4, NFR2, NFR4, NFR7
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from fehlerheft import cli, config, doctor
from fehlerheft.doctor import CheckResult, Status
from fehlerheft.models.chat import ModelError
from fehlerheft.models.stt import DEFAULT_WHISPER_MODEL
from fehlerheft.services import ServiceError

# region Test helpers

_GB = 1024**3
_GPU_NAMES = [
    "CUDA devices",
    "CUDA runtime DLLs",
    f"Whisper model {DEFAULT_WHISPER_MODEL}",
    "Benchmark recordings",
    "Piper voice file",
]
_PIPER_NAMES = ["Piper tool"]


def _piper(exe: Path) -> Callable[[], list[str]]:
    return lambda: [str(exe), "-m", "piper_tts.http_server"]


def _client(
    handler: httpx.MockTransport | None = None, tags: list[str] | None = None, seen: list[httpx.Request] | None = None
) -> httpx.Client:
    def respond(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, json={"models": [{"name": n} for n in tags or []]})

    return httpx.Client(transport=handler or httpx.MockTransport(respond))


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


# endregion

# region check_python


def test_check_python_windows_11_ok() -> None:
    assert doctor.check_python((3, 12), "Windows", "11").status is Status.OK


def test_check_python_linux_ok() -> None:
    assert doctor.check_python((3, 13), "Linux", "6.1").status is Status.OK


def test_check_python_windows_10_warns() -> None:
    result = doctor.check_python((3, 12), "Windows", "10")
    assert result.status is Status.WARN
    assert "Windows 11" in result.fix


def test_check_python_old_version_fails() -> None:
    result = doctor.check_python((3, 11), "Linux", "6.1")
    assert result.status is Status.FAIL
    assert "3.12" in result.fix


def test_check_python_unsupported_platform_fails() -> None:
    assert doctor.check_python((3, 12), "Darwin", "24").status is Status.FAIL


def test_check_python_defaults_use_running_interpreter() -> None:
    result = doctor.check_python()
    assert result.status is Status.OK
    assert f"Python {sys.version_info.major}.{sys.version_info.minor}" in result.detail


# endregion

# region check_ollama


def test_check_ollama_models_pulled_ok() -> None:
    results = doctor.check_ollama(_client(tags=["qwen3:8b", "llama3:latest"]), "http://x", ["qwen3:8b", "llama3"])
    assert [r.status for r in results] == [Status.OK, Status.OK, Status.OK]


def test_check_ollama_requests_api_tags() -> None:
    seen: list[httpx.Request] = []
    doctor.check_ollama(_client(seen=seen), "http://x", [])
    assert [r.url.path for r in seen] == ["/api/tags"]


def test_check_ollama_trailing_slash_url_requests_api_tags() -> None:
    seen: list[httpx.Request] = []
    doctor.check_ollama(_client(seen=seen), "http://x/", [])
    assert [str(r.url) for r in seen] == ["http://x/api/tags"]


def test_check_ollama_untagged_name_does_not_match_other_tag() -> None:
    results = doctor.check_ollama(_client(tags=["qwen3:8b"]), "http://x", ["qwen3"])
    assert results[1].status is Status.FAIL


def test_check_ollama_untagged_pulled_matches_latest_only() -> None:
    results = doctor.check_ollama(_client(tags=["llama3:latest"]), "http://x", ["llama3", "llama3:8b"])
    assert [r.status for r in results[1:]] == [Status.OK, Status.FAIL]


def test_check_ollama_model_missing_fails_with_pull_fix() -> None:
    results = doctor.check_ollama(_client(tags=["a:1"]), "http://x", ["qwen3:8b"])
    assert results[0].status is Status.OK
    assert results[1].status is Status.FAIL
    assert results[1].fix == "ollama pull qwen3:8b"


def test_check_ollama_unreachable_fails() -> None:
    results = doctor.check_ollama(_client(httpx.MockTransport(_refuse)), "http://x", ["m"])
    assert len(results) == 1
    assert results[0].status is Status.FAIL
    assert "http://x" in results[0].fix


def test_check_ollama_http_error_status_fails() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    assert doctor.check_ollama(_client(transport), "http://x", [])[0].status is Status.FAIL


def test_check_ollama_malformed_reply_fails() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"nope": 1}))
    result = doctor.check_ollama(_client(transport), "http://x", [])[0]
    assert result.status is Status.FAIL
    assert "unexpected" in result.detail


def test_check_ollama_non_json_reply_fails() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>"))
    assert doctor.check_ollama(_client(transport), "http://x", [])[0].status is Status.FAIL


# endregion

# region check_tts


def test_check_tts_reachable_ok() -> None:
    assert doctor.check_tts(_client(), "http://x").status is Status.OK


def test_check_tts_error_status_still_reachable() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    assert doctor.check_tts(_client(transport), "http://x").status is Status.OK


def test_check_tts_server_down_warns_serve_starts_it() -> None:
    result = doctor.check_tts(_client(httpx.MockTransport(_refuse)), "http://x")
    assert result.status is Status.WARN
    assert result.fix
    assert "fehlerheft serve" in result.fix


# endregion

# region check_piper_tool


def test_check_piper_tool_installed_ok(tmp_path: Path) -> None:
    exe = tmp_path / "python.exe"
    exe.write_bytes(b"x")
    assert doctor.check_piper_tool(_piper(exe)).status is Status.OK


def test_check_piper_tool_missing_fails_with_install_fix(tmp_path: Path) -> None:
    result = doctor.check_piper_tool(_piper(tmp_path / "missing.exe"))
    assert result.status is Status.FAIL
    assert 'uv tool install "piper-tts[http]"' in result.fix


def test_check_piper_tool_uv_missing_fails_with_install_fix() -> None:
    def no_uv() -> list[str]:
        msg = "uv was not found"
        raise ServiceError(msg)

    result = doctor.check_piper_tool(no_uv)
    assert result.status is Status.FAIL
    assert "uv was not found" in result.detail
    assert "uv tool install" in result.fix


def test_check_piper_tool_command_on_path_ok() -> None:
    assert doctor.check_piper_tool(lambda: [sys.executable]).status is Status.OK


# endregion

# region check_disk


def test_check_disk_enough_space_ok(tmp_path: Path) -> None:
    assert doctor.check_disk(tmp_path, lambda p: 50 * _GB).status is Status.OK


def test_check_disk_low_space_fails(tmp_path: Path) -> None:
    result = doctor.check_disk(tmp_path, lambda p: 1 * _GB)
    assert result.status is Status.FAIL
    assert "1.0 GB" in result.detail


def test_check_disk_missing_folder_measures_nearest_parent(tmp_path: Path) -> None:
    seen: list[Path] = []

    def probe(path: Path) -> int:
        seen.append(path)
        return 50 * _GB

    doctor.check_disk(tmp_path / "a" / "b", probe)
    assert seen == [tmp_path]


def test_check_disk_defaults_measure_real_disk() -> None:
    result = doctor.check_disk(min_gb=0)
    assert result.status is Status.OK
    match = re.match(r"([\d.]+) GB free", result.detail)
    assert match
    assert float(match.group(1)) > 0


# endregion

# region check_cuda


def test_check_cuda_device_visible_ok() -> None:
    result = doctor.check_cuda(lambda: 1)
    assert result.status is Status.OK
    assert "1 CUDA device" in result.detail


def test_check_cuda_no_device_fails_with_driver_fix() -> None:
    result = doctor.check_cuda(lambda: 0)
    assert result.status is Status.FAIL
    assert "driver" in result.fix


def test_check_cuda_import_error_fails_with_python_fix() -> None:
    def missing() -> int:
        msg = "No module named 'ctranslate2'"
        raise ImportError(msg)

    result = doctor.check_cuda(missing)
    assert result.status is Status.FAIL
    assert "3.12" in result.fix


def test_check_cuda_probe_error_fails() -> None:
    def broken() -> int:
        msg = "driver too old"
        raise RuntimeError(msg)

    result = doctor.check_cuda(broken)
    assert result.status is Status.FAIL
    assert "driver too old" in result.detail


def test_check_cuda_default_probe_uses_ctranslate2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=lambda: 2))
    assert doctor.check_cuda().detail.startswith("2 ")


def test_check_cuda_default_probe_registers_dll_dir_before_import(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    fake = SimpleNamespace(get_cuda_device_count=lambda: events.append("count") or 1)

    def register() -> None:
        events.append("register")
        # The fake appears only now, so the import succeeds only if it runs after registration.
        monkeypatch.setitem(sys.modules, "ctranslate2", fake)

    monkeypatch.delitem(sys.modules, "ctranslate2", raising=False)
    monkeypatch.setattr("fehlerheft.doctor.register_cublas_dll_dir", register)
    assert doctor.check_cuda().status is Status.OK
    assert events == ["register", "count"]


def test_check_cuda_default_probe_missing_package_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "ctranslate2", None)  # makes ``import ctranslate2`` raise ImportError
    assert doctor.check_cuda().status is Status.FAIL


# endregion

# region check_cuda_dlls


def test_check_cuda_dlls_loadable_ok() -> None:
    loaded: list[str] = []
    result = doctor.check_cuda_dlls(loaded.append, "Windows", lambda: None)
    assert result.status is Status.OK
    assert loaded == ["cublas64_12.dll", "cublasLt64_12.dll"]


def test_check_cuda_dlls_registers_dll_dir_before_loading() -> None:
    events: list[str] = []
    doctor.check_cuda_dlls(events.append, "Windows", lambda: events.append("register"))
    assert events[0] == "register"


def test_check_cuda_dlls_missing_fails_with_uv_sync_fix() -> None:
    def load(name: str) -> None:
        if name.startswith("cublasLt"):
            raise OSError(name)

    result = doctor.check_cuda_dlls(load, "Windows", lambda: None)
    assert result.status is Status.FAIL
    assert "cublasLt64_12.dll" in result.detail
    assert "cublas64_12.dll" not in result.detail
    assert "uv sync" in result.fix


def test_check_cuda_dlls_linux_not_checked() -> None:
    def never(name: str) -> None:
        raise AssertionError(name)

    assert doctor.check_cuda_dlls(never, "Linux", lambda: None).status is Status.OK


def test_check_cuda_dlls_default_system_uses_real_platform() -> None:
    assert doctor.check_cuda_dlls(lambda name: None).status is Status.OK


def test_check_cuda_dlls_preload_error_fails_with_message() -> None:
    def register() -> None:
        msg = "cublas64_12.dll is missing from somewhere"
        raise ModelError(msg)

    result = doctor.check_cuda_dlls(lambda name: None, "Windows", register)
    assert result.status is Status.FAIL
    assert "is missing from" in result.detail
    assert "uv sync" in result.fix


# endregion

# region check_whisper_model


def _cache_model(root: Path, with_snapshot: bool = True) -> None:
    snapshots = root / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" / "snapshots"
    snapshots.mkdir(parents=True)
    if with_snapshot:
        (snapshots / "abc123").mkdir()


def test_check_whisper_model_cached_ok(tmp_path: Path) -> None:
    _cache_model(tmp_path)
    assert doctor.check_whisper_model(tmp_path).status is Status.OK


def test_check_whisper_model_absent_warns_about_download(tmp_path: Path) -> None:
    result = doctor.check_whisper_model(tmp_path)
    assert result.status is Status.WARN
    assert "downloads" in result.fix


def test_check_whisper_model_empty_snapshots_warns(tmp_path: Path) -> None:
    _cache_model(tmp_path, with_snapshot=False)
    assert doctor.check_whisper_model(tmp_path).status is Status.WARN


def test_check_whisper_model_default_cache_follows_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cache_model(tmp_path / "hub")
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    assert doctor.check_whisper_model().status is Status.OK
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "other"))
    assert doctor.check_whisper_model().status is Status.WARN
    monkeypatch.delenv("HF_HUB_CACHE")
    monkeypatch.delenv("HF_HOME")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    assert str(tmp_path / "home") in doctor.check_whisper_model().detail


# endregion

# region check_voice_file


def test_check_voice_file_present_ok(tmp_path: Path) -> None:
    voice = tmp_path / "de.onnx"
    voice.write_bytes(b"x")
    (tmp_path / "de.onnx.json").write_bytes(b"x")
    assert doctor.check_voice_file(voice).status is Status.OK


def test_check_voice_file_without_json_fails(tmp_path: Path) -> None:
    voice = tmp_path / "de_DE-x.onnx"
    voice.write_bytes(b"x")

    result = doctor.check_voice_file(voice)

    assert result.status is Status.FAIL
    assert result.detail == f"not found: {voice}.json"
    assert "piper_tts.download_voices de_DE-x" in result.fix


def test_check_voice_file_missing_fails_with_download_fix(tmp_path: Path) -> None:
    result = doctor.check_voice_file(tmp_path / "de_DE-x.onnx")
    assert result.status is Status.FAIL
    assert "piper_tts.download_voices de_DE-x" in result.fix
    assert str(tmp_path) in result.fix


def test_default_voice_file_joins_voice_dir_and_voice(tmp_path: Path) -> None:
    settings = config.Settings(voice_dir=tmp_path, tts_voice="v")
    assert doctor.default_voice_file(settings) == tmp_path / "v.onnx"


# endregion

# region check_offered_voices

_KERSTIN = "de_DE-kerstin-medium"


def _voice_settings(tmp_path: Path, **values: str) -> config.Settings:
    return config.Settings(config_dir=tmp_path / "config", voice_dir=tmp_path / "voices", **values)


def _install(tmp_path: Path, name: str) -> None:
    (tmp_path / "voices").mkdir(exist_ok=True)
    (tmp_path / "voices" / f"{name}.onnx").write_bytes(b"x")
    (tmp_path / "voices" / f"{name}.onnx.json").write_bytes(b"x")


def test_check_offered_voices_missing_is_information_with_download(tmp_path: Path) -> None:
    (result,) = doctor.check_offered_voices(_voice_settings(tmp_path), lambda: "1.9.2")

    assert (result.name, result.status) == (f"Voice {_KERSTIN}", Status.INFO)
    assert "not installed" in result.detail
    assert "Piper 1.5" not in result.detail
    assert f"piper_tts.download_voices {_KERSTIN}" in result.fix
    assert str(tmp_path / "voices") in result.fix
    assert not doctor.has_failure([result])
    report = doctor.format_report([result])
    assert "[INFO] Voice" in report
    assert "fix: Download it with" in report
    assert "0 failed, 0 warning(s)" in report


def test_check_offered_voices_installed_ok(tmp_path: Path) -> None:
    _install(tmp_path, _KERSTIN)

    (result,) = doctor.check_offered_voices(_voice_settings(tmp_path), lambda: "1.9.2")

    assert (result.status, result.detail, result.fix) == (Status.OK, "installed", "")


@pytest.mark.parametrize("installed", [True, False])
def test_check_offered_voices_old_piper_says_upgrade(tmp_path: Path, installed: bool) -> None:
    if installed:
        _install(tmp_path, _KERSTIN)

    (result,) = doctor.check_offered_voices(_voice_settings(tmp_path), lambda: "1.4.2")

    assert result.status is Status.INFO
    assert "needs Piper 1.5 or newer, 1.4.2 is installed" in result.detail
    assert "uv tool upgrade piper-tts" in result.fix
    assert ("download_voices" in result.fix) is not installed


def test_check_offered_voices_leaves_tts_voice_to_voice_file_check(tmp_path: Path) -> None:
    results = doctor.check_offered_voices(_voice_settings(tmp_path, tts_voice=_KERSTIN), lambda: None)

    assert [r.name for r in results] == ["Voice de_DE-thorsten-high"]


def test_check_offered_voices_old_piper_for_tts_voice_warns(tmp_path: Path) -> None:
    results = doctor.check_offered_voices(_voice_settings(tmp_path, tts_voice=_KERSTIN), lambda: "1.4.2")

    result = next(r for r in results if r.name == f"Voice {_KERSTIN}")
    assert result.status is Status.WARN
    assert "needs Piper 1.5 or newer, 1.4.2 is installed" in result.detail
    assert result.fix == "Stop Fehlerheft, run `uv tool upgrade piper-tts`, then start it again."


@pytest.mark.parametrize("installed", [True, False])
def test_check_english_voice_missing_is_information(tmp_path: Path, installed: bool) -> None:
    if installed:
        _install(tmp_path, "en_GB-cori-high")

    result = doctor.check_english_voice(_voice_settings(tmp_path))

    assert result.status is (Status.OK if installed else Status.INFO)
    assert ("download_voices en_GB-cori-high" in result.fix) is not installed


def test_check_offered_voices_language_without_file_is_silent(tmp_path: Path) -> None:
    settings = _voice_settings(tmp_path, language="xx")

    assert doctor.check_offered_voices(settings, lambda: None) == []


def test_check_offered_voices_bad_file_warns(tmp_path: Path) -> None:
    folder = tmp_path / "config" / "languages" / "de"
    folder.mkdir(parents=True)
    (folder / "voices.toml").write_text("nonsense", encoding="utf-8")

    (result,) = doctor.check_offered_voices(_voice_settings(tmp_path), lambda: None)

    assert result.status is Status.WARN
    assert "voices.toml" in result.detail


# endregion

# region check_benchmark_recordings


def test_check_benchmark_recordings_none_says_where(tmp_path: Path) -> None:
    result = doctor.check_benchmark_recordings(tmp_path / "recordings")

    assert result.status is Status.OK
    assert str(tmp_path / "recordings") in result.detail
    assert result.detail.startswith("none")


def test_check_benchmark_recordings_present_counts_them(tmp_path: Path) -> None:
    (tmp_path / "01.wav").write_bytes(b"")
    (tmp_path / "01.txt").write_text("Ich [habe] Hunger.", encoding="utf-8")

    result = doctor.check_benchmark_recordings(tmp_path)

    assert result.status is Status.OK
    assert "1 private recording" in result.detail


# endregion

# region run_checks


def test_run_checks_lists_every_check_in_order() -> None:
    results = doctor.run_checks(
        _client(tags=["m:1"]), "http://o", "http://t", ["m:1"], piper_command=_piper(Path("none"))
    )
    names = [r.name for r in results]
    assert names == [
        "Python and platform",
        "Ollama",
        "Model m:1",
        *_PIPER_NAMES,
        "TTS server",
        "Disk space",
        *_GPU_NAMES,
    ]


def test_run_checks_missing_tts_voice_fails_beside_offered_voices(tmp_path: Path) -> None:
    settings = _voice_settings(tmp_path)

    results = doctor.run_checks(
        _client(),
        voice_file=doctor.default_voice_file(settings),
        piper_command=_piper(Path("none")),
        offered_voices_of=settings,
    )

    assert [(r.name, r.status) for r in results[-3:]] == [
        ("Piper voice file", Status.FAIL),
        (f"Voice {_KERSTIN}", Status.INFO),
        ("English voice en_GB-cori-high", Status.INFO),
    ]


def test_run_checks_no_models_checks_only_reachability() -> None:
    names = [r.name for r in doctor.run_checks(_client(), piper_command=_piper(Path("none")))]
    assert names == ["Python and platform", "Ollama", *_PIPER_NAMES, "TTS server", "Disk space", *_GPU_NAMES]


# endregion

# region format_report


def test_format_report_prints_fix_only_for_non_ok() -> None:
    text = doctor.format_report([
        CheckResult("A", Status.OK, "fine", "unused"),
        CheckResult("B", Status.FAIL, "broken", "do this"),
    ])
    assert "[OK  ] A: fine" in text
    assert "[FAIL] B: broken" in text
    assert "fix: do this" in text
    assert "unused" not in text
    assert "2 checks: 1 failed, 0 warning(s)." in text


# endregion

# region has_failure


@pytest.mark.parametrize(("status", "expected"), [(Status.OK, False), (Status.WARN, False), (Status.FAIL, True)])
def test_has_failure_status_only_fail_counts(status: Status, expected: bool) -> None:
    assert doctor.has_failure([CheckResult("A", status, "")]) is expected


# endregion

# region make_client


def test_make_client_has_short_timeout() -> None:
    with doctor.make_client() as client:
        assert client.timeout.connect == 3.0


# endregion

# region _load_dll


def test_load_dll_system_library_loads() -> None:
    if sys.platform != "win32":
        pytest.skip("plain LoadLibrary is Windows only")
    doctor._load_dll("kernel32.dll")


def test_load_dll_non_windows_raises_os_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="only loadable on Windows"):
        doctor._load_dll("cublas64_12.dll")


def test_load_dll_unknown_name_raises_os_error() -> None:
    with pytest.raises(OSError):
        doctor._load_dll("fehlerheft_no_such_library.dll")


# endregion


# region doctor options


def test_doctor_tts_options_default_from_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_text(
        'tts_url = "http://127.0.0.1:6000"\ntts_voice = "v1"\nvoice_dir = "' + tmp_path.as_posix() + '/vx"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    seen: list[tuple[object, ...]] = []

    def fake_run(client: httpx.Client, *args: object) -> list[CheckResult]:
        seen.append(args)
        return []

    monkeypatch.setattr(doctor, "run_checks", fake_run)
    cli.main(["doctor"])
    assert seen[0][1] == "http://127.0.0.1:6000"
    assert seen[0][3] == tmp_path / "vx" / "v1.onnx"
    assert isinstance(seen[0][5], config.Settings)  # the offered voices are reported for these settings
    assert seen[0][5].tts_voice == "v1"
    assert seen[0][6] == seen[0][5].data_dir / "eval" / "recordings"


# endregion

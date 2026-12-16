"""Tests for the doctor checks.

Covers: FR7, NFR2, NFR7
"""

from __future__ import annotations

from pathlib import Path

import httpx

from fehlerheft import doctor
from fehlerheft.doctor import CheckResult, Status

# region Test helpers

_GB = 1024**3


def _client(handler: httpx.MockTransport | None = None, tags: list[str] | None = None) -> httpx.Client:
    def respond(request: httpx.Request) -> httpx.Response:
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
    assert doctor.check_python().name == "Python and platform"


# endregion

# region check_ollama


def test_check_ollama_models_pulled_ok() -> None:
    results = doctor.check_ollama(_client(tags=["qwen3:8b", "llama3:latest"]), "http://x", ["qwen3:8b", "llama3"])
    assert [r.status for r in results] == [Status.OK, Status.OK, Status.OK]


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


def test_check_tts_unreachable_warns_not_fails() -> None:
    result = doctor.check_tts(_client(httpx.MockTransport(_refuse)), "http://x")
    assert result.status is Status.WARN
    assert result.fix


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
    assert doctor.check_disk(min_gb=0).status is Status.OK


# endregion

# region run_checks


def test_run_checks_lists_every_check_in_order() -> None:
    results = doctor.run_checks(_client(tags=["m:1"]), "http://o", "http://t", ["m:1"])
    names = [r.name for r in results]
    assert names == ["Python and platform", "Ollama", "Model m:1", "TTS server", "Disk space"]


def test_run_checks_no_models_checks_only_reachability() -> None:
    assert len(doctor.run_checks(_client())) == 4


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


def test_has_failure_warnings_do_not_count() -> None:
    assert not doctor.has_failure([CheckResult("A", Status.WARN, "")])
    assert doctor.has_failure([CheckResult("A", Status.FAIL, "")])


# endregion

# region make_client


def test_make_client_has_short_timeout() -> None:
    with doctor.make_client() as client:
        assert client.timeout.connect == 3.0


# endregion

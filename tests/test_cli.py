"""Tests for the command-line entry point.

Covers: FR1, FR7, NFR1, NFR2, NFR7
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from fehlerheft import cli, config, doctor, eval_live, eval_stt
from fehlerheft.doctor import CheckResult, Status
from fehlerheft.models import FasterWhisperTranscriber

# region Test helpers


class _Calls:
    def __init__(self, results: list[CheckResult]) -> None:
        self.results = results
        self.args: tuple[object, ...] = ()

    def run(self, client: httpx.Client, *args: object) -> list[CheckResult]:
        self.args = args
        return self.results


def _patch(monkeypatch: pytest.MonkeyPatch, results: list[CheckResult]) -> _Calls:
    calls = _Calls(results)
    monkeypatch.setattr(doctor, "run_checks", calls.run)
    return calls


# endregion

# region main


def test_main_doctor_all_ok_exit_zero(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _patch(monkeypatch, [CheckResult("A", Status.OK, "fine")])
    assert cli.main(["doctor"]) == 0
    assert "[OK  ] A: fine" in capsys.readouterr().out


def test_main_doctor_warning_exit_zero(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _patch(monkeypatch, [CheckResult("A", Status.WARN, "meh", "try")])
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "[WARN] A: meh" in out
    assert "fix: try" in out


def test_main_doctor_failure_exit_nonzero(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _patch(monkeypatch, [CheckResult("A", Status.FAIL, "bad", "fix it")])
    assert cli.main(["doctor"]) != 0
    assert "fix: fix it" in capsys.readouterr().out


def test_main_doctor_defaults_passed_to_checks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    calls = _patch(monkeypatch, [])
    cli.main(["doctor"])
    # Both roles default to one model, so it is checked once.
    assert calls.args[:3] == (doctor.DEFAULT_OLLAMA_URL, config.DEFAULT_TTS_URL, ["gemma4:12b"])
    assert isinstance(calls.args[3], Path)
    assert calls.args[3].name == f"{config.DEFAULT_TTS_VOICE}.onnx"


def test_main_doctor_options_passed_to_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch(monkeypatch, [])
    cli.main([
        "doctor",
        "--ollama-url",
        "http://localhost:1",
        "--tts-url",
        "http://t",
        "--model",
        "a",
        "--model",
        "b",
        "--voice-file",
        "v.onnx",
    ])
    assert calls.args[:4] == ("http://localhost:1", "http://t", ["a", "b"], Path("v.onnx"))


def test_main_doctor_unreachable_services_exit_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(doctor, "make_client", lambda: httpx.Client(transport=httpx.MockTransport(refuse)))
    assert cli.main(["doctor"]) != 0
    out = capsys.readouterr().out
    assert "[FAIL] Ollama" in out
    assert "fix:" in out


def test_main_ollama_url_off_this_computer_refused(capsys: pytest.CaptureFixture[str]) -> None:
    # NFR1: transcripts must not be sent to another machine.
    with pytest.raises(SystemExit) as exc:
        cli.main(["doctor", "--ollama-url", "http://192.168.1.5:11434"])
    assert exc.value.code == 2
    assert "127.0.0.1 or localhost" in capsys.readouterr().err


def test_main_no_command_exits_with_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2
    assert "usage" in capsys.readouterr().err


def test_main_doctor_help_lists_options(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["doctor", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--ollama-url" in out
    assert "--model" in out
    assert "--voice-file" in out


def _record_from_settings(monkeypatch: pytest.MonkeyPatch) -> list[config.Settings]:
    """Make ``from_settings`` record the settings it was given and return a real, unloaded adapter."""
    seen: list[config.Settings] = []
    real = FasterWhisperTranscriber.from_settings

    def record(settings: config.Settings) -> FasterWhisperTranscriber:
        seen.append(settings)
        return real(settings)

    monkeypatch.setattr(FasterWhisperTranscriber, "from_settings", staticmethod(record))
    return seen


def test_main_eval_stt_transcriber_from_whisper_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FEHLERHEFT_WHISPER_MODEL", "tiny")
    seen = _record_from_settings(monkeypatch)
    received: list[object] = []

    def fake_evaluate(folder: Path, transcriber: object = None) -> eval_stt.Report:
        received.append(transcriber)
        return eval_stt.Report()

    monkeypatch.setattr(eval_stt, "evaluate", fake_evaluate)
    cli.main(["eval-stt", str(tmp_path)])
    assert [s.whisper_model for s in seen] == ["tiny"]
    assert isinstance(received[0], FasterWhisperTranscriber)


def test_main_eval_live_transcriber_from_whisper_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FEHLERHEFT_WHISPER_MODEL", "tiny")
    seen = _record_from_settings(monkeypatch)
    received: list[eval_live.Seams | None] = []

    def fake_evaluate(*args: object, seams: eval_live.Seams | None = None, **kwargs: object) -> eval_live.Report:
        received.append(seams)
        return eval_live.Report()

    monkeypatch.setattr(eval_live, "evaluate", fake_evaluate)
    cli.main(["eval-live", str(tmp_path)])
    assert [s.whisper_model for s in seen] == ["tiny"]
    assert received[0] is not None
    assert isinstance(received[0].transcriber, FasterWhisperTranscriber)


# endregion

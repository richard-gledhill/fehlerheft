"""Tests for ``fehlerheft eval-live``.

Covers: NFR3, NFR4, FR7.1
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import FakeChatModel, FakeTranscriber

from fehlerheft import cli, config, eval_live
from fehlerheft.eval_live import GpuMemory, Seams, evaluate, format_report, parse_nvidia_smi, to_json
from fehlerheft.models import ModelError

# region Test helpers

_GB = 1024**3


class _Clock:
    """Advances by the next queued step (seconds) on every second reading, so each timed span is one step."""

    def __init__(self, spans_s: list[float]) -> None:
        self._spans = list(spans_s)
        self._now = 0.0
        self._start = True

    def __call__(self) -> float:
        if self._start:
            self._start = False
            return self._now
        self._start = True
        self._now += self._spans.pop(0)
        return self._now


@dataclass
class _LogChat(FakeChatModel):
    """FakeChatModel that also logs chats and unloads in one list, to check their order."""

    log: list[str] = field(default_factory=list)

    def chat(self, messages: Any, *, model: str, schema: Any = None, keep_alive: Any = None, think: Any = False) -> str:
        self.log.append(f"chat:{model}")
        return super().chat(messages, model=model, schema=schema, keep_alive=keep_alive, think=think)

    def unload(self, model: str) -> None:
        self.log.append(f"unload:{model}")
        super().unload(model)


def _folder(tmp_path: Path, names: tuple[str, ...] = ("01.wav", "02.wav")) -> Path:
    for name in names:
        (tmp_path / name).write_bytes(b"")
    return tmp_path


def _ps_client(models: list[dict[str, Any]] | int = 200, tags: list[dict[str, Any]] | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": tags or []})
        assert request.url.path == "/api/ps"
        if isinstance(models, int):
            return httpx.Response(models, text="boom")
        return httpx.Response(200, json={"models": models})

    return httpx.Client(transport=httpx.MockTransport(handler))


def _run(
    folder: Path,
    models: list[str],
    *,
    turns: int = 3,
    ps: list[dict[str, Any]] | int | None = None,
    tags: list[dict[str, Any]] | None = None,
    gpu: GpuMemory | None = None,
    think: bool | str = False,
    spans_s: list[float] | None = None,
    chat: FakeChatModel | None = None,
    stt: FakeTranscriber | None = None,
) -> eval_live.Report:
    stt = stt or FakeTranscriber(elapsed_ms=100.0)
    chat = chat or FakeChatModel()
    stt.queue(*["hallo"] * (turns * len(models)))
    chat.queue(*["antwort"] * (turns * len(models)))
    if ps is None:
        ps = [{"name": m, "size_vram": 4 * _GB} for m in models]
    seams = Seams(
        transcriber=stt,
        chat=chat,
        client=_ps_client(ps, tags),
        gpu_probe=lambda: gpu,
        clock=_Clock(spans_s or [1.0] * (turns * len(models))),
    )
    return evaluate(folder, models, turns=turns, think=think, seams=seams)


# endregion

# region evaluate


def test_evaluate_cold_turn_excluded_from_stats(tmp_path: Path) -> None:
    # Spans 10 s (cold), then 0.2, 0.4, 0.3 s of model time; STT is 100 ms every turn.
    report = _run(_folder(tmp_path), ["m"], turns=4, spans_s=[10.0, 0.2, 0.4, 0.3])
    result = report.models[0]
    assert result.cold is not None
    assert result.cold.llm_ms == pytest.approx(10_000)
    assert [round(t.llm_ms) for t in result.warm] == [200, 400, 300]
    stats = json.loads(to_json(report))["models"][0]["summary"]
    assert stats["llm_ms"] == {"median": pytest.approx(300), "max": pytest.approx(400)}
    assert stats["stt_ms"] == {"median": pytest.approx(100), "max": pytest.approx(100)}
    assert stats["stt_llm_ms"] == {"median": pytest.approx(400), "max": pytest.approx(500)}


def test_evaluate_turns_cycle_through_recordings(tmp_path: Path) -> None:
    stt = FakeTranscriber()
    _run(_folder(tmp_path), ["m"], turns=3, stt=stt)
    assert [p.name for p in stt.paths] == ["01.wav", "02.wav", "01.wav"]


def test_evaluate_sends_placeholder_prompt_and_transcript(tmp_path: Path) -> None:
    chat = FakeChatModel()
    _run(_folder(tmp_path), ["m"], turns=1, chat=chat)
    messages = chat.calls[0].messages
    assert messages[0] == {"role": "system", "content": eval_live.PLACEHOLDER_SYSTEM_PROMPT}
    assert messages[1] == {"role": "user", "content": "hallo"}


def test_evaluate_models_unloaded_in_order(tmp_path: Path) -> None:
    chat = _LogChat()
    _run(_folder(tmp_path), ["a", "b"], turns=2, chat=chat)
    assert chat.log == ["chat:a", "chat:a", "unload:a", "chat:b", "chat:b", "unload:b"]


def test_evaluate_model_error_reported_and_next_model_runs(tmp_path: Path) -> None:
    chat = _LogChat()
    stt = FakeTranscriber()
    stt.queue("x", "y", "z")
    chat.queue(ModelError("no such model"), "ok", "ok")
    seams = Seams(
        transcriber=stt, chat=chat, client=_ps_client([{"name": "b", "size_vram": _GB}]), gpu_probe=lambda: None
    )
    report = evaluate(_folder(tmp_path), ["a", "b"], turns=2, seams=seams)
    assert report.models[0].problems == ["no such model"]
    assert report.models[1].cold is not None
    assert chat.unloaded == ["a", "b"]


def test_evaluate_unload_failure_reported(tmp_path: Path) -> None:
    class _Stuck(FakeChatModel):
        def unload(self, model: str) -> None:
            msg = "unload refused"
            raise ModelError(msg)

    report = _run(_folder(tmp_path), ["m"], turns=1, chat=_Stuck())
    assert "could not unload m: unload refused" in report.models[0].problems


def test_evaluate_no_audio_reports_problem(tmp_path: Path) -> None:
    report = _run(tmp_path, ["m"], turns=1)
    assert report.models == []
    assert "no audio files" in report.problems[0]


def test_evaluate_default_chat_model_gets_no_short_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The 10 s client is for /api/ps only; chat calls (cold model load) must keep the adapter's own timeout.
    built: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    class _Recorder(FakeChatModel):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__()
            built.append((args, kwargs))
            self.queue("ok")

        def __enter__(self) -> _Recorder:
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

    monkeypatch.setattr(eval_live, "OllamaChatModel", _Recorder)
    stt = FakeTranscriber()
    stt.queue("hallo")
    seams = Seams(transcriber=stt, client=_ps_client([{"name": "m", "size_vram": _GB}]), gpu_probe=lambda: None)
    evaluate(_folder(tmp_path), ["m"], turns=1, ollama_url="http://host:1", seams=seams)
    assert built == [(("http://host:1",), {})]


def test_evaluate_zero_turns_reports_problem(tmp_path: Path) -> None:
    seams = Seams(transcriber=FakeTranscriber(), chat=FakeChatModel(), client=_ps_client(), gpu_probe=lambda: None)
    report = evaluate(_folder(tmp_path), ["m"], turns=0, seams=seams)
    assert report.models == []
    assert "--turns" in report.problems[0]


# endregion

# region VRAM and GPU memory


def test_evaluate_ollama_vram_converted_to_gb(tmp_path: Path) -> None:
    ps = [{"name": "other:1b", "size_vram": _GB}, {"name": "m:latest", "size_vram": 5 * _GB // 2}]
    report = _run(_folder(tmp_path), ["m"], turns=1, ps=ps)
    assert report.models[0].ollama_vram_gb == pytest.approx(2.5)


def test_evaluate_ollama_total_and_gpu_part_both_read(tmp_path: Path) -> None:
    ps = [{"name": "m:latest", "size": 20 * _GB, "size_vram": 12 * _GB}]
    report = _run(_folder(tmp_path), ["m"], turns=1, ps=ps, tags=[{"name": "m:latest", "size": 17 * _GB}])
    result = report.models[0]
    assert (result.ollama_size_gb, result.ollama_vram_gb, result.disk_gb) == (20.0, 12.0, 17.0)
    text = format_report(report, 1)
    assert "total 20.0 GB, on GPU (size_vram) 12.0 GB; size on disk 17.0 GB" in text
    assert "partly on the CPU: 60% of the model is on the GPU" in text
    assert "probably too low" not in text


def test_format_report_disk_size_unavailable_shows_not_available(tmp_path: Path) -> None:
    ps = [{"name": "m:latest", "size": 20 * _GB, "size_vram": 20 * _GB}]
    report = _run(_folder(tmp_path), ["m"], turns=1, ps=ps, tags=[])

    text = format_report(report, 1)

    assert report.models[0].disk_gb is None
    assert "size on disk not available" in text
    assert "probably too low" not in text


def test_evaluate_ollama_size_below_disk_size_flagged(tmp_path: Path) -> None:
    # What the real server reported for gemma4:12b: 1.4 GB for an 8 GB model, while nvidia-smi showed 11 GB.
    ps = [{"name": "gemma4:12b", "model": "gemma4:12b", "size": 1_455_591_259, "size_vram": 1_455_591_259}]
    report = _run(_folder(tmp_path), ["gemma4:12b"], turns=1, ps=ps, tags=[{"name": "gemma4:12b", "size": 8 * _GB}])
    text = format_report(report, 1)
    assert "total 1.4 GB, on GPU (size_vram) 1.4 GB; size on disk 8.0 GB" in text
    assert "probably too low" in text
    assert "partly on the CPU" not in text


@pytest.mark.parametrize(
    ("asked", "listed"), [("m", "m:latest"), ("m:latest", "m"), ("m:7b", "m:7b"), ("lib/m", "lib/m:latest")]
)
def test_evaluate_ps_name_matching_ignores_implicit_latest_tag(tmp_path: Path, asked: str, listed: str) -> None:
    ps = [{"name": "m:other", "size_vram": _GB}, {"name": listed, "size": 3 * _GB, "size_vram": 3 * _GB}]
    report = _run(_folder(tmp_path), [asked], turns=1, ps=ps)
    assert report.models[0].ollama_vram_gb == pytest.approx(3.0)


def test_evaluate_ps_with_several_loaded_models_picks_the_candidate(tmp_path: Path) -> None:
    ps = [{"name": "old", "size": 9 * _GB, "size_vram": 9 * _GB}, {"name": "new", "size": 2 * _GB, "size_vram": _GB}]
    report = _run(_folder(tmp_path), ["new"], turns=1, ps=ps)
    assert (report.models[0].ollama_size_gb, report.models[0].ollama_vram_gb) == (2.0, 1.0)


def test_evaluate_ps_non_numeric_size_is_not_available(tmp_path: Path) -> None:
    report = _run(_folder(tmp_path), ["m"], turns=1, ps=[{"name": "m", "size": "big", "size_vram": True}])
    assert report.models[0].ollama_size_gb is None
    assert report.models[0].ollama_vram_gb is None


def test_evaluate_think_passed_to_every_turn(tmp_path: Path) -> None:
    chat = FakeChatModel()
    _run(_folder(tmp_path), ["m"], turns=2, chat=chat, think="high")
    assert [call.think for call in chat.calls] == ["high", "high"]


def test_evaluate_think_off_by_default(tmp_path: Path) -> None:
    chat = FakeChatModel()
    _run(_folder(tmp_path), ["m"], turns=1, chat=chat)
    assert chat.calls[0].think is False


def test_evaluate_ps_missing_model_reported(tmp_path: Path) -> None:
    report = _run(_folder(tmp_path), ["m"], turns=1, ps=[])
    assert report.models[0].ollama_vram_gb is None
    assert "does not list m" in report.models[0].problems[0]


def test_evaluate_ps_error_reported_not_fatal(tmp_path: Path) -> None:
    report = _run(_folder(tmp_path), ["m"], turns=1, ps=500)
    assert report.models[0].ollama_vram_gb is None
    assert "/api/ps failed" in report.models[0].problems[0]
    assert report.models[0].cold is not None


@pytest.mark.parametrize(("used_mb", "fits"), [(12_000, True), (16_384, True), (20_000, False)])
def test_evaluate_gpu_memory_checked_against_16_gb(tmp_path: Path, used_mb: float, fits: bool) -> None:
    report = _run(_folder(tmp_path), ["m"], turns=1, gpu=GpuMemory(used_mb, 24_576))
    assert report.models[0].fits_budget is fits


def test_format_report_gpu_missing_says_not_available(tmp_path: Path) -> None:
    text = format_report(_run(_folder(tmp_path), ["m"], turns=2, gpu=None), 2)
    assert "nvidia-smi): not available" in text
    assert "cannot tell" in text
    assert "lower bound" in text
    assert "Ollama memory for the model: total not available, on GPU (size_vram) 4.0 GB" in text


def test_format_report_gpu_present_states_fit(tmp_path: Path) -> None:
    text = format_report(_run(_folder(tmp_path), ["m"], turns=2, gpu=GpuMemory(10_240, 16_384)), 2)
    assert "10.0 GB of 16.0 GB" in text
    assert "fit in 16 GB (NFR4): yes" in text


def test_format_report_single_turn_has_no_warm_stats(tmp_path: Path) -> None:
    text = format_report(_run(_folder(tmp_path), ["m"], turns=1), 1)
    assert "cold turn" in text
    assert "no warm turns" in text


# endregion

# region parse_nvidia_smi and probe


def test_parse_nvidia_smi_first_gpu() -> None:
    assert parse_nvidia_smi("1234, 16384\n10, 8192\n") == GpuMemory(1234.0, 16384.0)


@pytest.mark.parametrize("output", ["", "garbage", "1, 2, 3", "a, b"])
def test_parse_nvidia_smi_unexpected_output_none(output: str) -> None:
    assert parse_nvidia_smi(output) is None


def test_probe_nvidia_smi_not_on_path_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eval_live.shutil, "which", lambda _name: None)
    assert eval_live.probe_nvidia_smi() is None


def test_probe_nvidia_smi_runs_resolved_path(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        seen.update(kwargs, argv=argv)
        return type("Done", (), {"returncode": 0, "stdout": "100, 200\n"})()

    monkeypatch.setattr(eval_live.shutil, "which", lambda _name: "C:/tools/nvidia-smi.exe")
    monkeypatch.setattr(eval_live.subprocess, "run", fake_run)
    assert eval_live.probe_nvidia_smi() == GpuMemory(100.0, 200.0)
    assert seen["executable"] == "C:/tools/nvidia-smi.exe"
    assert "shell" not in seen
    assert "--query-gpu=memory.used,memory.total" in seen["argv"]


def test_probe_nvidia_smi_failure_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: Any, **_k: Any) -> Any:
        raise OSError

    monkeypatch.setattr(eval_live.shutil, "which", lambda _name: "x")
    monkeypatch.setattr(eval_live.subprocess, "run", broken)
    assert eval_live.probe_nvidia_smi() is None


# endregion

# region to_json


def test_to_json_includes_turns_and_fit(tmp_path: Path) -> None:
    data = json.loads(to_json(_run(_folder(tmp_path), ["m"], turns=2, gpu=GpuMemory(1000, 16_384))))
    model = data["models"][0]
    assert model["model"] == "m"
    assert model["fits_16_gb"] is True
    assert len(model["warm"]) == 1
    assert model["ollama_vram_gb"] == pytest.approx(4.0)


# endregion

# region CLI


def _capture(monkeypatch: pytest.MonkeyPatch, report: eval_live.Report) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def fake(folder: Path, models: list[str], **kwargs: Any) -> eval_live.Report:
        seen.update(folder=folder, models=models, **kwargs)
        return report

    monkeypatch.setattr(eval_live, "evaluate", fake)
    return seen


def _good_report() -> eval_live.Report:
    turn = eval_live.Turn("01.wav", "hallo", "hi", 1.0, 2.0)
    return eval_live.Report([eval_live.ModelResult("m", cold=turn)])


def test_main_eval_live_options_passed_and_json_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _capture(monkeypatch, _good_report())
    out = tmp_path / "r.json"
    argv = [
        "eval-live",
        "rec",
        "--model",
        "a",
        "--model",
        "b",
        "--turns",
        "7",
        "--ollama-url",
        "http://localhost:1",
        "--json",
    ]
    assert cli.main([*argv, str(out)]) == 0
    assert seen.pop("seams").transcriber is not None
    assert seen == {
        "folder": Path("rec"),
        "models": ["a", "b"],
        "turns": 7,
        "ollama_url": "http://localhost:1",
        "think": False,
    }
    assert "Model m" in capsys.readouterr().out
    assert json.loads(out.read_text(encoding="utf-8"))["models"][0]["model"] == "m"


def test_main_eval_live_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _capture(monkeypatch, _good_report())
    cli.main(["eval-live", "rec", "--model", "a"])
    assert seen["turns"] == eval_live.DEFAULT_TURNS
    assert seen["ollama_url"] == "http://127.0.0.1:11434"


@pytest.mark.parametrize(("option", "expected"), [("off", False), ("on", True), ("low", "low"), ("medium", "medium")])
def test_main_eval_live_think_option_passed(monkeypatch: pytest.MonkeyPatch, option: str, expected: bool | str) -> None:
    seen = _capture(monkeypatch, _good_report())
    cli.main(["eval-live", "rec", "--model", "a", "--think", option])
    assert seen["think"] == expected


def test_main_eval_live_no_models_run_exit_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    _capture(monkeypatch, eval_live.Report(problems=["rec: no audio files found"]))
    assert cli.main(["eval-live", "rec", "--model", "a"]) == 1


def test_main_eval_live_without_model_uses_configured_live_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    seen = _capture(monkeypatch, _good_report())
    cli.main(["eval-live", "rec"])
    assert seen["models"] == ["gemma4:12b"]


# endregion

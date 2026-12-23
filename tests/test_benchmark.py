"""Tests for ``fehlerheft benchmark``.

Covers: FR7.4, NFR1, NFR3, NFR4, NFR5, NFR6
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import FakeChatModel, FakeSynthesizer, FakeTranscriber

from fehlerheft import benchmark, cli, eval_corrections, eval_live, eval_stt
from fehlerheft.benchmark import BenchmarkError, Options, Seams
from fehlerheft.config import Settings
from fehlerheft.eval_live import GpuMemory
from fehlerheft.models import ChatMessage, ModelError, Transcription
from fehlerheft.services import ServiceError

# region Test helpers

_GB = 1024**3
_SENTENCES = eval_corrections.load_eval_sentences(eval_corrections.DEFAULT_DATA_PATH)
_SCRIPT = [s for s in _SENTENCES if benchmark.bracketed_reference(s) is not None]
_NOW = datetime(2027, 1, 2, 3, 4, 5)


def _item(sentence: str, *spans: str, category: str = "case") -> eval_corrections.EvalSentence:
    mistakes = tuple(eval_corrections.ExpectedMistake(span, ("x",), category) for span in spans)
    return eval_corrections.EvalSentence("t", "A1", sentence, mistakes, ())


class _Echo(FakeTranscriber):
    """Hears exactly the words of the recording's ``.txt``, or a fixed text without one."""

    def transcribe(self, audio_path: Path) -> Transcription:
        self.paths.append(audio_path)
        reference = audio_path.with_suffix(".txt")
        text = reference.read_text(encoding="utf-8") if reference.is_file() else "hallo"
        return Transcription(text.replace("[", "").replace("]", ""), 100.0)


@dataclass
class _Chat(FakeChatModel):
    """Answers any review with no mistakes and any live turn with a greeting; ``down`` models fail."""

    down: set[str] = field(default_factory=set)
    log: list[str] = field(default_factory=list)

    def chat(self, messages: list[ChatMessage], *, model: str, schema: Any = None, **kwargs: Any) -> str:
        self.log.append(f"chat:{model}")
        if model in self.down:
            msg = f"cannot read {Path.home() / 'secret' / 'model.bin'}"
            raise ModelError(msg)
        return '{"mistakes": []}' if schema else "Hallo!"

    def unload(self, model: str) -> None:
        self.log.append(f"unload:{model}")


class _Server:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def stop(self) -> None:
        self.log.append("tts:stop")


def _client(size_vram: int = 4 * _GB) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        models = [{"name": "gemma4:12b", "size": 4 * _GB, "size_vram": size_vram}]
        return httpx.Response(200, json={"models": models})

    return httpx.Client(transport=httpx.MockTransport(handler))


@dataclass
class _World:
    """The fakes of one run."""

    chat: _Chat = field(default_factory=_Chat)
    synthesizer: FakeSynthesizer = field(default_factory=FakeSynthesizer)
    transcribers: dict[str, list[_Echo]] = field(default_factory=dict)
    tts_starts: int = 0
    tts_error: Exception | None = None
    gpu: GpuMemory | None = field(default_factory=lambda: GpuMemory(8000.0, 16000.0))
    lines: list[str] = field(default_factory=list)

    def seams(self) -> Seams:
        def build(name: str) -> _Echo:
            transcriber = _Echo()
            self.transcribers.setdefault(name, []).append(transcriber)
            return transcriber

        def start() -> _Server:
            self.tts_starts += 1
            if self.tts_error is not None:
                raise self.tts_error
            return _Server(self.chat.log)

        return Seams(
            transcriber=build,
            chat=self.chat,
            synthesizer=self.synthesizer,
            start_tts=start,
            client=_client(),
            gpu_probe=lambda: self.gpu,
            now=lambda: _NOW,
            progress=self.lines.append,
        )


def _run(world: _World, options: Options | None = None, settings: Settings | None = None) -> benchmark.Report:
    return benchmark.run(
        settings or Settings(),
        options or Options(),
        ollama_url="http://127.0.0.1:11434",
        think=False,
        seams=world.seams(),
    )


def _recordings(folder: Path, reference: str = "Ich [habe] Hunger.") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "01.wav").write_bytes(b"audio")
    (folder / "01.txt").write_text(reference, encoding="utf-8")
    return folder


def _synthetic_dir(settings: Settings) -> Path:
    return settings.data_dir / "eval" / "synthetic" / settings.tts_voice


# endregion

# region Public API

# region recording_pairs


def test_recording_pairs_counts_only_usable_pairs(tmp_path: Path) -> None:
    _recordings(tmp_path)
    (tmp_path / "02.wav").write_bytes(b"")  # no text
    (tmp_path / "03.wav").write_bytes(b"")
    (tmp_path / "03.txt").write_text("[unclosed", encoding="utf-8")

    assert benchmark.recording_pairs(tmp_path) == 1
    assert benchmark.recording_pairs(tmp_path / "none") == 0


# endregion

# region bracketed_reference


def test_bracketed_reference_marks_each_mistake_in_order() -> None:
    item = _item("Ich habe nach Hause gegangen.", "gegangen", "habe")

    assert benchmark.bracketed_reference(item) == "Ich [habe] nach Hause [gegangen]."


def test_bracketed_reference_correct_sentence_unchanged() -> None:
    assert benchmark.bracketed_reference(_item("Ich bin da.")) == "Ich bin da."


@pytest.mark.parametrize(
    "item",
    [
        _item("das ist hund", "hund", category="spelling"),
        _item("Ja, gut.", ","),  # punctuation only
        _item("Ich gehen.", "gehe"),  # part of a word
        _item("Ich gehe.", "fehlt"),
        _item("du und du", "du"),
        _item("Ich gehe heim.", "Ich gehe", "gehe heim"),  # overlapping
        _item("Ich [gehe].", "gehe"),
    ],
)
def test_bracketed_reference_unusable_sentence_is_none(item: eval_corrections.EvalSentence) -> None:
    assert benchmark.bracketed_reference(item) is None


def test_bracketed_reference_packaged_set_parses_without_spelling() -> None:
    assert len(_SCRIPT) == sum(all(m.category_key != "spelling" for m in s.mistakes) for s in _SENTENCES)
    for item in _SCRIPT:
        parsed = eval_stt.parse_reference(benchmark.bracketed_reference(item) or "")
        assert len(parsed.mistakes) == len(item.mistakes), item.id
        assert parsed.words == eval_stt.normalise(item.sentence), item.id


# endregion

# region load_baseline and verdicts


def test_load_baseline_holds_the_reference_figures() -> None:
    baseline = benchmark.load_baseline()

    assert baseline.live.gpu_memory_gb == 12.8
    assert (baseline.speech.survived, baseline.speech.total, baseline.speech.set) == (14, 23, "private")
    assert baseline.review.model == "gemma4:12b"
    assert "RTX 5070 Ti" in baseline.hardware


@pytest.mark.parametrize(
    ("verdict", "value", "expected"),
    [
        (benchmark.nfr3_verdict, 3000.0, "pass"),
        (benchmark.nfr3_verdict, 3001.0, "fail"),
        (benchmark.nfr3_verdict, None, "not measured"),
        (benchmark.nfr4_verdict, 16384.0, "pass"),
        (benchmark.nfr4_verdict, 16385.0, "fail"),
        (benchmark.nfr4_verdict, None, "not measured"),
        (benchmark.nfr5_verdict, 120_000.0, "pass"),
        (benchmark.nfr5_verdict, 120_001.0, "fail"),
        (benchmark.nfr5_verdict, None, "not measured"),
        (benchmark.nfr6_verdict, 0.9, "pass"),
        (benchmark.nfr6_verdict, 0.89, "check"),
        (benchmark.nfr6_verdict, None, "not measured"),
    ],
)
def test_verdict_at_the_limits(verdict: Any, value: float | None, expected: str) -> None:
    assert verdict(value) == expected


# endregion

# region run: synthetic speech


def test_run_synthetic_set_speaks_each_usable_sentence_once() -> None:
    world, settings = _World(), Settings()

    report = _run(world, settings=settings)

    folder = _synthetic_dir(settings)
    assert len(world.synthesizer.calls) == len(_SCRIPT)
    assert sorted(p.stem for p in folder.glob("*.wav")) == sorted(s.id for s in _SCRIPT)
    assert not list(folder.glob("*.tmp"))
    assert world.tts_starts == 1
    assert world.chat.log[0] == "tts:stop"  # stopped before any model is used
    assert report.complete
    row = report.speech[0]
    assert (row.set, row.files, row.survived) == ("synthetic", len(_SCRIPT), row.total)


def test_run_synthetic_set_respeaks_only_what_changed_and_drops_removed() -> None:
    settings = Settings()
    _run(_World(), settings=settings)
    folder = _synthetic_dir(settings)
    first, second = _SCRIPT[0].id, _SCRIPT[1].id
    (folder / f"{first}.txt").write_text("alt", encoding="utf-8")
    (folder / f"{second}.wav").unlink()
    (folder / "gone.wav").write_bytes(b"")
    (folder / "gone.txt").write_text("alt", encoding="utf-8")
    world = _World()

    _run(world, settings=settings)

    assert [c[0] for c in world.synthesizer.calls] == [_SCRIPT[0].sentence, _SCRIPT[1].sentence]
    assert not list(folder.glob("gone.*"))
    world = _World()
    _run(world, settings=settings)
    assert world.tts_starts == 0


def test_run_voice_given_as_path_stays_in_synthetic_folder() -> None:
    settings = Settings(tts_voice="../recordings")
    private = _recordings(benchmark.recordings_dir(settings))

    _run(_World(), settings=settings)

    assert (private / "01.wav").is_file()  # not cleaned up as an old synthetic file
    assert [p.name for p in (settings.data_dir / "eval" / "synthetic").iterdir()] == ["_recordings"]


def test_run_piper_unavailable_skips_speech_and_reports_it() -> None:
    world = _World(tts_error=ServiceError("Piper is not installed"))

    report = _run(world)

    assert not report.complete
    assert report.speech == []
    assert report.live == []
    assert report.review
    assert any("Piper is not installed" in p for p in report.problems)


def test_run_synthesis_failure_leaves_set_to_be_repeated() -> None:
    world, settings = _World(), Settings()
    world.synthesizer.queue(ModelError("no voice"))

    report = _run(world, Options(role="live"), settings)

    assert not report.complete
    assert not list(_synthetic_dir(settings).glob("*.txt"))
    assert world.chat.log == ["tts:stop"]


# endregion

# region run: private recordings


def test_run_private_recordings_scored_apart_and_used_for_live() -> None:
    world, settings = _World(), Settings()
    folder = _recordings(benchmark.recordings_dir(settings))
    before = sorted(p.name for p in folder.iterdir())

    report = _run(world, settings=settings)

    assert [(r.set, r.files) for r in report.speech] == [("synthetic", len(_SCRIPT)), ("private", 1)]
    assert [r.set for r in report.live] == ["private"]
    assert sorted(p.name for p in folder.iterdir()) == before
    text = benchmark.format_markdown(report)
    assert "baseline: large-v3-turbo" in text.split("## Speech-to-text, private set")[1]
    assert "baseline: large-v3-turbo" not in text.split("## Speech-to-text, private set")[0]
    assert "316 ms" in text


def test_run_synthetic_only_never_shows_a_private_baseline() -> None:
    text = benchmark.format_markdown(_run(_World()))

    assert "14/23" not in text
    assert "316 ms" not in text
    assert "measured with the private recordings" in text
    assert "12.8 GB" in text


def test_run_private_recordings_survive_piper_failure(tmp_path: Path) -> None:
    world = _World(tts_error=ServiceError("down"))

    report = _run(world, Options(role="live", recordings=_recordings(tmp_path / "mine")))

    assert [r.set for r in report.speech] == ["private"]
    assert [r.set for r in report.live] == ["private"]
    assert not report.complete


def test_run_explicit_folder_without_pairs_raises(tmp_path: Path) -> None:
    with pytest.raises(BenchmarkError, match="no usable recordings"):
        _run(_World(), Options(recordings=tmp_path))


# endregion

# region run: models and roles


def test_run_defaults_to_the_configured_models_for_each_role() -> None:
    settings = Settings(live_model="live-m", review_model="review-m", whisper_model="small")

    report = _run(_World(), settings=settings)

    assert [r.model for r in report.live] == ["live-m"]
    assert [r.model for r in report.review] == ["review-m"]
    assert {r.whisper_model for r in report.speech} == {"small"}


def test_run_named_models_apply_to_both_roles_and_never_overlap() -> None:
    world = _World()

    report = _run(world, Options(models=["a", "b", "a"], whisper_models=["w1", "w2"]))

    assert [r.model for r in report.live] == ["a", "b"]
    assert [r.model for r in report.review] == ["a", "b"]
    assert [r.whisper_model for r in report.speech] == ["w1", "w2"]
    assert all(t.unloads for built in world.transcribers.values() for t in built)
    steps = [s for i, s in enumerate(world.chat.log) if s != "tts:stop" and s != world.chat.log[i - 1]]
    assert steps == ["chat:a", "unload:a", "chat:b", "unload:b", "chat:a", "unload:a", "chat:b", "unload:b"]
    assert any("Whisper" in line or "Speech-to-text" in line for line in world.lines)


def test_run_review_role_needs_no_speech_or_piper() -> None:
    world = _World()

    report = _run(world, Options(role="review"))

    assert world.tts_starts == 0
    assert world.transcribers == {}
    assert report.speech == []
    assert report.live == []
    assert report.complete
    assert "Speech-to-text" not in benchmark.format_markdown(report)


def test_run_live_role_skips_review() -> None:
    report = _run(_World(), Options(role="live"))

    assert report.review == []
    assert "## Review models" not in benchmark.format_markdown(report)


def test_run_live_row_has_verdicts_and_offload_note() -> None:
    world = _World(gpu=None)
    seams = world.seams()
    seams.client = _client(size_vram=2 * _GB)

    report = benchmark.run(
        Settings(), Options(role="live"), ollama_url="http://127.0.0.1:11434", think=False, seams=seams
    )

    row = report.live[0]
    assert (row.nfr3, row.nfr4, row.gpu_share) == ("pass", "not measured", 0.5)
    text = benchmark.format_markdown(report)
    assert "voice not included" in text
    assert "50% on the GPU" in text


def test_run_failing_model_is_reported_without_home_paths() -> None:
    world = _World(chat=_Chat(down={"bad"}))

    report = _run(world, Options(models=["bad"]))

    assert not report.complete
    assert report.live[0].nfr3 == "not measured"
    assert report.review[0].recall is None
    assert any("model.bin" in p for p in report.problems)
    data = benchmark.to_json(report)
    assert str(Path.home()) not in data.replace("\\\\", "\\")
    assert "secret" not in data


def test_run_whisper_that_cannot_load_is_one_problem() -> None:
    class _Broken(_Echo):
        def load(self) -> None:
            msg = "no such model"
            raise ModelError(msg)

    world = _World()
    seams = world.seams()
    seams.transcriber = lambda name: _Broken() if name == "bad" else _Echo()

    report = benchmark.run(
        Settings(),
        Options(role="live", whisper_models=["bad", "ok"]),
        ollama_url="http://127.0.0.1:11434",
        think=False,
        seams=seams,
    )

    assert not report.complete
    assert [r.whisper_model for r in report.speech] == ["ok"]
    assert [p for p in report.problems if "no such model" in p] == ["Whisper bad: no such model"]


def test_run_unmatched_suggestions_listed_for_judging() -> None:
    class _Inventing(_Chat):
        def chat(self, messages: list[ChatMessage], *, model: str, schema: Any = None, **kwargs: Any) -> str:
            mistake = {
                "original_span": "Ich",
                "corrected_span": "Du",
                "corrected_sentence": "Du | bist",
                "category_key": "vocabulary",
                "pattern_key": "k",
                "explanation_en": "Because.",
                "confidence": 0.9,
            }
            return json.dumps({"mistakes": [mistake]})

    report = _run(_World(chat=_Inventing()), Options(role="review"))

    assert report.review[0].nfr6 == "check"
    assert report.unmatched
    assert "## Unmatched suggestions" in benchmark.format_markdown(report)
    assert "## Unmatched suggestions" not in benchmark.format_markdown(report, unmatched=False)


def test_run_many_problems_are_capped(tmp_path: Path) -> None:
    folder = _recordings(tmp_path / "mine")
    for number in range(2, 10):
        (folder / f"{number:02}.wav").write_bytes(b"")

    report = _run(_World(), Options(role="live", recordings=folder))

    assert any("3 more problem(s)" in p for p in report.problems)


# endregion

# region write_results


def test_write_results_writes_dated_markdown_and_json(tmp_path: Path) -> None:
    report = _run(_World(), Options(role="review"))

    markdown, data = benchmark.write_results(report, tmp_path / "results")

    assert (markdown.name, data.name) == ("2027-01-02-030405.md", "2027-01-02-030405.json")
    loaded = json.loads(data.read_text(encoding="utf-8"))
    assert loaded["review"][0]["model"] == "gemma4:12b"
    assert loaded["details"][0]["part"] == "eval-corrections"
    assert "gemma4:12b" in markdown.read_text(encoding="utf-8")


# endregion

# endregion

# region Helpers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"Audio file not found: C:\Users\Someone\data\01.wav", "Audio file not found: 01.wav"),
        ("cannot open /opt/models/x/model.bin now", "cannot open model.bin now"),
        ("GET http://127.0.0.1:11434/api/tags failed", "GET http://127.0.0.1:11434/api/tags failed"),
        (r"'D:\\cache\\hub\\m.bin'", "'m.bin'"),
    ],
)
def test_without_folders_reduces_paths_to_file_names(text: str, expected: str) -> None:
    assert benchmark._without_folders(text, []) == expected


def test_without_folders_known_folder_with_space(tmp_path: Path) -> None:
    folder = tmp_path / "Some One" / "data"  # a path of this platform: only those are recognised by folder

    text = f"Audio file not found: {folder / 'eval' / '01.wav'}"

    assert benchmark._without_folders(text, [folder]) == "Audio file not found: 01.wav"


def test_display_absolute_whisper_path_is_reduced(tmp_path: Path) -> None:
    assert benchmark._display(str(tmp_path / "my-model")) == "my-model"
    assert benchmark._display("large-v3-turbo") == "large-v3-turbo"


# endregion

# region Command line


def _patch_run(monkeypatch: pytest.MonkeyPatch, world: _World) -> list[tuple[Options, str, Any]]:
    real = benchmark.run
    calls: list[tuple[Options, str, Any]] = []

    def run(settings: Settings, options: Options, *, ollama_url: str, think: Any) -> benchmark.Report:
        calls.append((options, ollama_url, think))
        return real(settings, options, ollama_url=ollama_url, think=think, seams=world.seams())

    monkeypatch.setattr(benchmark, "run", run)
    return calls


def test_main_benchmark_prints_summary_and_writes_results(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _patch_run(monkeypatch, _World())

    code = cli.main(["benchmark", "--role", "review", "--model", "m", "--think", "on"])

    assert code == 0
    options, url, think = calls[0]
    assert (list(options.models), options.role, url, think) == (["m"], "review", "http://127.0.0.1:11434", True)
    out = capsys.readouterr().out
    assert "## Review models" in out
    assert "Results written to" in out
    assert list(benchmark.results_dir(Settings()).glob("*.json"))


def test_main_benchmark_incomplete_run_exits_one(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_run(monkeypatch, _World(chat=_Chat(down={"gemma4:12b"})))

    assert cli.main(["benchmark", "--role", "review"]) == 1


def test_main_benchmark_unwritable_results_exit_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_run(monkeypatch, _World())

    def fail(*args: object) -> None:
        msg = "disk full"
        raise OSError(msg)

    monkeypatch.setattr(benchmark, "write_results", fail)

    assert cli.main(["benchmark", "--role", "review"]) == 1
    assert "disk full" in capsys.readouterr().err


def test_main_benchmark_bad_recordings_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["benchmark", "--recordings", str(tmp_path)]) == 2
    assert "no usable recordings" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["--role", "partner"], ["--ollama-url", "http://example.com:11434"]])
def test_main_benchmark_bad_argument_exits_two(args: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["benchmark", *args])

    assert exit_info.value.code == 2


# endregion

# region Defaults


def test_run_default_seams_build_whisper_from_settings_and_print_progress(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[str] = []

    def build(settings: Settings) -> _Echo:
        built.append(settings.whisper_model)
        return _Echo()

    monkeypatch.setattr(benchmark.FasterWhisperTranscriber, "from_settings", build)
    monkeypatch.setattr(benchmark.services, "start_tts", lambda settings: _Server([]))
    spoken: list[str] = []

    class _Voice(FakeSynthesizer):
        def __init__(self, url: str, voice: str) -> None:
            super().__init__()
            spoken.append(voice)

        def close(self) -> None:
            spoken.append("closed")

    monkeypatch.setattr(benchmark, "HttpSynthesizer", _Voice)
    monkeypatch.setattr(eval_live, "probe_nvidia_smi", lambda: None)
    seams = replace(Seams(), chat=_Chat(), client=_client())

    benchmark.run(
        Settings(),
        Options(role="live", whisper_models=["tiny"]),
        ollama_url="http://127.0.0.1:11434",
        think=False,
        seams=seams,
    )

    assert built == ["tiny", "tiny"]
    assert spoken == [Settings().tts_voice, "closed"]
    assert "Speech-to-text: tiny" in capsys.readouterr().err


# endregion

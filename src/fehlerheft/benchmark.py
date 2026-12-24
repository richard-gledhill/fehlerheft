"""``fehlerheft benchmark``: measure language and Whisper models on this computer with the same inputs each time.

Serves FR7.4 (the learner compares other local models with the default ones) against NFR3 (response time), NFR4 (GPU
memory), NFR5 (review time) and NFR6 (correction accuracy); NFR1 (only local services are called, and the results stay
in the data folder). See RFC-005 and ADR-010.

Nothing is measured in a new way: the speech-to-text figures come from :func:`~fehlerheft.eval_stt.evaluate`, the live
model figures from :func:`~fehlerheft.eval_live.evaluate` and the review figures from
:func:`~fehlerheft.eval_corrections.evaluate`. This module adds the data, the baseline, the verdicts and the report.

Speech is scored on two sets, never mixed. The *synthetic* set is made on this computer: Piper speaks each sentence of
the correction evaluation set once (not those with a spelling mistake, which cannot be heard) into
``<data folder>/eval/synthetic/<voice>/``. The *private* set is the learner's own ``NN.<audio>`` and ``NN.txt`` pairs,
which are only read.
"""

from __future__ import annotations

import json
import logging
import os
import re
import statistics
import sys
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx

from fehlerheft import eval_corrections, eval_live, eval_stt, services
from fehlerheft.config import Settings
from fehlerheft.models import (
    ChatModel,
    FasterWhisperTranscriber,
    HttpSynthesizer,
    ModelError,
    Synthesizer,
    Think,
    Transcriber,
)

_logger = logging.getLogger(__name__)

# region Constants and types

ROLES = ("live", "review", "both")
SYNTHETIC = "synthetic"
PRIVATE = "private"
MAX_LIVE_MS = 3000.0
"""NFR3: median time from releasing push-to-talk to the start of the reply."""
MAX_REVIEW_MS = 120_000.0
"""NFR5: a review is ready within 2 minutes."""
MIN_PRECISION = 0.9
"""NFR6: share of the suggested corrections that are correct."""
_UNHEARD_CATEGORY = "spelling"
_BASELINE_FILE = "benchmark_baseline.toml"
_LANGUAGE = "de"  # The evaluation set, and so the benchmark, is German.
_MS_PER_S = 1000.0
_MB_PER_GB = 1024
_MAX_PROBLEMS = 5
_NOT_MEASURED = "not measured"
_NOT_FILE_NAME = re.compile(r"[^\w-]+")
# The folders of an absolute Windows or POSIX path, not its file name; URLs do not match.
_SUBFOLDERS = r"(?:[^\\/\s'\":,]+[\\/])*"
_ABSOLUTE_FOLDERS = re.compile(r"(?<![\w:/.\\])(?:[A-Za-z]:[\\/]|/(?=[^\\/\s'\"]+/))" + _SUBFOLDERS)

Verdict = Literal["pass", "fail", "not measured", "check"]


class _Server(Protocol):
    def stop(self) -> None: ...


@dataclass(frozen=True)
class Options:
    """What to benchmark."""

    models: Sequence[str] = ()
    """Ollama models for each selected role; empty means the configured live and review models."""
    whisper_models: Sequence[str] = ()
    """Whisper models; empty means the configured one."""
    role: str = "both"
    recordings: Path | None = None
    """The learner's own recordings; ``None`` uses the data folder's, if it holds any."""


@dataclass
class Seams:
    """What a run depends on from outside; every field left ``None`` gets the real thing."""

    transcriber: Callable[[str], Transcriber] | None = None
    """Builds the speech-to-text model of a name."""
    chat: ChatModel | None = None
    synthesizer: Synthesizer | None = None
    start_tts: Callable[[], _Server] | None = None
    """Starts (or finds) the Piper server; :func:`~fehlerheft.services.start_tts` if ``None``."""
    client: httpx.Client | None = None
    """HTTP client for Ollama's memory figures."""
    gpu_probe: eval_live.GpuProbe | None = None
    clock: Callable[[], float] = time.perf_counter
    """Returns seconds; used to time the models."""
    now: Callable[[], datetime] = datetime.now
    """The local date and time of the run, which names the result files."""
    progress: Callable[[str], None] | None = None
    """Receives one line per stage; printed to standard error if ``None``."""


@dataclass(frozen=True)
class SpeechBaseline:
    """The baseline's speech-to-text figures."""

    date: str
    whisper_model: str
    set: str
    survived: int
    total: int
    wer: float
    warm_median_stt_ms: float
    source: str


@dataclass(frozen=True)
class LiveBaseline:
    """The baseline's live model figures."""

    date: str
    model: str
    whisper_model: str
    set: str
    stt_llm_ms: float
    gpu_memory_gb: float
    source: str


@dataclass(frozen=True)
class ReviewBaseline:
    """The baseline's review model figures."""

    date: str
    model: str
    matched: int
    suggestions: int
    matched_precision: float
    found: int
    expected: int
    recall: float
    false_positives: int
    correct_sentences: int
    estimate_s: float
    source: str


@dataclass(frozen=True)
class Baseline:
    """The figures of the default models on the reference computer."""

    hardware: str
    speech: SpeechBaseline
    live: LiveBaseline
    review: ReviewBaseline


@dataclass(frozen=True)
class SpeechRow:
    """One Whisper model on one set of recordings."""

    set: str
    whisper_model: str
    files: int
    survived: int
    total: int
    wer: float | None
    median_stt_ms: float | None


@dataclass(frozen=True)
class LiveRow:
    """One live model: latency (speech-to-text plus model) and GPU memory, with their verdicts."""

    model: str
    set: str
    whisper_model: str
    stt_llm_ms: float | None
    gpu_memory_gb: float | None
    gpu_share: float | None
    """Share of the model on the GPU when Ollama offloaded part of it to the CPU, else ``None``."""
    nfr3: Verdict
    nfr4: Verdict


@dataclass(frozen=True)
class ReviewRow:
    """One review model on the correction evaluation set, with its verdicts."""

    model: str
    matched: int
    suggestions: int
    matched_precision: float | None
    found: int
    expected: int
    recall: float | None
    false_positives: int
    correct_sentences: int
    errors: int
    estimate_s: float | None
    nfr5: Verdict
    nfr6: Verdict


@dataclass(frozen=True)
class Unmatched:
    """A suggestion that matched no known mistake, for a person to judge."""

    model: str
    sentence_id: str
    sentence: str
    original_span: str
    corrected_span: str
    category_key: str
    explanation_en: str


@dataclass
class Report:
    """Everything one run found; the Markdown and JSON results hold this."""

    date: str
    role: str
    think: Think
    voice: str
    baseline: Baseline
    speech: list[SpeechRow] = field(default_factory=list)
    live: list[LiveRow] = field(default_factory=list)
    review: list[ReviewRow] = field(default_factory=list)
    unmatched: list[Unmatched] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    complete: bool = True
    """Whether every selected part gave results."""
    details: list[dict[str, Any]] = field(default_factory=list)
    """The full output of each ``eval-*`` measurement, as its ``to_json`` gives it."""


@dataclass(frozen=True)
class _Set:
    name: str
    folder: Path


# endregion

# region Errors


class BenchmarkError(Exception):
    """The benchmark cannot run as asked; the message says why."""


# endregion

# region Public API


def recordings_dir(settings: Settings) -> Path:
    """Where the learner's private recordings go (they are never in git)."""
    return settings.data_dir / "eval" / "recordings"


def results_dir(settings: Settings) -> Path:
    """Where the result files are written."""
    return settings.data_dir / "eval" / "results"


def recording_pairs(folder: Path) -> int:
    """Count the usable recordings of a folder.

    Args:
        folder: Folder of ``NN.<audio>`` and ``NN.txt`` pairs; it need not exist.

    Returns:
        The number of audio files whose ``.txt`` is there and has valid brackets.
    """
    usable = set()
    for audio in eval_stt.list_audio(folder):
        try:
            eval_stt.parse_reference(audio.with_suffix(".txt").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, eval_stt.MalformedBracketsError):
            continue
        usable.add(audio.stem)
    return len(usable)


def bracketed_reference(item: eval_corrections.EvalSentence) -> str | None:
    """Turn an evaluation sentence into an ``eval-stt`` reference, its known mistakes in square brackets.

    Args:
        item: The sentence.

    Returns:
        The reference, or ``None`` if the sentence cannot be used for speech: it has a spelling mistake, which cannot
        be heard, or a mistake that cannot be bracketed as whole words.
    """
    if any(m.category_key == _UNHEARD_CATEGORY for m in item.mistakes) or set("[]") & set(item.sentence):
        return None
    spans: list[tuple[int, int]] = []
    for mistake in item.mistakes:
        start = item.sentence.find(mistake.original_span)
        end = start + len(mistake.original_span)
        if (
            start < 0
            or item.sentence.count(mistake.original_span) != 1
            or _splits_word(item.sentence, start)
            or _splits_word(item.sentence, end)
        ):
            return None
        spans.append((start, end))
    text, last = "", 0
    for start, end in sorted(spans):
        if start < last:
            return None
        text += f"{item.sentence[last:start]}[{item.sentence[start:end]}]"
        last = end
    text += item.sentence[last:]
    try:
        eval_stt.parse_reference(text)
    except eval_stt.MalformedBracketsError:
        return None
    return text


def load_baseline(language: str = _LANGUAGE) -> Baseline:
    """Load the packaged baseline figures."""
    path = resources.files("fehlerheft.languages").joinpath(language, _BASELINE_FILE)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return Baseline(
        data["hardware"],
        SpeechBaseline(**data["speech"]),
        LiveBaseline(**data["live"]),
        ReviewBaseline(**data["review"]),
    )


def nfr3_verdict(median_ms: float | None) -> Verdict:
    """NFR3: median speech-to-text plus model time of at most 3 s. The voice is not included."""
    if median_ms is None:
        return "not measured"
    return "pass" if median_ms <= MAX_LIVE_MS else "fail"


def nfr4_verdict(used_mb: float | None) -> Verdict:
    """NFR4: at most 16 GB of GPU memory in use; not measured without ``nvidia-smi``."""
    if used_mb is None:
        return "not measured"
    return "pass" if used_mb <= eval_live.GPU_BUDGET_MB else "fail"


def nfr5_verdict(estimate_ms: float | None) -> Verdict:
    """NFR5: the estimated review of 20 turns takes at most 2 minutes."""
    if estimate_ms is None:
        return "not measured"
    return "pass" if estimate_ms <= MAX_REVIEW_MS else "fail"


def nfr6_verdict(matched_precision: float | None) -> Verdict:
    """NFR6: matched precision of at least 90%. Below it is *check*, not *fail*: it is only a lower bound."""
    if matched_precision is None:
        return "not measured"
    return "pass" if matched_precision >= MIN_PRECISION else "check"


def run(settings: Settings, options: Options, *, ollama_url: str, think: Think, seams: Seams | None = None) -> Report:
    """Run the selected parts of the benchmark.

    Args:
        settings: The settings, for the default models, the voice, the TTS server and the data folder.
        options: What to benchmark.
        ollama_url: Ollama base URL on this computer.
        think: Thinking mode for the language models.
        seams: Replacements for the models, the TTS server, probes and clocks.

    Returns:
        The report; ``complete`` says whether every selected part gave results.

    Raises:
        BenchmarkError: ``options.recordings`` holds no usable recordings.
        eval_corrections.EvalDataError: The packaged evaluation set cannot be read.
    """
    seams = seams or Seams()
    private = _private_set(settings, options.recordings)
    sentences = eval_corrections.load_eval_sentences(eval_corrections.DEFAULT_DATA_PATH)
    report = Report(
        date=seams.now().strftime("%Y-%m-%d %H:%M:%S"),
        role=options.role,
        think=think,
        voice=settings.tts_voice,
        baseline=load_baseline(),
    )
    if options.role != "review":
        _run_speech(report, settings, options, private, sentences, ollama_url, think, seams)
    if options.role != "live":
        _run_review(report, settings, options, sentences, ollama_url, think, seams)
    folders = [settings.data_dir, settings.cache_dir, settings.config_dir, settings.voice_dir]
    if private is not None:
        folders.append(private.folder)
    _anonymise(report, [f for f in folders if f is not None])
    return report


def format_markdown(report: Report, *, unmatched: bool = True) -> str:
    """Render the report as Markdown.

    Args:
        report: The report.
        unmatched: Whether to list the unmatched suggestions; the printed summary leaves them out.

    Returns:
        The Markdown document.
    """
    lines = [
        f"# Benchmark {report.date}",
        "",
        f"Baseline hardware: {report.baseline.hardware}. Times and memory differ on other computers.",
    ]
    if report.role != "review":
        lines += _speech_lines(report) + _live_lines(report)
    if report.role != "live":
        lines += _review_lines(report)
    if unmatched and report.unmatched:
        lines += ["", "## Unmatched suggestions", "", "Judge these: matched precision is only a lower bound.", ""]
        lines += _table(
            ("Model", "Id", "Sentence", "Original -> corrected", "Category", "Explanation"),
            [
                (
                    u.model,
                    u.sentence_id,
                    u.sentence,
                    f"{u.original_span} -> {u.corrected_span}",
                    u.category_key,
                    u.explanation_en,
                )
                for u in report.unmatched
            ],
        )
    if report.problems:
        lines += ["", "## Problems", "", *(f"- {_one_line(p)}" for p in report.problems)]
    return "\n".join(lines) + "\n"


def to_json(report: Report) -> str:
    """Render the report as JSON with the same data as the Markdown, and every measurement in full."""
    return json.dumps(asdict(report), ensure_ascii=False, indent=2)


def write_results(report: Report, folder: Path) -> tuple[Path, Path]:
    """Write the report as ``<date>.md`` and ``<date>.json``.

    Args:
        report: The report.
        folder: The results folder; created if missing.

    Returns:
        The Markdown and JSON paths.
    """
    folder.mkdir(parents=True, exist_ok=True)
    stem = report.date.replace(" ", "-").replace(":", "")
    markdown, data = folder / f"{stem}.md", folder / f"{stem}.json"
    markdown.write_text(format_markdown(report), encoding="utf-8")
    data.write_text(to_json(report), encoding="utf-8")
    return markdown, data


# endregion

# region Helpers


def _splits_word(text: str, index: int) -> bool:
    return 0 < index < len(text) and text[index - 1].isalnum() and text[index].isalnum()


def _progress(seams: Seams, message: str) -> None:
    if seams.progress is not None:
        seams.progress(message)
    else:
        print(message, file=sys.stderr, flush=True)


def _private_set(settings: Settings, explicit: Path | None) -> _Set | None:
    folder = (explicit or recordings_dir(settings)).resolve()
    if recording_pairs(folder):
        return _Set(PRIVATE, folder)
    if explicit is not None:
        msg = f"{explicit}: no usable recordings (NN.<audio> with NN.txt, mistakes in [brackets])."
        raise BenchmarkError(msg)
    return None


def _synthetic_set(
    report: Report, settings: Settings, sentences: Sequence[eval_corrections.EvalSentence], seams: Seams
) -> _Set | None:
    """Bring the synthetic recordings up to date, speaking only what is new or changed; ``None`` if that fails."""
    script = {s.id: (s.sentence, text) for s in sentences if (text := bracketed_reference(s)) is not None}
    # ``tts_voice`` may be a path, and old files are deleted here: the folder must stay inside ``synthetic``.
    folder = (settings.data_dir / "eval" / SYNTHETIC / _NOT_FILE_NAME.sub("_", settings.tts_voice)).resolve()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.iterdir():
            if path.suffix == ".tmp" or (path.suffix in (".wav", ".txt") and path.stem not in script):
                path.unlink()
        stale = [key for key, (_, text) in script.items() if not _is_current(folder, key, text)]
        if stale:
            _progress(seams, f"Speaking {len(stale)} sentences with {settings.tts_voice}")
            _speak(report, settings, folder, [(key, *script[key]) for key in stale], seams)
    except (services.ServiceError, ModelError, OSError) as exc:
        report.problems.append(f"synthetic speech skipped: {exc}")
        return None
    return _Set(SYNTHETIC, folder)


def _is_current(folder: Path, key: str, reference: str) -> bool:
    text = folder / f"{key}.txt"
    if not (folder / f"{key}.wav").is_file() or not text.is_file():
        return False
    try:
        return text.read_text(encoding="utf-8") == reference
    except UnicodeDecodeError:
        return False


def _speak(
    report: Report, settings: Settings, folder: Path, items: Sequence[tuple[str, str, str]], seams: Seams
) -> None:
    server = (seams.start_tts or (lambda: services.start_tts(settings)))()
    own = None
    try:
        synthesizer = seams.synthesizer
        if synthesizer is None:
            synthesizer = own = HttpSynthesizer(settings.tts_url, settings.tts_voice)
        for key, sentence, reference in items:
            audio = synthesizer.synthesize(sentence).audio
            _write_atomic(folder / f"{key}.wav", audio)
            _write_atomic(folder / f"{key}.txt", reference.encode("utf-8"))  # last: marks the pair as complete
    finally:
        if own is not None:
            own.close()
        try:
            server.stop()  # before the models are measured, so it does not count towards memory
        except services.ServiceError as exc:
            report.problems.append(str(exc))


def _write_atomic(path: Path, data: bytes) -> None:
    partial = path.with_name(f"{path.name}.tmp")
    partial.write_bytes(data)
    os.replace(partial, path)


def _run_speech(
    report: Report,
    settings: Settings,
    options: Options,
    private: _Set | None,
    sentences: Sequence[eval_corrections.EvalSentence],
    ollama_url: str,
    think: Think,
    seams: Seams,
) -> None:
    synthetic = _synthetic_set(report, settings, sentences, seams)
    if synthetic is None:
        report.complete = False
    sets = [s for s in (synthetic, private) if s is not None]
    if not sets:
        report.problems.append("no recordings: speech-to-text and the live models were not measured")
        return
    build = seams.transcriber or (
        lambda name: FasterWhisperTranscriber.from_settings(settings.model_copy(update={"whisper_model": name}))
    )
    whisper_models = list(dict.fromkeys(options.whisper_models)) or [settings.whisper_model]
    for name in whisper_models:
        transcriber = build(name)
        try:
            transcriber.load()
            for recordings in sets:
                _progress(seams, f"Speech-to-text: {_display(name)} on the {recordings.name} set")
                _score_speech(report, recordings, name, transcriber)
        except ModelError as exc:
            report.complete = False
            report.problems.append(f"Whisper {_display(name)}: {exc}")
        finally:
            transcriber.unload()
    _run_live(report, settings, options, private or sets[0], whisper_models[0], build, ollama_url, think, seams)


def _score_speech(report: Report, recordings: _Set, whisper_model: str, transcriber: Transcriber) -> None:
    result = eval_stt.evaluate(recordings.folder, transcriber)
    report.speech.append(
        SpeechRow(
            set=recordings.name,
            whisper_model=_display(whisper_model),
            files=len(result.files),
            survived=result.survived,
            total=result.total,
            wer=result.wer if result.files else None,
            median_stt_ms=result.median_stt_ms,
        )
    )
    label = f"Whisper {_display(whisper_model)}, {recordings.name} set"
    report.problems += _capped(label, result.problems)
    report.details.append({
        "part": "eval-stt",
        "set": recordings.name,
        "whisper_model": _display(whisper_model),
        "report": json.loads(eval_stt.to_json(result)),
    })
    if not result.files:
        report.complete = False


def _run_live(
    report: Report,
    settings: Settings,
    options: Options,
    recordings: _Set,
    whisper_model: str,
    build: Callable[[str], Transcriber],
    ollama_url: str,
    think: Think,
    seams: Seams,
) -> None:
    transcriber = build(whisper_model)
    combined = eval_live.Report()
    try:
        for model in list(dict.fromkeys(options.models)) or [settings.live_model]:
            _progress(seams, f"Live model: {model} on the {recordings.name} set")
            part = eval_live.evaluate(
                recordings.folder,
                [model],
                ollama_url=ollama_url,
                think=think,
                seams=eval_live.Seams(
                    transcriber=transcriber,
                    chat=seams.chat,
                    client=seams.client,
                    gpu_probe=seams.gpu_probe,
                    clock=seams.clock,
                ),
            )
            combined.models += part.models
            combined.problems += part.problems
    finally:
        transcriber.unload()  # before the review models load (NFR4)
    for result in combined.models:
        median = statistics.median(t.total_ms for t in result.warm) if result.warm else None
        used = None if result.gpu is None else result.gpu.used_mb
        report.live.append(
            LiveRow(
                model=result.model,
                set=recordings.name,
                whisper_model=_display(whisper_model),
                stt_llm_ms=median,
                gpu_memory_gb=None if used is None else used / _MB_PER_GB,
                gpu_share=result.offloaded_share,
                nfr3=nfr3_verdict(median),
                nfr4=nfr4_verdict(used),
            )
        )
        report.problems += _capped(f"Live model {result.model}", result.problems)
        if median is None:
            report.complete = False
    report.problems += combined.problems
    report.details.append({
        "part": "eval-live",
        "set": recordings.name,
        "report": json.loads(eval_live.to_json(combined)),
    })


def _run_review(
    report: Report,
    settings: Settings,
    options: Options,
    sentences: Sequence[eval_corrections.EvalSentence],
    ollama_url: str,
    think: Think,
    seams: Seams,
) -> None:
    combined = eval_corrections.Report()
    for model in list(dict.fromkeys(options.models)) or [settings.review_model]:
        _progress(seams, f"Review model: {model} on {len(sentences)} sentences")
        part = eval_corrections.evaluate(
            sentences,
            [model],
            threshold=settings.review_threshold,
            ollama_url=ollama_url,
            think=think,
            seams=eval_corrections.Seams(chat=seams.chat, clock=seams.clock),
        )
        combined.models += part.models
        combined.problems += part.problems
    by_id = {s.id: s.sentence for s in sentences}
    for result in combined.models:
        estimate = result.estimate_ms
        report.review.append(
            ReviewRow(
                model=result.model,
                matched=result.matched,
                suggestions=len(result.suggestions),
                matched_precision=result.precision,
                found=result.expected_found,
                expected=result.expected,
                recall=result.recall if result.reviewed else None,
                false_positives=result.false_positives,
                correct_sentences=result.correct_reviewed,
                errors=result.errors,
                estimate_s=None if estimate is None else estimate / _MS_PER_S,
                nfr5=nfr5_verdict(estimate),
                nfr6=nfr6_verdict(result.precision),
            )
        )
        report.unmatched += [
            Unmatched(
                result.model,
                x.sentence_id,
                by_id[x.sentence_id],
                x.original_span,
                x.corrected_span,
                x.category_key,
                x.explanation_en,
            )
            for x in result.suggestions
            if not x.matched
        ]
        report.problems += _capped(f"Review model {result.model}", result.problems)
        first_error = next((s.error for s in result.sentences if s.error is not None), None)
        if first_error is not None:
            report.problems.append(
                f"Review model {result.model}: {result.errors} sentence(s) failed, first: {first_error}"
            )
        if not result.reviewed:
            report.complete = False
    report.problems += combined.problems
    report.details.append({"part": "eval-corrections", "report": json.loads(eval_corrections.to_json(combined))})


def _capped(label: str, problems: Sequence[str]) -> list[str]:
    lines = [f"{label}: {p}" for p in problems[:_MAX_PROBLEMS]]
    if len(problems) > _MAX_PROBLEMS:
        lines.append(f"{label}: {len(problems) - _MAX_PROBLEMS} more problem(s), see the JSON file")
    return lines


def _display(whisper_model: str) -> str:
    """A model name for the report: a model given as an absolute path is reduced to its folder name."""
    path = Path(whisper_model)
    return path.name if path.is_absolute() else whisper_model


def _anonymise(report: Report, folders: Sequence[Path]) -> None:
    """Reduce file paths in the problems and errors to file names, so results hold no user name or home folder."""
    report.problems = [_without_folders(p, folders) for p in report.problems]

    def walk(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, key) for v in value]
        if isinstance(value, str) and key in ("problems", "error"):
            return _without_folders(value, folders)
        return value

    report.details = walk(report.details)


def _without_folders(text: str, folders: Sequence[Path]) -> str:
    text = text.replace("\\\\", "\\")  # an OSError shows its file name with doubled backslashes
    home = Path.home()
    for folder in sorted({*folders, home}, key=lambda f: len(str(f)), reverse=True):
        if not folder.is_absolute():
            continue
        for form in {str(folder), folder.as_posix()}:
            text = re.sub(re.escape(form) + r"[\\/]" + _SUBFOLDERS, "", text, flags=re.IGNORECASE)
            text = re.sub(re.escape(form), "~" if folder == home else folder.name, text, flags=re.IGNORECASE)
    return _ABSOLUTE_FOLDERS.sub("", text)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    def line(cells: Sequence[str]) -> str:
        return "| " + " | ".join(_one_line(c).replace("|", "\\|") for c in cells) + " |"

    return [line(header), line(["---"] * len(header)), *(line(row) for row in rows)]


def _ms(value: float | None) -> str:
    return _NOT_MEASURED if value is None else f"{value:.0f} ms"


def _percent(value: float | None, digits: int = 0) -> str:
    return _NOT_MEASURED if value is None else f"{value:.{digits}%}"


def _speech_lines(report: Report) -> list[str]:
    base = report.baseline.speech
    lines: list[str] = []
    for name in (SYNTHETIC, PRIVATE):
        rows = [r for r in report.speech if r.set == name]
        if not rows:
            continue
        lines += ["", f"## Speech-to-text, {name} set", ""]
        cells = [
            (
                r.whisper_model,
                f"{r.survived}/{r.total}",
                _percent(r.wer, 1),
                _ms(r.median_stt_ms),
            )
            for r in rows
        ]
        if name == SYNTHETIC:
            lines += [
                f"Spoken by Piper ({report.voice}). Synthetic speech is easier to transcribe than a learner's, so these "
                "figures say nothing about real use. There is no baseline for this set.",
                "",
            ]
        else:
            lines += [
                f"The baseline is from the reference author's own private recordings ({base.date}): it compares only "
                "if these are the same files.",
                "",
            ]
        if name == base.set:
            cells.insert(
                0,
                (
                    f"baseline: {base.whisper_model}",
                    f"{base.survived}/{base.total}",
                    _percent(base.wer, 1),
                    _ms(base.warm_median_stt_ms),
                ),
            )
        lines += _table(("Whisper model", "Mistakes survived", "Word error rate", "Median time"), cells)
    return lines


def _live_lines(report: Report) -> list[str]:
    if not report.live:
        return []
    base = report.baseline.live
    used_set = report.live[0].set
    same_set = used_set == base.set
    cells = [
        (
            f"baseline: {base.model}",
            _ms(base.stt_llm_ms) if same_set else "not shown",
            "-",
            f"{base.gpu_memory_gb:.1f} GB",
            "-",
        )
    ]
    cells += [
        (
            r.model,
            _ms(r.stt_llm_ms),
            f"{r.nfr3} (voice not included)" if r.nfr3 == "pass" else r.nfr3,
            _NOT_MEASURED if r.gpu_memory_gb is None else f"{r.gpu_memory_gb:.1f} GB",
            r.nfr4,
        )
        for r in report.live
    ]
    lines = [
        "",
        "## Live models",
        "",
        f"On the {used_set} set, with Whisper {report.live[0].whisper_model}. Latency is the median speech-to-text plus "
        "model time.",
    ]
    if not same_set:
        lines += [f"The baseline latency was measured with the {base.set} recordings, so it is not shown here."]
    lines += ["", *_table(("Model", "Latency", "NFR3", "GPU memory", "NFR4"), cells)]
    offloaded = [(r.model, r.gpu_share) for r in report.live if r.gpu_share is not None]
    if offloaded:
        lines += [""] + [f"{model} ran partly on the CPU: {share:.0%} on the GPU." for model, share in offloaded]
    return lines


def _review_lines(report: Report) -> list[str]:
    base = report.baseline.review
    cells = [
        (
            f"baseline: {base.model}",
            f"{_percent(base.matched_precision)} ({base.matched}/{base.suggestions})",
            f"{_percent(base.recall)} ({base.found}/{base.expected})",
            f"{base.false_positives}/{base.correct_sentences}",
            f"{base.estimate_s:.0f} s",
            "-",
            "-",
        )
    ]
    cells += [
        (
            r.model,
            f"{_percent(r.matched_precision)} ({r.matched}/{r.suggestions})",
            f"{_percent(r.recall)} ({r.found}/{r.expected})",
            f"{r.false_positives}/{r.correct_sentences}",
            _NOT_MEASURED if r.estimate_s is None else f"{r.estimate_s:.0f} s",
            r.nfr5,
            r.nfr6,
        )
        for r in report.review
    ]
    header = ("Model", "Matched precision", "Recall", "False positives", "20 turns (est.)", "NFR5", "NFR6")
    return ["", "## Review models", "", *_table(header, cells)]


# endregion

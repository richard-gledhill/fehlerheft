"""``fehlerheft eval-stt``: how many deliberate mistakes survive transcription, and the word error rate.

Serves the PRD's riskiest assumption (speech-to-text keeps the learner's mistakes), FR2 (the transcript is the
text that gets reviewed) and NFR3 (the STT share of the response time).

A folder holds pairs ``NN.<audio>`` and ``NN.txt``. In ``NN.txt`` each deliberate mistake is wrapped in square
brackets; removing the brackets gives the reference text. Reference and transcript are normalised and aligned
word by word with Levenshtein distance. A mistake *survives* only if every reference word inside its brackets is
aligned to an identical transcript word at that position.

The first file includes loading the Whisper model, so its time is reported as *cold*: it is still listed, but it is
left out of the timing total and median (the same rule as ``eval-live``).
"""

from __future__ import annotations

import json
import logging
import re
import statistics
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from fehlerheft.models import FasterWhisperTranscriber, ModelError, Transcriber

_logger = logging.getLogger(__name__)

# region Constants and types

AUDIO_SUFFIXES = frozenset({".wav", ".m4a", ".mp3", ".ogg", ".webm", ".flac"})
_PUNCTUATION = re.compile(r"[^\w\s]|_", re.UNICODE)


class MalformedBracketsError(ValueError):
    """The reference text has unbalanced, nested or empty square brackets."""


@dataclass(frozen=True)
class Reference:
    """A parsed ``NN.txt``: the normalised reference words and the word span of each deliberate mistake."""

    words: list[str]
    mistakes: list[tuple[int, int]]
    """Half-open ``(start, end)`` indices into ``words``, one per bracketed mistake."""


@dataclass(frozen=True)
class FileResult:
    """The outcome for one audio file."""

    name: str
    transcript: str
    survived: int
    total: int
    edits: int
    reference_words: int
    wer: float
    stt_ms: float


@dataclass
class Report:
    """Per-file results, the problems found along the way, and the totals."""

    files: list[FileResult] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def survived(self) -> int:
        """Deliberate mistakes that survived transcription, over all files."""
        return sum(f.survived for f in self.files)

    @property
    def total(self) -> int:
        """Deliberate mistakes, over all files."""
        return sum(f.total for f in self.files)

    @property
    def wer(self) -> float:
        """Word error rate over all files (total edits over total reference words)."""
        words = sum(f.reference_words for f in self.files)
        return sum(f.edits for f in self.files) / words if words else 0.0

    @property
    def cold_stt_ms(self) -> float | None:
        """Time of the first file, which includes loading the model; ``None`` without files."""
        return self.files[0].stt_ms if self.files else None

    @property
    def stt_ms(self) -> float:
        """Total speech-to-text time in milliseconds, without the cold first file."""
        return sum(f.stt_ms for f in self.files[1:])

    @property
    def median_stt_ms(self) -> float | None:
        """Median speech-to-text time in milliseconds, without the cold first file; ``None`` if no warm file."""
        return statistics.median(f.stt_ms for f in self.files[1:]) if len(self.files) > 1 else None


# endregion

# region Public API


def normalise(text: str) -> list[str]:
    """Split text into lower-cased words without punctuation; umlauts and ß are kept.

    Args:
        text: Any text.

    Returns:
        The words; tokens that are only punctuation are dropped.
    """
    return _PUNCTUATION.sub(" ", text.lower()).split()


def parse_reference(text: str) -> Reference:
    """Parse a reference with bracketed mistakes.

    Args:
        text: Contents of an ``NN.txt``.

    Returns:
        The normalised words and the span of each mistake.

    Raises:
        MalformedBracketsError: Brackets are unclosed, nested, stray or hold no words.
    """
    words: list[str] = []
    mistakes: list[tuple[int, int]] = []
    start: int | None = None
    for part in re.split(r"([\[\]])", text):
        if part == "[":
            if start is not None:
                msg = "nested '['"
                raise MalformedBracketsError(msg)
            start = len(words)
        elif part == "]":
            if start is None:
                msg = "']' without '['"
                raise MalformedBracketsError(msg)
            if len(words) == start:
                msg = "empty brackets"
                raise MalformedBracketsError(msg)
            mistakes.append((start, len(words)))
            start = None
        else:
            words.extend(normalise(part))
    if start is not None:
        msg = "'[' without ']'"
        raise MalformedBracketsError(msg)
    if not words:
        msg = "no words"
        raise MalformedBracketsError(msg)
    return Reference(words, mistakes)


def align(reference: Sequence[str], hypothesis: Sequence[str]) -> tuple[int, list[bool]]:
    """Align reference and hypothesis words with Levenshtein distance.

    Args:
        reference: Reference words.
        hypothesis: Transcript words.

    Returns:
        The edit distance, and for each reference word whether it is aligned to an identical hypothesis word.
    """
    rows, cols = len(reference), len(hypothesis)
    dist = [[0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows + 1):
        dist[i][0] = i
    for j in range(cols + 1):
        dist[0][j] = j
    for i in range(1, rows + 1):
        for j in range(1, cols + 1):
            sub = dist[i - 1][j - 1] + (reference[i - 1] != hypothesis[j - 1])
            dist[i][j] = min(sub, dist[i - 1][j] + 1, dist[i][j - 1] + 1)
    matched = [False] * rows
    i, j = rows, cols
    while i > 0 and j > 0:
        same = reference[i - 1] == hypothesis[j - 1]
        if dist[i][j] == dist[i - 1][j - 1] + (not same):
            matched[i - 1] = same
            i, j = i - 1, j - 1
        elif dist[i][j] == dist[i - 1][j] + 1:
            i -= 1
        else:
            j -= 1
    return dist[rows][cols], matched


def list_audio(folder: Path) -> list[Path]:
    """List the audio files in a folder, sorted by name.

    Args:
        folder: Folder to look in (non-recursive); the suffix check ignores case.

    Returns:
        The files whose suffix is in :data:`AUDIO_SUFFIXES`; empty if ``folder`` is not a folder.
    """
    if not folder.is_dir():
        return []
    return [p for p in sorted(folder.iterdir()) if p.suffix.casefold() in AUDIO_SUFFIXES]


def evaluate(folder: Path, transcriber: Transcriber | None = None) -> Report:
    """Transcribe every usable audio and reference pair in a folder and score the transcripts.

    Args:
        folder: Folder of ``NN.<audio>`` and ``NN.txt`` pairs.
        transcriber: Speech-to-text model; defaults to the faster-whisper adapter.

    Returns:
        The report. Unpaired files, malformed brackets and failed transcriptions are listed in ``problems``.
    """
    report = Report()
    if not folder.is_dir():
        report.problems.append(f"{folder}: not a folder")
        return report
    audio, texts = _scan(folder, report)
    for stem in sorted(audio.keys() | texts.keys()):
        if stem not in texts:
            report.problems.append(f"{audio[stem].name}: no {stem}.txt")
        elif stem not in audio:
            report.problems.append(f"{texts[stem].name}: no audio file")
        else:
            if transcriber is None:
                transcriber = FasterWhisperTranscriber()
            _score(stem, audio[stem], texts[stem], transcriber, report)
    return report


def format_report(report: Report) -> str:
    """Render a report as a plain-text table followed by the problems.

    Args:
        report: The report.

    Returns:
        The text to print.
    """
    lines = [
        "eval-stt: the first file (cold, includes model load) is listed but left out of the STT ms total and median.",
        f"{'file':<10} {'survived':>8} {'WER':>7} {'STT ms':>8}  transcript",
    ]
    lines.extend(
        f"{f.name + ('*' if i == 0 else ''):<10} {f'{f.survived}/{f.total}':>8} {f.wer:>7.1%} {f.stt_ms:>8.0f}  "
        f"{f.transcript}"
        for i, f in enumerate(report.files)
    )
    lines.append(f"{'TOTAL':<10} {f'{report.survived}/{report.total}':>8} {report.wer:>7.1%} {report.stt_ms:>8.0f}")
    if report.median_stt_ms is not None:
        lines.append(f"STT median over {len(report.files) - 1} warm file(s): {report.median_stt_ms:.0f} ms")
    if report.files:
        lines.append("* cold file")
    if report.problems:
        lines.append("")
        lines.append("Problems:")
        lines.extend(f"  {p}" for p in report.problems)
    return "\n".join(lines)


def to_json(report: Report) -> str:
    """Render a report as JSON with the same data as the table.

    Args:
        report: The report.

    Returns:
        A JSON document with ``files``, ``total`` (timing totals leave out the cold first file) and ``problems``.
    """
    data: dict[str, Any] = {
        "files": [asdict(f) for f in report.files],
        "total": {
            "survived": report.survived,
            "total": report.total,
            "wer": report.wer,
            "stt_ms": report.stt_ms,
            "median_stt_ms": report.median_stt_ms,
            "cold_stt_ms": report.cold_stt_ms,
        },
        "problems": report.problems,
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


# endregion

# region Helpers


def _scan(folder: Path, report: Report) -> tuple[dict[str, Path], dict[str, Path]]:
    audio: dict[str, Path] = {}
    texts: dict[str, Path] = {}
    for path in sorted(folder.iterdir()):
        suffix = path.suffix.casefold()
        if suffix == ".txt":
            texts[path.stem] = path
        elif suffix in AUDIO_SUFFIXES:
            if path.stem in audio:
                report.problems.append(f"{path.name}: ignored, {audio[path.stem].name} has the same number")
            else:
                audio[path.stem] = path
    return audio, texts


def _score(stem: str, audio: Path, text: Path, transcriber: Transcriber, report: Report) -> None:
    try:
        reference = parse_reference(text.read_text(encoding="utf-8"))
    except (MalformedBracketsError, OSError, UnicodeDecodeError) as exc:
        report.problems.append(f"{text.name}: {exc}")
        return
    try:
        result = transcriber.transcribe(audio)
    except ModelError as exc:
        report.problems.append(f"{audio.name}: {exc}")
        return
    edits, matched = align(reference.words, normalise(result.text))
    survived = sum(all(matched[start:end]) for start, end in reference.mistakes)
    report.files.append(
        FileResult(
            name=stem,
            transcript=result.text,
            survived=survived,
            total=len(reference.mistakes),
            edits=edits,
            reference_words=len(reference.words),
            wer=edits / len(reference.words),
            stt_ms=result.elapsed_ms,
        )
    )


# endregion

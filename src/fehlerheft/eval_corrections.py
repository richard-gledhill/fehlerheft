"""``fehlerheft eval-corrections``: how good are a review model's corrections, and how fast?

Serves NFR6 (corrections are right or omitted: precision, recall and false positives on correct sentences),
NFR5 (review time, a proxy: one sentence at a time here) and FR7.1 (the model is swappable, so several candidates are
compared).

The command runs :func:`~fehlerheft.review.review_turn` (no context, patterns or focus) over the German evaluation set
(``languages/de/corrections.toml`` in the package) once per candidate model and compares each suggestion with the known mistakes.
A suggestion is *matched* when its ``corrected_span`` equals an accepted corrected span of an expected mistake in
that sentence, or when its ``corrected_sentence`` equals an accepted corrected sentence and its ``original_span``
overlaps the expected one, or (a wider or narrower span for the same fix) when the two ``original_span`` s overlap
and applying the suggestion to the sentence gives, within the union of the two spans, the same text as applying one
accepted corrected span of the expected mistake. Comparison is case-sensitive (a case-only spelling mistake such as
``hund`` for ``Hund`` is a real mistake), and only extra whitespace and trailing punctuation are ignored; the one
exception is the first letter of a region that starts the sentence, whose case may differ. A suggestion that changes
nothing never matches. Spans are compared by character position; a span that occurs more than once in the sentence
is tried at every occurrence. Each expected mistake is matched at most once. An unmatched suggestion may still be
right (the data lists only the corrections its author thought of), so *matched precision* is a lower bound and the
unmatched suggestions are listed for the owner to judge.

The first sentence of a model includes loading it, so it is reported as *cold* and left out of the median and
maximum. Each model is unloaded (``keep_alive: 0``) before the next one starts (NFR4).
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import statistics
import time
import tomllib
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from fehlerheft.languages import LEVELS, Category, load_categories
from fehlerheft.models import DEFAULT_OLLAMA_URL, ChatModel, ModelError, OllamaChatModel, Think
from fehlerheft.review import DEFAULT_CONFIDENCE_THRESHOLD, Mistake, review_turn

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_DATA_PATH = Path(str(resources.files("fehlerheft.languages").joinpath("de", "corrections.toml")))
"""The evaluation set shipped in the package, so it is found from any folder."""
ESTIMATE_TURNS = 20
"""Learner turns used for the review-time estimate (NFR5); an assumption, not a measurement."""

_SENTENCE_FIELDS = {"id", "level", "sentence", "mistakes"}
_OPTIONAL_SENTENCE_FIELDS = {"corrected_sentences", "note"}
_MISTAKE_FIELDS = {"original_span", "corrected_spans", "category_key"}
_TRAILING_PUNCTUATION = ".,;:!?\u2026"
_WHITESPACE = re.compile(r"\s+")
_MS_PER_S = 1000


@dataclass(frozen=True)
class ExpectedMistake:
    """One known mistake in an evaluation sentence."""

    original_span: str
    corrected_spans: tuple[str, ...]
    category_key: str


@dataclass(frozen=True)
class EvalSentence:
    """One evaluation sentence: a learner sentence with its known mistakes (none for a correct sentence)."""

    id: str
    level: str
    sentence: str
    mistakes: tuple[ExpectedMistake, ...]
    corrected_sentences: tuple[str, ...]


@dataclass
class Suggestion:
    """One suggestion of the review model and the expected mistake it matched, if any."""

    sentence_id: str
    original_span: str
    corrected_span: str
    corrected_sentence: str
    category_key: str
    explanation_en: str
    matched_category: str | None = None
    """Category of the expected mistake this suggestion matched; ``None`` if it matched none."""

    @property
    def matched(self) -> bool:
        """Whether the suggestion matched an expected mistake."""
        return self.matched_category is not None


@dataclass
class SentenceResult:
    """The review of one evaluation sentence."""

    id: str
    expected: int
    expected_found: int = 0
    suggestions: list[Suggestion] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str | None = None
    dropped_pattern: int = 0
    """Suggestions dropped for an empty pattern key; they count neither as suggestions nor as recall."""


@dataclass
class ModelResult:
    """The sentences reviewed by one model, with the numbers derived from them."""

    model: str
    sentences: list[SentenceResult] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    categories: dict[str, tuple[int, int]] = field(default_factory=dict)
    """Per category key: ``(expected mistakes found, expected mistakes)``."""

    @property
    def reviewed(self) -> list[SentenceResult]:
        """The sentences the model reviewed without error."""
        return [s for s in self.sentences if s.error is None]

    @property
    def errors(self) -> int:
        """Sentences whose review failed."""
        return len(self.sentences) - len(self.reviewed)

    @property
    def suggestions(self) -> list[Suggestion]:
        """All suggestions, in sentence order."""
        return [x for s in self.sentences for x in s.suggestions]

    @property
    def dropped_pattern(self) -> int:
        """Suggestions dropped for an empty pattern key, which lowers recall without being a wrong answer."""
        return sum(s.dropped_pattern for s in self.sentences)

    @property
    def matched(self) -> int:
        """Suggestions that matched an expected mistake."""
        return sum(1 for x in self.suggestions if x.matched)

    @property
    def expected(self) -> int:
        """Expected mistakes in all sentences, including those of failed reviews (they count as missed)."""
        return sum(s.expected for s in self.sentences)

    @property
    def expected_found(self) -> int:
        """Expected mistakes that a suggestion matched."""
        return sum(s.expected_found for s in self.sentences)

    @property
    def precision(self) -> float | None:
        """Matched share of the suggestions (a lower bound); ``None`` without suggestions."""
        total = len(self.suggestions)
        return self.matched / total if total else None

    @property
    def recall(self) -> float | None:
        """Share of the expected mistakes that were found; ``None`` without expected mistakes."""
        return self.expected_found / self.expected if self.expected else None

    @property
    def correct_reviewed(self) -> int:
        """Correct sentences (no expected mistake) that were reviewed without error."""
        return sum(1 for s in self.reviewed if s.expected == 0)

    @property
    def false_positives(self) -> int:
        """Correct sentences for which the model suggested at least one correction."""
        return sum(1 for s in self.reviewed if s.expected == 0 and s.suggestions)

    @property
    def false_positive_rate(self) -> float | None:
        """False positives as a share of the reviewed correct sentences; ``None`` without any."""
        return self.false_positives / self.correct_reviewed if self.correct_reviewed else None

    @property
    def cold_ms(self) -> float | None:
        """Time of the first sentence, which includes loading the model."""
        return self.sentences[0].elapsed_ms if self.sentences and self.sentences[0].error is None else None

    @property
    def warm_ms(self) -> list[float]:
        """Times of the successfully reviewed sentences after the first."""
        return [s.elapsed_ms for s in self.sentences[1:] if s.error is None]

    @property
    def total_ms(self) -> float:
        """Time of all review calls."""
        return sum(s.elapsed_ms for s in self.sentences)

    @property
    def estimate_ms(self) -> float | None:
        """Estimated review time for :data:`ESTIMATE_TURNS` learner turns: the warm median times the turns."""
        return statistics.median(self.warm_ms) * ESTIMATE_TURNS if self.warm_ms else None


@dataclass
class Seams:
    """What a run depends on from outside; every field left ``None`` gets the real thing."""

    chat: ChatModel | None = None
    """Review model backend; the Ollama adapter if ``None``."""
    clock: Callable[[], float] = time.perf_counter
    """Returns seconds; used to time each review."""


@dataclass
class Report:
    """Results per model and problems that are not about one model."""

    models: list[ModelResult] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def has_results(self) -> bool:
        """Whether any model reviewed at least one sentence without error."""
        return any(m.reviewed for m in self.models)

    @property
    def dropped_pattern(self) -> int:
        """Suggestions dropped for an empty pattern key, over all models."""
        return sum(m.dropped_pattern for m in self.models)


# endregion

# region Errors


class EvalDataError(Exception):
    """The evaluation file is missing or invalid; the message names the file and the problem."""


# endregion

# region Public API


def load_eval_sentences(path: Path) -> list[EvalSentence]:
    """Load the evaluation set.

    Args:
        path: The TOML file (``[[sentences]]`` tables with ``[[sentences.mistakes]]``).

    Returns:
        The sentences in file order.

    Raises:
        EvalDataError: The file is missing, is not TOML, or has missing or unknown fields or an unknown level.
    """
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        msg = f"Cannot read the evaluation data {path}: {exc.strerror or exc}."
        raise EvalDataError(msg) from exc
    except tomllib.TOMLDecodeError as exc:
        msg = f"{path} is not valid TOML: {exc}"
        raise EvalDataError(msg) from exc
    entries = data.get("sentences")
    if set(data) != {"sentences"} or not isinstance(entries, list):
        msg = f"{path}: expected only a [[sentences]] list, found keys {sorted(data)}."
        raise EvalDataError(msg)
    return [_parse_sentence(entry, path) for entry in entries]


def normalise(text: str) -> str:
    """Normalise a span for comparison: single spaces, no trailing punctuation; case is kept.

    Args:
        text: A span or sentence.

    Returns:
        The normalised text.
    """
    return _WHITESPACE.sub(" ", text).strip().rstrip(_TRAILING_PUNCTUATION + " ")


def match_suggestions(item: EvalSentence, suggestions: Sequence[Mistake]) -> SentenceResult:
    """Compare a sentence's suggestions with its expected mistakes.

    Args:
        item: The evaluation sentence.
        suggestions: What the review model suggested for it.

    Returns:
        The result with each suggestion marked matched or not; each expected mistake is matched at most once.
    """
    free = list(range(len(item.mistakes)))
    result = SentenceResult(item.id, len(item.mistakes))
    for mistake in suggestions:
        found = _find_match(item, mistake, free)
        if found is not None:
            free.remove(found)
            result.expected_found += 1
        result.suggestions.append(
            Suggestion(
                item.id,
                mistake.original_span,
                mistake.corrected_span,
                mistake.corrected_sentence,
                mistake.category_key,
                mistake.explanation_en,
                matched_category=None if found is None else item.mistakes[found].category_key,
            )
        )
    return result


def evaluate(
    sentences: Sequence[EvalSentence],
    models: Sequence[str],
    *,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    think: Think = False,
    seams: Seams | None = None,
) -> Report:
    """Review every sentence with each model and score the suggestions.

    Args:
        sentences: The evaluation sentences.
        models: Ollama model names to compare, in order.
        threshold: Minimum confidence to keep a suggestion, from 0 to 1.
        ollama_url: Ollama base URL, used by the default chat model.
        think: Thinking mode for the review model: off, on, or a level such as ``"low"``.
        seams: Replacements for the chat model and the clock.

    Returns:
        The report. A sentence whose review fails is counted as an error and the run goes on; each model is
        unloaded before the next one starts.
    """
    seams = seams or Seams()
    report = Report()
    if not sentences:
        report.problems.append("the evaluation data has no sentences")
        return report
    if not 0.0 <= threshold <= 1.0:
        report.problems.append(f"--threshold must be between 0 and 1, not {threshold}")
        return report
    categories = load_categories()
    expected_by_category = Counter(m.category_key for item in sentences for m in item.mistakes)
    with contextlib.ExitStack() as stack:
        chat = seams.chat or stack.enter_context(OllamaChatModel(ollama_url))
        for model in models:
            result = ModelResult(model)
            report.models.append(result)
            found_by_category: Counter[str] = Counter()
            try:
                for item in sentences:
                    result.sentences.append(_review_one(chat, item, categories, threshold, model, seams.clock, think))
                    found_by_category.update(
                        x.matched_category for x in result.sentences[-1].suggestions if x.matched_category
                    )
            finally:
                _unload(chat, model, result)
            result.categories = {
                key: (found_by_category[key], total) for key, total in sorted(expected_by_category.items())
            }
    return report


def format_report(report: Report) -> str:
    """Render a report as plain text.

    Args:
        report: The report.

    Returns:
        The text to print.
    """
    lines = [
        "eval-corrections: matched precision is a lower bound (unmatched suggestions may still be right; judge them "
        "in the --out report).",
        f"The first sentence (cold, includes model load) is left out of median and max. The time for "
        f"{ESTIMATE_TURNS} turns is an estimate: warm median x {ESTIMATE_TURNS}.",
    ]
    for r in report.models:
        lines += ["", f"Model {r.model}"]
        lines.extend(f"  {text}" for text in _summary_lines(r))
    lines += ["", f"Suggestions dropped for an empty pattern key, all models: {report.dropped_pattern}"]
    if report.problems:
        lines += ["", "Problems:", *(f"  {p}" for p in report.problems)]
    return "\n".join(lines)


def format_markdown(report: Report, data: Sequence[EvalSentence]) -> str:
    """Render a report as Markdown, with the unmatched suggestions in a table for the owner to judge.

    Args:
        report: The report.
        data: The evaluation sentences, to show the sentence next to each suggestion.

    Returns:
        The Markdown document.
    """
    by_id = {item.id: item.sentence for item in data}
    lines = [
        "# eval-corrections report",
        "",
        "Matched precision is a lower bound: an unmatched suggestion may still be a correct correction that the "
        "data did not list. Mark each row below.",
    ]
    for r in report.models:
        lines += ["", f"## {_cell(r.model)}", "", *(f"- {text}" for text in _summary_lines(r))]
    lines += ["", f"Suggestions dropped for an empty pattern key, all models: {report.dropped_pattern}"]
    if report.problems:
        lines += ["", "## Problems", "", *(f"- {_cell(p)}" for p in report.problems)]
    lines += [
        "",
        "## Unmatched suggestions",
        "",
        "| Model | Id | Sentence | Original -> corrected | Category | Explanation | Right? (y/n) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report.models:
        for x in r.suggestions:
            if not x.matched:
                change = f"{x.original_span} -> {x.corrected_span}"
                row = (r.model, x.sentence_id, by_id.get(x.sentence_id, ""), change, x.category_key, x.explanation_en)
                lines.append("| " + " | ".join(_cell(v) for v in row) + " |  |")
    return "\n".join(lines) + "\n"


def to_json(report: Report) -> str:
    """Render a report as JSON with the same data as the text.

    Args:
        report: The report.

    Returns:
        A JSON document with ``models`` (sentences and a summary each) and ``problems``.
    """
    models: list[dict[str, Any]] = []
    for r in report.models:
        data = asdict(r)
        data["summary"] = {
            "suggestions": len(r.suggestions),
            "matched": r.matched,
            "matched_precision": r.precision,
            "expected": r.expected,
            "expected_found": r.expected_found,
            "recall": r.recall,
            "dropped_pattern": r.dropped_pattern,
            "false_positives": r.false_positives,
            "correct_sentences": r.correct_reviewed,
            "false_positive_rate": r.false_positive_rate,
            "errors": r.errors,
            "total_ms": r.total_ms,
            "cold_ms": r.cold_ms,
            "warm_median_ms": statistics.median(r.warm_ms) if r.warm_ms else None,
            "warm_max_ms": max(r.warm_ms) if r.warm_ms else None,
            "estimate_turns": ESTIMATE_TURNS,
            "estimate_ms": r.estimate_ms,
        }
        models.append(data)
    return json.dumps({"models": models, "problems": report.problems}, ensure_ascii=False, indent=2)


# endregion

# region Helpers


def _parse_sentence(entry: object, path: Path) -> EvalSentence:
    if not isinstance(entry, dict):
        msg = f"{path}: every [[sentences]] entry must be a table."
        raise EvalDataError(msg)
    keys = set(entry)
    label = entry.get("id", "?")
    if not _SENTENCE_FIELDS <= keys <= _SENTENCE_FIELDS | _OPTIONAL_SENTENCE_FIELDS:
        msg = f"{path}: sentence {label}: unexpected or missing fields {sorted(keys)}."
        raise EvalDataError(msg)
    if entry["level"] not in LEVELS:
        msg = f"{path}: sentence {label}: level must be one of {', '.join(LEVELS)}, not {entry['level']!r}."
        raise EvalDataError(msg)
    raw_mistakes = entry["mistakes"]
    corrected = entry.get("corrected_sentences", [])
    if not isinstance(raw_mistakes, list) or not isinstance(corrected, list):
        msg = f"{path}: sentence {label}: mistakes and corrected_sentences must be lists."
        raise EvalDataError(msg)
    return EvalSentence(
        id=str(entry["id"]),
        level=str(entry["level"]),
        sentence=str(entry["sentence"]),
        mistakes=tuple(_parse_mistake(raw, path, str(label)) for raw in raw_mistakes),
        corrected_sentences=tuple(str(text) for text in corrected),
    )


def _parse_mistake(raw: object, path: Path, label: str) -> ExpectedMistake:
    if not isinstance(raw, dict) or set(raw) != _MISTAKE_FIELDS or not isinstance(raw["corrected_spans"], list):
        msg = f"{path}: sentence {label}: a mistake needs exactly {sorted(_MISTAKE_FIELDS)} (corrected_spans a list)."
        raise EvalDataError(msg)
    return ExpectedMistake(
        original_span=str(raw["original_span"]),
        corrected_spans=tuple(str(span) for span in raw["corrected_spans"]),
        category_key=str(raw["category_key"]),
    )


def _same(a: str, b: str, *, at_start: bool) -> bool:
    """Whether two texts are equal after :func:`normalise`; the first letter's case may differ at the sentence start."""
    a, b = normalise(a), normalise(b)
    if a == b:
        return True
    return at_start and bool(a) and a[1:] == b[1:] and a[:1].casefold() == b[:1].casefold()


def _find_match(item: EvalSentence, suggestion: Mistake, free: list[int]) -> int | None:
    if normalise(suggestion.corrected_span) == normalise(suggestion.original_span):
        return None
    for index in free:
        expected = item.mistakes[index]
        if _exact_span_match(item.sentence, expected, suggestion):
            return index
    if any(_same(suggestion.corrected_sentence, s, at_start=True) for s in item.corrected_sentences):
        for index in free:
            if _overlaps(item.sentence, item.mistakes[index].original_span, suggestion.original_span):
                return index
    for index in free:
        if _same_fix(item.sentence, item.mistakes[index], suggestion):
            return index
    return None


def _exact_span_match(sentence: str, expected: ExpectedMistake, suggestion: Mistake) -> bool:
    """Whether the corrected span is an accepted one and the original spans overlap, at some pair of occurrences."""
    for a_start, a_end in _occurrences(sentence, expected.original_span):
        for b_start, b_end in _occurrences(sentence, suggestion.original_span):
            if a_start < b_end and b_start < a_end:
                at_start = a_start == 0 and b_start == 0
                if any(_same(suggestion.corrected_span, c, at_start=at_start) for c in expected.corrected_spans):
                    return True
    return False


def _occurrences(sentence: str, span: str) -> list[tuple[int, int]]:
    """Character ranges ``(start, end)`` where ``span`` occurs in ``sentence``.

    Case-sensitive; only when the span does not occur that way does it fall back to a case-insensitive search, so a
    model that changed the case of a span still gets located. Comparisons of the spans' text stay case-sensitive.
    """
    if not span:
        return []
    for text, wanted in ((sentence, span), (sentence.lower(), span.lower())):
        starts = [i for i in range(len(text) - len(wanted) + 1) if text.startswith(wanted, i)]
        if starts:
            return [(i, i + len(span)) for i in starts]
    return []


def _overlaps(sentence: str, expected: str, suggested: str) -> bool:
    """Whether some occurrences of the two spans share characters of the sentence."""
    return any(
        a_start < b_end and b_start < a_end
        for a_start, a_end in _occurrences(sentence, expected)
        for b_start, b_end in _occurrences(sentence, suggested)
    )


def _same_fix(sentence: str, expected: ExpectedMistake, suggestion: Mistake) -> bool:
    """Whether the suggestion makes the expected change, with a wider or narrower span.

    For each pair of overlapping occurrences, both fixes rewrite the sentence; the text of the union of the two
    spans must be equal after normalisation.
    """
    for a_start, a_end in _occurrences(sentence, expected.original_span):
        for b_start, b_end in _occurrences(sentence, suggestion.original_span):
            if not (a_start < b_end and b_start < a_end):
                continue
            low, high = min(a_start, b_start), max(a_end, b_end)
            suggested = sentence[low:b_start] + suggestion.corrected_span + sentence[b_end:high]
            if any(
                _same(sentence[low:a_start] + accepted + sentence[a_end:high], suggested, at_start=low == 0)
                for accepted in expected.corrected_spans
            ):
                return True
    return False


def _review_one(
    chat: ChatModel,
    item: EvalSentence,
    categories: list[Category],
    threshold: float,
    model: str,
    clock: Callable[[], float],
    think: Think,
) -> SentenceResult:
    start = clock()
    try:
        reviewed = review_turn(
            chat, item.sentence, None, item.level, categories, {}, [], threshold, model=model, think=think
        )
    except ModelError as exc:
        elapsed = (clock() - start) * _MS_PER_S
        _logger.warning("Review of %s failed: %s", item.id, exc)
        return SentenceResult(item.id, len(item.mistakes), elapsed_ms=elapsed, error=str(exc))
    elapsed = (clock() - start) * _MS_PER_S
    result = match_suggestions(item, reviewed.mistakes)
    result.elapsed_ms = elapsed
    result.dropped_pattern = reviewed.dropped_pattern
    return result


def _unload(chat: ChatModel, model: str, result: ModelResult) -> None:
    try:
        chat.unload(model)
    except ModelError as exc:
        result.problems.append(f"could not unload {model}: {exc}")


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def _summary_lines(r: ModelResult) -> list[str]:
    lines = [
        f"sentences: {len(r.sentences)}, errors: {r.errors}",
        f"suggestions: {len(r.suggestions)}, matched: {r.matched}, matched precision (lower bound): "
        f"{_percent(r.precision)}",
        f"recall: {r.expected_found}/{r.expected} expected mistakes found ({_percent(r.recall)})",
        f"suggestions dropped for an empty pattern key (lower recall): {r.dropped_pattern}",
        f"false positives on correct sentences: {r.false_positives}/{r.correct_reviewed} "
        f"({_percent(r.false_positive_rate)})",
    ]
    lines.extend(
        f"recall {key}: {found}/{total} ({_percent(found / total)})" for key, (found, total) in r.categories.items()
    )
    lines.append(f"total time: {r.total_ms / _MS_PER_S:.1f} s")
    if r.cold_ms is not None:
        lines.append(f"cold sentence (excluded below): {r.cold_ms:.0f} ms")
    if r.warm_ms:
        lines.append(
            f"per sentence (over {len(r.warm_ms)} warm): median {statistics.median(r.warm_ms):.0f} ms, "
            f"max {max(r.warm_ms):.0f} ms"
        )
    if r.estimate_ms is not None:
        lines.append(f"estimated review time for {ESTIMATE_TURNS} learner turns: {r.estimate_ms / _MS_PER_S:.1f} s")
    lines.extend(f"problem: {p}" for p in r.problems)
    return lines


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


# endregion

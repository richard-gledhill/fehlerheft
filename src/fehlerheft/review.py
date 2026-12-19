"""Review: find the mistakes in a learner's turns with the review model (FR3, FR3.1, FR4, FR4.2, NFR5, NFR6).

:func:`review_session` reviews every learner turn of a session, each turn's final text with the partner turn before
it as context, and returns a :class:`~fehlerheft.store.ReviewResult` for :meth:`~fehlerheft.store.Store.record_review`.
:func:`review_turn` reviews one turn; the correction evaluation calls it with no context, patterns or focus.

The model is asked for structured output (:data:`REVIEW_SCHEMA`) and its reply is then checked here, because a local
model can still return something unusable. A reply that is not JSON or breaks the schema raises
:class:`ReviewError`. Single suggestions that are well formed but unusable are dropped and logged instead, so one
bad item does not lose the rest: an unknown category, an ``original_span`` that is not in the sentence, a
correction that changes nothing, or a confidence below the threshold (NFR6: when unsure, omit).

**Pattern identity (SPEC.md §4).** The model picks a known ``pattern_key`` or proposes a new one. The key is
slugified, then compared with every known pattern of the mistake's category, zero-count ones and those proposed
earlier in the same review included: key against key, and the proposed description against known descriptions. A
token rule on either reuses the known key: both strings must have the same words, in any order, where a word may
differ from its partner by a typo (see :func:`_same_words`). A string ratio is not used, because opposite rules
(``perfekt-sein-movement`` and ``perfekt-haben-movement``) score high on it. A key that is empty after slugifying
makes the suggestion invalid: it is dropped and logged. A key that names a stored pattern of another category keeps
that stored pattern's category. The prompt lists only patterns with at least one accepted mistake.
"""

from __future__ import annotations

import functools
import json
import logging
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from importlib import resources
from string import Template
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from fehlerheft.config import Settings
from fehlerheft.languages import LEVELS, Category, load_categories
from fehlerheft.models import ChatMessage, ChatModel, ModelError, Think
from fehlerheft.store import NewPattern, Pattern, ProposedMistake, ReviewResult, Store, Turn

__all__ = [
    "DEFAULT_CONFIDENCE_THRESHOLD",
    "REVIEW_SCHEMA",
    "KnownPattern",
    "Mistake",
    "ReviewError",
    "ReviewReply",
    "TurnReview",
    "build_review_messages",
    "review_session",
    "review_turn",
]

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_CONFIDENCE_THRESHOLD = 0.7
_WORD = re.compile(r"[^\W\d_]+")
_SHORT_WORD = 3
"""Words of at most this many characters must match exactly."""
_MEDIUM_WORD = 4
"""Words of this length may differ by one character; longer ones by two."""
_PROMPT_FILE = "review.md"
_HEADER_COMMENT = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
_MAX_REPORTED_ERRORS = 3
_MAX_KEY_LENGTH = 60
_TRANSLITERATION = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_NOT_SLUG = re.compile(r"[^a-z0-9]+")
_NO_CONTEXT = "There is no earlier line from the partner: the sentence opens the conversation or stands alone."
_NO_PATTERNS = "None yet. Propose a new pattern for each mistake."
_NO_FOCUS = 'None for this session, so "correct_uses" is always [].'

KnownPattern = Pattern | NewPattern
"""A pattern the identity check compares against: a stored one, or one proposed earlier in the same review."""


class Mistake(BaseModel):
    """One error in a learner sentence, as the review model reports it.

    Attributes:
        original_span: The learner's wording that contains the error, copied from the sentence.
        corrected_span: What replaces ``original_span``.
        corrected_sentence: The whole sentence with this one error corrected.
        category_key: Key of a :class:`~fehlerheft.languages.Category`.
        pattern_key: The recurring pattern: a known key, or a new one the model proposes. :func:`review_turn`
            replaces it with the resolved key.
        pattern_description: For a new pattern, the rule in one line of English; empty for a known pattern.
        example_correct: For a new pattern, a short correct German example; empty for a known pattern.
        explanation_en: One or two sentences in English.
        confidence: The model's confidence that this is a real error, from 0 to 1.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_serialization_defaults_required=True)

    original_span: str = Field(min_length=1)
    corrected_span: str = Field(min_length=1)
    corrected_sentence: str = Field(min_length=1)
    category_key: str = Field(min_length=1)
    pattern_key: str = ""
    pattern_description: str = ""
    example_correct: str = ""
    explanation_en: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)


class ReviewReply(BaseModel):
    """The whole reply the review model must give.

    An empty ``mistakes`` list means the sentence is correct; ``correct_uses`` holds the focus pattern keys the
    sentence uses correctly.
    """

    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)

    mistakes: list[Mistake]
    correct_uses: list[str] = Field(default_factory=list)


REVIEW_SCHEMA: dict[str, Any] = ReviewReply.model_json_schema(mode="serialization")
"""JSON schema passed to the chat model for structured output; every field is required of the model, but a reply
that leaves out the pattern fields or ``correct_uses`` still parses (its mistakes then have no pattern)."""


@dataclass(frozen=True)
class TurnReview:
    """What :func:`review_turn` found in one learner turn.

    Attributes:
        mistakes: The usable mistakes, each with its resolved ``pattern_key``.
        new_patterns: Patterns this turn introduced, to be created with zero counts.
        correct_uses: Focus pattern keys the turn used correctly, each at most once.
        dropped_pattern: How many otherwise usable suggestions were dropped for an empty pattern key.
    """

    mistakes: list[Mistake] = field(default_factory=list)
    new_patterns: list[NewPattern] = field(default_factory=list)
    correct_uses: list[str] = field(default_factory=list)
    dropped_pattern: int = 0


# endregion

# region Errors


class ReviewError(ModelError):
    """The review could not be completed: an unusable reply, or a turn that failed twice; the message says why."""


# endregion

# region Public API


def review_session(
    chat_model: ChatModel,
    store: Store,
    settings: Settings,
    session_id: int,
    *,
    categories: Sequence[Category] | None = None,
    keep_alive: str | int | None = None,
) -> ReviewResult:
    """Review every learner turn of a session and return what :meth:`Store.record_review` needs.

    Each learner turn's ``text_final`` is reviewed with the partner turn before it as context, using the session's
    stored focus patterns and the patterns already in the store. A turn whose review fails is retried once; a second
    failure fails the whole review. Nothing is stored here: the caller passes the result to ``record_review``.

    Args:
        chat_model: The review model's backend.
        store: The learner's store, read only.
        settings: ``review_model``, ``review_threshold``, ``think`` and the language data location.
        session_id: The session to review.
        categories: The categories to use; loaded from ``settings`` when not given.
        keep_alive: Passed through to ``chat_model``.

    Returns:
        The proposed mistakes, new patterns and correct uses (each focus pattern at most once, however many turns
        used it), with ``review_model`` set.

    Raises:
        NotFoundError: The session does not exist.
        ReviewError: A turn could not be reviewed in two attempts.
        CategoryError: The categories could not be loaded.
    """
    session = store.get_session(session_id)
    if categories is None:
        categories = load_categories(settings.language, settings.language_override_dir)
    focus = [p for p in (store.get_pattern(k) for k in store.session_focus(session_id)) if p is not None]
    known: dict[str, list[KnownPattern]] = {}
    for pattern in store.list_patterns():
        known.setdefault(pattern.category_key, []).append(pattern)
    mistakes: list[ProposedMistake] = []
    new_patterns: list[NewPattern] = []
    correct_uses: list[str] = []
    for turn, previous in _learner_turns(store.list_turns(session_id)):
        found = _review_with_retry(
            chat_model,
            turn,
            previous,
            session.level,
            categories,
            known,
            focus,
            settings,
            keep_alive,
        )
        mistakes.extend(_proposed(turn.id, mistake) for mistake in found.mistakes)
        for proposed in found.new_patterns:
            known.setdefault(proposed.category_key, []).append(proposed)
        new_patterns.extend(found.new_patterns)
        for key in found.correct_uses:
            if key not in correct_uses:  # a focus pattern counts once per session (FR4.2)
                correct_uses.append(key)
    return ReviewResult(mistakes, new_patterns, correct_uses, settings.review_model)


def review_turn(
    chat_model: ChatModel,
    turn_text: str,
    previous_partner_text: str | None,
    level: str,
    categories: Sequence[Category],
    patterns_by_category: Mapping[str, Sequence[KnownPattern]],
    focus_patterns: Sequence[Pattern],
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    *,
    model: str,
    keep_alive: str | int | None = None,
    think: Think = False,
) -> TurnReview:
    """Ask the review model for the mistakes in one learner turn and resolve their patterns.

    Args:
        chat_model: The review model's backend.
        turn_text: The learner turn's final text.
        previous_partner_text: The partner turn before it, sent as context; ``None`` when there is none.
        level: The learner's level, one of :data:`LEVELS`.
        categories: The categories the model may use; suggestions with any other key are dropped.
        patterns_by_category: Every known pattern by category key: stored ones (zero-count included) and ones
            proposed earlier in the same review. Only stored patterns with at least one accepted mistake are listed
            in the prompt; all of them are used to merge near-duplicate keys.
        focus_patterns: The session's focus patterns; only their keys are kept as correct uses.
        threshold: Minimum confidence to keep a suggestion, from 0 to 1.
        model: Model name passed to ``chat_model``.
        keep_alive: Passed through to ``chat_model``.
        think: Thinking mode passed through to ``chat_model``; off by default.

    Returns:
        The usable mistakes with resolved pattern keys, the new patterns they need and the correct uses.

    Raises:
        ValueError: ``level``, ``categories`` or ``threshold`` is invalid.
        ReviewError: The reply is not JSON or does not match :data:`REVIEW_SCHEMA`.
        ModelError: The backend failed.
    """
    _check_threshold(threshold)
    if not turn_text.strip():
        return TurnReview()
    messages = build_review_messages(
        turn_text,
        level,
        categories,
        previous_partner_text=previous_partner_text,
        patterns_by_category=patterns_by_category,
        focus_patterns=focus_patterns,
    )
    reply = _ask(chat_model, messages, model, keep_alive, think)
    known_categories = {category.key for category in categories}
    working = {key: list(patterns) for key, patterns in patterns_by_category.items()}
    result = TurnReview()
    dropped = 0
    for mistake in reply.mistakes:
        if not _keep(mistake, turn_text, known_categories, threshold):
            continue
        resolved = _resolve_pattern(mistake, working)
        if resolved is None:
            dropped += 1
            continue
        resolved_mistake, new_pattern = resolved
        result.mistakes.append(resolved_mistake)
        if new_pattern is not None:
            working.setdefault(new_pattern.category_key, []).append(new_pattern)
            result.new_patterns.append(new_pattern)
    result.correct_uses.extend(_correct_uses(reply.correct_uses, focus_patterns, result.mistakes))
    return replace(result, dropped_pattern=dropped)


def build_review_messages(
    sentence: str,
    level: str,
    categories: Sequence[Category],
    *,
    previous_partner_text: str | None = None,
    patterns_by_category: Mapping[str, Sequence[KnownPattern]] | None = None,
    focus_patterns: Sequence[Pattern] = (),
) -> list[ChatMessage]:
    """Build the chat messages for reviewing one sentence: the filled review prompt, then the sentence.

    Args:
        sentence: The learner's sentence.
        level: The learner's level, one of :data:`LEVELS`.
        categories: The categories to offer the model.
        previous_partner_text: The partner's line before the sentence, given as context.
        patterns_by_category: Known patterns by category key; only stored patterns with at least one accepted
            mistake are listed.
        focus_patterns: The session's focus patterns, whose correct uses the model reports.

    Returns:
        A system message with the prompt and a user message with the sentence.

    Raises:
        ValueError: ``level`` is not one of :data:`LEVELS`, or ``categories`` is empty.
    """
    if level not in LEVELS:
        msg = f"Level must be one of {', '.join(LEVELS)}, not {level!r}."
        raise ValueError(msg)
    if not categories:
        msg = "At least one category is needed to review a sentence."
        raise ValueError(msg)
    prompt = Template(_prompt_template()).substitute(
        level=level,
        context=_context(previous_partner_text),
        categories="\n".join(f"- {c.key}: {c.name}. {c.description}" for c in categories),
        patterns=_pattern_listing(categories, patterns_by_category or {}),
        focus="\n".join(f"- {p.pattern_key}: {p.description_en}" for p in focus_patterns) or _NO_FOCUS,
    )
    return [{"role": "system", "content": prompt}, {"role": "user", "content": sentence}]


# endregion

# region Helpers


@functools.cache
def _prompt_template() -> str:
    text = resources.files("fehlerheft").joinpath("prompts", _PROMPT_FILE).read_text(encoding="utf-8")
    return _HEADER_COMMENT.sub("", text, count=1)


def _check_threshold(threshold: float) -> None:
    if not 0.0 <= threshold <= 1.0:
        msg = f"Confidence threshold must be between 0 and 1, not {threshold}."
        raise ValueError(msg)


def _context(previous_partner_text: str | None) -> str:
    if previous_partner_text is None or not previous_partner_text.strip():
        return _NO_CONTEXT
    line = " ".join(previous_partner_text.split())
    return (
        f"Just before it, the conversation partner said: „{line}“\n"
        "Use that line only to understand what the learner meant. Do not review the partner's words: every "
        "mistake must be in the learner's sentence."
    )


def _pattern_listing(categories: Sequence[Category], patterns_by_category: Mapping[str, Sequence[KnownPattern]]) -> str:
    blocks = []
    for category in categories:
        listed = [
            p
            for p in patterns_by_category.get(category.key, ())
            if isinstance(p, Pattern) and p.times_wrong > 0 and p.category_key == category.key
        ]
        if listed:
            lines = "\n".join(f"  - {p.pattern_key}: {p.description_en}" for p in listed)
            blocks.append(f"- {category.key}:\n{lines}")
    return "\n".join(blocks) or _NO_PATTERNS


def _ask(
    chat_model: ChatModel, messages: list[ChatMessage], model: str, keep_alive: str | int | None, think: Think
) -> ReviewReply:
    text = chat_model.chat(messages, model=model, schema=REVIEW_SCHEMA, keep_alive=keep_alive, think=think)
    return _parse_reply(text)


def _parse_reply(text: str) -> ReviewReply:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        msg = f"The review model's reply is not valid JSON ({exc.msg} at character {exc.pos}): {text[:80]!r}"
        raise ReviewError(msg) from exc
    try:
        return ReviewReply.model_validate(data)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(str(part) for part in error['loc']) or 'reply'}: {error['msg']}"
            for error in exc.errors()[:_MAX_REPORTED_ERRORS]
        ]
        more = exc.error_count() - len(problems)
        suffix = f" (and {more} more)" if more > 0 else ""
        msg = f"The review model's reply does not match the mistake schema: {'; '.join(problems)}{suffix}."
        raise ReviewError(msg) from exc


def _keep(mistake: Mistake, sentence: str, known: set[str], threshold: float) -> bool:
    if mistake.category_key not in known:
        _logger.warning(
            "Dropped a suggestion with unknown category %r: %r", mistake.category_key, mistake.original_span
        )
        return False
    if mistake.original_span not in sentence:
        _logger.warning("Dropped a suggestion whose span %r is not in the sentence %r", mistake.original_span, sentence)
        return False
    if mistake.corrected_span == mistake.original_span:
        _logger.warning("Dropped a suggestion that changes nothing: %r", mistake.original_span)
        return False
    if mistake.confidence < threshold:
        _logger.info(
            "Dropped a suggestion below the threshold (%.2f < %.2f): %r",
            mistake.confidence,
            threshold,
            mistake.original_span,
        )
        return False
    return True


def _slugify(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.lower().translate(_TRANSLITERATION))
    ascii_only = folded.encode("ascii", "ignore").decode("ascii")
    return _NOT_SLUG.sub("-", ascii_only).strip("-")[:_MAX_KEY_LENGTH].rstrip("-")


def _words(text: str, *, split_key: bool) -> list[str]:
    """Lower-cased words of a pattern key (split on ``-``) or of a description (split on non-letters)."""
    if split_key:
        return [word for word in text.lower().split("-") if word]
    return _WORD.findall(text.lower())


def _distance(a: str, b: str) -> int:
    """Levenshtein distance between two words."""
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (char_a != char_b)))
        previous = current
    return previous[-1]


def _typo_apart(a: str, b: str) -> bool:
    """Whether two different words are a typo apart: one character for a four-letter word, two for a longer one."""
    shortest = min(len(a), len(b))
    if shortest <= _SHORT_WORD:
        return False
    return _distance(a, b) <= (1 if shortest == _MEDIUM_WORD else 2)


def _same_words(a: Sequence[str], b: Sequence[str]) -> bool:
    """Whether both word lists hold the same words in any order, each word allowed one typo (see :func:`_typo_apart`)."""
    if not a or len(a) != len(b):
        return False
    rest = list(b)
    for word in sorted(a, key=lambda w: w in rest, reverse=True):  # exact partners first
        partner = next((i for i, other in enumerate(rest) if other == word), None)
        if partner is None:
            partner = next((i for i, other in enumerate(rest) if _typo_apart(word, other)), None)
        if partner is None:
            return False
        del rest[partner]
    return True


def _resolve_pattern(
    mistake: Mistake, known: Mapping[str, Sequence[KnownPattern]]
) -> tuple[Mistake, NewPattern | None] | None:
    """Return the mistake with its resolved pattern key and, for a new pattern, the pattern to create.

    ``None`` if the pattern key is empty. A key of a known pattern in another category moves the mistake to that
    pattern's category.
    """
    key = _slugify(mistake.pattern_key)
    if not key:
        _logger.warning("Dropped a suggestion without a usable pattern key %r: %r", mistake.pattern_key, mistake)
        return None
    category = mistake.category_key
    for other, patterns in known.items():
        if other != category and any(p.pattern_key == key for p in patterns):
            _logger.warning(
                "The pattern %r belongs to category %r, not %r: using %r for the mistake", key, other, category, other
            )
            category = other
            break
    match = _closest(key, mistake.pattern_description, known.get(category, ()))
    if match is not None:
        if match != key:
            _logger.info("Merged proposed pattern %r into the known pattern %r", key, match)
        return mistake.model_copy(update={"pattern_key": match, "category_key": category}), None
    new_pattern = NewPattern(
        pattern_key=key,
        category_key=category,
        description_en=mistake.pattern_description.strip() or mistake.explanation_en,
        example_correct=mistake.example_correct.strip() or mistake.corrected_sentence,
    )
    return mistake.model_copy(update={"pattern_key": key, "category_key": category}), new_pattern


def _closest(key: str, description: str, candidates: Sequence[KnownPattern]) -> str | None:
    """The key of the first candidate with the same words as ``key`` or as ``description``; an exact key wins."""
    if any(pattern.pattern_key == key for pattern in candidates):
        return key
    key_words = _words(key, split_key=True)
    description_words = _words(description, split_key=False)
    for pattern in candidates:
        if _same_words(key_words, _words(pattern.pattern_key, split_key=True)) or _same_words(
            description_words, _words(pattern.description_en, split_key=False)
        ):
            return pattern.pattern_key
    return None


def _correct_uses(reported: Sequence[str], focus: Sequence[Pattern], mistakes: Sequence[Mistake]) -> list[str]:
    focus_keys = {p.pattern_key for p in focus}
    wrong = {m.pattern_key for m in mistakes}
    uses: list[str] = []
    for key in reported:
        if key not in focus_keys:
            _logger.info("Ignored a correct use of %r, which is not a focus pattern of this session", key)
        elif key in wrong:
            _logger.info("Ignored a correct use of %r: the same turn has a mistake of that pattern", key)
        elif key not in uses:
            uses.append(key)
    return uses


def _learner_turns(turns: Sequence[Turn]) -> list[tuple[Turn, str | None]]:
    """Pair each learner turn with the text of the nearest partner turn before it."""
    pairs: list[tuple[Turn, str | None]] = []
    previous: str | None = None
    for turn in sorted(turns, key=lambda t: t.idx):
        if turn.role == "partner":
            previous = turn.text_final
        else:
            pairs.append((turn, previous))
    return pairs


def _review_with_retry(
    chat_model: ChatModel,
    turn: Turn,
    previous: str | None,
    level: str,
    categories: Sequence[Category],
    known: Mapping[str, Sequence[KnownPattern]],
    focus: Sequence[Pattern],
    settings: Settings,
    keep_alive: str | int | None,
) -> TurnReview:
    review = functools.partial(
        review_turn,
        chat_model,
        turn.text_final,
        previous,
        level,
        categories,
        known,
        focus,
        settings.review_threshold,
        model=settings.review_model,
        keep_alive=keep_alive,
        think=settings.think,
    )
    try:
        return review()
    except ModelError as error:
        _logger.warning("Reviewing turn %d failed, retrying once: %s", turn.idx, error)
    try:
        return review()
    except ModelError as error:
        msg = f"The review of turn {turn.idx} failed twice, so the review stopped: {error}"
        raise ReviewError(msg) from error


def _proposed(turn_id: int, mistake: Mistake) -> ProposedMistake:
    return ProposedMistake(
        turn_id=turn_id,
        original_span=mistake.original_span,
        corrected_span=mistake.corrected_span,
        corrected_sentence=mistake.corrected_sentence,
        category_key=mistake.category_key,
        pattern_key=mistake.pattern_key,
        explanation_en=mistake.explanation_en,
        confidence=mistake.confidence,
    )


# endregion

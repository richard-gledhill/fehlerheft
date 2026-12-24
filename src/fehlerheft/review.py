"""Review: find the mistakes in a learner's turns with the review model (FR3, FR3.1, FR3.4, FR4, FR4.2, NFR5, NFR6).

:func:`review_session` reviews every learner turn of a session, each turn's final text with the partner turn before
it as context, and returns a :class:`~fehlerheft.store.ReviewResult` for :meth:`~fehlerheft.store.Store.record_review`.
:func:`review_stored_turn` does the same for one turn while the session runs, and :func:`review_session` then skips
that turn. :func:`review_turn` reviews one sentence; the correction evaluation calls it with no context, patterns or
focus.

The model is asked for structured output (:data:`REVIEW_SCHEMA`) and its reply is then checked here, because a local
model can still return something unusable. A reply that is not JSON or breaks the schema raises
:class:`ReviewError`. Single suggestions that are well formed but unusable are dropped and logged instead, so one
bad item does not lose the rest: an unknown category, an ``original_span`` that is not in the sentence, a
correction that changes nothing, or a confidence below the threshold (NFR6: when unsure, omit).

**Catch-all keys.** A pattern must fit every mistake in it, because the review shows its description with each one.
So a category's name (``other``) is never a pattern, and a pattern about one word is only used for that word; see
:func:`_resolve_pattern`.

**Pattern identity (SPEC.md §4).** The model picks a known ``pattern_key`` or proposes a new one. The key is
slugified, then compared with every known pattern of the mistake's category, zero-count ones and those proposed
earlier in the same review included: key against key, and the proposed description against known descriptions. A
token rule on either reuses the known key: both strings must have exactly the same words, in any order (see
:func:`_same_words`). There is no typo tolerance and no string ratio, because opposite rules differ by one letter or
a prefix (``einen`` and ``einem``, ``separable`` and ``inseparable``) or by one word (``perfekt-sein-movement`` and
``perfekt-haben-movement``). A key that is empty after slugifying makes the suggestion invalid: it is dropped and logged. A key that names a stored pattern of another category keeps
that stored pattern's category. The prompt lists only patterns with at least one accepted mistake.
"""

from __future__ import annotations

import functools
import json
import logging
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from importlib import resources
from string import Template
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from fehlerheft.config import Settings
from fehlerheft.languages import LEVELS, Category, load_categories
from fehlerheft.models import ChatMessage, ChatModel, ModelError, Think
from fehlerheft.store import (
    NewPattern,
    NotFoundError,
    Pattern,
    ProposedMistake,
    ReviewResult,
    Store,
    Turn,
    is_wording_pattern,
    pattern_slug,
    wording_pattern_description,
    wording_pattern_key,
)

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
    "review_stored_turn",
    "review_turn",
]

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_CONFIDENCE_THRESHOLD = 0.7
_WORD = re.compile(r"[^\W\d_]+")
_PROMPT_FILE = "review.md"
_HEADER_COMMENT = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
_MAX_REPORTED_ERRORS = 3
_VOCABULARY = "vocabulary"
"""The category whose patterns are each about one word or phrase (rule 7 of the prompt), named in their key."""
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


@dataclass(frozen=True)
class _Setup:
    """What every turn review of a session shares."""

    level: str
    categories: Sequence[Category]
    known: dict[str, list[KnownPattern]]
    """Every known pattern by category key; a session review adds the ones it proposes."""
    focus: Sequence[Pattern]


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

    A turn already reviewed during the session (:func:`review_stored_turn`) is not reviewed again: its mistakes are in
    the store, and its stored correct uses join the result if their pattern is still a focus pattern of the session.
    Each other learner turn's ``text_final`` is reviewed with the partner turn before it as context, using the session's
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
    setup = _setup(store, settings, session_id, categories)
    known, focus = setup.known, setup.focus
    focus_keys = {p.pattern_key for p in focus}
    mistakes: list[ProposedMistake] = []
    new_patterns: list[NewPattern] = []
    correct_uses: list[str] = []
    for turn, previous in _learner_turns(store.list_turns(session_id)):
        if turn.reviewed_at is not None:
            _add_once(correct_uses, [key for key in turn.correct_uses if key in focus_keys])
            continue
        found = _review_with_retry(chat_model, turn, previous, setup, settings, keep_alive)
        mistakes.extend(_proposed(turn.id, mistake) for mistake in found.mistakes)
        for proposed in found.new_patterns:
            known.setdefault(proposed.category_key, []).append(proposed)
        new_patterns.extend(found.new_patterns)
        _add_once(correct_uses, found.correct_uses)
    return ReviewResult(mistakes, new_patterns, correct_uses, settings.review_model)


def review_stored_turn(
    chat_model: ChatModel,
    store: Store,
    settings: Settings,
    session_id: int,
    turn_id: int,
    *,
    categories: Sequence[Category] | None = None,
    keep_alive: str | int | None = None,
) -> ReviewResult:
    """Review one learner turn of a session and return what :meth:`Store.record_turn_review` needs (FR3.4).

    The turn gets the same context, known patterns and focus patterns as in :func:`review_session`. It is tried once:
    the learner can ask again. Nothing is stored here.

    Args:
        chat_model: The review model's backend.
        store: The learner's store, read only.
        settings: ``review_model``, ``review_threshold``, ``think`` and the language data location.
        session_id: The turn's session.
        turn_id: The learner turn.
        categories: The categories to use; loaded from ``settings`` when not given.
        keep_alive: Passed through to ``chat_model``.

    Returns:
        The turn's proposed mistakes, new patterns and correct uses, with ``review_model`` set.

    Raises:
        NotFoundError: The session does not exist, or has no such learner turn.
        ModelError: The backend failed or its reply was unusable (:class:`ReviewError`).
        CategoryError: The categories could not be loaded.
    """
    setup = _setup(store, settings, session_id, categories)
    pairs = _learner_turns(store.list_turns(session_id))
    found = next(((turn, previous) for turn, previous in pairs if turn.id == turn_id), None)
    if found is None:
        msg = "No such turn."
        raise NotFoundError(msg)
    turn, previous = found
    result = _reviewer(chat_model, turn, previous, setup, settings, keep_alive)()
    mistakes = [_proposed(turn.id, mistake) for mistake in result.mistakes]
    return ReviewResult(mistakes, result.new_patterns, result.correct_uses, settings.review_model)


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
    catch_all = {pattern_slug(key) for key in known_categories} | {"other"}
    working = {key: list(patterns) for key, patterns in patterns_by_category.items()}
    result = TurnReview()
    dropped = 0
    for mistake in reply.mistakes:
        if not _keep(mistake, turn_text, known_categories, threshold):
            continue
        resolved = _resolve_pattern(mistake, working, catch_all)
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


def _words(text: str, *, split_key: bool) -> list[str]:
    """Words of a pattern key (split on ``-``) or of a description (split on non-letters), NFC-normalised and folded."""
    folded = unicodedata.normalize("NFC", text).casefold()
    if split_key:
        return [word for word in folded.split("-") if word]
    return _WORD.findall(folded)


def _same_words(a: Sequence[str], b: Sequence[str]) -> bool:
    """Whether both word lists hold exactly the same words, in any order (no typo tolerance)."""
    return bool(a) and Counter(a) == Counter(b)


def _resolve_pattern(
    mistake: Mistake, known: Mapping[str, Sequence[KnownPattern]], catch_all: Collection[str]
) -> tuple[Mistake, NewPattern | None] | None:
    """Return the mistake with its resolved pattern key and, for a new pattern, the pattern to create.

    ``None`` if the pattern key is empty. A key of a known pattern in another category moves the mistake to that
    pattern's category. Two keys are not trusted, and the mistake gets the pattern for its own correct wording instead:
    one in ``catch_all`` (a category's name), and a known word's pattern when the correction does not use that word.
    """
    key = pattern_slug(mistake.pattern_key)
    if not key:
        _logger.warning("Dropped a suggestion without a usable pattern key %r: %r", mistake.pattern_key, mistake)
        return None
    if key in catch_all:
        _logger.info("The pattern key %r names no rule: using the correct wording instead", key)
        return _by_wording(mistake, known)
    category = mistake.category_key
    for other, patterns in known.items():
        if other != category and any(p.pattern_key == key for p in patterns):
            _logger.warning(
                "The pattern %r belongs to category %r, not %r: using %r for the mistake", key, other, category, other
            )
            category = other
            break
    resolved, new_pattern = _match_or_create(
        mistake.model_copy(update={"pattern_key": key, "category_key": category}), known
    )
    if new_pattern is None:
        pattern = next(p for p in known[category] if p.pattern_key == resolved.pattern_key)
        if not _wording_fits(pattern, mistake):
            _logger.info("The pattern %r is about another word: using the correct wording instead", pattern.pattern_key)
            return _by_wording(mistake, known)
    return resolved, new_pattern


def _match_or_create(
    mistake: Mistake, known: Mapping[str, Sequence[KnownPattern]]
) -> tuple[Mistake, NewPattern | None]:
    """Give the mistake the known pattern with the same words in its category, or a new pattern for its (slug) key."""
    key, category = mistake.pattern_key, mistake.category_key
    match = _closest(key, mistake.pattern_description, known.get(category, ()))
    if match is not None:
        if match != key:
            _logger.info("Merged proposed pattern %r into the known pattern %r", key, match)
        return mistake.model_copy(update={"pattern_key": match}), None
    return mistake, NewPattern(
        pattern_key=key,
        category_key=category,
        description_en=mistake.pattern_description.strip() or mistake.explanation_en,
        example_correct=mistake.example_correct.strip() or mistake.corrected_sentence,
    )


def _by_wording(mistake: Mistake, known: Mapping[str, Sequence[KnownPattern]]) -> tuple[Mistake, NewPattern | None]:
    """Give the mistake the pattern for its own correct wording, whatever pattern the model named.

    Only the exact key matches: the same words in another order are another wording (``ich habe``, ``habe ich``).
    """
    key = wording_pattern_key(mistake.category_key, mistake.corrected_span)
    for category, patterns in known.items():
        if any(p.pattern_key == key for p in patterns):
            return mistake.model_copy(update={"pattern_key": key, "category_key": category}), None
    return mistake.model_copy(update={"pattern_key": key}), NewPattern(
        pattern_key=key,
        category_key=mistake.category_key,
        description_en=wording_pattern_description(mistake.corrected_span),
        example_correct=mistake.corrected_sentence,
    )


def _wording_fits(pattern: KnownPattern, mistake: Mistake) -> bool:
    """Whether a pattern about one word or phrase is about this correction; a pattern about a rule always fits.

    The pattern's words are those of its key after the category. They must be in the corrected sentence, in that order,
    and one of them in the part that was corrected. A longer form of the last word counts (``vollkornbrote``).
    """
    prefix = f"{pattern_slug(pattern.category_key)}-"
    about_words = pattern.category_key == _VOCABULARY or is_wording_pattern(pattern.description_en)
    if not (about_words and pattern.pattern_key.startswith(prefix)):
        return True
    wording = pattern.pattern_key.removeprefix(prefix)
    sentence = pattern_slug(mistake.corrected_sentence, max_length=None)
    span = pattern_slug(mistake.corrected_span, max_length=None)
    return f"-{wording}" in f"-{sentence}" and any(f"-{word}" in f"-{span}" for word in wording.split("-"))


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


def _setup(store: Store, settings: Settings, session_id: int, categories: Sequence[Category] | None) -> _Setup:
    session = store.get_session(session_id)
    if categories is None:
        categories = load_categories(settings.language, settings.language_override_dir)
    focus = [p for p in (store.get_pattern(k) for k in store.session_focus(session_id)) if p is not None]
    known: dict[str, list[KnownPattern]] = {}
    for pattern in store.list_patterns():
        known.setdefault(pattern.category_key, []).append(pattern)
    return _Setup(session.level, categories, known, focus)


def _add_once(found: list[str], keys: Sequence[str]) -> None:
    """Append the keys not yet in ``found``: a focus pattern counts once per session (FR4.2)."""
    for key in keys:
        if key not in found:
            found.append(key)


def _reviewer(
    chat_model: ChatModel,
    turn: Turn,
    previous: str | None,
    setup: _Setup,
    settings: Settings,
    keep_alive: str | int | None,
) -> Callable[[], TurnReview]:
    """The call that reviews one stored turn."""
    return functools.partial(
        review_turn,
        chat_model,
        turn.text_final,
        previous,
        setup.level,
        setup.categories,
        setup.known,
        setup.focus,
        settings.review_threshold,
        model=settings.review_model,
        keep_alive=keep_alive,
        think=settings.think,
    )


def _review_with_retry(
    chat_model: ChatModel,
    turn: Turn,
    previous: str | None,
    setup: _Setup,
    settings: Settings,
    keep_alive: str | int | None,
) -> TurnReview:
    review = _reviewer(chat_model, turn, previous, setup, settings, keep_alive)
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

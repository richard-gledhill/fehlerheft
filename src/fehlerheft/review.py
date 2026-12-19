"""Review: find the mistakes in a learner's sentence with the review model (FR3, FR3.1, NFR6).

Phase 0 reviews one sentence at a time, which is what the correction evaluation needs. Phase 1 adds context from
earlier turns, pattern keys and focus-pattern uses on top of :func:`review_sentence`.

The model is asked for structured output (:data:`REVIEW_SCHEMA`) and its reply is then checked here, because a local
model can still return something unusable. A reply that is not JSON or breaks the schema raises
:class:`ReviewError`. Single suggestions that are well formed but unusable are dropped and logged instead, so one
bad item does not lose the rest: an unknown category, an ``original_span`` that is not in the sentence, a
correction that changes nothing, or a confidence below the threshold (NFR6: when unsure, omit).
"""

from __future__ import annotations

import functools
import json
import logging
import re
from importlib import resources
from string import Template
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.json_schema import SkipJsonSchema

from fehlerheft.languages import Category
from fehlerheft.models import ChatMessage, ChatModel, ModelError, Think

__all__ = [
    "DEFAULT_CONFIDENCE_THRESHOLD",
    "LEVELS",
    "REVIEW_SCHEMA",
    "Mistake",
    "ReviewError",
    "ReviewReply",
    "build_review_messages",
    "review_sentence",
]

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_CONFIDENCE_THRESHOLD = 0.7
LEVELS = ("A1", "A2", "B1")
_PROMPT_FILE = "review.md"
_HEADER_COMMENT = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
_MAX_REPORTED_ERRORS = 3


class Mistake(BaseModel):
    """One error in a learner sentence, as the review model reports it.

    Attributes:
        original_span: The learner's wording that contains the error, copied from the sentence.
        corrected_span: What replaces ``original_span``.
        corrected_sentence: The whole sentence with this one error corrected.
        category_key: Key of a :class:`~fehlerheft.languages.Category`.
        explanation_en: One or two sentences in English.
        confidence: The model's confidence that this is a real error, from 0 to 1.
        pattern_key: The recurring pattern this mistake belongs to; filled in Phase 1, so not asked of the model yet.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    original_span: str = Field(min_length=1)
    corrected_span: str = Field(min_length=1)
    corrected_sentence: str = Field(min_length=1)
    category_key: str = Field(min_length=1)
    explanation_en: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    pattern_key: SkipJsonSchema[str | None] = None


class ReviewReply(BaseModel):
    """The whole reply the review model must give: an empty ``mistakes`` list means the sentence is correct."""

    model_config = ConfigDict(extra="forbid")

    mistakes: list[Mistake]


REVIEW_SCHEMA: dict[str, Any] = ReviewReply.model_json_schema()
"""JSON schema passed to the chat model for structured output."""

# endregion

# region Errors


class ReviewError(ModelError):
    """The review model's reply could not be used; the message says why."""


# endregion

# region Public API


def review_sentence(
    chat_model: ChatModel,
    sentence: str,
    level: str,
    categories: list[Category],
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    *,
    model: str,
    keep_alive: str | int | None = None,
    think: Think = False,
) -> list[Mistake]:
    """Ask the review model for the mistakes in one sentence.

    Args:
        chat_model: The review model's backend.
        sentence: The learner's sentence (a turn's final text).
        level: The learner's level, one of :data:`LEVELS`.
        categories: The categories the model may use; suggestions with any other key are dropped.
        threshold: Minimum confidence to keep a suggestion, from 0 to 1.
        model: Model name passed to ``chat_model``.
        keep_alive: Passed through to ``chat_model``.
        think: Thinking mode passed through to ``chat_model``; off by default.

    Returns:
        The usable mistakes in the order the model gave them; empty when the sentence is correct.

    Raises:
        ValueError: ``level``, ``categories`` or ``threshold`` is invalid.
        ReviewError: The reply is not JSON or does not match :data:`REVIEW_SCHEMA`.
        ModelError: The backend failed.
    """
    if not 0.0 <= threshold <= 1.0:
        msg = f"Confidence threshold must be between 0 and 1, not {threshold}."
        raise ValueError(msg)
    if not sentence.strip():
        return []
    messages = build_review_messages(sentence, level, categories)
    text = chat_model.chat(messages, model=model, schema=REVIEW_SCHEMA, keep_alive=keep_alive, think=think)
    reply = _parse_reply(text)
    known = {category.key for category in categories}
    return [mistake for mistake in reply.mistakes if _keep(mistake, sentence, known, threshold)]


def build_review_messages(sentence: str, level: str, categories: list[Category]) -> list[ChatMessage]:
    """Build the chat messages for reviewing one sentence: the filled review prompt, then the sentence.

    Args:
        sentence: The learner's sentence.
        level: The learner's level, one of :data:`LEVELS`.
        categories: The categories to offer the model.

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
    listing = "\n".join(f"- {c.key}: {c.name}. {c.description}" for c in categories)
    prompt = Template(_prompt_template()).substitute(level=level, categories=listing)
    return [{"role": "system", "content": prompt}, {"role": "user", "content": sentence}]


# endregion

# region Helpers


@functools.cache
def _prompt_template() -> str:
    text = resources.files("fehlerheft").joinpath("prompts", _PROMPT_FILE).read_text(encoding="utf-8")
    return _HEADER_COMMENT.sub("", text, count=1)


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


# endregion

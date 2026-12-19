"""Tests for reviewing one learner sentence with the review model.

Covers: FR3 (partial), FR3.1 (partial), FR7.3 (partial), NFR6
"""

from __future__ import annotations

import json
import logging
from importlib import resources
from typing import Any

import pytest
from fakes import FakeChatModel

from fehlerheft.languages import Category, load_categories
from fehlerheft.models import ModelError
from fehlerheft.review import (
    REVIEW_SCHEMA,
    Mistake,
    ReviewError,
    build_review_messages,
    review_sentence,
)

# region Test helpers

_SENTENCE = "Gestern ich habe ins Kino gegangen."
_CATEGORIES = load_categories("de")


def _item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "original_span": "habe",
        "corrected_span": "bin",
        "corrected_sentence": "Gestern ich bin ins Kino gegangen.",
        "category_key": "perfekt_auxiliary",
        "explanation_en": "Verbs of movement form the Perfekt with 'sein'.",
        "confidence": 0.9,
    }
    item.update(overrides)
    return item


def _reply(*items: dict[str, Any]) -> str:
    return json.dumps({"mistakes": list(items)})


def _review(fake: FakeChatModel, sentence: str = _SENTENCE, threshold: float = 0.7) -> list[Mistake]:
    return review_sentence(fake, sentence, "A2", _CATEGORIES, threshold, model="review-model")


# endregion

# region Constants and types

# region REVIEW_SCHEMA


def test_review_schema_requires_mistakes_array_without_pattern_key() -> None:
    mistake_schema = REVIEW_SCHEMA["$defs"]["Mistake"]

    assert REVIEW_SCHEMA["required"] == ["mistakes"]
    assert REVIEW_SCHEMA["properties"]["mistakes"]["type"] == "array"
    assert "pattern_key" not in mistake_schema["properties"]
    assert mistake_schema["additionalProperties"] is False
    assert mistake_schema["properties"]["confidence"] == {
        "maximum": 1.0,
        "minimum": 0.0,
        "title": "Confidence",
        "type": "number",
    }


# endregion

# endregion

# region Errors


def test_review_error_is_model_error() -> None:
    # Callers that handle backend failures (ModelError) also handle unusable replies.
    assert issubclass(ReviewError, ModelError)


# endregion

# region Public API

# region review_sentence


def test_review_sentence_valid_reply_returns_mistakes() -> None:
    word_order = _item(
        original_span="Gestern ich habe",
        corrected_span="Gestern habe ich",
        corrected_sentence="Gestern habe ich ins Kino gegangen.",
        category_key="word_order",
        explanation_en="In a main clause the verb comes second.",
        confidence=0.95,
    )
    fake = FakeChatModel()
    fake.queue(_reply(word_order, _item()))

    mistakes = _review(fake)

    assert mistakes == [Mistake(**word_order), Mistake(**_item())]
    assert mistakes[1].pattern_key is None


def test_review_sentence_no_mistakes_returns_empty_list() -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    assert _review(fake, "Gestern bin ich ins Kino gegangen.") == []


def test_review_sentence_sends_schema_model_and_sentence() -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    review_sentence(fake, _SENTENCE, "A2", _CATEGORIES, model="review-model", keep_alive="5m")

    call = fake.calls[0]
    assert call.schema == REVIEW_SCHEMA
    assert call.model == "review-model"
    assert call.keep_alive == "5m"
    assert call.messages[-1] == {"role": "user", "content": _SENTENCE}


def test_review_sentence_think_off_by_default_and_passed_through() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(), _reply())

    review_sentence(fake, _SENTENCE, "A2", _CATEGORIES, model="m")
    review_sentence(fake, _SENTENCE, "A2", _CATEGORIES, model="m", think="low")

    assert [call.think for call in fake.calls] == [False, "low"]


def test_review_sentence_filters_below_threshold() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(confidence=0.69), _item(confidence=0.7)))

    mistakes = _review(fake, threshold=0.7)

    assert [m.confidence for m in mistakes] == [0.7]


def test_review_sentence_unknown_category_dropped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(category_key="tense"), _item()))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        mistakes = _review(fake)

    assert [m.category_key for m in mistakes] == ["perfekt_auxiliary"]
    assert "unknown category 'tense'" in caplog.text


def test_review_sentence_span_not_in_sentence_dropped(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(original_span="hab"), _item(original_span="Kinos"), _item()))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        mistakes = _review(fake)

    # "hab" is a substring of "habe", so it stays; "Kinos" does not occur.
    assert [m.original_span for m in mistakes] == ["hab", "habe"]
    assert "span 'Kinos' is not in the sentence" in caplog.text


def test_review_sentence_unchanged_correction_dropped(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(corrected_span="habe")))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        assert _review(fake) == []

    assert "changes nothing" in caplog.text


def test_review_sentence_malformed_json_raises() -> None:
    fake = FakeChatModel()
    fake.queue('{"mistakes": [')

    with pytest.raises(ReviewError, match="not valid JSON"):
        _review(fake)


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        ("[]", "reply: Input should be"),
        ('{"errors": []}', "mistakes: Field required"),
        (_reply(_item(confidence=1.5)), r"mistakes\.0\.confidence: Input should be less than or equal to 1"),
        (_reply(_item(original_span="")), r"mistakes\.0\.original_span: String should have at least 1"),
        (_reply(_item(note="x")), r"mistakes\.0\.note: Extra inputs are not permitted"),
    ],
)
def test_review_sentence_schema_violation_raises(reply: str, message: str) -> None:
    fake = FakeChatModel()
    fake.queue(reply)

    with pytest.raises(ReviewError, match=message):
        _review(fake)


def test_review_sentence_many_violations_summarised() -> None:
    fake = FakeChatModel()
    fake.queue(json.dumps({"mistakes": [{}]}))

    with pytest.raises(ReviewError, match=r"\(and 3 more\)"):
        _review(fake)


def test_review_sentence_backend_error_propagates() -> None:
    fake = FakeChatModel()
    fake.queue(ModelError("Cannot reach Ollama"))

    with pytest.raises(ModelError, match="Cannot reach Ollama"):
        _review(fake)


def test_review_sentence_blank_sentence_skips_model() -> None:
    fake = FakeChatModel()

    assert _review(fake, "   ") == []
    assert fake.calls == []


@pytest.mark.parametrize("threshold", [-0.1, 1.1])
def test_review_sentence_bad_threshold_raises(threshold: float) -> None:
    with pytest.raises(ValueError, match="between 0 and 1"):
        _review(FakeChatModel(), threshold=threshold)


# endregion

# region build_review_messages


def test_build_review_messages_prompt_lists_categories_and_level() -> None:
    system, user = build_review_messages(_SENTENCE, "A1", _CATEGORIES)

    assert system["role"] == "system"
    assert user == {"role": "user", "content": _SENTENCE}
    prompt = system["content"]
    for category in _CATEGORIES:
        assert f"- {category.key}: {category.name}. {category.description}" in prompt
    assert "at level A1" in prompt
    assert "$" not in prompt


def test_build_review_messages_header_comment_removed() -> None:
    (system, _) = build_review_messages(_SENTENCE, "A2", _CATEGORIES)

    assert "<!--" not in system["content"]
    assert "Serves FR3" not in system["content"]
    assert system["content"].startswith("You are")


def test_build_review_messages_bad_level_raises() -> None:
    with pytest.raises(ValueError, match="Level must be one of A1, A2, B1"):
        build_review_messages(_SENTENCE, "C2", _CATEGORIES)


def test_build_review_messages_no_categories_raises() -> None:
    with pytest.raises(ValueError, match="At least one category"):
        build_review_messages(_SENTENCE, "A2", [])


def test_build_review_messages_custom_categories_used() -> None:
    # FR7.3: categories are data, so the prompt lists whatever list it is given.
    custom = [Category("genus", "Genus", "Falsches Genus.")]

    (system, _) = build_review_messages(_SENTENCE, "A2", custom)

    assert "- genus: Genus. Falsches Genus." in system["content"]
    assert "perfekt_auxiliary:" not in system["content"]


def test_review_prompt_resource_readable_via_importlib() -> None:
    resource = resources.files("fehlerheft").joinpath("prompts", "review.md")

    assert resource.is_file()
    text = resource.read_text(encoding="utf-8")
    assert "FR3" in text
    assert "NFR6" in text


# endregion

# endregion

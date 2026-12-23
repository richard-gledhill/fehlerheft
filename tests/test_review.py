"""Tests for reviewing a session, a turn and a sentence with the review model.

Covers: FR3, FR3.1, FR3.4, FR4 (pattern identity), FR4.2 (correct uses), FR7.3 (partial), NFR5 (retry), NFR6
"""

from __future__ import annotations

import json
import logging
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeChatModel

from fehlerheft.config import Settings
from fehlerheft.languages import Category, load_categories
from fehlerheft.models import ModelError
from fehlerheft.review import (
    REVIEW_SCHEMA,
    KnownPattern,
    Mistake,
    ReviewError,
    TurnReview,
    build_review_messages,
    review_session,
    review_stored_turn,
    review_turn,
)
from fehlerheft.store import NewPattern, NotFoundError, Pattern, ProposedMistake, ReviewResult, Store

# region Test helpers

_SENTENCE = "Gestern ich habe ins Kino gegangen."
_CATEGORIES = load_categories("de")


def _item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "original_span": "habe",
        "corrected_span": "bin",
        "corrected_sentence": "Gestern ich bin ins Kino gegangen.",
        "category_key": "perfekt_auxiliary",
        "pattern_key": "perfekt-sein-movement",
        "pattern_description": "Verbs of movement form the Perfekt with 'sein'.",
        "example_correct": "Ich bin nach Hause gefahren.",
        "explanation_en": "Verbs of movement form the Perfekt with 'sein'.",
        "confidence": 0.9,
    }
    item.update(overrides)
    return item


def _phase0_item(**overrides: Any) -> dict[str, Any]:
    """An item as a Phase 0 reply gave it, without the pattern fields."""
    item = _item(**overrides)
    for name in ("pattern_key", "pattern_description", "example_correct"):
        del item[name]
    return item


def _reply(*items: dict[str, Any]) -> str:
    return json.dumps({"mistakes": list(items)})


def _review(fake: FakeChatModel, sentence: str = _SENTENCE, threshold: float = 0.7) -> list[Mistake]:
    return review_turn(fake, sentence, None, "A2", _CATEGORIES, {}, [], threshold, model="review-model").mistakes


def _review_turn(
    fake: FakeChatModel,
    known: dict[str, list[KnownPattern]],
    *,
    previous: str | None = None,
    text: str = _SENTENCE,
) -> TurnReview:
    return review_turn(fake, text, previous, "A2", _CATEGORIES, known, [], model="review-model")


def _stored(key: str, description: str, *, times_wrong: int = 1, category: str = "perfekt_auxiliary") -> Pattern:
    return Pattern(key, category, description, "Ich bin gegangen.", times_wrong, 0, None, None)


def _store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data" / "fehlerheft.db")


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        config_dir=tmp_path / "config", data_dir=tmp_path / "data", review_model="review-model", think=False
    )


# endregion

# region Constants and types

# region REVIEW_SCHEMA


def test_review_schema_requires_every_field_of_model() -> None:
    mistake_schema = REVIEW_SCHEMA["$defs"]["Mistake"]

    assert REVIEW_SCHEMA["required"] == ["mistakes", "correct_uses"]
    assert REVIEW_SCHEMA["properties"]["mistakes"]["type"] == "array"
    assert REVIEW_SCHEMA["properties"]["correct_uses"]["items"] == {"type": "string"}
    assert REVIEW_SCHEMA["additionalProperties"] is False
    assert mistake_schema["additionalProperties"] is False
    assert {"pattern_key", "pattern_description", "example_correct"} <= set(mistake_schema["required"])
    assert set(mistake_schema["required"]) == set(mistake_schema["properties"])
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

# region review_session


def _seed_pattern(store: Store, key: str, description: str, *, accepted: bool = True) -> None:
    """Create a stored pattern through an earlier reviewed session; ``accepted`` gives it one accepted mistake."""
    session = store.start_session(level="A2", scenario_key=None, live_model="live")
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.")
    store.end_session(session.id)
    store.set_session_status(session.id, "reviewing", expected="ended")
    mistake = ProposedMistake(turn.id, "habe", "bin", "Ich bin gegangen.", "perfekt_auxiliary", key, "sein", 0.9)
    pattern = NewPattern(key, "perfekt_auxiliary", description, "Ich bin gegangen.")
    (stored,) = store.record_review(session.id, ReviewResult([mistake], [pattern]))
    if accepted:
        store.set_mistake_status(stored.id, "accepted")


def _session(store: Store, *texts: str, focus: tuple[str, ...] = ()) -> int:
    """Start a session whose turns alternate partner, learner, ... starting with the partner's opening line."""
    session = store.start_session(level="B1", scenario_key=None, live_model="live")
    for idx, text in enumerate(texts):
        store.add_turn(session.id, role="partner" if idx % 2 == 0 else "learner", text=text)
    store.set_session_focus(session.id, focus)
    return session.id


def test_review_session_reviews_learner_turns_with_context(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Was hast du gestern gemacht?", _SENTENCE, "Und dann?", "Dann ich schlafe.")
    fake = FakeChatModel()
    fake.queue(_reply(_item()), _reply())

    result = review_session(fake, store, _settings(tmp_path), session_id)

    # Each learner turn's final text is the user message; the partner turn before it is context in the prompt.
    assert [call.messages[-1]["content"] for call in fake.calls] == [_SENTENCE, "Dann ich schlafe."]
    assert "„Was hast du gestern gemacht?“" in fake.calls[0].messages[0]["content"]
    assert "„Und dann?“" in fake.calls[1].messages[0]["content"]
    assert "at level B1" in fake.calls[0].messages[0]["content"]
    assert {call.model for call in fake.calls} == {"review-model"}
    assert {call.think for call in fake.calls} == {False}
    learner_turn = store.list_turns(session_id)[1]
    assert result.mistakes == [
        ProposedMistake(
            learner_turn.id,
            "habe",
            "bin",
            "Gestern ich bin ins Kino gegangen.",
            "perfekt_auxiliary",
            "perfekt-sein-movement",
            "Verbs of movement form the Perfekt with 'sein'.",
            0.9,
        )
    ]
    assert [p.pattern_key for p in result.new_patterns] == ["perfekt-sein-movement"]
    assert result.correct_uses == []
    assert result.review_model == "review-model"


def test_review_session_reads_edited_final_text(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!", "Ich habe gegangen.")
    learner = store.list_turns(session_id)[1]
    store.edit_turn_text(learner.id, "Ich bin gegangen.")
    fake = FakeChatModel()
    fake.queue(_reply())

    review_session(fake, store, _settings(tmp_path), session_id)

    assert fake.calls[0].messages[-1]["content"] == "Ich bin gegangen."


def test_review_session_result_storable_by_record_review(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!", _SENTENCE)
    store.end_session(session_id)
    store.set_session_status(session_id, "reviewing", expected="ended")
    fake = FakeChatModel()
    fake.queue(_reply(_item()))

    stored = store.record_review(session_id, review_session(fake, store, _settings(tmp_path), session_id))

    assert [m.pattern_key for m in stored] == ["perfekt-sein-movement"]
    assert store.get_session(session_id).status == "reviewed"


def test_review_session_merges_near_duplicate_across_turns(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!", _SENTENCE, "Und?", "Ich habe gefahren.")
    fake = FakeChatModel()
    second = _item(
        original_span="habe",
        corrected_sentence="Ich bin gefahren.",
        pattern_key="perfekt-sein-movements",
    )
    fake.queue(_reply(_item()), _reply(second))

    result = review_session(fake, store, _settings(tmp_path), session_id)

    assert [m.pattern_key for m in result.mistakes] == ["perfekt-sein-movement", "perfekt-sein-movement"]
    assert [p.pattern_key for p in result.new_patterns] == ["perfekt-sein-movement"]


def test_review_session_uses_stored_focus_for_correct_uses(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _seed_pattern(store, "perfekt-sein-movement", "Movement verbs take sein.")
    _seed_pattern(store, "dative-after-mit", "Mit takes the dative.")
    session_id = _session(store, "Hallo!", "Ich bin gefahren.", focus=("perfekt-sein-movement", "unknown-key"))
    fake = FakeChatModel()
    fake.queue(json.dumps({"mistakes": [], "correct_uses": ["perfekt-sein-movement", "dative-after-mit"]}))

    result = review_session(fake, store, _settings(tmp_path), session_id)

    prompt = fake.calls[0].messages[0]["content"]
    focus_section = prompt.split("Focus patterns for this session")[1].split("Example.")[0]
    assert "- perfekt-sein-movement: Movement verbs take sein." in focus_section
    assert "dative-after-mit" not in focus_section
    assert result.correct_uses == ["perfekt-sein-movement"]


def test_review_session_counts_focus_pattern_once_per_session(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _seed_pattern(store, "perfekt-sein-movement", "Movement verbs take sein.")
    session_id = _session(
        store,
        "Hallo!",
        "Ich bin gefahren.",
        "Und?",
        "Ich bin gegangen.",
        "Und dann?",
        "Ich bin gelaufen.",
        focus=("perfekt-sein-movement",),
    )
    fake = FakeChatModel()
    reply = json.dumps({"mistakes": [], "correct_uses": ["perfekt-sein-movement"]})
    fake.queue(reply, reply, reply)

    result = review_session(fake, store, _settings(tmp_path), session_id)

    assert result.correct_uses == ["perfekt-sein-movement"]


def test_review_session_retries_failed_turn_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!", _SENTENCE)
    fake = FakeChatModel()
    fake.queue(ModelError("Ollama timed out"), _reply(_item()))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        result = review_session(fake, store, _settings(tmp_path), session_id)

    assert len(fake.calls) == 2
    assert len(result.mistakes) == 1
    assert "retrying once: Ollama timed out" in caplog.text


def test_review_session_second_failure_raises_readable_error(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!", "Gut.", "Und?", _SENTENCE)
    fake = FakeChatModel()
    fake.queue(_reply(), ModelError("Ollama timed out"), "not json")

    with pytest.raises(ReviewError, match=r"review of turn 3 failed twice.*not valid JSON") as caught:
        review_session(fake, store, _settings(tmp_path), session_id)

    assert isinstance(caught.value.__cause__, ReviewError)
    assert len(fake.calls) == 3


def test_review_session_custom_categories_used(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!", _SENTENCE)
    fake = FakeChatModel()
    fake.queue(_reply(_item()))
    custom = [Category("genus", "Genus", "Falsches Genus.")]

    result = review_session(fake, store, _settings(tmp_path), session_id, categories=custom)

    # perfekt_auxiliary is not among the given categories, so the suggestion is dropped.
    assert result.mistakes == []
    assert "- genus: Genus. Falsches Genus." in fake.calls[0].messages[0]["content"]


def test_review_session_no_learner_turns_returns_empty_result(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!")
    fake = FakeChatModel()

    result = review_session(fake, store, _settings(tmp_path), session_id)

    assert (list(result.mistakes), list(result.new_patterns), list(result.correct_uses)) == ([], [], [])
    assert result.review_model == "review-model"
    assert fake.calls == []


def test_review_session_unknown_session_raises(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        review_session(FakeChatModel(), _store(tmp_path), _settings(tmp_path), 99)


# endregion

# region review of a turn during the session


def _record(store: Store, turn_id: int, *, correct_uses: tuple[str, ...] = ()) -> None:
    turn = store.get_turn(turn_id)
    store.record_turn_review(turn_id, ReviewResult(correct_uses=correct_uses), stamp=turn.stamp, text=turn.text_final)


def _learner_ids(store: Store, session_id: int) -> list[int]:
    return [t.id for t in store.list_turns(session_id) if t.role == "learner"]


def test_review_stored_turn_uses_previous_line_known_patterns_and_focus(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _seed_pattern(store, "perfekt-sein-movement", "Verbs of movement take sein.")
    focus = ("perfekt-sein-movement",)
    session_id = _session(store, "Hallo!", "Ich bin da.", "Und gestern?", _SENTENCE, focus=focus)
    _first, turn_id = _learner_ids(store, session_id)
    fake = FakeChatModel([json.dumps({"mistakes": [_item()], "correct_uses": []})])

    result = review_stored_turn(fake, store, _settings(tmp_path), session_id, turn_id, keep_alive="30m")

    (call,) = fake.calls
    assert (call.model, call.keep_alive, call.think) == ("review-model", "30m", False)
    assert call.messages[-1]["content"] == _SENTENCE
    assert "Und gestern?" in call.messages[0]["content"]
    assert "perfekt-sein-movement" in call.messages[0]["content"]
    assert [(m.turn_id, m.pattern_key) for m in result.mistakes] == [(turn_id, "perfekt-sein-movement")]
    assert (result.new_patterns, result.review_model) == ([], "review-model")
    assert store.list_mistakes(session_id) == []  # nothing is stored here


def test_review_stored_turn_is_tried_once_and_refuses_other_turns(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _session(store, "Hallo!", _SENTENCE)
    (turn_id,) = _learner_ids(store, session_id)
    fake = FakeChatModel(["not json", _reply()])

    with pytest.raises(ReviewError):
        review_stored_turn(fake, store, _settings(tmp_path), session_id, turn_id)
    assert len(fake.calls) == 1
    with pytest.raises(NotFoundError):
        review_stored_turn(fake, store, _settings(tmp_path), session_id, store.list_turns(session_id)[0].id)


def test_review_session_skips_reviewed_turns_and_adds_their_correct_uses_once(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _seed_pattern(store, "perfekt-sein-movement", "Verbs of movement take sein.")
    _seed_pattern(store, "dative-after-mit", "Mit takes the dative.")
    focus = ("perfekt-sein-movement", "dative-after-mit")
    session_id = _session(store, "A", "Eins.", "B", "Zwei.", "C", _SENTENCE, focus=focus)
    first, second, _third = _learner_ids(store, session_id)
    _record(store, first, correct_uses=("perfekt-sein-movement", "gone-pattern"))
    _record(store, second, correct_uses=("perfekt-sein-movement",))
    fake = FakeChatModel([json.dumps({"mistakes": [], "correct_uses": ["dative-after-mit", "perfekt-sein-movement"]})])

    result = review_session(fake, store, _settings(tmp_path), session_id)

    assert [c.messages[-1]["content"] for c in fake.calls] == [_SENTENCE]
    assert result.correct_uses == ["perfekt-sein-movement", "dative-after-mit"]


# endregion

# region review_turn


def test_review_turn_existing_key_reused() -> None:
    known = {"perfekt_auxiliary": [_stored("perfekt-sein-movement", "Movement verbs take sein.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_description="", example_correct="")))

    result = _review_turn(fake, known)

    assert [m.pattern_key for m in result.mistakes] == ["perfekt-sein-movement"]
    assert result.new_patterns == []


def test_review_turn_reordered_key_merged_with_zero_count() -> None:
    # Zero-count patterns are not in the prompt but still take part in the identity check.
    known = {"perfekt_auxiliary": [_stored("perfekt-sein-bewegung", "Movement verbs take sein.", times_wrong=0)]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key="Bewegung sein Perfekt", pattern_description="")))

    result = _review_turn(fake, known)

    assert [m.pattern_key for m in result.mistakes] == ["perfekt-sein-bewegung"]
    assert result.new_patterns == []
    assert "perfekt-sein-bewegung" not in fake.calls[0].messages[0]["content"]


def test_review_turn_near_duplicate_description_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("sein-for-motion", "Verbs of movement form the Perfekt with sein.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item()))

    result = _review_turn(fake, known)

    assert [m.pattern_key for m in result.mistakes] == ["sein-for-motion"]
    assert result.new_patterns == []


def test_review_turn_dissimilar_pattern_not_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("perfekt-haben-object", "Verbs with an object take haben.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item()))

    result = _review_turn(fake, known)

    assert [p.pattern_key for p in result.new_patterns] == ["perfekt-sein-movement"]


def test_review_turn_reordered_keys_within_turn_merged() -> None:
    first = _item(original_span="Gestern ich habe", corrected_span="Gestern habe ich", category_key="word_order")
    first |= {"pattern_key": "verb-second", "pattern_description": "The verb comes second."}
    second = _item(original_span="ich habe", corrected_span="habe ich", category_key="word_order")
    second |= {"pattern_key": "second-verb", "pattern_description": "Conjugated verb in position two."}
    fake = FakeChatModel()
    fake.queue(_reply(first, second))

    result = _review_turn(fake, {})

    assert [m.pattern_key for m in result.mistakes] == ["verb-second", "verb-second"]
    assert [p.pattern_key for p in result.new_patterns] == ["verb-second"]


def test_review_turn_new_key_slugified_and_created() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key="  Perfekt: sein + Bewegung (Fuß, Müll) ")))

    result = _review_turn(fake, {})

    assert result.new_patterns == [
        NewPattern(
            "perfekt-sein-bewegung-fuss-muell",
            "perfekt_auxiliary",
            "Verbs of movement form the Perfekt with 'sein'.",
            "Ich bin nach Hause gefahren.",
        )
    ]
    assert result.mistakes[0].pattern_key == "perfekt-sein-bewegung-fuss-muell"


def test_review_turn_new_pattern_without_description_uses_mistake() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_description=" ", example_correct="")))

    (pattern,) = _review_turn(fake, {}).new_patterns

    assert pattern.description_en == "Verbs of movement form the Perfekt with 'sein'."
    assert pattern.example_correct == "Gestern ich bin ins Kino gegangen."


def test_review_turn_long_key_truncated() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key="word " * 30)))

    (pattern,) = _review_turn(fake, {}).new_patterns

    assert len(pattern.pattern_key) <= 60
    assert not pattern.pattern_key.endswith("-")


@pytest.mark.parametrize("key", ["other", "Other", "vocabulary", "perfekt_auxiliary", "word order"])
def test_review_turn_category_name_as_key_uses_wording(key: str) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key=key, pattern_description="The learner confused two words.")))

    result = _review_turn(fake, {})

    assert result.mistakes[0].pattern_key == "perfekt-auxiliary-bin"
    assert result.new_patterns == [
        NewPattern(
            "perfekt-auxiliary-bin",
            "perfekt_auxiliary",
            "Correct wording: \u201cbin\u201d",
            "Gestern ich bin ins Kino gegangen.",
        )
    ]


def test_review_turn_unrelated_mistakes_keyed_other_kept_apart() -> None:
    said = "Es ist Kata und Horthemd und Hortenhemd."
    words = [("Kata", "Karte"), ("Horthemd", "Hemd"), ("Hortenhemd", "Hemd")]
    fake = FakeChatModel()
    fake.queue(
        _reply(
            *(
                _item(
                    original_span=wrong,
                    corrected_span=right,
                    corrected_sentence=said.replace(wrong, right),
                    category_key="vocabulary",
                    pattern_key="other",
                )
                for wrong, right in words
            )
        )
    )

    result = _review_turn(fake, {}, text=said)

    # The same correct word is the same pattern; another word is another one.
    assert [m.pattern_key for m in result.mistakes] == ["vocabulary-karte", "vocabulary-hemd", "vocabulary-hemd"]
    assert [p.pattern_key for p in result.new_patterns] == ["vocabulary-karte", "vocabulary-hemd"]


def _known_word(key: str, description: str, category: str = "vocabulary") -> dict[str, list[KnownPattern]]:
    return {category: [Pattern(key, category, description, "Satz.", 1, 0, "2026-12-23", None)]}


_CHOCOLATE = "Hast du einmal Schokolade?"


@pytest.mark.parametrize(
    ("known", "corrected", "expected"),
    [
        # about another word: never shown with this mistake
        (
            _known_word("vocabulary-noch", "Correct wording: \u201cnoch\u201d"),
            "Hättest du mal",
            "vocabulary-haettest-du-mal",
        ),
        (_known_word("vocabulary-geschenk", "'Gift' is 'Geschenk'."), "Hättest du mal", "vocabulary-haettest-du-mal"),
        # the word is in the sentence, but not in what was corrected
        (
            _known_word("vocabulary-schokolade", "The word is 'Schokolade'."),
            "Hättest du mal",
            "vocabulary-haettest-du-mal",
        ),
        # only part of the phrase
        (_known_word("vocabulary-noch-kuchen", "Say 'noch Kuchen'."), "Hast du noch", "vocabulary-hast-du-noch"),
        # about this word, also in a longer form
        (_known_word("vocabulary-noch", "Correct wording: \u201cnoch\u201d"), "Hast du noch", "vocabulary-noch"),
        (_known_word("vocabulary-noch-schokolade", "Say 'noch'."), "Hast du noch", "vocabulary-noch-schokolade"),
        (_known_word("vocabulary-hat", "Say 'hat'."), "Hattest du", "vocabulary-hat"),
        # a key that names no word of its category is a rule
        (_known_word("false-friends", "Do not trust look-alikes."), "Hättest du mal", "false-friends"),
    ],
)
def test_review_turn_known_word_pattern_kept_only_for_its_word(
    known: dict[str, list[KnownPattern]], corrected: str, expected: str
) -> None:
    fake = FakeChatModel()
    fake.queue(
        _reply(
            _item(
                original_span="Hast du einmal",
                corrected_span=corrected,
                corrected_sentence=f"{corrected} Schokolade?",
                category_key="vocabulary",
                pattern_key=known["vocabulary"][0].pattern_key,
                pattern_description="",
            )
        )
    )

    assert _review_turn(fake, known, text=_CHOCOLATE).mistakes[0].pattern_key == expected


@pytest.mark.parametrize("key", ["other", "word-order-ich-habe"])
def test_review_turn_wording_in_other_order_not_merged(key: str) -> None:
    known = _known_word("word-order-ich-habe", "Correct wording: \u201cich habe\u201d", "word_order")
    fake = FakeChatModel()
    item = {"original_span": "ich habe", "corrected_span": "habe ich", "corrected_sentence": "Heute habe ich Zeit."}
    fake.queue(_reply(_item(**item, category_key="word_order", pattern_key=key, pattern_description="")))

    assert _review_turn(fake, known, text="Heute ich habe Zeit.").mistakes[0].pattern_key == "word-order-habe-ich"


def test_review_turn_wording_with_other_number_not_merged() -> None:
    known = _known_word("vocabulary-um-10", "Correct wording: \u201cum 10\u201d")
    fake = FakeChatModel()
    item = {"original_span": "am 11", "corrected_span": "um 11", "corrected_sentence": "Es beginnt um 11."}
    fake.queue(_reply(_item(**item, category_key="vocabulary", pattern_key="other")))

    assert _review_turn(fake, known, text="Es beginnt am 11.").mistakes[0].pattern_key == "vocabulary-um-11"


def test_review_turn_wording_key_of_other_category_uses_stored_category() -> None:
    known = _known_word("vocabulary-bin", "Say 'bin'.", "spelling")
    fake = FakeChatModel()
    fake.queue(_reply(_item(category_key="vocabulary", pattern_key="other")))

    result = _review_turn(fake, known)

    assert (result.mistakes[0].pattern_key, result.mistakes[0].category_key) == ("vocabulary-bin", "spelling")
    assert result.new_patterns == []


def test_review_turn_known_word_late_in_long_sentence_kept() -> None:
    start = "Gestern Nachmittag habe ich mit meiner Schwester im Supermarkt an der Ecke"
    known = _known_word("vocabulary-vollkornbrot", "Say 'Vollkornbrot'.")
    fake = FakeChatModel()
    item = {"original_span": "Wolkenbrot", "corrected_span": "Vollkornbrot"}
    item["corrected_sentence"] = f"{start} Vollkornbrot gekauft."
    fake.queue(_reply(_item(**item, category_key="vocabulary", pattern_key="vocabulary-vollkornbrot")))

    (mistake,) = _review_turn(fake, known, text=f"{start} Wolkenbrot gekauft.").mistakes

    assert mistake.pattern_key == "vocabulary-vollkornbrot"


def test_review_turn_known_rule_with_category_prefix_kept() -> None:
    known = _known_word("spelling-umlaut", "Some vowels need an umlaut.", "spelling")
    fake = FakeChatModel()
    item = {"original_span": "mude", "corrected_span": "müde", "corrected_sentence": "Ich bin müde."}
    fake.queue(_reply(_item(**item, category_key="spelling", pattern_key="spelling-umlaut", pattern_description="")))

    assert _review_turn(fake, known, text="Ich bin mude.").mistakes[0].pattern_key == "spelling-umlaut"


def test_review_turn_wording_pattern_outside_vocabulary_checked() -> None:
    known = _known_word("spelling-fleisch", "Correct wording: \u201cFleisch\u201d", "spelling")
    fake = FakeChatModel()
    item = {"original_span": "mude", "corrected_span": "müde", "corrected_sentence": "Ich bin müde."}
    fake.queue(_reply(_item(**item, category_key="spelling", pattern_key="spelling-fleisch", pattern_description="")))

    assert _review_turn(fake, known, text="Ich bin mude.").mistakes[0].pattern_key == "spelling-muede"


def test_review_turn_catch_all_key_ignores_known_catch_all() -> None:
    known = Pattern("other", "perfekt_auxiliary", "Confused words.", "Ich bin da.", 11, 0, "2026-12-23", None)
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key="other", pattern_description="")))

    assert _review_turn(fake, {"perfekt_auxiliary": [known]}).mistakes[0].pattern_key == "perfekt-auxiliary-bin"


@pytest.mark.parametrize("key", ["", "  ", "!!!", "→"])
def test_review_turn_unusable_key_dropped(key: str, caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key=key), _item(pattern_key="perfekt-sein")))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        result = _review_turn(fake, {})

    assert [m.pattern_key for m in result.mistakes] == ["perfekt-sein"]
    assert "without a usable pattern key" in caplog.text


def test_review_turn_key_of_other_category_uses_stored_category(caplog: pytest.LogCaptureFixture) -> None:
    known = {"word_order": [_stored("perfekt-sein-movement", "Something else.", category="word_order")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_description="")))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        result = _review_turn(fake, known)

    assert [(m.pattern_key, m.category_key) for m in result.mistakes] == [("perfekt-sein-movement", "word_order")]
    assert result.new_patterns == []
    assert "belongs to category 'word_order', not 'perfekt_auxiliary'" in caplog.text


def test_review_turn_unusable_key_counted_as_dropped() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key=""), _item(pattern_key="!!!"), _item(pattern_key="perfekt-sein")))

    result = _review_turn(fake, {})

    assert len(result.mistakes) == 1
    assert result.dropped_pattern == 2


@pytest.mark.parametrize(
    ("key_a", "key_b"),
    [
        ("perfekt-sein-movement", "perfekt-haben-movement"),
        ("two-way-preposition-dative", "two-way-preposition-accusative"),
        ("adjective-ending-dative", "adjective-ending-accusative"),
        ("separable-verbs", "inseparable-verbs"),
        ("regular-verb-perfekt", "irregular-verb-perfekt"),
        ("definite-article-gender", "indefinite-article-gender"),
        ("formal-address", "informal-address"),
        ("einen-after-durch", "einem-after-durch"),
        ("dieser-ending", "diesen-ending"),
    ],
)
def test_review_turn_opposite_rule_keys_not_merged(key_a: str, key_b: str) -> None:
    known = {"perfekt_auxiliary": [_stored(key_a, "Some rule.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key=key_b, pattern_description="")))

    result = _review_turn(fake, known)

    assert [p.pattern_key for p in result.new_patterns] == [key_b]


def test_review_turn_opposite_rule_descriptions_not_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("mit-dative", "The preposition mit always takes the dative.")]}
    fake = FakeChatModel()
    fake.queue(
        _reply(_item(pattern_key="von-dative", pattern_description="The preposition von always takes the dative."))
    )

    result = _review_turn(fake, known)

    assert [p.pattern_key for p in result.new_patterns] == ["von-dative"]


def test_review_turn_opposite_rule_einen_einem_descriptions_not_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("durch-einen", "Durch takes einen with masculine nouns.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key="durch-einem", pattern_description="Durch takes einem with masculine nouns.")))

    result = _review_turn(fake, known)

    assert [p.pattern_key for p in result.new_patterns] == ["durch-einem"]


def test_review_turn_nfd_description_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("known-key", "Der Plural von Mutter nimmt einen Umlaut: M\u00fctter.")]}
    fake = FakeChatModel()
    fake.queue(
        _reply(
            _item(
                pattern_key="other-key",
                pattern_description="Der Plural von Mutter nimmt einen Umlaut: Mu\u0308tter.",
            )
        )
    )

    result = _review_turn(fake, known)

    assert [m.pattern_key for m in result.mistakes] == ["known-key"]
    assert result.new_patterns == []


def test_review_turn_word_order_key_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("dative-preposition-mit", "Some rule.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key="preposition-dative-mit", pattern_description="")))

    result = _review_turn(fake, known)

    assert [m.pattern_key for m in result.mistakes] == ["dative-preposition-mit"]
    assert result.new_patterns == []


def test_review_turn_word_order_description_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("known-key", "Mit always takes the dative, as a preposition.")]}
    fake = FakeChatModel()
    fake.queue(
        _reply(_item(pattern_key="other-key", pattern_description="as a preposition, mit always takes the dative"))
    )

    result = _review_turn(fake, known)

    assert [m.pattern_key for m in result.mistakes] == ["known-key"]


@pytest.mark.parametrize(
    ("known_key", "proposed"),
    [("preposition-dative", "preposition-datve"), ("verb-second", "verb-secnd"), ("noun-gender", "noun-gendr")],
)
def test_review_turn_typo_key_not_merged(known_key: str, proposed: str) -> None:
    known = {"perfekt_auxiliary": [_stored(known_key, "Some rule.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key=proposed, pattern_description="")))

    assert [p.pattern_key for p in _review_turn(fake, known).new_patterns] == [proposed]


def test_review_turn_different_word_count_key_not_merged() -> None:
    known = {"perfekt_auxiliary": [_stored("verb-second", "Some rule.")]}
    fake = FakeChatModel()
    fake.queue(_reply(_item(pattern_key="verb-second-position", pattern_description="")))

    assert [p.pattern_key for p in _review_turn(fake, known).new_patterns] == ["verb-second-position"]


def test_review_turn_unknown_category_dropped_before_pattern() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(category_key="tense")))

    assert _review_turn(fake, {}) == TurnReview()


def test_review_turn_correct_uses_only_supplied_focus() -> None:
    focus = [_stored("perfekt-sein-movement", "Movement verbs take sein."), _stored("dative-after-mit", "Mit.")]
    reply = {
        "mistakes": [_item(pattern_key="dative-after-mit", category_key="perfekt_auxiliary")],
        "correct_uses": ["perfekt-sein-movement", "not-in-focus", "perfekt-sein-movement", "dative-after-mit"],
    }
    fake = FakeChatModel()
    fake.queue(json.dumps(reply))

    result = review_turn(
        fake, _SENTENCE, None, "A2", _CATEGORIES, {"perfekt_auxiliary": focus}, focus, model="review-model"
    )

    # Unknown keys are ignored, repeats count once, and a pattern with a mistake in the same turn is no correct use.
    assert result.correct_uses == ["perfekt-sein-movement"]


def test_review_turn_correct_uses_ignored_without_focus() -> None:
    fake = FakeChatModel()
    fake.queue(json.dumps({"mistakes": [], "correct_uses": ["perfekt-sein-movement"]}))

    result = _review_turn(fake, {})

    assert result.correct_uses == []
    assert 'None for this session, so "correct_uses" is always []' in fake.calls[0].messages[0]["content"]


def test_review_turn_sends_context_in_prompt_and_turn_as_user() -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    _review_turn(fake, {}, previous="Was hast du\n gestern gemacht?")

    system, user = fake.calls[0].messages
    assert "the conversation partner said: „Was hast du gestern gemacht?“" in system["content"]
    assert user == {"role": "user", "content": _SENTENCE}


@pytest.mark.parametrize("previous", [None, "  "])
def test_review_turn_without_context_says_so(previous: str | None) -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    _review_turn(fake, {}, previous=previous)

    assert "There is no earlier line from the partner" in fake.calls[0].messages[0]["content"]


def test_review_turn_prompt_lists_only_accepted_patterns() -> None:
    known: dict[str, list[KnownPattern]] = {
        "perfekt_auxiliary": [
            _stored("perfekt-sein-movement", "Movement verbs take sein."),
            _stored("perfekt-zero", "Never accepted.", times_wrong=0),
            NewPattern("perfekt-proposed", "perfekt_auxiliary", "Proposed earlier.", "Ich bin da."),
        ],
        "word_order": [_stored("verb-second", "The verb comes second.", category="word_order")],
    }
    fake = FakeChatModel()
    fake.queue(_reply())

    _review_turn(fake, known)

    prompt = fake.calls[0].messages[0]["content"]
    assert "- word_order:\n  - verb-second: The verb comes second." in prompt
    assert "- perfekt_auxiliary:\n  - perfekt-sein-movement: Movement verbs take sein." in prompt
    assert "perfekt-zero" not in prompt
    assert "perfekt-proposed" not in prompt


def test_review_turn_no_patterns_says_none_yet() -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    _review_turn(fake, {"perfekt_auxiliary": [_stored("perfekt-zero", "Never accepted.", times_wrong=0)]})

    assert "None yet. Propose a new pattern" in fake.calls[0].messages[0]["content"]


def test_review_turn_sends_schema_model_and_options() -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    review_turn(fake, _SENTENCE, None, "A2", _CATEGORIES, {}, [], model="m", keep_alive="5m", think="low")

    call = fake.calls[0]
    assert (call.schema, call.model, call.keep_alive, call.think) == (REVIEW_SCHEMA, "m", "5m", "low")


def test_review_turn_filters_below_threshold() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(confidence=0.5)))

    assert review_turn(fake, _SENTENCE, None, "A2", _CATEGORIES, {}, [], 0.6, model="m") == TurnReview()


def test_review_turn_blank_text_skips_model() -> None:
    fake = FakeChatModel()

    assert _review_turn(fake, {}, text="  ") == TurnReview()
    assert fake.calls == []


def test_review_turn_bad_threshold_raises() -> None:
    with pytest.raises(ValueError, match="between 0 and 1"):
        review_turn(FakeChatModel(), _SENTENCE, None, "A2", _CATEGORIES, {}, [], 2.0, model="m")


def test_review_turn_malformed_reply_raises() -> None:
    fake = FakeChatModel()
    fake.queue('{"mistakes": [')

    with pytest.raises(ReviewError, match="not valid JSON"):
        _review_turn(fake, {})


# endregion

# region review_turn without context


def test_review_turn_bare_valid_reply_returns_mistakes() -> None:
    word_order = _item(
        original_span="Gestern ich habe",
        corrected_span="Gestern habe ich",
        corrected_sentence="Gestern habe ich ins Kino gegangen.",
        category_key="word_order",
        pattern_key="verb-second-main-clause",
        explanation_en="In a main clause the verb comes second.",
        confidence=0.95,
    )
    fake = FakeChatModel()
    fake.queue(_reply(word_order, _item()))

    mistakes = _review(fake)

    assert mistakes == [Mistake(**word_order), Mistake(**_item())]


def test_review_turn_bare_phase0_reply_without_pattern_fields_parses_but_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_phase0_item()))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        assert _review(fake) == []

    assert "without a usable pattern key" in caplog.text


def test_review_turn_bare_no_mistakes_returns_empty_list() -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    assert _review(fake, "Gestern bin ich ins Kino gegangen.") == []


def test_review_turn_bare_sends_schema_model_and_sentence() -> None:
    fake = FakeChatModel()
    fake.queue(_reply())

    review_turn(fake, _SENTENCE, None, "A2", _CATEGORIES, {}, [], model="review-model", keep_alive="5m")

    call = fake.calls[0]
    assert call.schema == REVIEW_SCHEMA
    assert call.model == "review-model"
    assert call.keep_alive == "5m"
    assert call.messages[-1] == {"role": "user", "content": _SENTENCE}


def test_review_turn_bare_think_off_by_default_and_passed_through() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(), _reply())

    review_turn(fake, _SENTENCE, None, "A2", _CATEGORIES, {}, [], model="m")
    review_turn(fake, _SENTENCE, None, "A2", _CATEGORIES, {}, [], model="m", think="low")

    assert [call.think for call in fake.calls] == [False, "low"]


def test_review_turn_bare_filters_below_threshold() -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(confidence=0.69), _item(confidence=0.7)))

    mistakes = _review(fake, threshold=0.7)

    assert [m.confidence for m in mistakes] == [0.7]


def test_review_turn_bare_unknown_category_dropped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(category_key="tense"), _item()))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        mistakes = _review(fake)

    assert [m.category_key for m in mistakes] == ["perfekt_auxiliary"]
    assert "unknown category 'tense'" in caplog.text


def test_review_turn_bare_span_not_in_sentence_dropped(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(original_span="hab"), _item(original_span="Kinos"), _item()))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        mistakes = _review(fake)

    # "hab" is a substring of "habe", so it stays; "Kinos" does not occur.
    assert [m.original_span for m in mistakes] == ["hab", "habe"]
    assert "span 'Kinos' is not in the sentence" in caplog.text


def test_review_turn_bare_unchanged_correction_dropped(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeChatModel()
    fake.queue(_reply(_item(corrected_span="habe")))

    with caplog.at_level(logging.WARNING, logger="fehlerheft.review"):
        assert _review(fake) == []

    assert "changes nothing" in caplog.text


def test_review_turn_bare_malformed_json_raises() -> None:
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
def test_review_turn_bare_schema_violation_raises(reply: str, message: str) -> None:
    fake = FakeChatModel()
    fake.queue(reply)

    with pytest.raises(ReviewError, match=message):
        _review(fake)


def test_review_turn_bare_many_violations_summarised() -> None:
    fake = FakeChatModel()
    fake.queue(json.dumps({"mistakes": [{}]}))

    with pytest.raises(ReviewError, match=r"\(and 3 more\)"):
        _review(fake)


def test_review_turn_bare_backend_error_propagates() -> None:
    fake = FakeChatModel()
    fake.queue(ModelError("Cannot reach Ollama"))

    with pytest.raises(ModelError, match="Cannot reach Ollama"):
        _review(fake)


def test_review_turn_bare_blank_sentence_skips_model() -> None:
    fake = FakeChatModel()

    assert _review(fake, "   ") == []
    assert fake.calls == []


@pytest.mark.parametrize("threshold", [-0.1, 1.1])
def test_review_turn_bare_bad_threshold_raises(threshold: float) -> None:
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

"""Schema checks for the German correction evaluation set, ``tests/data/corrections_de.toml``.

Covers: NFR6, FR3.1 (partial)
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from fehlerheft.eval_corrections import EvalSentence, load_eval_sentences
from fehlerheft.languages import load_categories

# region Test helpers

DATA_FILE = Path(__file__).parent / "data" / "corrections_de.toml"
LEVELS = {"A1", "A2"}
MIN_WITH_MISTAKES = 50
MIN_CORRECT = 15

SENTENCES = load_eval_sentences(DATA_FILE)
WITH_MISTAKES = [item for item in SENTENCES if item.mistakes]
CORRECT = [item for item in SENTENCES if not item.mistakes]


def _apply_first_corrections(item: EvalSentence) -> str:
    text = item.sentence
    for mistake in item.mistakes:
        text = text.replace(mistake.original_span, mistake.corrected_spans[0], 1)
    return text


# endregion

# region Counts and ids


def test_corrections_data_has_enough_mistake_sentences() -> None:
    assert len(WITH_MISTAKES) >= MIN_WITH_MISTAKES


def test_corrections_data_has_enough_correct_sentences() -> None:
    assert len(CORRECT) >= MIN_CORRECT


def test_corrections_data_ids_unique() -> None:
    counts = Counter(item.id for item in SENTENCES)

    assert [key for key, count in counts.items() if count > 1] == []


def test_corrections_data_sentences_unique() -> None:
    counts = Counter(item.sentence for item in SENTENCES)

    assert [key for key, count in counts.items() if count > 1] == []


def test_corrections_data_levels_valid() -> None:
    assert {item.level for item in SENTENCES} <= LEVELS


def test_corrections_data_has_two_mistake_sentences() -> None:
    assert sum(len(item.mistakes) >= 2 for item in SENTENCES) >= 5


# endregion

# region Categories


def test_corrections_data_category_keys_exist() -> None:
    known = {category.key for category in load_categories("de")}
    used = {mistake.category_key for item in SENTENCES for mistake in item.mistakes}

    assert used <= known


def test_corrections_data_covers_every_category() -> None:
    known = {category.key for category in load_categories("de")}
    used = {mistake.category_key for item in SENTENCES for mistake in item.mistakes}

    assert used == known


@pytest.mark.parametrize("key", ["perfekt_auxiliary", "article_gender"])
def test_corrections_data_key_categories_well_covered(key: str) -> None:
    counts = Counter(mistake.category_key for item in SENTENCES for mistake in item.mistakes)

    assert counts[key] >= 5


# endregion

# region Mistakes and corrections


@pytest.mark.parametrize("item", WITH_MISTAKES, ids=lambda item: item.id)
def test_corrections_data_original_span_occurs_once(item: EvalSentence) -> None:
    for mistake in item.mistakes:
        assert mistake.original_span, item.id
        assert item.sentence.count(mistake.original_span) == 1, mistake.original_span


@pytest.mark.parametrize("item", WITH_MISTAKES, ids=lambda item: item.id)
def test_corrections_data_corrected_spans_differ(item: EvalSentence) -> None:
    for mistake in item.mistakes:
        assert mistake.corrected_spans, mistake.original_span
        assert mistake.original_span not in mistake.corrected_spans
        assert len(set(mistake.corrected_spans)) == len(mistake.corrected_spans)


@pytest.mark.parametrize("item", WITH_MISTAKES, ids=lambda item: item.id)
def test_corrections_data_first_spans_give_corrected_sentence(item: EvalSentence) -> None:
    # Applying each mistake's first corrected span, in order, gives the first accepted correction.
    assert item.corrected_sentences
    assert _apply_first_corrections(item) == item.corrected_sentences[0]
    assert item.sentence not in item.corrected_sentences


@pytest.mark.parametrize("item", CORRECT, ids=lambda item: item.id)
def test_corrections_data_correct_sentence_has_no_corrections(item: EvalSentence) -> None:
    assert item.corrected_sentences == ()


# endregion

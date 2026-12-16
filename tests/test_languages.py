"""Tests for the language data loader and the shipped German categories.

Covers: FR3.1 (partial), FR7.3 (partial)
"""

from __future__ import annotations

from importlib import resources

import pytest

from fehlerheft.languages import Category, CategoryError, load_categories, parse_categories

# region Test helpers

_ENTRY = 'key = "case"\nname = "Case"\ndescription = "Wrong case."\n'


def _file(*entries: str) -> str:
    return "".join(f"[[categories]]\n{entry}\n" for entry in entries)


# endregion

# region Public API

# region load_categories


def test_load_categories_de_returns_expected_keys() -> None:
    keys = [category.key for category in load_categories("de")]

    assert keys == [
        "word_order",
        "case",
        "article_gender",
        "verb_conjugation",
        "perfekt_auxiliary",
        "vocabulary",
        "prepositions",
        "spelling",
        "other",
    ]


def test_load_categories_de_entries_have_text() -> None:
    for category in load_categories():
        assert category.name.strip()
        assert category.description.strip()


def test_load_categories_resource_readable_via_importlib() -> None:
    # The wheel ships this file as package data (checked with `uv build` for the task); read it the way the loader does.
    resource = resources.files("fehlerheft.languages").joinpath("de", "categories.toml")

    assert resource.is_file()
    assert "[[categories]]" in resource.read_text(encoding="utf-8")


def test_load_categories_unknown_language_raises() -> None:
    with pytest.raises(CategoryError, match="No categories for language 'xx'"):
        load_categories("xx")


@pytest.mark.parametrize("language", ["DE", "../de", "", "deutsch"])
def test_load_categories_bad_language_code_raises(language: str) -> None:
    with pytest.raises(CategoryError, match="not two or three lowercase letters"):
        load_categories(language)


# endregion

# region parse_categories


def test_parse_categories_valid_returns_categories_in_order() -> None:
    text = _file(_ENTRY, 'key = "other"\nname = "Other"\ndescription = "Anything else."\n')

    assert parse_categories(text, source="t.toml") == [
        Category("case", "Case", "Wrong case."),
        Category("other", "Other", "Anything else."),
    ]


def test_parse_categories_duplicate_key_raises() -> None:
    with pytest.raises(CategoryError, match=r"t\.toml: category key 'case' appears more than once"):
        parse_categories(_file(_ENTRY, _ENTRY), source="t.toml")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not = [valid", "not valid TOML"),
        ("", r"non-empty \[\[categories\]\] array"),
        ("categories = []", r"non-empty \[\[categories\]\] array"),
        ('categories = "case"', r"non-empty \[\[categories\]\] array"),
        ('categories = ["case"]', "category 1 is not a table"),
        (_file('key = "case"\nname = "Case"\n'), "category 1: missing description"),
        (_file(_ENTRY + 'colour = "red"\n'), "category 1: unknown colour"),
        (_file('key = "case"\ndescr = "x"\n'), "missing name, description; unknown descr"),
        (_file('key = "case"\nname = ""\ndescription = "x"\n'), "name must be a non-empty string"),
        (_file('key = "case"\nname = "Case"\ndescription = 3\n'), "description must be a non-empty string"),
        (_file('key = "Word Order"\nname = "W"\ndescription = "x"\n'), "key 'Word Order' must be lowercase"),
    ],
)
def test_parse_categories_invalid_file_raises(text: str, message: str) -> None:
    with pytest.raises(CategoryError, match=message):
        parse_categories(text, source="t.toml")


# endregion

# endregion

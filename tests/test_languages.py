"""Tests for the language data loaders, the user-folder overrides and the shipped German categories and scenarios.

Covers: FR1.3 (scenario data), FR1.6 (visual cues), FR3.1 (editable categories), FR7 and FR7.3 (offered partner voices)
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from fehlerheft.languages import (
    Category,
    CategoryError,
    Cue,
    CueError,
    LanguageDataError,
    Scenario,
    ScenarioError,
    Voice,
    VoiceError,
    load_categories,
    load_cues,
    load_scenarios,
    load_voices,
    parse_categories,
    parse_cues,
    parse_scenarios,
    parse_voices,
)

# region Test helpers

_ENTRY = 'key = "case"\nname = "Case"\ndescription = "Wrong case."\n'
_FREE_CHAT = '[free_chat]\ntitle = "Free chat"\nsetting = "Ein Gespräch."\nrole = "eine Bekannte"\nlevels = ["A1"]\n'
_SCENARIO = 'key = "cafe"\ntitle = "Café"\nsetting = "Ein Café."\nrole = "die Kellnerin"\nlevels = ["A2", "A1"]\n'


def _file(*entries: str) -> str:
    return "".join(f"[[categories]]\n{entry}\n" for entry in entries)


def _scenarios(*entries: str, free_chat: str = _FREE_CHAT) -> str:
    return free_chat + "".join(f"[[scenarios]]\n{entry}\n" for entry in entries)


_MALE = 'name = "de_DE-a-low"\nlabel = "A"\ngender = "male"\nlicence = "CC0"\nsource = "card a"\n'
_FEMALE = 'name = "de_DE-b-low"\nlabel = "B"\ngender = "female"\nlicence = "CC0"\nsource = "card b"\n'


def _voices(*entries: str) -> str:
    return "".join(f"[[voices]]\n{entry}\n" for entry in entries)


_COFFEE = 'emoji = "☕"\nwords = ["Kaffee", "Kaffees"]\n'


def _cues(*entries: str) -> str:
    return "".join(f"[[cues]]\n{entry}\n" for entry in entries)


# endregion

# region Errors


def test_language_errors_share_base_class() -> None:
    assert issubclass(CategoryError, LanguageDataError)
    assert issubclass(ScenarioError, LanguageDataError)
    assert issubclass(VoiceError, LanguageDataError)
    assert issubclass(CueError, LanguageDataError)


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


def test_load_categories_override_file_replaces_packaged(tmp_path: Path) -> None:
    (tmp_path / "categories.toml").write_text(_file(_ENTRY), encoding="utf-8")

    assert load_categories("de", tmp_path) == [Category("case", "Case", "Wrong case.")]


def test_load_categories_override_dir_without_file_uses_packaged(tmp_path: Path) -> None:
    (tmp_path / "scenarios.toml").write_text(_scenarios(_SCENARIO), encoding="utf-8")  # other file: no effect

    assert load_categories("de", tmp_path) == load_categories("de")


def test_load_categories_override_new_language_loads(tmp_path: Path) -> None:
    # FR7.3: a language the package does not ship can be added as data in the override folder.
    (tmp_path / "categories.toml").write_text(_file(_ENTRY), encoding="utf-8")

    assert [category.key for category in load_categories("fr", tmp_path)] == ["case"]


def test_load_categories_invalid_override_names_file(tmp_path: Path) -> None:
    override = tmp_path / "categories.toml"
    override.write_text("categories = []", encoding="utf-8")

    with pytest.raises(CategoryError, match=f"{override.name} needs a non-empty"):
        load_categories("de", tmp_path)


def test_load_categories_unreadable_override_raises(tmp_path: Path) -> None:
    (tmp_path / "categories.toml").write_bytes(b"\xff\xfe not utf-8 \xff")

    with pytest.raises(CategoryError, match="Cannot read"):
        load_categories("de", tmp_path)


def test_load_categories_unknown_language_raises() -> None:
    with pytest.raises(CategoryError, match="No categories for language 'xx'"):
        load_categories("xx")


@pytest.mark.parametrize("language", ["DE", "../de", "", "deutsch"])
def test_load_categories_bad_language_code_raises(language: str, tmp_path: Path) -> None:
    with pytest.raises(CategoryError, match="not two or three lowercase letters"):
        load_categories(language, tmp_path)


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

# region load_scenarios


def test_load_scenarios_de_free_chat_first() -> None:
    free_chat, *scenarios = load_scenarios("de")

    assert free_chat.key is None
    assert free_chat.is_free_chat
    assert free_chat.levels == ("A1", "A2", "B1")
    assert len(scenarios) >= 8
    assert not any(scenario.is_free_chat for scenario in scenarios)


def test_load_scenarios_de_every_level_has_scenarios() -> None:
    scenarios = load_scenarios()[1:]

    for level in ("A1", "A2", "B1"):
        assert sum(level in scenario.levels for scenario in scenarios) >= 3, level


def test_load_scenarios_de_entries_have_text() -> None:
    for scenario in load_scenarios():
        assert scenario.title.strip()
        assert scenario.setting.strip()
        assert scenario.role.strip()


def test_load_scenarios_resource_readable_via_importlib() -> None:
    resource = resources.files("fehlerheft.languages").joinpath("de", "scenarios.toml")

    assert resource.is_file()
    assert "[[scenarios]]" in resource.read_text(encoding="utf-8")


def test_load_scenarios_override_file_replaces_packaged(tmp_path: Path) -> None:
    (tmp_path / "scenarios.toml").write_text(_scenarios(_SCENARIO), encoding="utf-8")

    assert [scenario.key for scenario in load_scenarios("de", tmp_path)] == [None, "cafe"]


def test_load_scenarios_override_dir_without_file_uses_packaged(tmp_path: Path) -> None:
    (tmp_path / "categories.toml").write_text(_file(_ENTRY), encoding="utf-8")  # other file: no effect

    assert load_scenarios("de", tmp_path) == load_scenarios("de")


def test_load_scenarios_invalid_override_raises(tmp_path: Path) -> None:
    (tmp_path / "scenarios.toml").write_text(_scenarios(), encoding="utf-8")

    with pytest.raises(ScenarioError, match=r"scenarios\.toml needs a non-empty \[\[scenarios\]\] array"):
        load_scenarios("de", tmp_path)


def test_load_scenarios_unknown_language_raises() -> None:
    with pytest.raises(ScenarioError, match="No scenarios for language 'xx'"):
        load_scenarios("xx")


def test_load_scenarios_bad_language_code_raises() -> None:
    with pytest.raises(ScenarioError, match="not two or three lowercase letters"):
        load_scenarios("../de")


# endregion

# region parse_scenarios


def test_parse_scenarios_valid_returns_free_chat_then_scenarios() -> None:
    other = 'key = "bakery"\ntitle = "Bakery"\nsetting = "Eine Bäckerei."\nrole = "der Verkäufer"\nlevels = ["A1"]\n'

    assert parse_scenarios(_scenarios(_SCENARIO, other), source="s.toml") == [
        Scenario(None, "Free chat", "Ein Gespräch.", "eine Bekannte", ("A1",)),
        Scenario("cafe", "Café", "Ein Café.", "die Kellnerin", ("A1", "A2")),  # levels put in level order
        Scenario("bakery", "Bakery", "Eine Bäckerei.", "der Verkäufer", ("A1",)),
    ]


def test_parse_scenarios_duplicate_key_raises() -> None:
    with pytest.raises(ScenarioError, match=r"s\.toml: scenario key 'cafe' appears more than once"):
        parse_scenarios(_scenarios(_SCENARIO, _SCENARIO), source="s.toml")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not = [valid", "not valid TOML"),
        ("[[scenarios]]\n" + _SCENARIO, r"needs a \[free_chat\] table"),
        (_scenarios(), r"non-empty \[\[scenarios\]\] array"),
        ('scenarios = ["cafe"]\n' + _FREE_CHAT, "scenario 1 is not a table"),
        (_scenarios(_SCENARIO, free_chat='free_chat = "yes"\n'), "free_chat is not a table"),
        (_scenarios(_SCENARIO, free_chat=_FREE_CHAT + 'key = "free"\n'), "free_chat: unknown key"),
        (_scenarios('key = "cafe"\ntitle = "C"\nsetting = "S"\nlevels = ["A1"]\n'), "scenario 1: missing role"),
        (_scenarios(_SCENARIO + 'mood = "happy"\n'), "scenario 1: unknown mood"),
        (_scenarios(_SCENARIO.replace('title = "Café"', 'title = " "')), "title must be a non-empty string"),
        (_scenarios(_SCENARIO.replace('"die Kellnerin"', "3")), "role must be a non-empty string"),
        (_scenarios(_SCENARIO.replace('"cafe"', '"Café Bar"')), "key 'Café Bar' must be lowercase"),
        (_scenarios(_SCENARIO.replace('["A2", "A1"]', "[]")), "levels must be a non-empty list"),
        (_scenarios(_SCENARIO.replace('["A2", "A1"]', '"A1"')), "levels must be a non-empty list"),
        (_scenarios(_SCENARIO.replace('["A2", "A1"]', '["A1", "C1"]')), "levels must be from A1, A2, B1, not 'C1'"),
        (_scenarios(_SCENARIO.replace('["A2", "A1"]', '["A1", "A1"]')), "lists a level more than once"),
    ],
)
def test_parse_scenarios_invalid_file_raises(text: str, message: str) -> None:
    with pytest.raises(ScenarioError, match=message):
        parse_scenarios(text, source="s.toml")


# endregion

# region load_voices


def test_load_voices_de_offers_cc0_male_and_female_with_sources() -> None:
    voices = load_voices("de")

    assert [(v.name, v.label, v.gender, v.licence, v.min_piper) for v in voices] == [
        ("de_DE-thorsten-high", "Thorsten", "male", "CC0 (German dataset)", None),
        ("de_DE-kerstin-medium", "Kerstin", "female", "CC0 (German dataset)", "1.5"),
    ]
    thorsten, kerstin = (v.base or "" for v in voices)
    assert "lessac" in thorsten
    assert "blizzard/2013/lessac_blizzard2013/license.html" in thorsten
    for fact in ("hifi_tts_92", "CC BY 4.0", "NVIDIA Corporation", "openslr.org/109", "Cori Samuel"):
        assert fact in kerstin
    assert all(v.source.startswith("https://huggingface.co/rhasspy/piper-voices/") for v in voices)
    assert all(v.name.split("-")[1] in v.source for v in voices)  # each card is the voice's own


def test_load_voices_override_file_replaces_packaged(tmp_path: Path) -> None:
    (tmp_path / "voices.toml").write_text(_voices(_MALE, _FEMALE), encoding="utf-8")

    assert load_voices("de", tmp_path) == [
        Voice("de_DE-a-low", "A", "male", "CC0", "card a"),
        Voice("de_DE-b-low", "B", "female", "CC0", "card b"),
    ]


def test_load_voices_override_folder_without_file_uses_packaged(tmp_path: Path) -> None:
    assert load_voices("de", tmp_path) == load_voices("de")


def test_load_voices_language_without_file_is_empty(tmp_path: Path) -> None:
    assert load_voices("xx") == []
    assert load_voices("xx", tmp_path) == []


def test_load_voices_bad_language_code_raises() -> None:
    with pytest.raises(VoiceError, match="Language code"):
        load_voices("../de")


def test_load_voices_invalid_file_raises(tmp_path: Path) -> None:
    (tmp_path / "voices.toml").write_text("nonsense", encoding="utf-8")

    with pytest.raises(VoiceError, match=r"voices\.toml"):
        load_voices("xx", tmp_path)


# endregion

# region parse_voices


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (_voices(_MALE), "one male and one female"),
        (_voices(_FEMALE), "one male and one female"),
        (_voices(_MALE, _FEMALE, _FEMALE), "more than once"),
        (_voices(_MALE, _FEMALE.replace('"female"', '"other"')), "gender must be"),
        (_voices(_MALE, _FEMALE.replace('licence = "CC0"\n', "")), "missing licence"),
        (_voices(_MALE, _FEMALE.replace('source = "card b"\n', "")), "missing source"),
        (_voices(_MALE, _FEMALE + 'speed = "1"\n'), "unknown speed"),
        (_voices(_MALE, _FEMALE + 'min_piper = "new"\n'), "min_piper must be"),
        (_voices(_MALE, _FEMALE + "min_piper = 1.5\n"), "min_piper must be a non-empty string"),
        (_voices(_MALE, _FEMALE.replace("de_DE-b-low", "../b")), "must be letters"),
        (_voices(_MALE, _FEMALE.replace("de_DE-b-low", "C:/b")), "must be letters"),
        (_voices(_MALE, _FEMALE.replace("de_DE-b-low", "b.onnx")), "must be letters"),
        ("", "non-empty"),
    ],
)
def test_parse_voices_invalid_file_raises(text: str, problem: str) -> None:
    with pytest.raises(VoiceError, match=problem):
        parse_voices(text, source="voices.toml")


# endregion

# region load_cues


def test_load_cues_de_lists_about_200_nouns_with_their_forms() -> None:
    cues = load_cues("de")
    words = [word for cue in cues for word in cue.words]
    by_word = {word: cue.emoji for cue in cues for word in cue.words}

    assert len(cues) >= 200
    assert len(words) == len(set(words))
    assert all(word[0].isupper() for word in words)  # nouns only
    assert {by_word[form] for form in ("Apfel", "Apfels", "Äpfel", "Äpfeln")} == {"🍎"}
    # Words with several common senses stay out, as do forms that double as another word.
    for ambiguous in ("Bank", "Schloss", "Birne", "Gericht", "Erde", "Eis", "Weinen", "Ringen", "Wales", "Junge"):
        assert ambiguous not in by_word


def test_load_cues_override_file_replaces_packaged(tmp_path: Path) -> None:
    (tmp_path / "cues.toml").write_text(_cues(_COFFEE), encoding="utf-8")

    assert load_cues("de", tmp_path) == [Cue("☕", ("Kaffee", "Kaffees"))]


def test_load_cues_override_folder_without_file_uses_packaged(tmp_path: Path) -> None:
    assert load_cues("de", tmp_path) == load_cues("de")


def test_load_cues_language_without_file_is_empty(tmp_path: Path) -> None:
    assert load_cues("xx") == []
    assert load_cues("xx", tmp_path) == []


def test_load_cues_bad_language_code_raises() -> None:
    with pytest.raises(CueError, match="Language code"):
        load_cues("../de")


# endregion

# region parse_cues


def test_parse_cues_hyphenated_word_is_accepted() -> None:
    assert parse_cues(_cues('emoji = "🚇"\nwords = ["U-Bahn"]\n'), source="c.toml") == [Cue("🚇", ("U-Bahn",))]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("nonsense", "not valid TOML"),
        ("", "non-empty"),
        (_cues(_COFFEE + 'note = "x"\n'), "cue 1: unknown note"),
        (_cues('words = ["Tee"]\n'), "missing emoji"),
        (_cues(_COFFEE.replace("☕", "")), "emoji must be"),
        (_cues(_COFFEE.replace("☕", "  ")), "emoji must be"),
        (_cues(_COFFEE.replace("☕", "cup")), "emoji must be"),
        (_cues(_COFFEE.replace("☕", "1")), "emoji must be"),
        (_cues(_COFFEE.replace('"☕"', "1")), "emoji must be"),
        (_cues('emoji = "☕"\nwords = []\n'), "words must be"),
        (_cues('emoji = "☕"\nwords = "Kaffee"\n'), "words must be"),
        (_cues('emoji = "☕"\nwords = [""]\n'), "words must be"),
        (_cues('emoji = "☕"\nwords = [1]\n'), "words must be"),
        (_cues('emoji = "☕"\nwords = ["der Kaffee"]\n'), "words must be"),
        (_cues('emoji = "☕"\nwords = ["Kaffee-"]\n'), "words must be"),
        (_cues('emoji = "☕"\nwords = ["Kaffee", "Kaffee"]\n'), "cue 1: words lists a word more than once"),
        (_cues(_COFFEE, 'emoji = "🍵"\nwords = ["Kaffees"]\n'), "cue 2: word 'Kaffees' is already listed"),
    ],
)
def test_parse_cues_invalid_file_raises(text: str, problem: str) -> None:
    with pytest.raises(CueError, match=problem) as raised:
        parse_cues(text, source="cues.toml")
    assert "cues.toml" in str(raised.value)


# endregion

# endregion

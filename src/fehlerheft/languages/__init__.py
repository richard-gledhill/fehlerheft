"""Language data: mistake categories, conversation scenarios, partner voices and visual cues.

Covers FR1.3, FR1.6, FR3.1, FR7 and FR7.3. All of it is data, not code: ``languages/<language>/categories.toml``,
``scenarios.toml``, ``voices.toml`` and ``cues.toml`` ship in the package, so another language is a new folder rather
than new code. Each loader takes an optional override folder (``Settings.language_override_dir``, the config folder's
``languages/<language>/``); a same-named file there replaces the packaged one, which is how the learner edits a list.

Free chat is not a scenario with a key: a free-chat session stores ``scenario_key = NULL`` (SPEC.md §4). The
scenarios file still describes it, in a ``[free_chat]`` table, so the partner has a setting and role for it and the
learner can edit them; :func:`load_scenarios` returns it first, as a :class:`Scenario` whose ``key`` is ``None``.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

__all__ = [
    "LEVELS",
    "Category",
    "CategoryError",
    "Cue",
    "CueError",
    "LanguageDataError",
    "Scenario",
    "ScenarioError",
    "Voice",
    "VoiceError",
    "load_categories",
    "load_cues",
    "load_scenarios",
    "load_voices",
    "parse_categories",
    "parse_cues",
    "parse_scenarios",
    "parse_voices",
]

# region Constants and types

DEFAULT_LANGUAGE = "de"
CATEGORIES_FILE = "categories.toml"
SCENARIOS_FILE = "scenarios.toml"
VOICES_FILE = "voices.toml"
CUES_FILE = "cues.toml"
GENDERS = ("male", "female")
LEVELS = ("A1", "A2", "B1")
"""The learner levels, lowest first; the one list the review, store and scenarios share."""
_KEY_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
_LANGUAGE_PATTERN = re.compile(r"[a-z]{2,3}")
_CATEGORY_FIELDS = ("key", "name", "description")
_FREE_CHAT_FIELDS = ("title", "setting", "role", "levels")
_SCENARIO_FIELDS = ("key", *_FREE_CHAT_FIELDS)
_VOICE_FIELDS = ("name", "label", "gender", "licence", "source")
_CUE_FIELDS = ("emoji", "words")
# A voice name becomes a file name, so it may hold no dot or path separator.
_VOICE_NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
_VERSION_PATTERN = re.compile(r"\d+(\.\d+)*")


@dataclass(frozen=True)
class Category:
    """A broad kind of learner error.

    Attributes:
        key: Stable slug stored with each mistake (``perfekt_auxiliary``).
        name: Short English name shown to the learner.
        description: One line saying what belongs in this category.
    """

    key: str
    name: str
    description: str


@dataclass(frozen=True)
class Scenario:
    """A topic or role-play for a session, or free chat.

    Attributes:
        key: Stable slug stored as the session's ``scenario_key`` (``cafe``); ``None`` for free chat.
        title: Short English title shown to the learner.
        setting: German description of the situation, given to the partner.
        role: Who the partner plays, in German.
        levels: The levels the scenario suits, in ``A1``, ``A2``, ``B1`` order.
    """

    key: str | None
    title: str
    setting: str
    role: str
    levels: tuple[str, ...]

    @property
    def is_free_chat(self) -> bool:
        """Whether this is free chat rather than a scenario."""
        return self.key is None


@dataclass(frozen=True)
class Voice:
    """A partner voice the learner can choose.

    Attributes:
        name: Piper voice name (``de_DE-thorsten-high``), also the stem of its files in ``voice_dir``.
        label: Short name shown to the learner.
        gender: ``male`` or ``female``.
        licence: Licence of the voice.
        source: Where the licence was read.
        base: What the voice was finetuned from, with that base's recorded licence facts.
        min_piper: Oldest ``piper-tts`` version that can load the voice; ``None`` when any can.
    """

    name: str
    label: str
    gender: str
    licence: str
    source: str
    min_piper: str | None = None
    base: str | None = None


@dataclass(frozen=True)
class Cue:
    """A picture shown after a noun.

    Attributes:
        emoji: The emoji.
        words: Every written form of the noun that gets it.
    """

    emoji: str
    words: tuple[str, ...]


# endregion

# region Errors


class LanguageDataError(Exception):
    """A language data file is missing or invalid; the message names the file and the problem."""


class CategoryError(LanguageDataError):
    """A categories file is missing or invalid."""


class ScenarioError(LanguageDataError):
    """A scenarios file is missing or invalid."""


class VoiceError(LanguageDataError):
    """A voices file is missing or invalid."""


class CueError(LanguageDataError):
    """A cues file is invalid."""


# endregion

# region Public API


def load_categories(language: str = DEFAULT_LANGUAGE, override_dir: Path | None = None) -> list[Category]:
    """Load the categories for a language, from the override folder if it has a categories file.

    Args:
        language: Language code, the name of a folder under ``fehlerheft/languages/``.
        override_dir: Folder whose ``categories.toml``, if present, replaces the packaged one.

    Returns:
        The categories in file order.

    Raises:
        CategoryError: The language code is invalid, there is no categories file, or the file is invalid.

    Example:
        >>> [c.key for c in load_categories("de")][:2]
        ['word_order', 'case']
    """
    text, source = _read(language, CATEGORIES_FILE, override_dir, CategoryError, "categories")
    return parse_categories(text, source=source)


def load_scenarios(language: str = DEFAULT_LANGUAGE, override_dir: Path | None = None) -> list[Scenario]:
    """Load free chat and the scenarios for a language, from the override folder if it has a scenarios file.

    Args:
        language: Language code, the name of a folder under ``fehlerheft/languages/``.
        override_dir: Folder whose ``scenarios.toml``, if present, replaces the packaged one.

    Returns:
        Free chat (``key`` ``None``) first, then the scenarios in file order.

    Raises:
        ScenarioError: The language code is invalid, there is no scenarios file, or the file is invalid.

    Example:
        >>> [s.key for s in load_scenarios("de")][:3]
        [None, 'introductions', 'cafe']
    """
    text, source = _read(language, SCENARIOS_FILE, override_dir, ScenarioError, "scenarios")
    return parse_scenarios(text, source=source)


def load_voices(language: str = DEFAULT_LANGUAGE, override_dir: Path | None = None) -> list[Voice]:
    """Load the offered partner voices for a language, from the override folder if it has a voices file.

    Args:
        language: Language code, the name of a folder under ``fehlerheft/languages/``.
        override_dir: Folder whose ``voices.toml``, if present, replaces the packaged one.

    Returns:
        The voices in file order; none when the language has no voices file, so only ``tts_voice`` is offered.

    Raises:
        VoiceError: The language code is invalid or the file is invalid.

    Example:
        >>> [v.name for v in load_voices("de")]
        ['de_DE-thorsten-high', 'de_DE-kerstin-medium']
    """
    if _has_none(language, VOICES_FILE, override_dir):
        return []
    text, source = _read(language, VOICES_FILE, override_dir, VoiceError, "voices")
    return parse_voices(text, source=source)


def load_cues(language: str = DEFAULT_LANGUAGE, override_dir: Path | None = None) -> list[Cue]:
    """Load the visual cues for a language, from the override folder if it has a cues file.

    Args:
        language: Language code, the name of a folder under ``fehlerheft/languages/``.
        override_dir: Folder whose ``cues.toml``, if present, replaces the packaged one.

    Returns:
        The cues in file order; none when the language has no cues file.

    Raises:
        CueError: The language code is invalid or the file is invalid.

    Example:
        >>> load_cues("de")[0].words[:2]
        ('Apfel', 'Apfels')
    """
    if _has_none(language, CUES_FILE, override_dir):
        return []
    text, source = _read(language, CUES_FILE, override_dir, CueError, "cues")
    return parse_cues(text, source=source)


def parse_categories(text: str, *, source: str) -> list[Category]:
    """Parse and check the text of a categories file.

    Args:
        text: TOML with a ``[[categories]]`` array whose entries have exactly ``key``, ``name`` and ``description``.
        source: Where the text came from, used in error messages.

    Returns:
        The categories in file order.

    Raises:
        CategoryError: The TOML is invalid, the array is missing or empty, an entry has missing, extra or empty
            fields, a key is not a slug, or a key is repeated.
    """
    data = _load_toml(text, source, CategoryError)
    entries = _entries(data, "categories", source, CategoryError)
    categories: list[Category] = []
    seen: set[str] = set()
    for position, entry in enumerate(entries, start=1):
        where = f"{source}, category {position}"
        values = _strings(_fields(entry, _CATEGORY_FIELDS, where, CategoryError), where, CategoryError)
        key = _check_key(values["key"], where, CategoryError)
        if key in seen:
            msg = f"{source}: category key {key!r} appears more than once."
            raise CategoryError(msg)
        seen.add(key)
        categories.append(Category(key, values["name"], values["description"]))
    return categories


def parse_scenarios(text: str, *, source: str) -> list[Scenario]:
    """Parse and check the text of a scenarios file.

    Args:
        text: TOML with a ``[free_chat]`` table (``title``, ``setting``, ``role``, ``levels``) and a ``[[scenarios]]``
            array whose entries have those fields plus ``key``. ``levels`` is a non-empty list of distinct levels.
        source: Where the text came from, used in error messages.

    Returns:
        Free chat (``key`` ``None``) first, then the scenarios in file order.

    Raises:
        ScenarioError: The TOML is invalid, ``[free_chat]`` is missing, the array is missing or empty, an entry has
            missing, extra or empty fields, a key is not a slug, a key is repeated, or ``levels`` is invalid.
    """
    data = _load_toml(text, source, ScenarioError)
    if "free_chat" not in data:
        msg = f"{source} needs a [free_chat] table."
        raise ScenarioError(msg)
    scenarios = [_parse_scenario(data["free_chat"], _FREE_CHAT_FIELDS, f"{source}, free_chat")]
    seen: set[str | None] = set()
    for position, entry in enumerate(_entries(data, "scenarios", source, ScenarioError), start=1):
        scenario = _parse_scenario(entry, _SCENARIO_FIELDS, f"{source}, scenario {position}")
        if scenario.key in seen:
            msg = f"{source}: scenario key {scenario.key!r} appears more than once."
            raise ScenarioError(msg)
        seen.add(scenario.key)
        scenarios.append(scenario)
    return scenarios


def parse_voices(text: str, *, source: str) -> list[Voice]:
    """Parse and check the text of a voices file.

    Args:
        text: TOML with a ``[[voices]]`` array whose entries have ``name``, ``label``, ``gender``, ``licence``,
            ``source`` and optionally ``min_piper`` and ``base``.
        source: Where the text came from, used in error messages.

    Returns:
        The voices in file order.

    Raises:
        VoiceError: The TOML is invalid, the array is missing or empty, an entry has missing, extra or empty fields,
            a name is not a plain voice name or is repeated, a gender or version is invalid, or there is not at least
            one male and one female voice.
    """
    data = _load_toml(text, source, VoiceError)
    voices: list[Voice] = []
    seen: set[str] = set()
    for position, entry in enumerate(_entries(data, "voices", source, VoiceError), start=1):
        where = f"{source}, voice {position}"
        voice = _parse_voice(entry, where)
        if voice.name in seen:
            msg = f"{source}: voice name {voice.name!r} appears more than once."
            raise VoiceError(msg)
        seen.add(voice.name)
        voices.append(voice)
    if {v.gender for v in voices} != set(GENDERS):
        msg = f"{source} needs at least one male and one female voice."
        raise VoiceError(msg)
    return voices


def parse_cues(text: str, *, source: str) -> list[Cue]:
    """Parse and check the text of a cues file.

    Args:
        text: TOML with a ``[[cues]]`` array whose entries have exactly ``emoji`` and ``words``.
        source: Where the text came from, used in error messages.

    Returns:
        The cues in file order.

    Raises:
        CueError: The TOML is invalid, the array is missing or empty, an entry has missing or extra fields, an emoji is
            empty or holds letters or digits, ``words`` is not a non-empty list of distinct words made of letters and
            hyphens, or a word is in two entries.
    """
    data = _load_toml(text, source, CueError)
    cues: list[Cue] = []
    seen: set[str] = set()
    for position, entry in enumerate(_entries(data, "cues", source, CueError), start=1):
        where = f"{source}, cue {position}"
        cue = _parse_cue(entry, where)
        for word in cue.words:
            if word in seen:
                msg = f"{where}: word {word!r} is already listed."
                raise CueError(msg)
            seen.add(word)
        cues.append(cue)
    return cues


# endregion

# region Helpers


def _read(
    language: str, filename: str, override_dir: Path | None, error: type[LanguageDataError], what: str
) -> tuple[str, str]:
    """Return the text of a language file and its source label, preferring the override folder."""
    if not _LANGUAGE_PATTERN.fullmatch(language):
        msg = f"Language code {language!r} is not two or three lowercase letters."
        raise error(msg)
    if override_dir is not None and (override := override_dir / filename).is_file():
        try:
            return override.read_text(encoding="utf-8"), str(override)
        except (OSError, UnicodeDecodeError) as exc:
            msg = f"Cannot read {override}: {exc}"
            raise error(msg) from exc
    resource = resources.files(__name__).joinpath(language, filename)
    source = f"languages/{language}/{filename}"
    if not resource.is_file():
        msg = f"No {what} for language {language!r}: {source} does not exist."
        raise error(msg)
    return resource.read_text(encoding="utf-8"), source


def _has_none(language: str, filename: str, override_dir: Path | None) -> bool:
    """Whether an optional language file exists nowhere; an invalid code is left for :func:`_read` to refuse."""
    if not _LANGUAGE_PATTERN.fullmatch(language):
        return False
    if override_dir is not None and (override_dir / filename).is_file():
        return False
    return not resources.files(__name__).joinpath(language, filename).is_file()


def _load_toml(text: str, source: str, error: type[LanguageDataError]) -> dict[str, object]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        msg = f"{source} is not valid TOML: {exc}"
        raise error(msg) from exc


def _entries(data: dict[str, object], name: str, source: str, error: type[LanguageDataError]) -> list[object]:
    entries = data.get(name)
    if not isinstance(entries, list) or not entries:
        msg = f"{source} needs a non-empty [[{name}]] array."
        raise error(msg)
    return entries


def _fields(entry: object, fields: tuple[str, ...], where: str, error: type[LanguageDataError]) -> dict[str, object]:
    """Check an entry is a table with exactly ``fields`` and return their values."""
    if not isinstance(entry, dict):
        msg = f"{where} is not a table."
        raise error(msg)
    missing = [name for name in fields if name not in entry]
    extra = sorted(set(entry) - set(fields))
    if missing or extra:
        problems = [f"missing {', '.join(missing)}"] if missing else []
        problems += [f"unknown {', '.join(extra)}"] if extra else []
        msg = f"{where}: {'; '.join(problems)}."
        raise error(msg)
    return {name: entry[name] for name in fields}


def _strings(values: dict[str, object], where: str, error: type[LanguageDataError]) -> dict[str, str]:
    """Check every value is a non-empty string."""
    checked: dict[str, str] = {}
    for name, value in values.items():
        if not isinstance(value, str) or not value.strip():
            msg = f"{where}: {name} must be a non-empty string."
            raise error(msg)
        checked[name] = value
    return checked


def _check_key(key: str, where: str, error: type[LanguageDataError]) -> str:
    if not _KEY_PATTERN.fullmatch(key):
        msg = f"{where}: key {key!r} must be lowercase letters, digits and underscores, starting with a letter."
        raise error(msg)
    return key


def _parse_scenario(entry: object, fields: tuple[str, ...], where: str) -> Scenario:
    values = _fields(entry, fields, where, ScenarioError)
    levels = _check_levels(values.pop("levels"), where)
    text = _strings(values, where, ScenarioError)
    key = _check_key(text["key"], where, ScenarioError) if "key" in text else None
    return Scenario(key, text["title"], text["setting"], text["role"], levels)


def _parse_voice(entry: object, where: str) -> Voice:
    rest = dict(entry) if isinstance(entry, dict) else entry
    names = ("min_piper", "base")
    optional = {name: rest.pop(name) for name in names if name in rest} if isinstance(rest, dict) else {}
    text = _strings(_fields(rest, _VOICE_FIELDS, where, VoiceError), where, VoiceError)
    extra = _strings(optional, where, VoiceError)
    minimum = extra.get("min_piper")
    if not _VOICE_NAME_PATTERN.fullmatch(text["name"]):
        msg = f"{where}: name {text['name']!r} must be letters, digits, underscores and hyphens."
        raise VoiceError(msg)
    if text["gender"] not in GENDERS:
        msg = f"{where}: gender must be male or female, not {text['gender']!r}."
        raise VoiceError(msg)
    if minimum is not None and not _VERSION_PATTERN.fullmatch(minimum):
        msg = f"{where}: min_piper must be a version such as 1.5, not {minimum!r}."
        raise VoiceError(msg)
    return Voice(
        text["name"], text["label"], text["gender"], text["licence"], text["source"], minimum, extra.get("base")
    )


def _parse_cue(entry: object, where: str) -> Cue:
    values = _fields(entry, _CUE_FIELDS, where, CueError)
    emoji, words = values["emoji"], values["words"]
    if not isinstance(emoji, str) or not emoji.strip() or any(char.isalnum() for char in emoji):
        msg = f"{where}: emoji must be an emoji, without letters or digits."
        raise CueError(msg)
    if not isinstance(words, list) or not words or not all(_is_word(word) for word in words):
        msg = f"{where}: words must be a non-empty list of words made of letters and hyphens."
        raise CueError(msg)
    if len(set(words)) != len(words):
        msg = f"{where}: words lists a word more than once."
        raise CueError(msg)
    return Cue(emoji, tuple(words))


def _is_word(value: object) -> bool:
    return isinstance(value, str) and all(part.isalpha() for part in value.split("-"))


def _check_levels(value: object, where: str) -> tuple[str, ...]:
    """Check ``levels`` is a non-empty list of distinct known levels; return them in level order."""
    if not isinstance(value, list) or not value:
        msg = f"{where}: levels must be a non-empty list of {', '.join(LEVELS)}."
        raise ScenarioError(msg)
    unknown = [level for level in value if level not in LEVELS]
    if unknown:
        msg = f"{where}: levels must be from {', '.join(LEVELS)}, not {', '.join(map(repr, unknown))}."
        raise ScenarioError(msg)
    if len(set(value)) != len(value):
        msg = f"{where}: levels lists a level more than once."
        raise ScenarioError(msg)
    return tuple(level for level in LEVELS if level in value)


# endregion

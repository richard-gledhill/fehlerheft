"""Language data: the mistake categories for each target language (FR3.1, FR7.3).

Categories are data, not code: ``languages/<language>/categories.toml`` ships in the package, so another language
is a new folder rather than new code. Phase 1 adds ``scenarios.toml`` beside it and a same-named file in the user
config folder that overrides the shipped one; both reuse :func:`parse_categories`.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from importlib import resources

__all__ = ["Category", "CategoryError", "load_categories", "parse_categories"]

# region Constants and types

DEFAULT_LANGUAGE = "de"
CATEGORIES_FILE = "categories.toml"
_KEY_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
_LANGUAGE_PATTERN = re.compile(r"[a-z]{2,3}")
_FIELDS = ("key", "name", "description")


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


# endregion

# region Errors


class CategoryError(Exception):
    """A categories file is missing or invalid; the message names the file and the problem."""


# endregion

# region Public API


def load_categories(language: str = DEFAULT_LANGUAGE) -> list[Category]:
    """Load the categories shipped with the package for a language.

    Args:
        language: Language code, the name of a folder under ``fehlerheft/languages/``.

    Returns:
        The categories in file order.

    Raises:
        CategoryError: The language has no categories file, or the file is invalid.

    Example:
        >>> [c.key for c in load_categories("de")][:2]
        ['word_order', 'case']
    """
    if not _LANGUAGE_PATTERN.fullmatch(language):
        msg = f"Language code {language!r} is not two or three lowercase letters."
        raise CategoryError(msg)
    resource = resources.files(__name__).joinpath(language, CATEGORIES_FILE)
    source = f"languages/{language}/{CATEGORIES_FILE}"
    if not resource.is_file():
        msg = f"No categories for language {language!r}: {source} does not exist."
        raise CategoryError(msg)
    return parse_categories(resource.read_text(encoding="utf-8"), source=source)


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
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        msg = f"{source} is not valid TOML: {exc}"
        raise CategoryError(msg) from exc
    entries = data.get("categories")
    if not isinstance(entries, list) or not entries:
        msg = f"{source} needs a non-empty [[categories]] array."
        raise CategoryError(msg)
    categories: list[Category] = []
    seen: set[str] = set()
    for position, entry in enumerate(entries, start=1):
        category = _parse_entry(entry, f"{source}, category {position}")
        if category.key in seen:
            msg = f"{source}: category key {category.key!r} appears more than once."
            raise CategoryError(msg)
        seen.add(category.key)
        categories.append(category)
    return categories


# endregion

# region Helpers


def _parse_entry(entry: object, where: str) -> Category:
    if not isinstance(entry, dict):
        msg = f"{where} is not a table."
        raise CategoryError(msg)
    missing = [name for name in _FIELDS if name not in entry]
    extra = sorted(set(entry) - set(_FIELDS))
    if missing or extra:
        problems = [f"missing {', '.join(missing)}"] if missing else []
        problems += [f"unknown {', '.join(extra)}"] if extra else []
        msg = f"{where}: {'; '.join(problems)}."
        raise CategoryError(msg)
    values = {name: entry[name] for name in _FIELDS}
    for name, value in values.items():
        if not isinstance(value, str) or not value.strip():
            msg = f"{where}: {name} must be a non-empty string."
            raise CategoryError(msg)
    if not _KEY_PATTERN.fullmatch(values["key"]):
        msg = (
            f"{where}: key {values['key']!r} must be lowercase letters, digits and underscores, starting with a letter."
        )
        raise CategoryError(msg)
    return Category(**values)


# endregion

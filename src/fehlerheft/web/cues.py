"""Visual cues (FR1.6): which words of a turn get an emoji after them."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from functools import cache

from fehlerheft.config import Settings
from fehlerheft.languages import LanguageDataError, load_cues

__all__ = ["cue_marker", "split_cues"]

_logger = logging.getLogger(__name__)
# Letters and hyphens together, so a hyphenated compound or "Apfel- und Birnensaft" is not matched by its parts.
_WORD = re.compile(r"[\w-]+")

# region Public API


def split_cues(text: str, emoji_by_word: Mapping[str, str]) -> list[tuple[str, str | None]]:
    """Cut a text after each word that has a cue.

    Whole words only, case-sensitive.

    Args:
        text: The text of a turn.
        emoji_by_word: The emoji for each word form.

    Returns:
        ``(piece, emoji)`` pairs, the emoji belonging after its piece or ``None``; the pieces join back to ``text``.

    Example:
        >>> split_cues("Ein Kaffee, bitte.", {"Kaffee": "☕"})
        [('Ein Kaffee', '☕'), (', bitte.', None)]
    """
    pieces: list[tuple[str, str | None]] = []
    start = 0
    for match in _WORD.finditer(text):
        if emoji := emoji_by_word.get(match.group()):
            pieces.append((text[start : match.end()], emoji))
            start = match.end()
    if text[start:]:
        pieces.append((text[start:], None))
    return pieces


def cue_marker(settings: Settings) -> Callable[[str], list[tuple[str, str | None]]]:
    """Return :func:`split_cues` for the learner's cue list, which is read at the first call and then kept."""
    words = cache(lambda: _emoji_by_word(settings))
    return lambda text: split_cues(text, words())


# endregion

# region Helpers


def _emoji_by_word(settings: Settings) -> dict[str, str]:
    try:
        cues = load_cues(settings.language, settings.language_override_dir)
    except LanguageDataError:
        _logger.exception("Cannot load the visual cues; showing none")
        return {}
    return {word: cue.emoji for cue in cues for word in cue.words}


# endregion

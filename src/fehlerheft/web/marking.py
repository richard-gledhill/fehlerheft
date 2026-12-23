"""Where a mistake's wording is in a sentence, for the screens that mark it (FR3.2, FR4)."""

from __future__ import annotations

from fehlerheft.store import Mistake

__all__ = ["correction_spans", "pieces"]

# region Public API


def correction_spans(sentence: str, mistake: Mistake) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """Find a mistake in the learner's sentence and its correction in the corrected sentence.

    The same words may occur more than once, so the occurrence that fits the correction is chosen.

    Args:
        sentence: The learner's sentence.
        mistake: The mistake made in it.

    Returns:
        The start and end of the original span in ``sentence`` and of the corrected span in the corrected sentence;
        ``None`` for a span that is not found.
    """
    anchor = _first_difference(sentence, mistake.corrected_sentence)
    start = _locate(sentence, mistake.original_span, anchor, mistake)
    said = None if start is None else (start, start + len(mistake.original_span))
    fixed_at = _locate(mistake.corrected_sentence, mistake.corrected_span, anchor if start is None else start)
    fixed = None if fixed_at is None else (fixed_at, fixed_at + len(mistake.corrected_span))
    return said, fixed


def pieces(text: str, spans: list[tuple[int, int]]) -> tuple[tuple[str, bool], ...]:
    """Split ``text`` into unmarked and marked pieces; overlapping spans become one.

    Args:
        text: The text to split.
        spans: The start and end of each part to mark.

    Returns:
        The pieces in order, each with whether it is marked.
    """
    found: list[tuple[str, bool]] = []
    done = 0
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    for start, end in merged:
        found += [(text[done:start], False), (text[start:end], True)]
        done = end
    found.append((text[done:], False))
    return tuple(piece for piece in found if piece[0])


# endregion

# region Helpers


def _first_difference(one: str, other: str) -> int:
    """The index of the first character at which the two texts differ."""
    pairs = enumerate(zip(one, other, strict=False))
    return next((i for i, (a, b) in pairs if a != b), min(len(one), len(other)))


def _locate(text: str, span: str, anchor: int, mistake: Mistake | None = None) -> int | None:
    """Where ``span`` is in ``text``, or ``None``.

    Given the ``mistake``, an occurrence whose replacement gives its corrected sentence wins; otherwise the one
    nearest to ``anchor``, the place where the sentence and its correction start to differ.
    """
    if not span:
        return None
    starts = [i for i in range(len(text)) if text.startswith(span, i)]
    if not starts:
        return None
    if mistake is not None:
        for i in starts:
            if text[:i] + mistake.corrected_span + text[i + len(span) :] == mistake.corrected_sentence:
                return i
    return min(starts, key=lambda i: max(i - anchor, anchor - i - len(span), 0))


# endregion

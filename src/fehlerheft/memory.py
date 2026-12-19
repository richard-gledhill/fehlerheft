"""Memory: choose the focus patterns for the next session (FR4, FR4.1).

:func:`top_focus_patterns` reads the patterns from the store and ranks the unmastered ones that have at least one
accepted mistake by ``times_wrong x 0.5 ** (days since last_seen_at / recency_half_life_days)``. Ties go to the
most recently seen pattern, then to the smaller key. It only reads: mastery is kept by the store inside every
count-changing transaction.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fehlerheft.config import Settings
from fehlerheft.store import Pattern, Store

__all__ = ["top_focus_patterns"]

_SECONDS_PER_DAY = 86400.0


# region Public API


def top_focus_patterns(store: Store, settings: Settings, now: datetime) -> list[Pattern]:
    """Return the patterns to focus on in a new session, best first.

    Args:
        store: The store to read patterns from.
        settings: Provides ``focus_count`` and ``recency_half_life_days``.
        now: The current time, injected so the ranking is repeatable.

    Returns:
        At most ``settings.focus_count`` unmastered patterns with at least one accepted mistake.
    """
    if settings.focus_count <= 0:
        return []
    candidates = [
        p
        for p in store.list_patterns(accepted_only=True)
        if p.mastered_at is None and p.times_wrong >= 1 and p.last_seen_at
    ]
    ranked = sorted(candidates, key=lambda p: (-_weight(p, settings, now), _neg_seen(p), p.pattern_key))
    return ranked[: settings.focus_count]


# endregion

# region Helpers


def _seen(pattern: Pattern) -> float:
    """Return ``last_seen_at`` as a timestamp (a pattern with a mistake always has one)."""
    return datetime.fromisoformat(pattern.last_seen_at or "").timestamp()


def _neg_seen(pattern: Pattern) -> float:
    return -_seen(pattern)


def _weight(pattern: Pattern, settings: Settings, now: datetime) -> float:
    days = max(0.0, (now.astimezone(UTC).timestamp() - _seen(pattern)) / _SECONDS_PER_DAY)
    return float(pattern.times_wrong * 0.5 ** (days / settings.recency_half_life_days))


# endregion

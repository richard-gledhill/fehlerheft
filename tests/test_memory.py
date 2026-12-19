"""Tests for focus-pattern selection.

Covers: FR4, FR4.1
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fehlerheft.config import Settings
from fehlerheft.memory import top_focus_patterns
from fehlerheft.store import NewPattern, ProposedMistake, ReviewResult, Store

# region Test helpers

NOW = datetime(2026, 3, 1, tzinfo=UTC)


def _settings(tmp_path: Path, **overrides: int) -> Settings:
    return Settings(config_dir=tmp_path, **overrides)


def _seed(store: Store, key: str, *, wrong: int, days_ago: float, correct_uses: int = 0, threshold: int = 3) -> None:
    """Record a review ``days_ago`` before ``NOW`` with ``wrong`` accepted mistakes on pattern ``key``."""
    at = NOW - timedelta(days=days_ago)
    session = store.start_session(level="A2", scenario_key=None, live_model="live", now=at)
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.", now=at)
    store.end_session(session.id, now=at)
    store.set_session_status(session.id, "reviewing", expected="ended", now=at)
    mistake = ProposedMistake(turn.id, "habe gegangen", "bin gegangen", "Ich bin gegangen.", "cat", key, "x", 0.9)
    result = ReviewResult(
        mistakes=[mistake] * wrong,
        new_patterns=[NewPattern(key, "cat", "desc", "Ich bin gegangen.")],
        correct_uses=[key] * correct_uses,
    )
    for recorded in store.record_review(session.id, result, mastery_threshold=threshold, now=at):
        store.set_mistake_status(recorded.id, "accepted", mastery_threshold=threshold)


def _keys(store: Store, settings: Settings) -> list[str]:
    return [p.pattern_key for p in top_focus_patterns(store, settings, NOW)]


# endregion

# region top_focus_patterns


def test_top_focus_patterns_recency_outweighs_count(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    _seed(store, "old-many", wrong=4, days_ago=42)  # 4 x 0.125 = 0.5
    _seed(store, "new-few", wrong=1, days_ago=0)  # 1.0
    assert _keys(store, _settings(tmp_path)) == ["new-few", "old-many"]


def test_top_focus_patterns_count_wins_when_equally_recent(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    _seed(store, "few", wrong=1, days_ago=3)
    _seed(store, "many", wrong=3, days_ago=3)
    assert _keys(store, _settings(tmp_path)) == ["many", "few"]


def test_top_focus_patterns_half_life_setting_used(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    _seed(store, "old-many", wrong=4, days_ago=14)
    _seed(store, "new-few", wrong=1, days_ago=0)
    assert _keys(store, _settings(tmp_path, recency_half_life_days=14)) == ["old-many", "new-few"]
    assert _keys(store, _settings(tmp_path, recency_half_life_days=1)) == ["new-few", "old-many"]


def test_top_focus_patterns_tie_goes_to_most_recent_then_key(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    # 2 x 0.5 == 1 x 1: equal weights, the pattern seen more recently first
    _seed(store, "b-recent", wrong=1, days_ago=0)
    _seed(store, "a-older", wrong=2, days_ago=14)
    # same weight and same time: key order
    _seed(store, "d-same", wrong=1, days_ago=5)
    _seed(store, "c-same", wrong=1, days_ago=5)
    result = _keys(store, _settings(tmp_path, focus_count=4))
    assert result.index("b-recent") < result.index("a-older")
    assert result.index("c-same") < result.index("d-same")


def test_top_focus_patterns_mastered_and_zero_count_excluded(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    _seed(store, "mastered", wrong=1, days_ago=10)
    _seed(store, "mastered", wrong=0, days_ago=5, correct_uses=3)
    pattern = store.get_pattern("mastered")
    assert pattern is not None
    assert pattern.mastered_at is not None
    _seed(store, "zero", wrong=0, days_ago=1)
    _seed(store, "live", wrong=1, days_ago=1)
    assert _keys(store, _settings(tmp_path)) == ["live"]


def test_top_focus_patterns_fewer_than_focus_count(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    assert _keys(store, _settings(tmp_path)) == []
    _seed(store, "only", wrong=1, days_ago=1)
    assert _keys(store, _settings(tmp_path)) == ["only"]


def test_top_focus_patterns_limited_to_focus_count(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    for index, key in enumerate(["a", "b", "c", "d"]):
        _seed(store, key, wrong=1, days_ago=index)
    assert _keys(store, _settings(tmp_path, focus_count=2)) == ["a", "b"]


def test_top_focus_patterns_focus_count_zero_returns_nothing(tmp_path: Path) -> None:
    store = Store(tmp_path / "db.sqlite")
    _seed(store, "a", wrong=1, days_ago=1)
    assert _keys(store, _settings(tmp_path, focus_count=0)) == []


# endregion

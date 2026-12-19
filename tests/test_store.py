"""Tests for the SQLite store.

Covers: FR2, FR4, FR4.2, NFR8
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from fehlerheft.store import (
    ConflictError,
    NewPattern,
    NotFoundError,
    ProposedMistake,
    ReviewResult,
    Store,
    StoreError,
)

# region Test helpers

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data" / "fehlerheft.db")


def _pattern(key: str = "perfekt-sein", category: str = "perfekt_auxiliary") -> NewPattern:
    return NewPattern(key, category, "Uses sein with movement verbs", "Ich bin gegangen.")


def _mistake(turn_id: int, key: str = "perfekt-sein", category: str = "perfekt_auxiliary") -> ProposedMistake:
    return ProposedMistake(turn_id, "habe gegangen", "bin gegangen", "Ich bin gegangen.", category, key, "sein", 0.9)


def _session_with_mistakes(store: Store, count: int = 1) -> tuple[int, list[int]]:
    """Return a session id and the ids of ``count`` proposed mistakes on one pattern."""
    session = store.start_session(level="A2", scenario_key=None, live_model="live", now=T0)
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.", now=T0)
    result = ReviewResult(mistakes=[_mistake(turn.id)] * count, new_patterns=[_pattern()])
    return session.id, [m.id for m in store.record_review(session.id, result, now=T0)]


# endregion

# region Store


def test_store_open_new_file_migrates_and_creates_default_profile(tmp_path: Path) -> None:
    store = _store(tmp_path)
    profile = store.get_profile()
    assert (profile.level, profile.recasts_enabled, profile.keep_audio, profile.playback_speed) == (
        "A2",
        True,
        False,
        1.0,
    )


def test_store_reopen_is_idempotent_and_keeps_data(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.update_profile(level="B1")
    reopened = Store(store.path)
    assert reopened.get_profile().level == "B1"
    with sqlite3.connect(store.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 1


def test_store_newer_schema_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with sqlite3.connect(store.path) as conn:
        conn.execute("INSERT INTO schema_version (version) VALUES (99)")
    with pytest.raises(StoreError, match="newer"):
        Store(store.path)


def test_store_unreadable_file_raises_store_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a database" * 100)
    with pytest.raises(StoreError, match="Database error"):
        Store(bad)


def test_store_uncreatable_folder_raises_store_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(StoreError, match="Cannot create"):
        Store(blocker / "sub" / "db.sqlite")


def test_store_foreign_keys_enforced(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(NotFoundError):
        store.add_turn(999, role="learner", text="x")
    with pytest.raises(StoreError, match="unknown pattern"):
        store.record_review(
            store.start_session(level="A2", scenario_key=None, live_model="m").id,
            ReviewResult(correct_uses=["no-such-pattern"]),
        )


# region Profile


def test_update_profile_changes_given_fields_only(tmp_path: Path) -> None:
    store = _store(tmp_path)
    profile = store.update_profile(recasts_enabled=False, keep_audio=True, playback_speed=0.8)
    assert (profile.level, profile.recasts_enabled, profile.keep_audio, profile.playback_speed) == (
        "A2",
        False,
        True,
        0.8,
    )


def test_update_profile_invalid_level_raises(tmp_path: Path) -> None:
    with pytest.raises(StoreError, match="level"):
        _store(tmp_path).update_profile(level="C2")


def test_update_profile_non_positive_speed_raises(tmp_path: Path) -> None:
    with pytest.raises(StoreError, match="speed"):
        _store(tmp_path).update_profile(playback_speed=0)


# endregion

# region Sessions


def test_session_lifecycle_stamps_and_guards(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A1", scenario_key="cafe", live_model="live", now=T0)
    assert session.status == "active"
    assert store.active_session() == session
    assert store.get_session(session.id) == session
    assert store.list_sessions() == [session]

    ended = store.end_session(session.id, now=T0 + timedelta(minutes=5))
    assert (ended.status, ended.ended_at) == ("ended", (T0 + timedelta(minutes=5)).isoformat())
    assert store.active_session() is None

    reviewing = store.set_session_status(session.id, "reviewing", expected="ended", now=T0 + timedelta(hours=1))
    assert reviewing.review_started_at == (T0 + timedelta(hours=1)).isoformat()
    assert store.active_review() == reviewing

    failed = store.set_session_status(session.id, "review_failed", expected="reviewing", error="boom", now=T0)
    assert (failed.review_error, failed.review_ended_at is not None) == ("boom", True)
    again = store.set_session_status(session.id, "reviewing", expected=["review_failed"], now=T0)
    assert (again.review_error, again.review_ended_at) == (None, None)
    done = store.set_session_status(session.id, "reviewed", expected="reviewing", now=T0)
    assert (done.status, done.review_error) == ("reviewed", None)


def test_set_session_status_wrong_current_status_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    with pytest.raises(ConflictError, match="active"):
        store.set_session_status(session.id, "reviewing", expected="ended")
    with pytest.raises(ConflictError):
        store.end_session(store.end_session(session.id).id)
    with pytest.raises(NotFoundError):
        store.get_session(404)
    with pytest.raises(NotFoundError):
        store.set_session_status(404, "ended", expected="active")


def test_fail_interrupted_reviews_marks_reviewing_sessions(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.start_session(level="A2", scenario_key=None, live_model="m")
    second = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.end_session(first.id)
    store.set_session_status(first.id, "reviewing", expected="ended")
    assert store.fail_interrupted_reviews(now=T0) == 1
    assert store.get_session(first.id).review_error == "interrupted"
    assert store.get_session(first.id).status == "review_failed"
    assert store.get_session(second.id).status == "active"
    assert store.fail_interrupted_reviews() == 0


def test_session_focus_roundtrip_replaces_and_needs_session(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    assert store.session_focus(session.id) == []
    store.set_session_focus(session.id, ["b", "a", "a"])
    assert store.session_focus(session.id) == ["a", "b"]
    store.set_session_focus(session.id, ["c"])
    assert store.session_focus(session.id) == ["c"]
    with pytest.raises(NotFoundError):
        store.set_session_focus(404, ["a"])


# endregion

# region Turns


def test_add_turn_indexes_from_zero_and_stores_timings(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    opening = store.add_turn(session.id, role="partner", text="Hallo!", llm_ms=120)
    learner = store.add_turn(session.id, role="learner", text="Hi", input_mode="voice", stt_ms=300, audio_path="a.wav")
    assert (opening.idx, opening.text_heard, opening.llm_ms) == (0, None, 120)
    assert (learner.idx, learner.text_heard, learner.text_final, learner.stt_ms) == (1, "Hi", "Hi", 300)
    assert store.list_turns(session.id) == [opening, learner]
    assert store.get_turn(learner.id) == learner
    with pytest.raises(NotFoundError):
        store.get_turn(404)


def test_edit_turn_text_updates_final_only(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen")
    edited = store.edit_turn_text(turn.id, "Ich bin gegangen")
    assert (edited.text_heard, edited.text_final) == ("Ich habe gegangen", "Ich bin gegangen")


def test_edit_turn_text_partner_turn_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    partner = store.add_turn(session.id, role="partner", text="Hallo")
    with pytest.raises(ConflictError, match="learner"):
        store.edit_turn_text(partner.id, "x")
    with pytest.raises(NotFoundError):
        store.edit_turn_text(404, "x")


@pytest.mark.parametrize(
    ("status", "allowed"),
    [("ended", True), ("review_failed", True), ("reviewing", False), ("reviewed", False)],
)
def test_edit_turn_text_by_session_status(tmp_path: Path, status: str, allowed: bool) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = store.add_turn(session.id, role="learner", text="a")
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE session SET status = ?", (status,))
    if allowed:
        assert store.edit_turn_text(turn.id, "b").text_final == "b"
    else:
        with pytest.raises(ConflictError, match=status):
            store.edit_turn_text(turn.id, "b")


# endregion

# region Review


def test_record_review_stores_proposed_mistakes_without_counts(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, ids = _session_with_mistakes(store)
    mistakes = store.list_mistakes(session_id)
    assert [m.id for m in mistakes] == ids
    assert mistakes[0].status == "proposed"
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert (pattern.times_wrong, pattern.times_right, pattern.last_seen_at) == (0, 0, None)
    assert store.list_patterns(accepted_only=True) == []
    assert store.category_counts() == {}
    assert store.list_mistakes(session_id, status="accepted") == []
    assert store.get_mistake(ids[0]) == mistakes[0]


def test_record_review_stores_review_model_and_keeps_existing_pattern(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, _ = _session_with_mistakes(store)
    other = NewPattern("perfekt-sein", "other", "different", "x")
    store.record_review(session_id, ReviewResult(new_patterns=[other], review_model="rev"))
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert pattern.category_key == "perfekt_auxiliary"
    assert store.get_session(session_id).review_model == "rev"
    assert store.list_patterns(category_key="other") == []
    assert len(store.list_patterns(category_key="perfekt_auxiliary")) == 1


def test_record_review_unknown_session_or_pattern_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(NotFoundError):
        store.record_review(404, ReviewResult())
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = store.add_turn(session.id, role="learner", text="x")
    with pytest.raises(StoreError, match="unknown"):
        store.record_review(session.id, ReviewResult(mistakes=[_mistake(turn.id, key="missing")]))
    assert store.list_mistakes(session.id) == []


def test_set_mistake_status_accept_reject_accept_keeps_counts_consistent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, (mistake_id,) = _session_with_mistakes(store)

    def state() -> tuple[int, int, int]:
        pattern = store.get_pattern("perfekt-sein")
        assert pattern is not None
        uses = [u for u in store.pattern_history("perfekt-sein") if not u.correct]
        return pattern.times_wrong, len(uses), store.category_counts().get("perfekt_auxiliary", 0)

    accepted = store.set_mistake_status(mistake_id, "accepted", now=T0 + timedelta(days=1))
    assert accepted.status == "accepted"
    assert state() == (1, 1, 1)
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert pattern.last_seen_at == (T0 + timedelta(days=1)).isoformat()
    assert store.list_patterns(accepted_only=True) == [pattern]
    assert store.pattern_history("perfekt-sein")[0].mistake_id == mistake_id

    store.set_mistake_status(mistake_id, "accepted")  # repeating changes nothing
    assert state() == (1, 1, 1)
    store.set_mistake_status(mistake_id, "rejected")
    assert state() == (0, 0, 0)
    store.set_mistake_status(mistake_id, "accepted")
    assert state() == (1, 1, 1)
    assert store.list_mistakes(session_id, status="accepted")[0].id == mistake_id


def test_set_mistake_status_invalid_or_unknown_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _, (mistake_id,) = _session_with_mistakes(store)
    bad: Any = "proposed"
    with pytest.raises(StoreError, match="decision"):
        store.set_mistake_status(mistake_id, bad)
    with pytest.raises(NotFoundError):
        store.set_mistake_status(404, "accepted")
    with pytest.raises(NotFoundError):
        store.get_mistake(404)


def test_mastery_reached_at_threshold_and_cleared_by_later_accepted_mistake(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, ids = _session_with_mistakes(store, count=2)
    store.set_mistake_status(ids[0], "accepted", mastery_threshold=2, now=T0)

    store.record_review(session_id, ReviewResult(correct_uses=["perfekt-sein"]), mastery_threshold=2, now=T0)
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert (pattern.times_right, pattern.mastered_at) == (1, None)

    stamp = T0 + timedelta(days=2)
    store.record_review(session_id, ReviewResult(correct_uses=["perfekt-sein"]), mastery_threshold=2, now=stamp)
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert (pattern.times_right, pattern.mastered_at) == (2, stamp.isoformat())

    store.set_mistake_status(ids[1], "accepted", mastery_threshold=2, now=T0 + timedelta(days=3))
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert (pattern.times_wrong, pattern.mastered_at) == (2, None)

    # Rejecting that mistake again restores the earlier run of correct uses.
    store.set_mistake_status(ids[1], "rejected", mastery_threshold=2, now=T0 + timedelta(days=4))
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert pattern.mastered_at == (T0 + timedelta(days=4)).isoformat()


def test_mastery_keeps_original_timestamp_while_still_mastered(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, (mistake_id,) = _session_with_mistakes(store)
    store.set_mistake_status(mistake_id, "accepted", mastery_threshold=1, now=T0)
    first = T0 + timedelta(days=1)
    store.record_review(session_id, ReviewResult(correct_uses=["perfekt-sein"]), mastery_threshold=1, now=first)
    store.record_review(session_id, ReviewResult(correct_uses=["perfekt-sein"]), mastery_threshold=1, now=T0)
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert pattern.mastered_at == first.isoformat()


def test_category_counts_counts_accepted_mistakes_per_category(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = store.add_turn(session.id, role="learner", text="x")
    result = ReviewResult(
        mistakes=[_mistake(turn.id), _mistake(turn.id), _mistake(turn.id, "case-x", "case")],
        new_patterns=[_pattern(), _pattern("case-x", "case")],
    )
    first, second, third = (m.id for m in store.record_review(session.id, result))
    for mistake_id in (first, second, third):
        store.set_mistake_status(mistake_id, "accepted")
    store.set_mistake_status(second, "rejected")
    assert store.category_counts() == {"case": 1, "perfekt_auxiliary": 1}


def test_list_patterns_orders_by_key_and_pattern_history_empty_for_unknown(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.record_review(session.id, ReviewResult(new_patterns=[_pattern("b"), _pattern("a")]))
    assert [p.pattern_key for p in store.list_patterns()] == ["a", "b"]
    assert store.get_pattern("zzz") is None
    assert store.pattern_history("zzz") == []


# endregion

# endregion

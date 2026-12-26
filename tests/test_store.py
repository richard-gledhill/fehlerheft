"""Tests for the SQLite store.

Covers: FR2, FR2.2, FR3, FR3.2, FR3.4, FR4, FR4.1, FR4.2, FR7, NFR1, NFR3, NFR5, NFR8
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from fehlerheft import store as store_module
from fehlerheft.store import (
    ConflictError,
    NewPattern,
    NotFoundError,
    Profile,
    ProposedMistake,
    ReviewResult,
    SessionUses,
    Store,
    StoreError,
    Turn,
    review_state,
)

# region Test helpers

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data" / "fehlerheft.db")


def _pattern(key: str = "perfekt-sein", category: str = "perfekt_auxiliary") -> NewPattern:
    return NewPattern(key, category, "Uses sein with movement verbs", "Ich bin gegangen.")


def _mistake(turn_id: int, key: str = "perfekt-sein", category: str = "perfekt_auxiliary") -> ProposedMistake:
    return ProposedMistake(turn_id, "habe gegangen", "bin gegangen", "Ich bin gegangen.", category, key, "sein", 0.9)


def _reviewing_session(store: Store, at: datetime = T0) -> tuple[int, int]:
    """Return the ids of a ``reviewing`` session and its one learner turn, all stamped ``at``."""
    session = store.start_session(level="A2", scenario_key=None, live_model="live", now=at)
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.", now=at)
    store.end_session(session.id, now=at)
    store.set_session_status(session.id, "reviewing", expected="ended", now=at)
    return session.id, turn.id


def _review(
    store: Store, at: datetime = T0, *, count: int = 0, correct_uses: tuple[str, ...] = (), threshold: int = 2
) -> tuple[int, list[int]]:
    """Run a whole review at ``at``: ``count`` proposed mistakes on one pattern plus the given correct uses.

    Returns the session id and the mistake ids. The mistakes' turn and the review share the time ``at``.
    """
    session_id, turn_id = _reviewing_session(store, at)
    result = ReviewResult(mistakes=[_mistake(turn_id)] * count, new_patterns=[_pattern()], correct_uses=correct_uses)
    mistakes = store.record_review(session_id, result, mastery_threshold=threshold, now=at)
    return session_id, [m.id for m in mistakes]


def _session_with_mistakes(store: Store, count: int = 1) -> tuple[int, list[int]]:
    """Return a reviewed session id and the ids of ``count`` proposed mistakes on one pattern."""
    return _review(store, count=count)


def _day(days: int) -> datetime:
    return T0 + timedelta(days=days)


def _pattern_state(store: Store) -> tuple[int, int, str | None, str | None]:
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    return pattern.times_wrong, pattern.times_right, pattern.last_seen_at, pattern.mastered_at


# endregion

# region Public API

# region Store


def test_store_open_new_file_migrates_and_creates_default_profile(tmp_path: Path) -> None:
    store = _store(tmp_path)
    profile = store.get_profile()
    assert (profile.level, profile.recasts_enabled, profile.keep_audio, profile.playback_speed) == (
        "A2",
        True,
        False,
        0.8,
    )


def test_store_reopen_is_idempotent_and_keeps_data(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.update_profile(level="B1")
    reopened = Store(store.path)
    assert reopened.get_profile().level == "B1"
    with sqlite3.connect(store.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == len(store_module._MIGRATIONS)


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
    session_id, _ = _reviewing_session(store)
    with pytest.raises(StoreError, match="unknown pattern"):
        store.record_review(session_id, ReviewResult(correct_uses=["no-such-pattern"]))


def test_store_failing_migration_leaves_no_partial_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    broken = (("CREATE TABLE half_done (x INTEGER)", "INSERT INTO missing_table VALUES (1)"),)
    monkeypatch.setattr(store_module, "_MIGRATIONS", (*store_module._MIGRATIONS, *broken))
    with pytest.raises(StoreError, match="Database error"):
        Store(store.path)
    with sqlite3.connect(store.path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "half_done" not in tables
        assert (
            conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == len(store_module._MIGRATIONS) - 1
        )


def test_store_constraint_violation_raises_store_error(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    bad_role: Any = "robot"
    with pytest.raises(StoreError, match="Database error"):
        store.add_turn(session.id, role=bad_role, text="x")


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
    assert store.get_session(first.id).review_ended_at == T0.isoformat()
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

# region delete_session


def _accepted_session(
    store: Store, day: int, *, wrong: tuple[str, ...] = (), right: tuple[str, ...] = (), new: tuple[str, ...] = ()
) -> int:
    """A reviewed session on ``day`` with an accepted mistake per ``wrong`` key and the ``right`` correct uses."""
    session_id, turn_id = _reviewing_session(store, _day(day))
    result = ReviewResult(
        mistakes=[_mistake(turn_id, key) for key in wrong],
        new_patterns=[_pattern(key) for key in (*wrong, *right, *new)],
        correct_uses=right,
    )
    for mistake in store.record_review(session_id, result, mastery_threshold=2, now=_day(day)):
        store.set_mistake_status(mistake.id, "accepted", mastery_threshold=2)
    return session_id


def _row_counts(store: Store, session_id: int) -> list[int]:
    queries = (
        "SELECT COUNT(*) FROM session WHERE id = ?",
        "SELECT COUNT(*) FROM turn WHERE session_id = ?",
        "SELECT COUNT(*) FROM session_focus WHERE session_id = ?",
        "SELECT COUNT(*) FROM pattern_use WHERE session_id = ?",
        "SELECT COUNT(*) FROM mistake m JOIN turn t ON t.id = m.turn_id WHERE t.session_id = ?",
    )
    with sqlite3.connect(store.path) as conn:
        return [conn.execute(query, (session_id,)).fetchone()[0] for query in queries]


def test_delete_session_removes_its_rows_only(tmp_path: Path) -> None:
    store = _store(tmp_path)
    kept = _accepted_session(store, 0, wrong=("shared",))
    gone = _accepted_session(store, 1, wrong=("shared",), right=("other",))
    for session_id in (kept, gone):
        store.set_session_focus(session_id, ["shared"])
    before = _row_counts(store, kept), store.list_turns(kept), store.list_mistakes(kept)

    deleted = store.delete_session(gone, stamp=store.get_session(gone).started_at, keep_counts=False)

    assert deleted.id == gone
    assert _row_counts(store, gone) == [0, 0, 0, 0, 0]
    assert (_row_counts(store, kept), store.list_turns(kept), store.list_mistakes(kept)) == before


@pytest.mark.parametrize("status", ["ended", "review_failed"])
def test_delete_session_not_reviewed_succeeds(tmp_path: Path, status: str) -> None:
    store = _store(tmp_path)
    session_id, _ = _reviewing_session(store)
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE session SET status = ?", (status,))

    store.delete_session(session_id, keep_counts=False)

    assert store.list_sessions() == []


@pytest.mark.parametrize(
    ("history", "deleted", "expected"),
    [
        # history: a wrong or right use per day. expected: the counts, then the days of the last mistake and mastery
        ("wwrr", 0, (1, 2, 1, 3)),
        ("wwrr", 1, (1, 2, 0, 3)),
        ("wwrr", 3, (2, 1, 1, None)),
        ("wrwr", 2, (1, 2, 0, 3)),
    ],
    ids=["first mistake", "last mistake", "mastery lost", "mastery gained"],
)
def test_delete_session_recounts_patterns(
    tmp_path: Path, history: str, deleted: int, expected: tuple[int, int, int, int | None]
) -> None:
    store = _store(tmp_path)
    key = ("perfekt-sein",)
    sessions = [
        _accepted_session(store, day, wrong=key if use == "w" else (), right=key if use == "r" else ())
        for day, use in enumerate(history)
    ]

    store.delete_session(sessions[deleted], mastery_threshold=2, keep_counts=False)

    wrong, right, last_wrong, mastered = expected
    assert _pattern_state(store) == (
        wrong,
        right,
        _day(last_wrong).isoformat(),
        None if mastered is None else _day(mastered).isoformat(),
    )


def test_delete_session_removes_only_orphaned_patterns(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _accepted_session(store, 0, wrong=("shared",), new=("idle",))  # idle: no use anywhere, not touched below
    gone = _accepted_session(store, 1, wrong=("shared", "mine"), right=("my-right",))
    session_id, turn_id = _reviewing_session(store, _day(2))  # a mistake nobody decided also touches its pattern
    store.record_review(
        session_id, ReviewResult(mistakes=[_mistake(turn_id, "undecided")], new_patterns=[_pattern("undecided")])
    )

    store.delete_session(gone, keep_counts=False)
    store.delete_session(session_id, keep_counts=False)

    assert [p.pattern_key for p in store.list_patterns()] == ["idle", "shared"]


def test_delete_session_keeps_pattern_used_correctly_elsewhere(tmp_path: Path) -> None:
    store = _store(tmp_path)
    gone = _accepted_session(store, 0, wrong=("used",))
    _accepted_session(store, 1, right=("used",))

    store.delete_session(gone, keep_counts=False)

    (pattern,) = store.list_patterns()
    assert (pattern.pattern_key, pattern.times_wrong, pattern.times_right) == ("used", 0, 1)


def test_delete_session_keep_counts_leaves_patterns_unchanged(tmp_path: Path) -> None:
    store = _store(tmp_path)
    sessions = [
        _accepted_session(store, 0, wrong=("perfekt-sein",)),
        _accepted_session(store, 1, right=("perfekt-sein",)),
        _accepted_session(store, 2, right=("perfekt-sein",)),
    ]
    before = store.list_patterns()
    categories = store.category_counts()
    assert store.session_uses(sessions[0]) == SessionUses(mistakes=1, correct=0)
    assert store.session_uses(sessions[1]) == SessionUses(mistakes=0, correct=1)

    for session_id in sessions:
        # Another threshold than the reviews used: mastery is kept too, not worked out again.
        store.delete_session(session_id, keep_counts=True, mastery_threshold=3)

    assert store.list_sessions() == []
    assert before[0].mastered_at is not None
    assert store.list_patterns() == before
    assert store.patterns_with_kept_mistakes() == {"perfekt-sein"}
    assert store.category_counts() == categories
    assert [(u.session_id, u.mistake_id, u.correct) for u in store.pattern_history("perfekt-sein")] == [
        (None, None, False),
        (None, None, True),
        (None, None, True),
    ]


def test_delete_session_kept_counts_survive_later_changes(tmp_path: Path) -> None:
    store = _store(tmp_path)
    kept = _accepted_session(store, 0, wrong=("perfekt-sein",))
    store.delete_session(kept, keep_counts=True)

    # The next session gets the deleted one's id, and its counts are its own.
    again = _accepted_session(store, 1, wrong=("perfekt-sein",))
    assert again == kept
    assert store.session_uses(again) == SessionUses(mistakes=1, correct=0)
    assert store.patterns_seen_before(again) == {"perfekt-sein"}
    store.delete_session(again, keep_counts=False)

    (pattern,) = store.list_patterns()
    assert (pattern.times_wrong, pattern.last_seen_at) == (1, _day(0).isoformat())


def test_patterns_seen_before_ignores_kept_correct_and_later_uses(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _accepted_session(store, 1, wrong=("own",))
    for day, uses in ((0, {"right": ("right-before",)}), (2, {"wrong": ("wrong-after",)})):
        store.delete_session(_accepted_session(store, day, **uses), keep_counts=True)

    assert store.patterns_seen_before(session_id) == set()


def test_delete_session_keep_counts_still_removes_unused_pattern(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, turn_id = _reviewing_session(store)
    store.record_review(session_id, ReviewResult(mistakes=[_mistake(turn_id, "new")], new_patterns=[_pattern("new")]))

    store.delete_session(session_id, keep_counts=True)  # its one mistake was never accepted

    assert store.list_patterns() == []


@pytest.mark.parametrize("version", [1, 4])
def test_migrate_pattern_uses_kept_when_table_is_made_again(tmp_path: Path, version: int) -> None:
    path = tmp_path / "data" / "old.db"
    _database_at_version(path, version, 1.0)
    rows = [(3, 1, "p", 0, 1, "2026-12-01"), (7, 1, "p", 1, None, "2026-12-02")]
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO session (id, level, live_model, status, started_at) VALUES (1, 'A2', 'm', 'reviewed', 'x')"
        )
        conn.execute(
            "INSERT INTO turn (id, session_id, idx, role, text_final, input_mode, created_at) "
            "VALUES (1, 1, 0, 'learner', 'Hallo', 'typed', 'x')"
        )
        conn.execute("INSERT INTO pattern VALUES ('p', 'case', 'Rule', 'Satz.', 1, 1, '2026-12-01', NULL)")
        conn.execute("INSERT INTO mistake VALUES (1, 1, 'x', 'y', 'y.', 'case', 'p', 'Why.', 0.9, 'accepted', 'x')")
        conn.executemany(
            "INSERT INTO pattern_use (id, session_id, pattern_key, correct, mistake_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )

    history = Store(path).pattern_history("p")

    assert [(u.id, u.session_id, u.pattern_key, int(u.correct), u.mistake_id, u.created_at) for u in history] == rows


@pytest.mark.parametrize(
    ("status", "stamp", "reason"),
    [("active", None, "still active"), ("reviewing", None, "review is running"), ("ended", "other", "have changed")],
)
def test_delete_session_refused_removes_nothing(tmp_path: Path, status: str, stamp: str | None, reason: str) -> None:
    store = _store(tmp_path)
    session_id, _ = _reviewing_session(store)
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE session SET status = ?", (status,))
    before = _row_counts(store, session_id)

    with pytest.raises(ConflictError, match=reason):
        store.delete_session(session_id, stamp=stamp, keep_counts=False)
    with pytest.raises(ConflictError, match=reason):
        store.deletable_session(session_id, stamp=stamp)

    assert _row_counts(store, session_id) == before


def test_delete_session_during_another_review_removes_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id = _accepted_session(store, 0, wrong=("mine",))
    reviewing, _ = _reviewing_session(store, _day(1))
    before = _row_counts(store, session_id), store.list_patterns()

    with pytest.raises(ConflictError, match="review is running"):
        store.delete_session(session_id, keep_counts=False)

    assert (_row_counts(store, session_id), store.list_patterns()) == before
    store.set_session_status(reviewing, "review_failed", expected="reviewing")
    store.delete_session(session_id, keep_counts=False)


def test_delete_session_unknown_session(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        _store(tmp_path).delete_session(9, keep_counts=False)


# endregion

# region Turns


def test_add_turn_partner_markers_only_in_spoken_text(tmp_path: Path) -> None:
    store = Store(tmp_path / "markers.db")
    session_id = store.start_session(level="A2", scenario_key=None, live_model="m").id
    marked = "Das heißt [en]the bill[/en]."

    partner = store.add_turn(session_id, role="partner", text=marked)
    learner = store.add_turn(session_id, role="learner", text=marked)

    assert (partner.text_final, partner.spoken_text) == ("Das heißt the bill.", marked)
    assert (learner.text_final, learner.spoken_text) == (marked, None)  # what the learner typed is never changed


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


def test_set_turn_audio_records_name_and_tts_ms(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = store.add_turn(session.id, role="partner", text="Hallo")

    recorded = store.set_turn_audio(turn.id, f"reply-{turn.id}.wav", 350)

    updated = store.get_turn(turn.id)
    assert recorded is True
    assert (updated.audio_path, updated.tts_ms) == (f"reply-{turn.id}.wav", 350)
    with pytest.raises(NotFoundError):
        store.set_turn_audio(404, "reply-404.wav", 1)


def test_migrate_v1_database_adds_reply_ms(tmp_path: Path) -> None:
    path = tmp_path / "data" / "old.db"
    path.parent.mkdir()
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        for statement in store_module._MIGRATIONS[0]:
            conn.execute(statement)
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        conn.execute(
            "INSERT INTO session (level, live_model, status, started_at) VALUES ('A2', 'm', 'active', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO turn (session_id, idx, role, text_final, input_mode, created_at) "
            "VALUES (1, 0, 'partner', 'Hallo', 'typed', '2026-01-01')"
        )

    store = Store(path)

    assert [t.text_final for t in store.list_turns(1)] == ["Hallo"]
    assert store.list_turns(1)[0].reply_ms is None
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == len(store_module._MIGRATIONS)


def _database_at_version(path: Path, version: int, speed: float) -> None:
    path.parent.mkdir(exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        for number, statements in enumerate(store_module._MIGRATIONS[:version], start=1):
            for statement in statements:
                conn.execute(statement)
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (number,))
        conn.execute("UPDATE learner_profile SET playback_speed = ?", (speed,))


def test_migrate_old_default_speed_moves_to_new_default(tmp_path: Path) -> None:
    path = tmp_path / "data" / "old.db"
    _database_at_version(path, 2, 1.0)

    assert Store(path).get_profile().playback_speed == 0.8


def test_migrate_chosen_speed_kept(tmp_path: Path) -> None:
    path = tmp_path / "data" / "old.db"
    _database_at_version(path, 2, 1.2)

    assert Store(path).get_profile().playback_speed == 1.2


def test_migrate_catch_all_pattern_split_by_correct_wording(tmp_path: Path) -> None:
    path = tmp_path / "data" / "old.db"
    _database_at_version(path, 4, 1.0)
    mistakes = [  # id, corrected span, pattern, status
        (1, "Vollkornbrot", "other", "accepted"),
        (2, "Hemd", "other", "accepted"),
        (3, "Vollkornbrot", "other", "accepted"),
        (4, "mit Karte", "other", "rejected"),
        (5, "Klavier", "vocabulary-music", "accepted"),
    ]
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO session (id, level, live_model, status, started_at) VALUES (1, 'A2', 'm', 'reviewed', 'x')"
        )
        conn.execute(
            "INSERT INTO turn (id, session_id, idx, role, text_final, input_mode, created_at) "
            "VALUES (1, 1, 0, 'learner', 'Hallo', 'typed', 'x')"
        )
        for key, wrong, right in (("other", 3, 1), ("vocabulary-music", 1, 1), ("word-order", 0, 0)):
            conn.execute(
                "INSERT INTO pattern VALUES (?, 'vocabulary', 'Rule', 'Satz.', ?, ?, '2026-12-05', NULL)",
                (key, wrong, right),
            )
            conn.execute("INSERT INTO session_focus VALUES (1, ?)", (key,))
        for mistake_id, span, key, status in mistakes:
            conn.execute(
                "INSERT INTO mistake VALUES (?, 1, 'x', ?, ?, 'vocabulary', ?, 'Why.', 0.9, ?, 'x')",
                (mistake_id, span, f"Satz mit {span}.", key, status),
            )
            if status == "accepted":
                conn.execute(
                    "INSERT INTO pattern_use (session_id, pattern_key, correct, mistake_id, created_at) "
                    "VALUES (1, ?, 0, ?, ?)",
                    (key, mistake_id, f"2026-12-0{mistake_id}"),
                )
        for key in ("other", "vocabulary-music"):
            conn.execute(
                "INSERT INTO pattern_use (session_id, pattern_key, correct, created_at) VALUES (1, ?, 1, 'x')", (key,)
            )

    store = Store(path)

    brot = "vocabulary-vollkornbrot"
    assert {m.id: (m.pattern_key, m.status) for m in store.list_mistakes(1)} == {
        1: (brot, "accepted"),
        2: ("vocabulary-hemd", "accepted"),
        3: (brot, "accepted"),
        4: ("vocabulary-mit-karte", "rejected"),
        5: ("vocabulary-music", "accepted"),
    }
    assert {p.pattern_key: (p.times_wrong, p.times_right, p.last_seen_at) for p in store.list_patterns()} == {
        brot: (2, 0, "2026-12-03"),
        "vocabulary-hemd": (1, 0, "2026-12-02"),
        "vocabulary-mit-karte": (0, 0, None),
        "vocabulary-music": (1, 1, "2026-12-05"),
    }
    pattern = store.get_pattern(brot)
    assert pattern is not None
    assert (pattern.description_en, pattern.example_correct) == (
        "Correct wording: \u201cVollkornbrot\u201d",
        "Satz mit Vollkornbrot.",
    )
    assert store.session_focus(1) == ["vocabulary-music"]

    store.set_mistake_status(3, "rejected")  # the moved use still belongs to its mistake
    changed = store.get_pattern(brot)
    assert changed is not None
    assert (changed.times_wrong, changed.last_seen_at) == (1, "2026-12-01")


@pytest.mark.parametrize(
    ("made_on", "mastered_at"),
    [("2026-12-09", None), ("2026-12-02", "2026-12-06")],
)
def test_migrate_catch_all_mistake_joins_existing_pattern(
    tmp_path: Path, made_on: str, mastered_at: str | None
) -> None:
    path = tmp_path / "data" / "old.db"
    _database_at_version(path, 4, 1.0)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO session (id, level, live_model, status, started_at) VALUES (1, 'A2', 'm', 'reviewed', 'x')"
        )
        conn.execute(
            "INSERT INTO turn (id, session_id, idx, role, text_final, input_mode, created_at) "
            "VALUES (1, 1, 0, 'learner', 'Hallo', 'typed', 'x')"
        )
        for key, seen, mastered in (("other", made_on, None), ("vocabulary-hemd", "2026-12-01", "2026-12-06")):
            conn.execute(
                "INSERT INTO pattern VALUES (?, 'vocabulary', 'Rule', 'Satz.', 1, 0, ?, ?)", (key, seen, mastered)
            )
        for number, (key, day) in enumerate((("vocabulary-hemd", "2026-12-01"), ("other", made_on)), start=1):
            conn.execute(
                "INSERT INTO mistake VALUES (?, 1, 'x', 'Hemd', 'Satz.', 'vocabulary', ?, 'Why.', 0.9, 'accepted', 'x')",
                (number, key),
            )
            conn.execute(
                "INSERT INTO pattern_use (session_id, pattern_key, correct, mistake_id, created_at) "
                "VALUES (1, ?, 0, ?, ?)",
                (key, number, day),
            )
        for day in ("2026-12-04", "2026-12-05", "2026-12-06"):
            conn.execute(
                "INSERT INTO pattern_use (session_id, pattern_key, correct, created_at) "
                "VALUES (1, 'vocabulary-hemd', 1, ?)",
                (day,),
            )

    (pattern,) = Store(path).list_patterns()

    # Correct uses are not counted as mistakes, and only a mistake made after mastery undoes it.
    assert (pattern.pattern_key, pattern.description_en) == ("vocabulary-hemd", "Rule")
    assert (pattern.times_wrong, pattern.last_seen_at, pattern.mastered_at) == (2, made_on, mastered_at)


@pytest.mark.parametrize(
    ("category", "span", "key"),
    [
        ("vocabulary", "mit Karte", "vocabulary-mit-karte"),
        ("perfekt_auxiliary", "müßte", "perfekt-auxiliary-muesste"),
        ("spelling", ",", "spelling-punctuation"),
    ],
)
def test_wording_pattern_key_names_category_and_wording(category: str, span: str, key: str) -> None:
    assert store_module.wording_pattern_key(category, span) == key


def test_set_voice_stores_name_and_null(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.get_profile().voice is None

    store.set_voice("de_DE-kerstin-medium")
    assert store.get_profile().voice == "de_DE-kerstin-medium"
    store.update_profile(level="B1")  # other fields leave the voice alone
    assert store.get_profile().voice == "de_DE-kerstin-medium"

    store.set_voice(None)
    with sqlite3.connect(store.path) as conn:
        assert conn.execute("SELECT voice FROM learner_profile").fetchone()[0] is None


def test_migrate_previous_database_adds_voice_and_keeps_data(tmp_path: Path) -> None:
    path = tmp_path / "data" / "old.db"
    _database_at_version(path, 3, 1.2)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE learner_profile SET level = 'B1', recasts_enabled = 0, keep_audio = 1")
        conn.execute(
            "INSERT INTO session (level, live_model, status, started_at) VALUES ('B1', 'm', 'ended', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO turn (session_id, idx, role, text_final, input_mode, created_at, reply_ms) "
            "VALUES (1, 0, 'partner', 'Hallo', 'typed', '2026-01-01', 900)"
        )

    store = Store(path)

    assert store.get_profile() == Profile("B1", False, True, 1.2, None)
    assert [(t.text_final, t.reply_ms) for t in store.list_turns(1)] == [("Hallo", 900)]
    store.set_voice("v")
    assert Store(path).get_profile().voice == "v"  # a second start does not migrate again


def _voice_exchange(store: Store) -> tuple[int, int]:
    """Return the ids of a spoken learner turn and the partner reply to it."""
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.add_turn(session.id, role="partner", text="Hallo")
    learner = store.add_turn(session.id, role="learner", text="Ich bin Anna", input_mode="voice")
    reply = store.add_turn(session.id, role="partner", text="Schön")
    return learner.id, reply.id


def test_set_reply_ms_records_reply_to_voice_turn(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _learner, reply = _voice_exchange(store)

    store.set_reply_ms(reply, 1800)

    assert store.get_turn(reply).reply_ms == 1800


def test_set_reply_ms_second_value_refused_first_kept(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _learner, reply = _voice_exchange(store)
    store.set_reply_ms(reply, 1800)

    with pytest.raises(ConflictError, match="already"):
        store.set_reply_ms(reply, 900)

    assert store.get_turn(reply).reply_ms == 1800


def test_set_reply_ms_learner_turn_and_opening_refused(tmp_path: Path) -> None:
    store = _store(tmp_path)
    learner, reply = _voice_exchange(store)

    with pytest.raises(ConflictError):
        store.set_reply_ms(learner, 1000)
    with pytest.raises(ConflictError):
        store.set_reply_ms(reply - 2, 1000)  # the opening line answers no turn


def test_set_reply_ms_reply_to_typed_turn_refused(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.add_turn(session.id, role="partner", text="Hallo")
    store.add_turn(session.id, role="learner", text="Hallo", input_mode="typed")
    reply = store.add_turn(session.id, role="partner", text="Schön")

    with pytest.raises(ConflictError):
        store.set_reply_ms(reply.id, 1000)


def test_set_reply_ms_unknown_turn_not_found(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        _store(tmp_path).set_reply_ms(404, 1000)


def test_set_turn_audio_session_reviewing_refuses(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = store.add_turn(session.id, role="partner", text="Hallo")
    store.set_session_status(session.id, "ended", expected="active")
    store.set_session_status(session.id, "reviewing", expected="ended")

    recorded = store.set_turn_audio(turn.id, f"reply-{turn.id}.wav", 350)

    assert recorded is False
    assert store.get_turn(turn.id).audio_path is None


def test_clear_audio_paths_clears_partner_and_optionally_learner(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    other = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.add_turn(session.id, role="partner", text="Hallo", audio_path="reply-1.wav")
    store.add_turn(session.id, role="learner", text="Hi", input_mode="voice", audio_path="rec-0123456789abcdef.webm")
    store.add_turn(other.id, role="partner", text="Hallo", audio_path="reply-3.wav")
    assert store.clear_audio_paths(session.id, keep_learner=True) == 1
    assert [t.audio_path for t in store.list_turns(session.id)] == [None, "rec-0123456789abcdef.webm"]
    assert store.clear_audio_paths(session.id, keep_learner=False) == 1
    assert [t.audio_path for t in store.list_turns(session.id)] == [None, None]
    assert store.list_turns(other.id)[0].audio_path == "reply-3.wav"


def test_add_turn_expected_last_role_mismatch_conflicts(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.add_turn(session.id, role="partner", text="Hallo", expected_last_role="none")
    with pytest.raises(ConflictError, match="moved on"):
        store.add_turn(session.id, role="partner", text="Nochmal", expected_last_role="none")
    store.add_turn(session.id, role="learner", text="Hi")
    store.add_turn(session.id, role="partner", text="Wie geht's?", expected_last_role="learner")
    with pytest.raises(ConflictError, match="moved on"):
        store.add_turn(session.id, role="partner", text="Doppelt", expected_last_role="learner")
    assert len(store.list_turns(session.id)) == 3


@pytest.mark.parametrize("status", ["ended", "reviewing", "reviewed", "review_failed"])
def test_add_turn_inactive_session_conflicts(tmp_path: Path, status: str) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE session SET status = ?", (status,))
    with pytest.raises(ConflictError, match=status):
        store.add_turn(session.id, role="learner", text="x")
    assert store.list_turns(session.id) == []


def test_delete_last_exchange_removes_from_last_learner_turn(tmp_path: Path) -> None:
    store = _store(tmp_path)
    other = store.start_session(level="A2", scenario_key=None, live_model="m")
    theirs = ["o0", "o1", "o2", "o3", "o4", "o5"]  # their idx overlap the removed ones
    for index, text in enumerate(theirs):
        store.add_turn(other.id, role="partner" if index % 2 == 0 else "learner", text=text)
    store.end_session(other.id)
    untouched = store.list_turns(other.id)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    for index, (role, text) in enumerate([
        ("partner", "p0"),
        ("learner", "l1"),
        ("partner", "p1"),
        ("learner", "l2"),
        ("partner", "p2"),
    ]):
        store.add_turn(session.id, role=role, text=text, now=_day(index))  # type: ignore[arg-type]

    removed = store.delete_last_exchange(session.id)

    assert [t.text_final for t in removed] == ["l2", "p2"]
    assert [t.text_final for t in store.list_turns(session.id)] == ["p0", "l1", "p1"]
    assert store.list_turns(other.id) == untouched
    assert [t.text_final for t in untouched] == theirs
    again = store.add_turn(session.id, role="learner", text="l2 again", now=_day(9))
    assert (again.id, again.idx) == (removed[0].id, 3)
    assert again.stamp != removed[0].stamp


@pytest.mark.parametrize("problem", ["no learner turn", "ended", "other stamp"])
def test_delete_last_exchange_refused_removes_nothing(tmp_path: Path, problem: str) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.add_turn(session.id, role="partner", text="p0")
    if problem != "no learner turn":
        store.add_turn(session.id, role="learner", text="l1")
    if problem == "ended":
        store.end_session(session.id)
    turns = store.list_turns(session.id)

    with pytest.raises(ConflictError):
        store.delete_last_exchange(session.id, stamp="1" if problem == "other stamp" else None)

    assert store.list_turns(session.id) == turns


def test_delete_last_exchange_unknown_session(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        _store(tmp_path).delete_last_exchange(9)


def test_edit_turn_text_other_stamp_changes_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    old = store.add_turn(session.id, role="learner", text="alt", now=_day(0))
    store.delete_last_exchange(session.id)
    new = store.add_turn(session.id, role="learner", text="neu", now=_day(1))
    assert new.id == old.id

    with pytest.raises(ConflictError, match="Redo"):
        store.edit_turn_text(new.id, "falsch", stamp=old.stamp)

    assert store.get_turn(new.id) == new
    assert store.edit_turn_text(new.id, "besser", stamp=new.stamp).text_final == "besser"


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
    [("active", True), ("ended", True), ("review_failed", True), ("reviewing", False), ("reviewed", False)],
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


# region record_review


def test_record_review_stores_proposed_mistakes_without_counts(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, ids = _session_with_mistakes(store)
    mistakes = store.list_mistakes(session_id)
    assert [m.id for m in mistakes] == ids
    assert mistakes[0].status == "proposed"
    assert _pattern_state(store) == (0, 0, None, None)
    assert store.list_patterns(accepted_only=True) == []
    assert store.category_counts() == {}
    assert store.list_mistakes(session_id, status="accepted") == []
    assert store.get_mistake(ids[0]) == mistakes[0]


def test_record_review_marks_session_reviewed_in_same_call(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, _ = _review(store, _day(1))
    session = store.get_session(session_id)
    assert (session.status, session.review_ended_at, session.review_error) == ("reviewed", _day(1).isoformat(), None)


def test_record_review_stores_review_model_and_keeps_existing_pattern(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _review(store)
    session_id, _ = _reviewing_session(store, _day(1))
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
    session_id, turn_id = _reviewing_session(store)
    with pytest.raises(StoreError, match="unknown"):
        store.record_review(session_id, ReviewResult(mistakes=[_mistake(turn_id, key="missing")]))
    assert store.list_mistakes(session_id) == []
    assert store.get_session(session_id).status == "reviewing"


@pytest.mark.parametrize("status", ["active", "ended", "reviewed", "review_failed"])
def test_record_review_session_not_reviewing_raises(tmp_path: Path, status: str) -> None:
    store = _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE session SET status = ?", (status,))
    with pytest.raises(ConflictError, match=status):
        store.record_review(session.id, ReviewResult())


def test_record_review_turn_of_another_session_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _, other_turn = _reviewing_session(store)
    session_id, _ = _reviewing_session(store)
    with pytest.raises(StoreError, match="does not belong"):
        store.record_review(session_id, ReviewResult(mistakes=[_mistake(other_turn)], new_patterns=[_pattern()]))
    assert store.get_session(session_id).status == "reviewing"


def test_record_review_failed_attempt_then_retry_leaves_no_duplicates(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, turn_id = _reviewing_session(store)
    bad = ReviewResult(mistakes=[_mistake(turn_id)], new_patterns=[_pattern()], correct_uses=["no-such-pattern"])
    with pytest.raises(StoreError, match="unknown"):
        store.record_review(session_id, bad)
    assert store.list_mistakes(session_id) == []  # the failed attempt rolled back completely
    good = ReviewResult(mistakes=[_mistake(turn_id)], new_patterns=[_pattern()], correct_uses=["perfekt-sein"])
    store.record_review(session_id, good, now=T0)
    assert len(store.list_mistakes(session_id)) == 1
    assert [u.correct for u in store.pattern_history("perfekt-sein")] == [True]


def test_record_review_rerun_replaces_proposed_mistakes_and_correct_uses_only(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, (decided, _) = _review(store, count=2, correct_uses=("perfekt-sein",))
    store.set_mistake_status(decided, "accepted")
    turn_id = store.get_mistake(decided).turn_id
    store.set_session_status(session_id, "reviewing", expected="reviewed", now=_day(1))
    store.record_review(session_id, ReviewResult(mistakes=[_mistake(turn_id)]), now=_day(1))
    remaining = store.list_mistakes(session_id)
    assert sorted(m.status for m in remaining) == ["accepted", "proposed"]  # not three: the old proposed one went
    assert store.get_mistake(decided).status == "accepted"
    assert _pattern_state(store)[:2] == (1, 0)  # the earlier correct use is gone; the accepted mistake stays


# endregion

# region set_mistake_status


def test_set_mistake_status_accept_reject_accept_keeps_counts_consistent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, (mistake_id,) = _session_with_mistakes(store)

    def state() -> tuple[int, int, int]:
        uses = [u for u in store.pattern_history("perfekt-sein") if not u.correct]
        return _pattern_state(store)[0], len(uses), store.category_counts().get("perfekt_auxiliary", 0)

    accepted = store.set_mistake_status(mistake_id, "accepted")
    assert accepted.status == "accepted"
    assert state() == (1, 1, 1)
    pattern = store.get_pattern("perfekt-sein")
    assert pattern is not None
    assert pattern.last_seen_at == T0.isoformat()  # when the mistake was made, not when it was decided
    assert store.list_patterns(accepted_only=True) == [pattern]
    assert store.pattern_history("perfekt-sein")[0].mistake_id == mistake_id

    store.set_mistake_status(mistake_id, "accepted")  # repeating changes nothing
    assert state() == (1, 1, 1)
    store.set_mistake_status(mistake_id, "rejected")
    assert state() == (0, 0, 0)
    store.set_mistake_status(mistake_id, "accepted")
    assert state() == (1, 1, 1)
    assert store.list_mistakes(session_id, status="accepted")[0].id == mistake_id


def test_set_mistake_status_reject_leaves_correct_uses_untouched(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _, (mistake_id,) = _review(store, count=1)
    _review(store, _day(1), correct_uses=("perfekt-sein",))
    store.set_mistake_status(mistake_id, "accepted")
    store.set_mistake_status(mistake_id, "rejected")
    assert [u.correct for u in store.pattern_history("perfekt-sein")] == [True]
    assert _pattern_state(store)[:2] == (0, 1)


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


def test_set_mistake_status_session_not_reviewed_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, (mistake_id,) = _session_with_mistakes(store)
    store.set_session_status(session_id, "reviewing", expected="reviewed")
    with pytest.raises(ConflictError, match="reviewing"):
        store.set_mistake_status(mistake_id, "accepted")
    assert store.get_mistake(mistake_id).status == "proposed"


# endregion

# region mastery


def test_mastery_reached_at_threshold_and_cleared_by_later_accepted_mistake(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _, ids = _review(store, count=2)
    store.set_mistake_status(ids[0], "accepted", mastery_threshold=2)

    _review(store, _day(1), correct_uses=("perfekt-sein",))
    assert _pattern_state(store) == (1, 1, T0.isoformat(), None)
    _review(store, _day(2), correct_uses=("perfekt-sein",))
    assert _pattern_state(store) == (1, 2, T0.isoformat(), _day(2).isoformat())

    # Accepting the other, older mistake later does not disturb the mastery: it happened before the correct uses.
    store.set_mistake_status(ids[1], "accepted", mastery_threshold=2)
    assert _pattern_state(store) == (2, 2, T0.isoformat(), _day(2).isoformat())

    # A mistake made after the correct uses clears it; rejecting it restores the earlier mastery.
    _, (late,) = _review(store, _day(3), count=1)
    store.set_mistake_status(late, "accepted", mastery_threshold=2)
    assert _pattern_state(store) == (3, 2, _day(3).isoformat(), None)
    store.set_mistake_status(late, "rejected", mastery_threshold=2)
    assert _pattern_state(store) == (2, 2, T0.isoformat(), _day(2).isoformat())


def test_set_mistake_status_reject_then_accept_old_mistake_keeps_mastery_and_last_seen(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _, (mistake_id,) = _review(store, count=1)
    store.set_mistake_status(mistake_id, "accepted", mastery_threshold=2)
    _review(store, _day(1), correct_uses=("perfekt-sein",))
    _review(store, _day(2), correct_uses=("perfekt-sein",))
    mastered = (1, 2, T0.isoformat(), _day(2).isoformat())
    assert _pattern_state(store) == mastered

    store.set_mistake_status(mistake_id, "rejected", mastery_threshold=2)
    assert _pattern_state(store) == (0, 2, None, None)
    store.set_mistake_status(mistake_id, "accepted", mastery_threshold=2)
    assert _pattern_state(store) == mastered  # same mastered_at and last_seen_at as before the undo


def test_mastery_timestamp_is_the_use_that_completed_the_run(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _, (mistake_id,) = _review(store, count=1)
    store.set_mistake_status(mistake_id, "accepted", mastery_threshold=1)
    _review(store, _day(1), correct_uses=("perfekt-sein",), threshold=1)
    _review(store, _day(2), correct_uses=("perfekt-sein",), threshold=1)
    assert _pattern_state(store)[3] == _day(1).isoformat()


# endregion


# endregion

# region Screen reads


def _reviewed(
    store: Store, days: int, *keys: str, accept: bool = True, edited: str | None = None
) -> tuple[int, list[int]]:
    """A session reviewed on day ``days`` with one mistake per key in its one turn, accepted unless ``accept`` is off."""
    at = _day(days)
    session = store.start_session(level="A2", scenario_key=None, live_model="live", now=at)
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.", now=at)
    store.end_session(session.id, now=at)
    if edited is not None:
        store.edit_turn_text(turn.id, edited)
    store.set_session_status(session.id, "reviewing", expected="ended", now=at)
    result = ReviewResult(
        mistakes=[_mistake(turn.id, key) for key in keys], new_patterns=[_pattern(key) for key in keys]
    )
    ids = [m.id for m in store.record_review(session.id, result, now=at)]
    if accept:
        for mistake_id in ids:
            store.set_mistake_status(mistake_id, "accepted")
    return session.id, ids


@pytest.mark.parametrize(
    ("status", "proposed", "expected"),
    [
        ("active", 0, "active"),
        ("ended", 0, "to_review"),
        ("reviewing", 0, "reviewing"),
        ("review_failed", 0, "to_review"),
        ("reviewed", 0, "reviewed"),
        ("reviewed", 1, "to_review"),
    ],
)
def test_review_state_by_status_and_proposed(status: Any, proposed: int, expected: str) -> None:
    assert review_state(status, proposed) == expected


def test_session_counts_covers_every_session(tmp_path: Path) -> None:
    store = _store(tmp_path)
    reviewed, (first, second, _) = _reviewed(store, 0, "a", "b", "c", accept=False)
    store.set_mistake_status(first, "accepted")
    store.set_mistake_status(second, "rejected")
    empty = store.start_session(level="A2", scenario_key=None, live_model="live").id  # no turns at all

    counts = store.session_counts()

    assert set(counts) == {reviewed, empty}
    assert (counts[reviewed].status, counts[reviewed].accepted, counts[reviewed].proposed) == ("reviewed", 1, 1)
    assert counts[reviewed].review_state == "to_review"
    assert (counts[empty].accepted, counts[empty].proposed, counts[empty].review_state) == (0, 0, "active")


def test_session_counts_without_sessions_is_empty(tmp_path: Path) -> None:
    assert _store(tmp_path).session_counts() == {}


def test_latest_accepted_mistakes_picks_newest_turn_per_key(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _, (newest,) = _reviewed(store, 2, "a")
    _reviewed(store, 1, "a")  # stored later, said earlier
    _, (only_b,) = _reviewed(store, 0, "b")
    _reviewed(store, 3, "a", accept=False)
    _, (rejected,) = _reviewed(store, 4, "c", accept=False)
    store.set_mistake_status(rejected, "rejected")

    latest = store.latest_accepted_mistakes(["a", "b", "c", "unknown"])

    assert {key: m.id for key, m in latest.items()} == {"a": newest, "b": only_b}


def test_latest_accepted_mistakes_only_asked_keys(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _reviewed(store, 0, "a", "b")

    assert set(store.latest_accepted_mistakes(iter(["b"]))) == {"b"}
    assert store.latest_accepted_mistakes([]) == {}


def test_recent_pattern_counts_keeps_last_five_reviewed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _reviewed(store, 0, "old")  # sixth newest, so it drops out
    first, _ = _reviewed(store, 1, "a", "a", "b")
    second, (rejected,) = _reviewed(store, 2, "a", accept=False)
    store.set_mistake_status(rejected, "rejected")  # nothing accepted, still one of the five
    others = [_reviewed(store, day, "b")[0] for day in (3, 4, 5)]
    unreviewed = store.start_session(level="A2", scenario_key=None, live_model="live")
    store.end_session(unreviewed.id)

    recent = store.recent_pattern_counts()

    assert recent.session_ids == (first, second, *others)  # oldest first
    assert recent.for_pattern("a") == (2, 0, 0, 0, 0)
    assert recent.for_pattern("b") == (1, 0, 1, 1, 1)
    assert recent.for_pattern("old") == (0, 0, 0, 0, 0)
    assert "old" not in recent.by_pattern


def test_recent_pattern_counts_leaves_out_undecided_session(tmp_path: Path) -> None:
    store = _store(tmp_path)
    decided, _ = _reviewed(store, 0, "a")
    _, (first, _) = _reviewed(store, 1, "a", "b", accept=False)
    store.set_mistake_status(first, "accepted")  # the other is still proposed

    recent = store.recent_pattern_counts()

    assert recent.session_ids == (decided,)
    assert recent.by_pattern == {"a": (1,)}


def test_recent_pattern_counts_without_reviews_is_empty(tmp_path: Path) -> None:
    recent = _store(tmp_path).recent_pattern_counts()

    assert (recent.session_ids, recent.by_pattern, recent.for_pattern("a")) == ((), {}, ())


def test_patterns_seen_before_needs_accepted_mistake_in_earlier_session(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first, _ = _reviewed(store, 0, "accepted")
    _, (rejected,) = _reviewed(store, 1, "rejected", accept=False)
    store.set_mistake_status(rejected, "rejected")
    _reviewed(store, 2, "proposed", accept=False)
    current, _ = _reviewed(store, 3, "current")
    _reviewed(store, 4, "later")

    assert store.patterns_seen_before(current) == {"accepted"}
    assert store.patterns_seen_before(first) == set()


def test_patterns_seen_before_equal_start_time_goes_by_id(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first, _ = _reviewed(store, 0, "first")
    second, _ = _reviewed(store, 0, "second")

    assert store.patterns_seen_before(first) == set()
    assert store.patterns_seen_before(second) == {"first"}


def test_patterns_seen_before_goes_by_start_time_before_id(tmp_path: Path) -> None:
    store = _store(tmp_path)
    later, _ = _reviewed(store, 1, "later")  # stored first, started later
    earlier, _ = _reviewed(store, 0, "earlier")

    assert store.patterns_seen_before(later) == {"earlier"}
    assert store.patterns_seen_before(earlier) == set()


def test_pattern_mistakes_newest_first_with_session_and_final_text(tmp_path: Path) -> None:
    store = _store(tmp_path)
    newer_session, (newer,) = _reviewed(store, 1, "a", edited="Zweite.")  # stored first, said later
    older_session, (older,) = _reviewed(store, 0, "a", edited="Erste.")
    _reviewed(store, 2, "a", accept=False)
    _reviewed(store, 3, "b")

    found = store.pattern_mistakes("a")

    assert [(m.mistake.id, m.session_id, m.turn_text) for m in found] == [
        (newer, newer_session, "Zweite."),
        (older, older_session, "Erste."),
    ]
    assert found[0].mistake == store.get_mistake(newer)
    assert store.pattern_mistakes("unknown") == []


# endregion

# region Patterns


def test_category_counts_counts_accepted_mistakes_per_category(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, turn_id = _reviewing_session(store)
    result = ReviewResult(
        mistakes=[_mistake(turn_id), _mistake(turn_id), _mistake(turn_id, "case-x", "case")],
        new_patterns=[_pattern(), _pattern("case-x", "case")],
    )
    first, second, third = (m.id for m in store.record_review(session_id, result))
    for mistake_id in (first, second, third):
        store.set_mistake_status(mistake_id, "accepted")
    store.set_mistake_status(second, "rejected")
    assert store.category_counts() == {"case": 1, "perfekt_auxiliary": 1}


def test_list_patterns_orders_by_key_and_pattern_history_empty_for_unknown(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session_id, _ = _reviewing_session(store)
    store.record_review(session_id, ReviewResult(new_patterns=[_pattern("b"), _pattern("a")]))
    assert [p.pattern_key for p in store.list_patterns()] == ["a", "b"]
    assert store.get_pattern("zzz") is None
    assert store.pattern_history("zzz") == []


# endregion

# region review of a turn during the session


def _live_turn(store: Store, text: str = "Ich habe gegangen.", at: datetime = T0) -> Turn:
    """A learner turn of a new ``active`` session."""
    session = store.start_session(level="A2", scenario_key=None, live_model="m", now=at)
    return store.add_turn(session.id, role="learner", text=text, now=at)


def _reviewed_turn(
    store: Store, turn: Turn, *, count: int = 1, correct_uses: tuple[str, ...] = (), key: str = "perfekt-sein"
) -> list[int]:
    """Record a turn's review with ``count`` proposed mistakes on one pattern; return their ids."""
    result = ReviewResult([_mistake(turn.id, key)] * count, [_pattern(key)], correct_uses)
    store.record_turn_review(turn.id, result, stamp=turn.stamp, text=turn.text_final, now=_day(0))
    return [m.id for m in store.list_mistakes(turn.session_id) if m.turn_id == turn.id]


def test_record_turn_review_stores_proposed_mistakes_and_marks_turn(tmp_path: Path) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    assert (turn.reviewed_at, turn.correct_uses) == (None, ())

    _reviewed_turn(store, turn, correct_uses=("perfekt-sein",))

    updated = store.get_turn(turn.id)
    assert (updated.reviewed_at, updated.correct_uses) == (_day(0).isoformat(), ("perfekt-sein",))
    assert [m.status for m in store.list_mistakes(turn.session_id)] == ["proposed"]
    assert _pattern_state(store) == (0, 0, None, None)
    assert store.pattern_history("perfekt-sein") == []  # a correct use counts only with the session's review


def test_record_turn_review_accepts_ended_session(tmp_path: Path) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    store.end_session(turn.session_id)

    _reviewed_turn(store, turn)

    assert store.get_turn(turn.id).reviewed_at is not None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("stamp", "has changed"),
        ("text", "has changed"),
        ("reviewed", "already been reviewed"),
        ("reviewing", "is reviewing"),
        ("reviewed_session", "is reviewed"),
        ("partner", "own turns"),
    ],
)
def test_record_turn_review_refuses_and_stores_nothing(tmp_path: Path, change: str, message: str) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    stamp, text = turn.stamp, turn.text_final
    if change == "stamp":
        stamp = "1"
    elif change == "text":
        store.edit_turn_text(turn.id, "Neu")
    elif change == "reviewed":
        _reviewed_turn(store, turn, count=0)
    elif change == "partner":
        turn = store.add_turn(turn.session_id, role="partner", text="Hallo", now=_day(1))
        stamp, text = turn.stamp, turn.text_final
    else:
        with sqlite3.connect(store.path) as conn:
            conn.execute("UPDATE session SET status = ?", (change.removesuffix("_session"),))

    with pytest.raises(ConflictError, match=message):
        store.record_turn_review(turn.id, ReviewResult([_mistake(turn.id)], [_pattern()]), stamp=stamp, text=text)

    assert store.list_mistakes(turn.session_id) == []
    assert [p.pattern_key for p in store.list_patterns()] == (["perfekt-sein"] if change == "reviewed" else [])


def test_record_turn_review_bad_mistake_stores_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    for mistake, match in ((_mistake(turn.id + 1), "does not belong"), (_mistake(turn.id, "missing"), "Database")):
        with pytest.raises(StoreError, match=match):
            store.record_turn_review(turn.id, ReviewResult([mistake]), stamp=turn.stamp, text=turn.text_final)
    assert store.get_turn(turn.id).reviewed_at is None
    with pytest.raises(NotFoundError):
        store.record_turn_review(404, ReviewResult(), stamp="1", text="x")


@pytest.mark.parametrize("status", ["active", "ended", "review_failed"])
def test_set_mistake_status_turn_reviewed_in_session_updates_counts(tmp_path: Path, status: str) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    (mistake_id,) = _reviewed_turn(store, turn)
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE session SET status = ?", (status,))

    store.set_mistake_status(mistake_id, "accepted")
    assert _pattern_state(store)[:2] == (1, 0)
    store.set_mistake_status(mistake_id, "rejected")
    assert _pattern_state(store)[:2] == (0, 0)


def test_set_mistake_status_turn_reviewed_session_reviewing_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    (mistake_id,) = _reviewed_turn(store, turn)
    store.end_session(turn.session_id)
    store.set_session_status(turn.session_id, "reviewing", expected="ended")

    with pytest.raises(ConflictError, match="reviewing"):
        store.set_mistake_status(mistake_id, "accepted")


def test_record_review_keeps_findings_of_reviewed_turns(tmp_path: Path) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    first, second = _reviewed_turn(store, turn, count=2)
    store.set_mistake_status(first, "accepted")
    other = store.add_turn(turn.session_id, role="learner", text="Ich habe gegangen.", now=_day(1))
    store.end_session(turn.session_id)
    store.set_session_status(turn.session_id, "reviewing", expected="ended")

    store.record_review(turn.session_id, ReviewResult([_mistake(other.id)]), now=_day(1))

    found = store.list_mistakes(turn.session_id)
    assert [(m.id, m.status) for m in found[:2]] == [(first, "accepted"), (second, "proposed")]
    assert [m.turn_id for m in found] == [turn.id, turn.id, other.id]


@pytest.mark.parametrize("how", ["edit", "redo"])
def test_removing_reviewed_text_removes_findings_and_counts_again(tmp_path: Path, how: str) -> None:
    store = _store(tmp_path)
    _review(store, count=1)  # an earlier session's mistake on the same pattern
    store.set_mistake_status(store.list_mistakes(1)[0].id, "accepted")
    turn = _live_turn(store, at=_day(1))
    (mine,) = _reviewed_turn(store, turn)
    other = _live_turn_of(store, turn.session_id)
    _reviewed_turn(store, other, key="only-here")
    store.set_mistake_status(mine, "accepted")
    assert _pattern_state(store)[0] == 2

    if how == "edit":
        store.edit_turn_text(turn.id, "Neu")
        store.edit_turn_text(other.id, "Auch neu")
        assert (store.get_turn(turn.id).reviewed_at, store.get_turn(turn.id).correct_uses) == (None, ())
    else:
        store.delete_last_exchange(turn.session_id)  # the later turn
        store.delete_last_exchange(turn.session_id)

    assert store.list_mistakes(turn.session_id) == []
    assert _pattern_state(store)[0] == 1
    assert store.get_pattern("only-here") is None  # no mistake and no use left


def _live_turn_of(store: Store, session_id: int) -> Turn:
    return store.add_turn(session_id, role="learner", text="Noch eins.", now=_day(2))


def test_edit_turn_text_same_text_keeps_review(tmp_path: Path) -> None:
    store = _store(tmp_path)
    turn = _live_turn(store)
    (mistake_id,) = _reviewed_turn(store, turn, correct_uses=("perfekt-sein",))
    store.set_mistake_status(mistake_id, "accepted")

    updated = store.edit_turn_text(turn.id, turn.text_final)

    assert updated.reviewed_at is not None
    assert updated.correct_uses == ("perfekt-sein",)
    assert _pattern_state(store)[0] == 1


@pytest.mark.parametrize(("threshold", "mastered"), [(1, True), (2, False)])
def test_edit_turn_text_recounts_mastery_with_threshold(tmp_path: Path, threshold: int, mastered: bool) -> None:
    store = _store(tmp_path)
    _review(store, count=1)
    store.set_mistake_status(store.list_mistakes(1)[0].id, "accepted")
    _review(store, _day(1), correct_uses=("perfekt-sein",), threshold=threshold)
    turn = _live_turn(store, at=_day(2))
    (mine,) = _reviewed_turn(store, turn)  # recorded at the day 0 stamp; its use counts at the turn's time
    store.set_mistake_status(mine, "accepted", mastery_threshold=threshold)
    assert _pattern_state(store)[3] is None

    store.edit_turn_text(turn.id, "Neu", mastery_threshold=threshold)

    assert (_pattern_state(store)[3] is not None) is mastered


def test_migrate_v6_database_adds_turn_review_columns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "data" / "old.db"
    with monkeypatch.context() as patch:
        patch.setattr(store_module, "_MIGRATIONS", store_module._MIGRATIONS[:6])
        Store(path)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO session (level, live_model, status, started_at) VALUES ('A2', 'm', 'active', 'x')")
        conn.execute(
            "INSERT INTO turn (session_id, idx, role, text_heard, text_final, input_mode, created_at) "
            "VALUES (1, 0, 'learner', 'Hallo', 'Hallo', 'typed', '2026-01-01')"
        )

    store = Store(path)

    (turn,) = store.list_turns(1)
    assert (turn.text_final, turn.reviewed_at, turn.correct_uses) == ("Hallo", None, ())
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 7


# endregion

# endregion

# endregion

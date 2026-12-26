"""The SQLite store: schema, migrations and every SQL statement (FR2, FR3.4, FR4, FR4.2, NFR8).

Nothing else in the package writes SQL. A :class:`Store` wraps the database path; each public method opens a
short-lived connection (WAL, foreign keys on) and always closes it, so web requests and the background review never
share a connection. Every method that changes uses recomputes the affected patterns' counts and ``mastered_at`` in
the same transaction, so counts, ``pattern_use`` rows and mastery never disagree. Timestamps are UTC ISO 8601 text;
``now`` parameters default to the current time and exist so tests are deterministic.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fehlerheft.languages import LEVELS
from fehlerheft.speech import plain_text

__all__ = [
    "ConflictError",
    "Mistake",
    "NewPattern",
    "NotFoundError",
    "Pattern",
    "PatternMistake",
    "PatternUse",
    "Profile",
    "ProposedMistake",
    "RecentPatternCounts",
    "ReviewResult",
    "ReviewState",
    "Session",
    "SessionCounts",
    "SessionStatus",
    "SessionUses",
    "Store",
    "StoreError",
    "Turn",
    "is_wording_pattern",
    "pattern_slug",
    "review_state",
    "wording_pattern_description",
    "wording_pattern_key",
]

# region Constants and types

SessionStatus = Literal["active", "ended", "reviewing", "reviewed", "review_failed"]
ReviewState = Literal["active", "reviewing", "to_review", "reviewed"]
"""What a learner is told about a session's review; see :func:`review_state`."""
DEFAULT_MASTERY_THRESHOLD = 3
RECENT_SESSIONS = 5
"""How many reviewed sessions :meth:`Store.recent_pattern_counts` covers by default."""
_EDITABLE = ("active", "ended", "review_failed")
_DECISIONS = ("accepted", "rejected")
_TURN_REVIEWABLE = ("active", "ended")

_MAX_KEY_LENGTH = 60
_WORDING = "Correct wording: "
_TRANSLITERATION = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_NOT_SLUG = re.compile(r"[^a-z0-9]+")
_CATCH_ALL_KEYS = frozenset({
    "other",
    "word-order",
    "case",
    "article-gender",
    "verb-conjugation",
    "perfekt-auxiliary",
    "vocabulary",
    "prepositions",
    "spelling",
})
"""The packaged category keys as pattern keys when migration 5 was written; part of that migration, so never change."""

# Each migration is a tuple of single statements, run in one explicit transaction (no SQL is split on ";").
_MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """
        CREATE TABLE learner_profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            level TEXT NOT NULL DEFAULT 'A2' CHECK (level IN ('A1', 'A2', 'B1')),
            recasts_enabled INTEGER NOT NULL DEFAULT 1,
            keep_audio INTEGER NOT NULL DEFAULT 0,
            playback_speed REAL NOT NULL DEFAULT 1.0
        )
        """,
        """
        INSERT INTO learner_profile (id) VALUES (1)
        """,
        """
        CREATE TABLE session (
            id INTEGER PRIMARY KEY,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            level TEXT NOT NULL,
            scenario_key TEXT,
            live_model TEXT NOT NULL,
            review_model TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'ended', 'reviewing', 'reviewed', 'review_failed')),
            review_started_at TEXT,
            review_ended_at TEXT,
            review_error TEXT
        )
        """,
        """
        CREATE TABLE session_focus (
            session_id INTEGER NOT NULL REFERENCES session (id),
            pattern_key TEXT NOT NULL,
            PRIMARY KEY (session_id, pattern_key)
        )
        """,
        """
        CREATE TABLE turn (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES session (id),
            idx INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('learner', 'partner')),
            text_heard TEXT,
            text_final TEXT NOT NULL,
            input_mode TEXT NOT NULL CHECK (input_mode IN ('voice', 'typed')),
            audio_path TEXT,
            stt_ms INTEGER,
            llm_ms INTEGER,
            tts_ms INTEGER,
            created_at TEXT NOT NULL,
            UNIQUE (session_id, idx)
        )
        """,
        """
        CREATE TABLE pattern (
            pattern_key TEXT PRIMARY KEY,
            category_key TEXT NOT NULL,
            description_en TEXT NOT NULL,
            example_correct TEXT NOT NULL,
            times_wrong INTEGER NOT NULL DEFAULT 0,
            times_right INTEGER NOT NULL DEFAULT 0,
            last_seen_at TEXT,
            mastered_at TEXT
        )
        """,
        """
        CREATE TABLE mistake (
            id INTEGER PRIMARY KEY,
            turn_id INTEGER NOT NULL REFERENCES turn (id),
            original_span TEXT NOT NULL,
            corrected_span TEXT NOT NULL,
            corrected_sentence TEXT NOT NULL,
            category_key TEXT NOT NULL,
            pattern_key TEXT NOT NULL REFERENCES pattern (pattern_key),
            explanation_en TEXT NOT NULL,
            confidence REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'accepted', 'rejected')),
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE pattern_use (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES session (id),
            pattern_key TEXT NOT NULL REFERENCES pattern (pattern_key),
            correct INTEGER NOT NULL CHECK (correct IN (0, 1)),
            mistake_id INTEGER REFERENCES mistake (id),
            created_at TEXT NOT NULL
        )
        """,
    ),
    ("ALTER TABLE turn ADD COLUMN reply_ms INTEGER",),
    # The owner found 1.0 too fast: the default playback speed is 0.8. A profile still at the old default moves to it;
    # a speed the learner chose with the slider stays.
    ("UPDATE learner_profile SET playback_speed = 0.8 WHERE playback_speed = 1.0",),
    ("ALTER TABLE learner_profile ADD COLUMN voice TEXT",),  # NULL means the tts_voice setting
    # The review model could name a pattern after a category ("other"), which then collected unrelated mistakes. Each
    # of those mistakes moves to a pattern for its own correction, with its decision and its use.
    (
        """
        INSERT OR IGNORE INTO pattern (pattern_key, category_key, description_en, example_correct)
        SELECT wording_pattern_key(category_key, corrected_span), category_key,
            wording_pattern_description(corrected_span), corrected_sentence
        FROM mistake WHERE is_catch_all(pattern_key) ORDER BY id
        """,
        """
        UPDATE mistake SET pattern_key = wording_pattern_key(category_key, corrected_span)
        WHERE is_catch_all(pattern_key)
        """,
        """
        UPDATE pattern_use SET pattern_key = (SELECT m.pattern_key FROM mistake m WHERE m.id = mistake_id)
        WHERE is_catch_all(pattern_key) AND mistake_id IS NOT NULL
        """,
        "DELETE FROM pattern_use WHERE is_catch_all(pattern_key)",  # correct uses of no real pattern
        "DELETE FROM session_focus WHERE is_catch_all(pattern_key)",
        "DELETE FROM pattern WHERE is_catch_all(pattern_key)",
        """
        UPDATE pattern SET (times_wrong, last_seen_at) =
            (SELECT COUNT(*), MAX(u.created_at) FROM pattern_use u
             WHERE u.pattern_key = pattern.pattern_key AND u.correct = 0)
        """,
        "UPDATE pattern SET mastered_at = NULL WHERE last_seen_at > mastered_at",  # a moved mistake came after mastery
    ),
    # A use may outlive its session: the learner can delete a session and keep its counts (RFC-002). SQLite cannot drop
    # NOT NULL from a column, so the table is made again.
    (
        """
        CREATE TABLE pattern_use_new (
            id INTEGER PRIMARY KEY,
            session_id INTEGER REFERENCES session (id),
            pattern_key TEXT NOT NULL REFERENCES pattern (pattern_key),
            correct INTEGER NOT NULL CHECK (correct IN (0, 1)),
            mistake_id INTEGER REFERENCES mistake (id),
            created_at TEXT NOT NULL
        )
        """,
        """
        INSERT INTO pattern_use_new (id, session_id, pattern_key, correct, mistake_id, created_at)
        SELECT id, session_id, pattern_key, correct, mistake_id, created_at FROM pattern_use
        """,
        "DROP TABLE pattern_use",
        "ALTER TABLE pattern_use_new RENAME TO pattern_use",
    ),
    # A turn can be reviewed while its session runs (RFC-003). Both are NULL until then.
    (
        "ALTER TABLE turn ADD COLUMN reviewed_at TEXT",
        "ALTER TABLE turn ADD COLUMN correct_uses TEXT",  # JSON list of focus pattern keys
    ),
)


@dataclass(frozen=True)
class Profile:
    """The single learner profile row."""

    level: str
    recasts_enabled: bool
    keep_audio: bool
    playback_speed: float
    voice: str | None = None
    """The partner voice the learner chose; ``None`` means the ``tts_voice`` setting."""


@dataclass(frozen=True)
class Session:
    """A conversation session."""

    id: int
    started_at: str
    ended_at: str | None
    level: str
    scenario_key: str | None
    live_model: str
    review_model: str | None
    status: SessionStatus
    review_started_at: str | None
    review_ended_at: str | None
    review_error: str | None


@dataclass(frozen=True)
class Turn:
    """One turn; ``text_heard`` is the STT or typed text of a learner turn, ``text_final`` the text after any edit."""

    id: int
    session_id: int
    idx: int
    role: Literal["learner", "partner"]
    text_heard: str | None
    text_final: str
    input_mode: Literal["voice", "typed"]
    audio_path: str | None
    stt_ms: int | None
    llm_ms: int | None
    tts_ms: int | None
    created_at: str
    reply_ms: int | None = None
    """Release of push-to-talk to the start of this partner reply's audio, measured by the browser (NFR3)."""
    reviewed_at: str | None = None
    """When this learner turn was reviewed during its session (FR3.4); ``None`` if it was not."""
    correct_uses: tuple[str, ...] = ()
    """The focus pattern keys that review found used correctly; they count when the session is reviewed."""
    spoken_text: str | None = None
    """A partner line as the model wrote it, with English marked for :func:`fehlerheft.speech.speak`; ``text_final`` is
    the same line without the markers. ``None`` for a learner turn."""

    @property
    def stamp(self) -> str:
        """The digits of ``created_at``: SQLite reuses a deleted turn's id, and this tells the two turns apart."""
        return re.sub(r"\D", "", self.created_at)


@dataclass(frozen=True)
class Mistake:
    """A mistake the review proposed; only ``accepted`` ones count towards a pattern."""

    id: int
    turn_id: int
    original_span: str
    corrected_span: str
    corrected_sentence: str
    category_key: str
    pattern_key: str
    explanation_en: str
    confidence: float
    status: Literal["proposed", "accepted", "rejected"]
    created_at: str


@dataclass(frozen=True)
class Pattern:
    """A recurring mistake pattern with its counts."""

    pattern_key: str
    category_key: str
    description_en: str
    example_correct: str
    times_wrong: int
    times_right: int
    last_seen_at: str | None
    mastered_at: str | None


@dataclass(frozen=True)
class PatternUse:
    """One incorrect (from an accepted mistake) or correct use of a pattern."""

    id: int
    session_id: int | None
    """``None`` once the session was deleted and its counts were kept."""
    pattern_key: str
    correct: bool
    mistake_id: int | None
    created_at: str


@dataclass(frozen=True)
class ProposedMistake:
    """Input to :meth:`Store.record_review`: a mistake the review found in a learner turn."""

    turn_id: int
    original_span: str
    corrected_span: str
    corrected_sentence: str
    category_key: str
    pattern_key: str
    explanation_en: str
    confidence: float


@dataclass(frozen=True)
class NewPattern:
    """Input to :meth:`Store.record_review`: a pattern the review proposes; ignored if the key already exists."""

    pattern_key: str
    category_key: str
    description_en: str
    example_correct: str


@dataclass(frozen=True)
class ReviewResult:
    """Everything a completed review hands to :meth:`Store.record_review`."""

    mistakes: Sequence[ProposedMistake] = ()
    new_patterns: Sequence[NewPattern] = ()
    correct_uses: Sequence[str] = ()
    review_model: str | None = None


@dataclass(frozen=True)
class SessionCounts:
    """A session's status with how many of its mistakes are accepted and how many still wait for a decision."""

    status: SessionStatus
    accepted: int
    proposed: int

    @property
    def review_state(self) -> ReviewState:
        """The session's :func:`review_state`."""
        return review_state(self.status, self.proposed)


@dataclass(frozen=True)
class SessionUses:
    """What one session adds to the pattern counts."""

    mistakes: int
    """Accepted mistakes."""
    correct: int
    """Correct uses of focus patterns."""


@dataclass(frozen=True)
class RecentPatternCounts:
    """Accepted mistakes per pattern in the last reviewed sessions."""

    session_ids: tuple[int, ...]
    """The sessions covered, oldest first; each has every mistake decided."""
    by_pattern: dict[str, tuple[int, ...]]
    """One count per session in ``session_ids``, for each pattern with an accepted mistake in any of them."""

    def for_pattern(self, pattern_key: str) -> tuple[int, ...]:
        """Return a pattern's count in each covered session, zeros if it has none."""
        return self.by_pattern.get(pattern_key, (0,) * len(self.session_ids))


@dataclass(frozen=True)
class PatternMistake:
    """An accepted mistake of a pattern, with the session it was made in and the turn's final text."""

    mistake: Mistake
    session_id: int
    turn_text: str


# endregion

# region Errors


class StoreError(Exception):
    """A readable store failure (bad input, missing row, broken database)."""


class NotFoundError(StoreError):
    """The requested row does not exist."""


class ConflictError(StoreError):
    """The operation is not allowed in the row's current state (a web route answers 409)."""


# endregion

# region Public API


def review_state(status: SessionStatus, proposed: int) -> ReviewState:
    """Say where a session's review stands, from its status and undecided mistakes (FR3.2).

    Args:
        status: The session's stored status.
        proposed: How many of its mistakes are still ``proposed``.

    Returns:
        ``active`` or ``reviewing`` as the status says; ``to_review`` for an ``ended`` or ``review_failed`` session and
        for a ``reviewed`` one with a mistake still undecided; otherwise ``reviewed``.
    """
    if status in ("active", "reviewing"):
        return status
    if status == "reviewed" and not proposed:
        return "reviewed"
    return "to_review"


def pattern_slug(text: str, *, max_length: int | None = _MAX_KEY_LENGTH) -> str:
    """Return ``text`` as a pattern key: lowercase ASCII words joined by hyphens; empty if it has none.

    ``max_length`` cuts it to the length of a key; ``None`` keeps every word.
    """
    folded = unicodedata.normalize("NFKD", text.lower().translate(_TRANSLITERATION))
    ascii_only = folded.encode("ascii", "ignore").decode("ascii")
    return _NOT_SLUG.sub("-", ascii_only).strip("-")[:max_length].rstrip("-")


def wording_pattern_key(category_key: str, corrected_span: str) -> str:
    """Return the key of the pattern for one correct wording, such as ``vocabulary-vollkornbrot``.

    It is used when the review model names no specific rule: the same correction then counts as the same pattern,
    and unrelated mistakes never share one. A correction without letters or digits is about punctuation.
    """
    return pattern_slug(f"{category_key} {pattern_slug(corrected_span) or 'punctuation'}")


def wording_pattern_description(corrected_span: str) -> str:
    """Return the description of the pattern for one correct wording."""
    return f"{_WORDING}\u201c{corrected_span}\u201d"


def is_wording_pattern(description: str) -> bool:
    """Whether a pattern's description comes from :func:`wording_pattern_description`."""
    return description.startswith(_WORDING)


class Store:
    """The learner's database. Open it once with the file path; it migrates the schema on construction."""

    def __init__(self, path: Path) -> None:
        """Create the parent folder if needed and apply any pending migrations.

        Args:
            path: The SQLite file.

        Raises:
            StoreError: If the file cannot be opened or is from a newer version.
        """
        self.path = path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            msg = f"Cannot create the database folder for {path}: {error}"
            raise StoreError(msg) from error
        self._migrate()

    # region Profile

    def get_profile(self) -> Profile:
        """Return the learner profile."""
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM learner_profile WHERE id = 1").fetchone()
        return Profile(
            row["level"], bool(row["recasts_enabled"]), bool(row["keep_audio"]), row["playback_speed"], row["voice"]
        )

    def set_voice(self, voice: str | None) -> None:
        """Set the chosen partner voice; ``None`` goes back to the ``tts_voice`` setting."""
        with self._tx() as conn:
            conn.execute("UPDATE learner_profile SET voice = ? WHERE id = 1", (voice,))

    def update_profile(
        self,
        *,
        level: str | None = None,
        recasts_enabled: bool | None = None,
        keep_audio: bool | None = None,
        playback_speed: float | None = None,
    ) -> Profile:
        """Change the given profile fields and return the profile.

        Raises:
            StoreError: If ``level`` is not A1, A2 or B1, or ``playback_speed`` is not positive.
        """
        if level is not None and level not in LEVELS:
            msg = f"Unknown level {level!r}; use one of {', '.join(LEVELS)}."
            raise StoreError(msg)
        if playback_speed is not None and playback_speed <= 0:
            msg = "Playback speed must be positive."
            raise StoreError(msg)
        with self._tx() as conn:
            conn.execute(
                "UPDATE learner_profile SET level = COALESCE(?, level), "
                "recasts_enabled = COALESCE(?, recasts_enabled), keep_audio = COALESCE(?, keep_audio), "
                "playback_speed = COALESCE(?, playback_speed) WHERE id = 1",
                (
                    level,
                    None if recasts_enabled is None else int(recasts_enabled),
                    None if keep_audio is None else int(keep_audio),
                    playback_speed,
                ),
            )
        return self.get_profile()

    # endregion

    # region Sessions

    def start_session(
        self, *, level: str, scenario_key: str | None, live_model: str, now: datetime | None = None
    ) -> Session:
        """Create an ``active`` session."""
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT INTO session (started_at, level, scenario_key, live_model) VALUES (?, ?, ?, ?)",
                (_iso(now), level, scenario_key, live_model),
            )
            return _session(_one(conn, "SELECT * FROM session WHERE id = ?", (cursor.lastrowid,), "session"))

    def get_session(self, session_id: int) -> Session:
        """Return a session.

        Raises:
            NotFoundError: If there is no such session.
        """
        with self._tx() as conn:
            return _session(_one(conn, "SELECT * FROM session WHERE id = ?", (session_id,), "session"))

    def list_sessions(self) -> list[Session]:
        """Return all sessions, newest first."""
        with self._tx() as conn:
            return [_session(r) for r in conn.execute("SELECT * FROM session ORDER BY id DESC")]

    def session_counts(self) -> dict[int, SessionCounts]:
        """Return every session's status and accepted and proposed mistake counts, by session id (one query)."""
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT s.id, s.status, COALESCE(c.accepted, 0) AS accepted, COALESCE(c.proposed, 0) AS proposed "
                "FROM session s LEFT JOIN ("
                "SELECT t.session_id, SUM(m.status = 'accepted') AS accepted, SUM(m.status = 'proposed') AS proposed "
                "FROM mistake m JOIN turn t ON t.id = m.turn_id GROUP BY t.session_id"
                ") c ON c.session_id = s.id"
            )
            return {r["id"]: SessionCounts(r["status"], r["accepted"], r["proposed"]) for r in rows}

    def active_session(self) -> Session | None:
        """Return the session with status ``active``, if any."""
        return self._first_with_status("active")

    def active_review(self) -> Session | None:
        """Return the session with status ``reviewing``, if any."""
        return self._first_with_status("reviewing")

    def set_session_status(
        self,
        session_id: int,
        status: SessionStatus,
        *,
        expected: SessionStatus | Iterable[SessionStatus],
        error: str | None = None,
        now: datetime | None = None,
    ) -> Session:
        """Move a session to ``status`` only if it is currently one of ``expected`` (the guard).

        ``ended`` stamps ``ended_at``; ``reviewing`` stamps ``review_started_at`` and clears the review end and
        error; ``reviewed`` and ``review_failed`` stamp ``review_ended_at``; ``review_failed`` stores ``error``.

        Raises:
            NotFoundError: If there is no such session.
            ConflictError: If the current status is not an expected one.
        """
        allowed = (expected,) if isinstance(expected, str) else tuple(expected)
        stamp = _iso(now)
        with self._tx() as conn:
            current = _session(_one(conn, "SELECT * FROM session WHERE id = ?", (session_id,), "session"))
            if current.status not in allowed:
                msg = f"Session {session_id} is {current.status}; expected {' or '.join(allowed)}."
                raise ConflictError(msg)
            conn.execute(
                "UPDATE session SET status = ?, "
                "ended_at = CASE WHEN ? = 'ended' THEN ? ELSE ended_at END, "
                "review_started_at = CASE WHEN ? = 'reviewing' THEN ? ELSE review_started_at END, "
                "review_ended_at = CASE WHEN ? = 'reviewing' THEN NULL "
                "WHEN ? IN ('reviewed', 'review_failed') THEN ? ELSE review_ended_at END, "
                "review_error = CASE WHEN ? = 'review_failed' THEN ? "
                "WHEN ? IN ('reviewing', 'reviewed') THEN NULL ELSE review_error END WHERE id = ?",
                (status, status, stamp, status, stamp, status, status, stamp, status, error, status, session_id),
            )
            return _session(_one(conn, "SELECT * FROM session WHERE id = ?", (session_id,), "session"))

    def end_session(self, session_id: int, *, now: datetime | None = None) -> Session:
        """Move an ``active`` session to ``ended`` and stamp ``ended_at``.

        Raises:
            NotFoundError: If there is no such session.
            ConflictError: If the session is not active.
        """
        return self.set_session_status(session_id, "ended", expected="active", now=now)

    def fail_interrupted_reviews(self, *, now: datetime | None = None) -> int:
        """Move every ``reviewing`` session to ``review_failed`` ("interrupted"); return how many."""
        with self._tx() as conn:
            return conn.execute(
                "UPDATE session SET status = 'review_failed', review_ended_at = ?, review_error = 'interrupted' "
                "WHERE status = 'reviewing'",
                (_iso(now),),
            ).rowcount

    def deletable_session(self, session_id: int, *, stamp: str | None = None) -> Session:
        """Return a session if :meth:`delete_session` would delete it now.

        Args:
            session_id: The session.
            stamp: The ``started_at`` of the session the caller means; another one under this id refuses.

        Raises:
            NotFoundError: If there is no such session.
            ConflictError: If the session is active, any session is being reviewed, or it was not started at ``stamp``.
        """
        with self._tx() as conn:
            return _deletable(conn, session_id, stamp)

    def session_uses(self, session_id: int) -> SessionUses:
        """Count what the session adds to the pattern counts; an unknown session adds nothing."""
        with self._tx() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS uses, COALESCE(SUM(correct), 0) AS correct FROM pattern_use WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return SessionUses(mistakes=row["uses"] - row["correct"], correct=row["correct"])

    def delete_session(
        self,
        session_id: int,
        *,
        keep_counts: bool,
        stamp: str | None = None,
        mastery_threshold: int = DEFAULT_MASTERY_THRESHOLD,
    ) -> Session:
        """Delete a session with its turns and mistakes, and keep or undo its effect on patterns.

        All in one transaction. With ``keep_counts`` its pattern uses stay, tied to no session or mistake, so counts
        and mastery do not change. Without, they go too and every pattern the session touched is counted again. Either
        way, a touched pattern left with no mistake and no use is deleted. The caller deletes the audio files first: a
        new session can get the same id.

        Args:
            session_id: The session.
            keep_counts: Whether its accepted mistakes and correct uses still count.
            stamp: The ``started_at`` of the session the caller means; another one under this id refuses.
            mastery_threshold: Correct uses after the last mistake that master a pattern.

        Returns:
            The deleted session.

        Raises:
            NotFoundError: If there is no such session.
            ConflictError: If the session is active, any session is being reviewed, or it was not started at ``stamp``.
        """
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")  # the status cannot change between the check and the deletes
            session = _deletable(conn, session_id, stamp)
            touched = [
                r["pattern_key"]
                for r in conn.execute(
                    "SELECT pattern_key FROM pattern_use WHERE session_id = ? UNION SELECT m.pattern_key "
                    "FROM mistake m JOIN turn t ON t.id = m.turn_id WHERE t.session_id = ?",
                    (session_id, session_id),
                )
            ]
            if keep_counts:
                conn.execute(
                    "UPDATE pattern_use SET session_id = NULL, mistake_id = NULL WHERE session_id = ?", (session_id,)
                )
            else:
                conn.execute("DELETE FROM pattern_use WHERE session_id = ?", (session_id,))
            conn.execute(
                "DELETE FROM mistake WHERE turn_id IN (SELECT id FROM turn WHERE session_id = ?)", (session_id,)
            )
            conn.execute("DELETE FROM session_focus WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM turn WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM session WHERE id = ?", (session_id,))
            _prune_patterns(conn, touched, None if keep_counts else mastery_threshold)
            return session

    def set_session_focus(self, session_id: int, pattern_keys: Iterable[str]) -> None:
        """Store the focus patterns given to the session at its start (replaces any earlier set).

        Raises:
            NotFoundError: If there is no such session.
        """
        with self._tx() as conn:
            _one(conn, "SELECT id FROM session WHERE id = ?", (session_id,), "session")
            conn.execute("DELETE FROM session_focus WHERE session_id = ?", (session_id,))
            conn.executemany(
                "INSERT OR IGNORE INTO session_focus (session_id, pattern_key) VALUES (?, ?)",
                [(session_id, key) for key in pattern_keys],
            )

    def session_focus(self, session_id: int) -> list[str]:
        """Return the session's focus pattern keys, sorted."""
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT pattern_key FROM session_focus WHERE session_id = ? ORDER BY pattern_key", (session_id,)
            )
            return [r["pattern_key"] for r in rows]

    # endregion

    # region Turns

    def add_turn(
        self,
        session_id: int,
        *,
        role: Literal["learner", "partner"],
        text: str,
        input_mode: Literal["voice", "typed"] = "typed",
        audio_path: str | None = None,
        stt_ms: int | None = None,
        llm_ms: int | None = None,
        tts_ms: int | None = None,
        expected_last_role: Literal["learner", "partner", "none"] | None = None,
        now: datetime | None = None,
    ) -> Turn:
        """Append a turn (``idx`` counts from 0, so the opening line is partner turn 0).

        A learner turn stores ``text`` as both ``text_heard`` and ``text_final``; a partner turn has no
        ``text_heard``. The session must be ``active``, and when ``expected_last_role`` is given the session's last
        turn must have that role (``"none"``: no turns yet). Together these stop a double submit or an end during a
        model call from storing two partner turns in a row or a turn on an ended session.

        Raises:
            NotFoundError: If there is no such session.
            ConflictError: If the session is not active or the last turn is not the expected one.
        """
        with self._tx() as conn:
            status = _one(conn, "SELECT status FROM session WHERE id = ?", (session_id,), "session")["status"]
            if status != "active":
                msg = f"This session is {status}, so it takes no new turns."
                raise ConflictError(msg)
            if expected_last_role is not None:
                last = conn.execute(
                    "SELECT role FROM turn WHERE session_id = ? ORDER BY idx DESC LIMIT 1", (session_id,)
                ).fetchone()
                if (last["role"] if last else "none") != expected_last_role:
                    msg = "The conversation has moved on, so this turn was not stored."
                    raise ConflictError(msg)
            idx = conn.execute("SELECT COALESCE(MAX(idx) + 1, 0) FROM turn WHERE session_id = ?", (session_id,))
            cursor = conn.execute(
                "INSERT INTO turn (session_id, idx, role, text_heard, text_final, input_mode, audio_path, "
                "stt_ms, llm_ms, tts_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    idx.fetchone()[0],
                    role,
                    text if role == "learner" else None,
                    text,
                    input_mode,
                    audio_path,
                    stt_ms,
                    llm_ms,
                    tts_ms,
                    _iso(now),
                ),
            )
            return _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (cursor.lastrowid,), "turn"))

    def get_turn(self, turn_id: int) -> Turn:
        """Return a turn.

        Raises:
            NotFoundError: If there is no such turn.
        """
        with self._tx() as conn:
            return _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (turn_id,), "turn"))

    def list_turns(self, session_id: int) -> list[Turn]:
        """Return a session's turns in order."""
        with self._tx() as conn:
            rows = conn.execute("SELECT * FROM turn WHERE session_id = ? ORDER BY idx", (session_id,))
            return [_turn(r) for r in rows]

    def set_turn_audio(self, turn_id: int, audio_path: str, tts_ms: int) -> bool:
        """Record a turn's synthesized audio file name and how long the synthesis took.

        Nothing is recorded once the session has moved on (its status is neither ``active`` nor ``ended``), because a
        review deletes the session's audio; the check and the update share one transaction.

        Returns:
            ``True`` if recorded, ``False`` if the session no longer takes audio (delete the file).

        Raises:
            NotFoundError: If there is no such turn.
        """
        with self._tx() as conn:
            turn = _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (turn_id,), "turn"))
            status = _one(conn, "SELECT status FROM session WHERE id = ?", (turn.session_id,), "session")["status"]
            if status not in ("active", "ended"):
                return False
            conn.execute("UPDATE turn SET audio_path = ?, tts_ms = ? WHERE id = ?", (audio_path, tts_ms, turn_id))
            return True

    def set_reply_ms(self, turn_id: int, reply_ms: int) -> None:
        """Record the browser-measured time from releasing push-to-talk to the start of a partner reply (NFR3).

        Only a partner turn that answers a voice turn qualifies, and only the first value is kept; the check and the
        update share one transaction.

        Raises:
            NotFoundError: If there is no such turn.
            ConflictError: If the turn is not a partner turn answering a voice turn, or already has a value.
        """
        with self._tx() as conn:
            turn = _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (turn_id,), "turn"))
            previous = conn.execute(
                "SELECT input_mode FROM turn WHERE session_id = ? AND idx = ?", (turn.session_id, turn.idx - 1)
            ).fetchone()
            if turn.role != "partner" or previous is None or previous["input_mode"] != "voice":
                msg = "Only a reply to a spoken turn has a reply time."
                raise ConflictError(msg)
            if turn.reply_ms is not None:
                msg = "This reply already has a reply time."
                raise ConflictError(msg)
            conn.execute("UPDATE turn SET reply_ms = ? WHERE id = ?", (reply_ms, turn_id))

    def clear_audio_paths(self, session_id: int, *, keep_learner: bool) -> int:
        """Set ``audio_path`` to NULL for the session's partner turns, and for learner turns unless kept.

        Args:
            session_id: The session whose audio files were deleted or moved.
            keep_learner: Whether the learner recordings were kept, so their paths stay.

        Returns:
            How many turns were changed.
        """
        sql = "UPDATE turn SET audio_path = NULL WHERE session_id = ? AND audio_path IS NOT NULL"
        if keep_learner:
            sql += " AND role = 'partner'"
        with self._tx() as conn:
            return conn.execute(sql, (session_id,)).rowcount

    def delete_last_exchange(
        self, session_id: int, *, stamp: str | None = None, mastery_threshold: int = DEFAULT_MASTERY_THRESHOLD
    ) -> list[Turn]:
        """Delete the last learner turn and every turn after it, in one transaction.

        The session must be ``active``. Mistakes from a turn's review during the session (FR3.4), with their pattern
        uses, go too: the touched patterns are counted again, and one left with no mistake and no use is deleted. The
        caller deletes the turns' audio files afterwards.

        Args:
            session_id: The session.
            stamp: The :attr:`Turn.stamp` of the learner turn the caller means; another one there refuses.
            mastery_threshold: Correct uses after the last mistake that master a pattern.

        Returns:
            The deleted turns in order, the learner turn first.

        Raises:
            NotFoundError: If there is no such session.
            ConflictError: If the session is not active, has no learner turn, or its last one is not ``stamp``.
        """
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")  # no turn can be added between finding the last one and deleting
            status = _one(conn, "SELECT status FROM session WHERE id = ?", (session_id,), "session")["status"]
            if status != "active":
                msg = f"This session is {status}, so its turns cannot be removed."
                raise ConflictError(msg)
            last = conn.execute(
                "SELECT * FROM turn WHERE session_id = ? AND role = 'learner' ORDER BY idx DESC LIMIT 1", (session_id,)
            ).fetchone()
            if last is None:
                msg = "There is no turn of yours to redo."
                raise ConflictError(msg)
            if stamp is not None and _turn(last).stamp != stamp:
                msg = "The conversation has changed, so nothing was removed. Reload the page."
                raise ConflictError(msg)
            where = (session_id, last["idx"])
            rows = conn.execute("SELECT * FROM turn WHERE session_id = ? AND idx >= ? ORDER BY idx", where)
            removed = [_turn(r) for r in rows]
            _remove_findings(conn, [t.id for t in removed], mastery_threshold)
            conn.execute("DELETE FROM turn WHERE session_id = ? AND idx >= ?", where)
            return removed

    def edit_turn_text(
        self, turn_id: int, text: str, *, stamp: str | None = None, mastery_threshold: int = DEFAULT_MASTERY_THRESHOLD
    ) -> Turn:
        """Set a learner turn's ``text_final`` (never ``text_heard``); no reply is triggered.

        A changed text undoes the turn's review during the session (FR3.4): its mistakes and their pattern uses go,
        those patterns are counted again (one left with no mistake and no use is deleted) and the turn can be reviewed
        again. The same text changes nothing.

        Args:
            turn_id: The turn.
            text: The new final text.
            stamp: The :attr:`Turn.stamp` of the turn the caller means; another one under this id refuses.
            mastery_threshold: Correct uses after the last mistake that master a pattern.

        Raises:
            NotFoundError: If there is no such turn.
            ConflictError: If the turn is not ``stamp``, is a partner turn, or its session is ``reviewing`` or
                ``reviewed``.
        """
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")  # a Redo cannot come between the checks and the update
            turn = _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (turn_id,), "turn"))
            if stamp is not None and turn.stamp != stamp:
                msg = "That turn was removed with Redo, so your change was not saved. Reload the page."
                raise ConflictError(msg)
            if turn.role != "learner":
                msg = "Only the learner's own turns can be edited."
                raise ConflictError(msg)
            status = _session(_one(conn, "SELECT * FROM session WHERE id = ?", (turn.session_id,), "session")).status
            if status not in _EDITABLE:
                msg = f"Turns cannot be edited while the session is {status}."
                raise ConflictError(msg)
            if text != turn.text_final:
                _remove_findings(conn, [turn_id], mastery_threshold)
                conn.execute(
                    "UPDATE turn SET text_final = ?, reviewed_at = NULL, correct_uses = NULL WHERE id = ?",
                    (text, turn_id),
                )
            return _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (turn_id,), "turn"))

    # endregion

    # region Review

    def record_turn_review(
        self, turn_id: int, result: ReviewResult, *, stamp: str, text: str, now: datetime | None = None
    ) -> Turn:
        """Store the review of one turn made during its session (FR3.4), in one transaction.

        New patterns are created with zero counts (an existing key is left alone) and each mistake is stored as
        ``proposed``. The correct uses are kept on the turn: they become ``pattern_use`` rows only with the session's
        review, so a focus pattern counts once per session (FR4.2).

        Args:
            turn_id: The learner turn.
            result: What its review found; every mistake must be of this turn.
            stamp: The :attr:`Turn.stamp` of the turn that was reviewed.
            text: The text that was reviewed.
            now: When it was reviewed.

        Returns:
            The turn as it is now.

        Raises:
            NotFoundError: If there is no such turn.
            ConflictError: If the turn is not a learner turn, is not ``stamp``, its text is not ``text`` any more, it
                is already reviewed, or its session is not ``active`` or ``ended``.
            StoreError: If a mistake names another turn or a pattern that does not exist.
        """
        when = _iso(now)
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")  # no edit, Redo or session review between the checks and the inserts
            turn = _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (turn_id,), "turn"))
            status = _one(conn, "SELECT status FROM session WHERE id = ?", (turn.session_id,), "session")["status"]
            if turn.role != "learner":
                msg = "Only the learner's own turns can be reviewed."
            elif turn.stamp != stamp or turn.text_final != text:
                msg = "That turn has changed, so its review was not saved."
            elif turn.reviewed_at is not None:
                msg = "That turn has already been reviewed."
            elif status not in _TURN_REVIEWABLE:
                msg = f"The session is {status}, so the review of this turn was not saved."
            else:
                msg = ""
            if msg:
                raise ConflictError(msg)
            if any(m.turn_id != turn_id for m in result.mistakes):
                msg = f"A mistake does not belong to turn {turn_id}."
                raise StoreError(msg)
            _insert_patterns(conn, result.new_patterns)
            for mistake in result.mistakes:
                _insert_mistake(conn, mistake, when)  # an unknown pattern fails the foreign key
            conn.execute(
                "UPDATE turn SET reviewed_at = ?, correct_uses = ? WHERE id = ?",
                (when, json.dumps(list(result.correct_uses)), turn_id),
            )
            return _turn(_one(conn, "SELECT * FROM turn WHERE id = ?", (turn_id,), "turn"))

    def record_review(
        self,
        session_id: int,
        result: ReviewResult,
        *,
        mastery_threshold: int = DEFAULT_MASTERY_THRESHOLD,
        now: datetime | None = None,
    ) -> list[Mistake]:
        """Store a finished review in one transaction, mark the session ``reviewed`` and return the mistakes.

        The session must be ``reviewing``. Re-running a review is safe: the session's earlier ``proposed``
        mistakes and correct-use rows are deleted first (decided mistakes stay, and so does everything found by a
        turn's review during the session), all in the same transaction as the inserts and the status change, so a
        crash leaves either the old state or the new one.

        New patterns are created with zero counts (an existing key is left alone); each mistake is stored as
        ``proposed`` and changes no counts. A correct use has no turn of its own, so its ``pattern_use`` row is
        stamped with the review time ``now``: it counts as after every mistake made before the review. Mastery is
        recomputed for the patterns touched.

        Raises:
            NotFoundError: If the session does not exist.
            ConflictError: If the session is not ``reviewing``.
            StoreError: If a mistake names a turn outside the session, or a mistake or correct use names a
                pattern that does not exist.
        """
        stamp = _iso(now)
        with self._tx() as conn:
            try:
                status = _session(_one(conn, "SELECT * FROM session WHERE id = ?", (session_id,), "session")).status
                if status != "reviewing":
                    msg = f"Session {session_id} is {status}; a review can only be stored while it is reviewing."
                    raise ConflictError(msg)
                own_turns = {r[0] for r in conn.execute("SELECT id FROM turn WHERE session_id = ?", (session_id,))}
                for proposed in result.mistakes:
                    if proposed.turn_id not in own_turns:
                        msg = f"Turn {proposed.turn_id} does not belong to session {session_id}."
                        raise StoreError(msg)
                earlier = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT pattern_key FROM pattern_use WHERE session_id = ? AND correct = 1",
                        (session_id,),
                    )
                ]
                conn.execute("DELETE FROM pattern_use WHERE session_id = ? AND correct = 1", (session_id,))
                conn.execute(
                    "DELETE FROM mistake WHERE status = 'proposed' "
                    "AND turn_id IN (SELECT id FROM turn WHERE session_id = ? AND reviewed_at IS NULL)",
                    (session_id,),
                )
                _insert_patterns(conn, result.new_patterns)
                ids = [_insert_mistake(conn, m, stamp) for m in result.mistakes]
                conn.executemany(
                    "INSERT INTO pattern_use (session_id, pattern_key, correct, created_at) VALUES (?, ?, 1, ?)",
                    [(session_id, key, stamp) for key in result.correct_uses],
                )
                for key in {*earlier, *result.correct_uses}:
                    _refresh_pattern(conn, key, mastery_threshold)
                conn.execute(
                    "UPDATE session SET status = 'reviewed', review_ended_at = ?, review_error = NULL, "
                    "review_model = COALESCE(?, review_model) WHERE id = ?",
                    (stamp, result.review_model, session_id),
                )
                return [_mistake(_one(conn, "SELECT * FROM mistake WHERE id = ?", (i,), "mistake")) for i in ids]
            except sqlite3.IntegrityError as error:
                msg = f"The review names an unknown pattern or turn: {error}"
                raise StoreError(msg) from error

    def list_mistakes(self, session_id: int, *, status: str | None = None) -> list[Mistake]:
        """Return a session's mistakes in turn order, optionally only those with ``status``."""
        sql = (
            "SELECT m.* FROM mistake m JOIN turn t ON t.id = m.turn_id WHERE t.session_id = ? "
            "AND (? IS NULL OR m.status = ?) ORDER BY t.idx, m.id"
        )
        with self._tx() as conn:
            return [_mistake(r) for r in conn.execute(sql, (session_id, status, status))]

    def patterns_seen_before(self, session_id: int) -> set[str]:
        """Return the pattern keys with an accepted mistake in a session started before the given one.

        These are the patterns that are "recurring" in that session's review. A mistake whose session was deleted but
        whose count was kept is included. An unknown session has none.
        """
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT DISTINCT m.pattern_key FROM session this "
                "JOIN session s ON (s.started_at, s.id) < (this.started_at, this.id) "
                "JOIN turn t ON t.session_id = s.id "
                "JOIN mistake m ON m.turn_id = t.id AND m.status = 'accepted' WHERE this.id = ? "
                "UNION SELECT u.pattern_key FROM session this "
                "JOIN pattern_use u ON u.session_id IS NULL AND u.correct = 0 AND u.created_at < this.started_at "
                "WHERE this.id = ?",
                (session_id, session_id),
            )
            return {r["pattern_key"] for r in rows}

    def get_mistake(self, mistake_id: int) -> Mistake:
        """Return a mistake.

        Raises:
            NotFoundError: If there is no such mistake.
        """
        with self._tx() as conn:
            return _mistake(_one(conn, "SELECT * FROM mistake WHERE id = ?", (mistake_id,), "mistake"))

    def set_mistake_status(
        self,
        mistake_id: int,
        status: Literal["accepted", "rejected"],
        *,
        mastery_threshold: int = DEFAULT_MASTERY_THRESHOLD,
    ) -> Mistake:
        """Accept or reject a mistake (the learner may change a decision) and update its pattern.

        Accepting adds an incorrect ``pattern_use`` row tied to the mistake, stamped with when the mistake was made
        (its turn's ``created_at``), not when the learner clicked; rejecting removes it. Counts, ``last_seen_at``
        and mastery are recomputed from the rows in time order in the same transaction, so undoing a decision on an
        old mistake never disturbs mastery. Repeating the current decision changes nothing.

        Raises:
            NotFoundError: If there is no such mistake.
            ConflictError: If the mistake's session is not ``reviewed`` and its turn was not reviewed during a session
                that is ``active``, ``ended`` or ``review_failed``.
            StoreError: If ``status`` is not ``accepted`` or ``rejected``.
        """
        if status not in _DECISIONS:
            msg = f"A decision is one of {', '.join(_DECISIONS)}, not {status!r}."
            raise StoreError(msg)
        with self._tx() as conn:
            mistake = _mistake(_one(conn, "SELECT * FROM mistake WHERE id = ?", (mistake_id,), "mistake"))
            found = _one(
                conn,
                "SELECT s.status, t.reviewed_at FROM session s JOIN turn t ON t.session_id = s.id WHERE t.id = ?",
                (mistake.turn_id,),
                "session",
            )
            session_status = found["status"]
            if session_status != "reviewed" and (found["reviewed_at"] is None or session_status not in _EDITABLE):
                msg = f"Mistakes can only be decided once the review is done; the session is {session_status}."
                raise ConflictError(msg)
            if mistake.status == status:
                return mistake
            conn.execute("UPDATE mistake SET status = ? WHERE id = ?", (status, mistake_id))
            if status == "accepted":
                conn.execute(
                    "INSERT INTO pattern_use (session_id, pattern_key, correct, mistake_id, created_at) "
                    "SELECT t.session_id, ?, 0, ?, t.created_at FROM turn t WHERE t.id = ?",
                    (mistake.pattern_key, mistake_id, mistake.turn_id),
                )
            else:
                conn.execute("DELETE FROM pattern_use WHERE mistake_id = ?", (mistake_id,))
            _refresh_pattern(conn, mistake.pattern_key, mastery_threshold)
            return _mistake(_one(conn, "SELECT * FROM mistake WHERE id = ?", (mistake_id,), "mistake"))

    # endregion

    # region Patterns

    def list_patterns(self, *, accepted_only: bool = False, category_key: str | None = None) -> list[Pattern]:
        """Return patterns ordered by key; ``accepted_only`` keeps those with at least one accepted mistake."""
        sql = (
            "SELECT * FROM pattern WHERE (? = 0 OR times_wrong > 0) AND (? IS NULL OR category_key = ?) "
            "ORDER BY pattern_key"
        )
        with self._tx() as conn:
            return [_pattern(r) for r in conn.execute(sql, (int(accepted_only), category_key, category_key))]

    def get_pattern(self, pattern_key: str) -> Pattern | None:
        """Return a pattern, or ``None`` if the key is unknown."""
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM pattern WHERE pattern_key = ?", (pattern_key,)).fetchone()
        return None if row is None else _pattern(row)

    def pattern_history(self, pattern_key: str) -> list[PatternUse]:
        """Return a pattern's uses, oldest first."""
        with self._tx() as conn:
            rows = conn.execute("SELECT * FROM pattern_use WHERE pattern_key = ? ORDER BY id", (pattern_key,))
            return [
                PatternUse(
                    r["id"], r["session_id"], r["pattern_key"], bool(r["correct"]), r["mistake_id"], r["created_at"]
                )
                for r in rows
            ]

    def latest_accepted_mistakes(self, pattern_keys: Iterable[str]) -> dict[str, Mistake]:
        """Return each asked pattern's latest accepted mistake, latest by when its turn was said (one query).

        Args:
            pattern_keys: The patterns to look up.

        Returns:
            The mistake per pattern key; a key with no accepted mistake is absent.
        """
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM mistake WHERE id IN (SELECT id FROM ("
                "SELECT m.id, ROW_NUMBER() OVER (PARTITION BY m.pattern_key "
                "ORDER BY t.created_at DESC, t.id DESC, m.id DESC) AS newest "
                "FROM mistake m JOIN turn t ON t.id = m.turn_id "
                "WHERE m.status = 'accepted' AND m.pattern_key IN (SELECT value FROM json_each(?))"
                ") WHERE newest = 1)",
                (json.dumps(list(pattern_keys)),),
            )
            return {r["pattern_key"]: _mistake(r) for r in rows}

    def patterns_with_kept_mistakes(self) -> set[str]:
        """Return the pattern keys that count a mistake of a deleted session, so they may have no example left."""
        with self._tx() as conn:
            rows = conn.execute("SELECT DISTINCT pattern_key FROM pattern_use WHERE session_id IS NULL AND correct = 0")
            return {r["pattern_key"] for r in rows}

    def recent_pattern_counts(self, limit: int = RECENT_SESSIONS) -> RecentPatternCounts:
        """Count accepted mistakes per pattern in each of the newest ``limit`` reviewed sessions (one query).

        Only sessions whose review state is ``reviewed`` count: one with a mistake still undecided would look like a
        session without mistakes. A reviewed session with no accepted mistake still takes one of the places.
        """
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT r.id, m.pattern_key, COUNT(m.id) AS n "
                "FROM (SELECT s.id FROM session s WHERE s.status = 'reviewed' AND NOT EXISTS ("
                "SELECT 1 FROM turn t JOIN mistake m ON m.turn_id = t.id "
                "WHERE t.session_id = s.id AND m.status = 'proposed') ORDER BY s.id DESC LIMIT ?) r "
                "LEFT JOIN turn t ON t.session_id = r.id "
                "LEFT JOIN mistake m ON m.turn_id = t.id AND m.status = 'accepted' "
                "GROUP BY r.id, m.pattern_key ORDER BY r.id",
                (limit,),
            ).fetchall()
        session_ids = tuple(dict.fromkeys(r["id"] for r in rows))
        counts: dict[str, list[int]] = {}
        for row in rows:
            if row["pattern_key"] is not None:
                counts.setdefault(row["pattern_key"], [0] * len(session_ids))[session_ids.index(row["id"])] = row["n"]
        return RecentPatternCounts(session_ids, {key: tuple(values) for key, values in counts.items()})

    def pattern_mistakes(self, pattern_key: str) -> list[PatternMistake]:
        """Return a pattern's accepted mistakes, newest turn first, each with its session and turn text."""
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT m.*, t.session_id, t.text_final FROM mistake m JOIN turn t ON t.id = m.turn_id "
                "WHERE m.pattern_key = ? AND m.status = 'accepted' "
                "ORDER BY t.created_at DESC, t.id DESC, m.id DESC",
                (pattern_key,),
            )
            found = []
            for row in rows:
                columns = dict(row)
                session_id, text = columns.pop("session_id"), columns.pop("text_final")
                found.append(PatternMistake(Mistake(**columns), session_id, text))
            return found

    def category_counts(self) -> dict[str, int]:
        """Return accepted mistakes per category key (FR4), kept counts included; categories with none are absent."""
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT category_key, SUM(times_wrong) AS n FROM pattern WHERE times_wrong > 0 "
                "GROUP BY category_key ORDER BY category_key"
            )
            return {r["category_key"]: r["n"] for r in rows}

    # endregion

    # region Connections

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection in one transaction (commit or roll back) and always close it.

        Every ``sqlite3.Error``, constraint failures included, leaves as a :class:`StoreError`.
        """
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA journal_mode = WAL")
                with conn:
                    yield conn
        except sqlite3.Error as error:
            msg = f"Database error in {self.path}: {error}"
            raise StoreError(msg) from error

    def _migrate(self) -> None:
        with self._tx() as conn:
            # Explicit BEGIN: Python opens no transaction before DDL, so a failing migration would half-apply.
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            current = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0
            if current > len(_MIGRATIONS):
                msg = f"The database is from a newer version (schema {current})."
                raise StoreError(msg)
            conn.create_function("is_catch_all", 1, _CATCH_ALL_KEYS.__contains__, deterministic=True)
            conn.create_function("wording_pattern_key", 2, wording_pattern_key, deterministic=True)
            conn.create_function("wording_pattern_description", 1, wording_pattern_description, deterministic=True)
            for version, statements in enumerate(_MIGRATIONS[current:], start=current + 1):
                for statement in statements:
                    conn.execute(statement)
                conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))

    def _first_with_status(self, status: SessionStatus) -> Session | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM session WHERE status = ? ORDER BY id LIMIT 1", (status,)).fetchone()
        return None if row is None else _session(row)

    # endregion


# endregion

# region Helpers


def _iso(now: datetime | None) -> str:
    return (now or datetime.now(UTC)).astimezone(UTC).isoformat()


def _one(conn: sqlite3.Connection, sql: str, params: tuple[object, ...], what: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(sql, params).fetchone()
    if row is None:
        msg = f"No such {what}."
        raise NotFoundError(msg)
    return row


def _deletable(conn: sqlite3.Connection, session_id: int, stamp: str | None) -> Session:
    """The session, if it may be deleted: not active, no review running, and started at ``stamp`` when given.

    A running review may be about to use a pattern which only this session has, so nothing is deleted meanwhile.
    """
    session = _session(_one(conn, "SELECT * FROM session WHERE id = ?", (session_id,), "session"))
    if session.status == "active":
        msg = f"Session {session_id} is still active, so it cannot be deleted. End it first."
        raise ConflictError(msg)
    if conn.execute("SELECT 1 FROM session WHERE status = 'reviewing'").fetchone() is not None:
        msg = "A review is running. Wait for it to finish before you delete a session."
        raise ConflictError(msg)
    if stamp is not None and session.started_at != stamp:
        msg = "The sessions have changed, so nothing was deleted. Go back to Home and try again."
        raise ConflictError(msg)
    return session


def _session(row: sqlite3.Row) -> Session:
    return Session(**dict(row))


def _turn(row: sqlite3.Row) -> Turn:
    columns = dict(row)
    used = columns.pop("correct_uses")
    if columns["role"] == "partner":  # the column keeps the markers, so that a replay is spoken the same way
        columns["spoken_text"] = columns["text_final"]
        columns["text_final"] = plain_text(columns["text_final"])
    return Turn(**columns, correct_uses=tuple(json.loads(used)) if used else ())


def _mistake(row: sqlite3.Row) -> Mistake:
    return Mistake(**dict(row))


def _pattern(row: sqlite3.Row) -> Pattern:
    return Pattern(**dict(row))


def _insert_patterns(conn: sqlite3.Connection, patterns: Sequence[NewPattern]) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO pattern (pattern_key, category_key, description_en, example_correct) "
        "VALUES (?, ?, ?, ?)",
        [(p.pattern_key, p.category_key, p.description_en, p.example_correct) for p in patterns],
    )


def _remove_findings(conn: sqlite3.Connection, turn_ids: Sequence[int], threshold: int) -> None:
    """Delete the turns' mistakes and the pattern uses tied to them, and count or delete the touched patterns."""
    ids = json.dumps(list(turn_ids))
    rows = conn.execute(
        "SELECT DISTINCT pattern_key FROM mistake WHERE turn_id IN (SELECT value FROM json_each(?))", (ids,)
    )
    touched = [r["pattern_key"] for r in rows]
    conn.execute(
        "DELETE FROM pattern_use WHERE mistake_id IN "
        "(SELECT id FROM mistake WHERE turn_id IN (SELECT value FROM json_each(?)))",
        (ids,),
    )
    conn.execute("DELETE FROM mistake WHERE turn_id IN (SELECT value FROM json_each(?))", (ids,))
    _prune_patterns(conn, touched, threshold)


def _prune_patterns(conn: sqlite3.Connection, keys: Iterable[str], threshold: int | None) -> None:
    """After rows were removed: count each pattern again (unless ``threshold`` is ``None``: its counts stay), and
    delete one left with no mistake and no use.
    """
    for key in keys:
        if threshold is not None:
            _refresh_pattern(conn, key, threshold)
        conn.execute(
            "DELETE FROM pattern WHERE pattern_key = ? "
            "AND NOT EXISTS (SELECT 1 FROM mistake WHERE pattern_key = pattern.pattern_key) "
            "AND NOT EXISTS (SELECT 1 FROM pattern_use WHERE pattern_key = pattern.pattern_key)",
            (key,),
        )


def _insert_mistake(conn: sqlite3.Connection, m: ProposedMistake, stamp: str) -> int:
    cursor = conn.execute(
        "INSERT INTO mistake (turn_id, original_span, corrected_span, corrected_sentence, category_key, "
        "pattern_key, explanation_en, confidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            m.turn_id,
            m.original_span,
            m.corrected_span,
            m.corrected_sentence,
            m.category_key,
            m.pattern_key,
            m.explanation_en,
            m.confidence,
            stamp,
        ),
    )
    return int(cursor.lastrowid or 0)


def _refresh_pattern(conn: sqlite3.Connection, key: str, threshold: int) -> None:
    """Recompute a pattern's counts, ``last_seen_at`` and ``mastered_at`` from its ``pattern_use`` rows.

    Rows are read in time order (``created_at``, then ``id``). ``last_seen_at`` is the time of the latest incorrect
    use; ``mastered_at`` is the time of the use that completed the current run of ``threshold`` correct uses after
    the last incorrect one, so it depends only on the rows, never on when this runs.
    """
    uses = conn.execute(
        "SELECT correct, created_at FROM pattern_use WHERE pattern_key = ? ORDER BY created_at, id", (key,)
    )
    wrong = right = run = 0
    last_wrong: str | None = None
    mastered_at: str | None = None
    for use in uses:
        if use["correct"]:
            right += 1
            run += 1
            if wrong > 0 and run == threshold:
                mastered_at = use["created_at"]
        else:
            wrong += 1
            run = 0
            last_wrong = use["created_at"]
            mastered_at = None
    conn.execute(
        "UPDATE pattern SET times_wrong = ?, times_right = ?, last_seen_at = ?, mastered_at = ? WHERE pattern_key = ?",
        (wrong, right, last_wrong, mastered_at, key),
    )


# endregion

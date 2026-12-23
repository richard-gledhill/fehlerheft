"""Tests for the review routes: run, decide, patterns, and the focus carried into the next session.

Covers: FR1, FR2.2, FR3, FR3.2, FR4, FR4.1, FR4.2, FR7.1, NFR1, NFR4, NFR5
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeChatModel, FakeSynthesizer, FakeTranscriber
from fastapi.testclient import TestClient

from fehlerheft import config, web
from fehlerheft.models import ModelError
from fehlerheft.store import NewPattern, Pattern, ProposedMistake, ReviewResult, Store
from fehlerheft.web.reviews import thread_runner

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": LOCAL}
HTMX = {**ORIGIN, "HX-Request": "true"}
OPENING = "Hallo! Was möchten Sie trinken?"
ANSWER = "Gern! Mit Milch?"
SENTENCE = "Gestern ich habe Kaffee getrunken."
PATTERN_KEY = "perfekt-sein-movement"
DESCRIPTION = "Verbs of movement form the Perfekt with 'sein'."


@dataclass
class Rig:
    client: TestClient
    store: Store
    model: FakeChatModel
    held: list[Callable[[], None]] = field(default_factory=list)
    hold: bool = False
    runner_error: Exception | None = None

    def run_held(self) -> None:
        while self.held:
            self.held.pop(0)()


@dataclass
class _SlowTranscriber(FakeTranscriber):
    """``load`` signals ``entered``, then waits (at most 5 s) for ``release``."""

    entered: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)

    def load(self) -> None:
        self.entered.set()
        self.release.wait(5)
        super().load()


@dataclass
class _UnloadFails(FakeChatModel):
    error: Exception = field(default_factory=lambda: ModelError("cannot unload"))

    def unload(self, model: str) -> None:
        raise self.error


@dataclass
class _Ordered(FakeChatModel):
    """Records every chat and unload call, in order, as ``chat:<model>`` and ``unload:<model>``."""

    events: list[str] = field(default_factory=list)

    def chat(self, messages: Any, **kwargs: Any) -> str:
        self.events.append(f"chat:{kwargs['model']}")
        return super().chat(messages, **kwargs)

    def unload(self, model: str) -> None:
        self.events.append(f"unload:{model}")
        super().unload(model)


def _rig(
    tmp_path: Path,
    model: FakeChatModel | None = None,
    synthesizer: FakeSynthesizer | None = None,
    transcriber: FakeTranscriber | None = None,
    **overrides: Any,
) -> Rig:
    settings = config.Settings(
        port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", cache_dir=tmp_path / "cache", **overrides
    )
    store = Store(tmp_path / "data" / "test.db")
    held: list[Callable[[], None]] = []
    rig: Rig | None = None

    def runner(job: Callable[[], None]) -> None:
        if rig is not None and rig.runner_error is not None:
            raise rig.runner_error
        if rig is not None and rig.hold:
            held.append(job)
        else:
            job()

    chat_model = model or FakeChatModel()
    client = TestClient(
        web.create_app(settings, store, chat_model, runner, transcriber=transcriber, synthesizer=synthesizer),
        base_url=LOCAL,
    )
    rig = Rig(client, store, chat_model, held)
    return rig


def _sql(rig: Rig, sql: str, *params: object) -> None:
    """Change the database behind the store's back, to reach states the app itself cannot produce."""
    with closing(sqlite3.connect(rig.store.path)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(sql, params)


def _pattern(store: Store, key: str) -> Pattern:
    pattern = store.get_pattern(key)
    assert pattern is not None
    return pattern


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return _rig(tmp_path)


def _item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "original_span": "habe",
        "corrected_span": "bin",
        "corrected_sentence": "Gestern bin ich gegangen.",
        "category_key": "perfekt_auxiliary",
        "pattern_key": PATTERN_KEY,
        "pattern_description": DESCRIPTION,
        "example_correct": "Ich bin nach Hause gefahren.",
        "explanation_en": "Movement verbs take sein.",
        "confidence": 0.9,
    }
    item.update(overrides)
    return item


def _reply(*items: dict[str, Any], correct_uses: tuple[str, ...] = ()) -> str:
    return json.dumps({"mistakes": list(items), "correct_uses": list(correct_uses)})


def _ended(rig: Rig, text: str = SENTENCE) -> int:
    """Start a session, take one typed turn, end it and return its id."""
    rig.model.queue(OPENING)
    response = rig.client.post(
        "/sessions", data={"level": "A2", "scenario": "cafe", "recasts": "true"}, headers=ORIGIN, follow_redirects=False
    )
    session_id = int(response.headers["location"].rsplit("/", 1)[1])
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": text}, headers=ORIGIN)
    rig.client.post(f"/sessions/{session_id}/end", headers=ORIGIN)
    return session_id


def _review(rig: Rig, session_id: int, *replies: str | Exception) -> Any:
    rig.model.queue(*replies)
    return rig.client.post(f"/sessions/{session_id}/review", headers=ORIGIN, follow_redirects=False)


def _seed_pattern(store: Store, key: str, *, wrong: int = 1) -> None:
    """Store a pattern with ``wrong`` accepted mistakes through an earlier reviewed session."""
    session = store.start_session(level="A2", scenario_key=None, live_model="live")
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.")
    store.end_session(session.id)
    store.set_session_status(session.id, "reviewing", expected="ended")
    mistakes = [
        ProposedMistake(turn.id, "habe", "bin", "Ich bin gegangen.", "perfekt_auxiliary", key, "sein", 0.9)
        for _ in range(wrong)
    ]
    pattern = NewPattern(key, "perfekt_auxiliary", f"Description of {key}.", f"Beispiel {key}.")
    for stored in store.record_review(session.id, ReviewResult(mistakes, [pattern])):
        store.set_mistake_status(stored.id, "accepted")


# endregion

# region POST /sessions/{id}/review


def test_review_full_session_accept_counts_and_next_prompt_has_focus(rig: Rig) -> None:
    session_id = _ended(rig)
    rig.client.patch(
        f"/turns/{rig.store.list_turns(session_id)[1].id}", data={"text": SENTENCE}, headers=HTMX
    )  # last edit, same text

    response = _review(rig, session_id, _reply(_item()))

    assert response.status_code == 303
    assert response.headers["location"] == f"/sessions/{session_id}/review"
    assert rig.store.get_session(session_id).status == "reviewed"
    page = rig.client.get(f"/sessions/{session_id}/review").text
    assert "Gestern ich <mark>habe</mark> Kaffee getrunken." in page
    assert 'Gestern <mark class="fix">bin</mark> ich gegangen.' in page
    assert "Perfekt auxiliary" in page
    assert "Movement verbs take sein." in page
    assert "The review took" in page
    session = rig.store.get_session(session_id)
    assert session.review_started_at is not None
    assert session.review_ended_at is not None
    assert datetime.fromisoformat(session.review_ended_at) >= datetime.fromisoformat(session.review_started_at)
    (mistake,) = rig.store.list_mistakes(session_id)

    decided = rig.client.patch(f"/mistakes/{mistake.id}", data={"status": "accepted"}, headers=HTMX)

    assert decided.status_code == 200
    assert "Accepted" in decided.text
    assert _pattern(rig.store, PATTERN_KEY).times_wrong == 1
    assert rig.store.category_counts() == {"perfekt_auxiliary": 1}

    rig.model.queue(OPENING)
    rig.client.post("/sessions", data={"level": "A2", "scenario": "cafe"}, headers=ORIGIN)

    active = rig.store.active_session()
    assert active is not None
    new_id = active.id
    assert rig.store.session_focus(new_id) == [PATTERN_KEY]
    assert DESCRIPTION in rig.model.calls[-1].messages[0]["content"]
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{new_id}/turns", data={"text": "Hallo"}, headers=ORIGIN)
    assert DESCRIPTION in rig.model.calls[-1].messages[0]["content"]  # each turn's prompt uses the stored focus


def test_review_decision_toggle_moves_pattern_and_category_counts(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    (mistake,) = rig.store.list_mistakes(session_id)

    rig.client.patch(f"/mistakes/{mistake.id}", data={"status": "accepted"}, headers=HTMX)
    accepted = (_pattern(rig.store, PATTERN_KEY).times_wrong, rig.store.category_counts())
    rig.client.patch(f"/mistakes/{mistake.id}", data={"status": "rejected"}, headers=HTMX)
    rejected = (_pattern(rig.store, PATTERN_KEY).times_wrong, rig.store.category_counts())
    rig.client.patch(f"/mistakes/{mistake.id}", data={"status": "accepted"}, headers=HTMX)
    accepted_again = (_pattern(rig.store, PATTERN_KEY).times_wrong, rig.store.category_counts())

    assert accepted == (1, {"perfekt_auxiliary": 1})
    assert rejected == (0, {})
    assert accepted_again == accepted


def test_review_htmx_start_redirects_with_header(rig: Rig) -> None:
    session_id = _ended(rig)
    rig.model.queue(_reply())

    response = rig.client.post(f"/sessions/{session_id}/review", headers=HTMX)

    assert response.status_code == 204
    assert response.headers["HX-Redirect"] == f"/sessions/{session_id}/review"


def test_review_edit_refused_during_and_after(rig: Rig) -> None:
    session_id = _ended(rig)
    turn = rig.store.list_turns(session_id)[1]
    rig.hold = True
    _review(rig, session_id)

    during = rig.client.patch(f"/turns/{turn.id}", data={"text": "Neu"}, headers=HTMX)
    rig.model.queue(_reply())
    rig.run_held()
    after = rig.client.patch(f"/turns/{turn.id}", data={"text": "Neu"}, headers=HTMX)

    assert during.status_code == after.status_code == 409
    assert rig.store.list_turns(session_id)[1].text_final == SENTENCE


def test_review_failure_shows_reason_and_retry_replaces_it(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, ModelError("Ollama is not running"), ModelError("Ollama is not running"))

    session = rig.store.get_session(session_id)
    page = rig.client.get(f"/sessions/{session_id}/review").text
    assert session.status == "review_failed"
    assert "Ollama is not running" in page
    assert "Try the review again" in page
    assert "hx-trigger" not in page

    _review(rig, session_id, _reply(_item()))

    assert rig.store.get_session(session_id).status == "reviewed"
    assert len(rig.store.list_mistakes(session_id)) == 1


def test_review_unexpected_crash_marks_failed(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _ended(rig)

    def boom(*args: object, **kwargs: object) -> None:
        msg = "secret internals"
        raise RuntimeError(msg)

    monkeypatch.setattr("fehlerheft.web.reviews.review.review_session", boom)
    _review(rig, session_id)

    session = rig.store.get_session(session_id)
    assert session.status == "review_failed"
    assert "secret internals" not in (session.review_error or "")


def test_review_second_start_refused_while_running(rig: Rig) -> None:
    first = _ended(rig)
    second = _ended(rig)
    rig.hold = True
    _review(rig, first)

    again = rig.client.post(f"/sessions/{first}/review", headers=ORIGIN)
    other = rig.client.post(f"/sessions/{second}/review", headers=ORIGIN)

    assert again.status_code == other.status_code == 409
    assert "already running" in other.text
    assert rig.store.get_session(second).status == "ended"


def test_review_refused_while_another_session_active(rig: Rig) -> None:
    ended = _ended(rig)
    rig.model.queue(OPENING)
    rig.client.post("/sessions", data={"level": "A2", "scenario": ""}, headers=ORIGIN)

    response = rig.client.post(f"/sessions/{ended}/review", headers=ORIGIN)

    assert response.status_code == 409
    assert "End your current session" in response.text
    assert rig.store.get_session(ended).status == "ended"


def test_review_new_session_refused_during_review(rig: Rig) -> None:
    session_id = _ended(rig)
    rig.hold = True
    _review(rig, session_id)

    response = rig.client.post("/sessions", data={"level": "A2", "scenario": ""}, headers=ORIGIN)

    assert response.status_code == 409
    assert "review is still running" in response.text


def test_review_not_started_for_reviewed_or_unknown_session(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply())

    again = rig.client.post(f"/sessions/{session_id}/review", headers=ORIGIN)
    unknown = rig.client.post("/sessions/999/review", headers=ORIGIN)

    assert again.status_code == 409
    assert unknown.status_code == 404


def test_review_correct_uses_follow_stored_focus_after_ranking_change(rig: Rig) -> None:
    _seed_pattern(rig.store, "alpha", wrong=1)
    session_id = _ended(rig)
    assert rig.store.session_focus(session_id) == ["alpha"]
    _seed_pattern(rig.store, "beta", wrong=5)  # now ranks above alpha, after the session started

    _review(rig, session_id, _reply(correct_uses=("alpha", "beta")))

    assert _pattern(rig.store, "alpha").times_right == 1
    assert _pattern(rig.store, "beta").times_right == 0


def test_review_interrupted_review_failed_on_app_start(tmp_path: Path) -> None:
    store = Store(tmp_path / "data" / "test.db")
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.end_session(session.id)
    store.set_session_status(session.id, "reviewing", expected="ended")

    settings = config.Settings(
        port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", cache_dir=tmp_path / "cache"
    )
    client = TestClient(web.create_app(settings, store, FakeChatModel()), base_url=LOCAL)

    assert store.get_session(session.id).status == "review_failed"
    page = client.get(f"/sessions/{session.id}/review").text
    assert "interrupted" in page
    assert "Try the review again" in page


@pytest.mark.parametrize(
    ("review_model", "unloaded"), [("big-review", ["gemma4:12b", "big-review"]), ("gemma4:12b", [])]
)
def test_review_unloads_models_only_when_they_differ(tmp_path: Path, review_model: str, unloaded: list[str]) -> None:
    rig = _rig(tmp_path, live_model="gemma4:12b", review_model=review_model)
    session_id = _ended(rig)

    _review(rig, session_id, _reply())

    assert rig.model.unloaded == unloaded
    assert rig.model.calls[-1].model == review_model


def test_review_live_model_unloaded_before_first_review_call(tmp_path: Path) -> None:
    model = _Ordered()
    rig = _rig(tmp_path, model, live_model="live-m", review_model="review-m")
    session_id = _ended(rig)
    model.events.clear()  # the session's own chat calls came before the review

    _review(rig, session_id, _reply())

    assert model.events == ["unload:live-m", "chat:review-m", "unload:review-m"]


@pytest.mark.parametrize("fails", [False, True])
def test_review_unloads_review_model_before_session_leaves_reviewing(tmp_path: Path, fails: bool) -> None:
    # Once the session is `reviewed` a new session may warm up the live model, so the review model must be gone first.
    statuses: list[str] = []
    holder: list[Rig] = []

    class Watching(_Ordered):
        def unload(self, model: str) -> None:
            if model == "review-m":
                statuses.append(holder[0].store.list_sessions()[0].status)
            super().unload(model)

    rig = _rig(tmp_path, Watching(), live_model="live-m", review_model="review-m")
    holder.append(rig)
    session_id = _ended(rig)

    _review(rig, session_id, ModelError("review model down") if fails else _reply())

    assert statuses == ["reviewing"]
    assert rig.store.get_session(session_id).status == ("review_failed" if fails else "reviewed")


def test_start_review_returns_before_warm_up_finishes(tmp_path: Path) -> None:
    transcriber = _SlowTranscriber()
    rig = _rig(tmp_path, transcriber=transcriber, live_model="live-m", review_model="review-m")
    session_id = _ended(rig)
    assert transcriber.entered.wait(5)  # the warm-up is inside its Whisper load
    rig.hold = True

    response = _review(rig, session_id, _reply())

    # The request answered at once: the join on the warm-up belongs to the review job, which is still held.
    assert response.status_code == 303
    assert not transcriber.release.is_set()
    assert rig.store.get_session(session_id).status == "reviewing"
    job = threading.Thread(target=rig.run_held)
    job.start()
    job.join(0.3)
    assert job.is_alive()  # the job waits for the warm-up before it unloads anything
    assert rig.model.unloaded == []
    transcriber.release.set()
    job.join(5)

    assert rig.store.get_session(session_id).status == "reviewed"
    assert rig.model.loaded == []  # the cancelled warm-up never loaded the live model
    assert rig.model.unloaded == ["live-m", "review-m"]


@pytest.mark.parametrize("error", [ModelError("cannot unload"), RuntimeError("socket closed")])
def test_review_unload_failure_does_not_stop_review(tmp_path: Path, error: Exception) -> None:
    rig = _rig(tmp_path, _UnloadFails(error=error), live_model="a", review_model="b")
    session_id = _ended(rig)

    _review(rig, session_id, _reply())

    assert rig.store.get_session(session_id).status == "reviewed"


def test_review_runner_failure_marks_review_failed(rig: Rig) -> None:
    session_id = _ended(rig)
    rig.runner_error = RuntimeError("can't start new thread")

    response = _review(rig, session_id)

    session = rig.store.get_session(session_id)
    assert response.status_code == 303
    assert session.status == "review_failed"
    assert "could not be started" in (session.review_error or "")
    assert "can't start new thread" not in (session.review_error or "")


# endregion

# region GET /sessions/{id}/review


def test_show_review_polls_while_running_and_stops_when_done(rig: Rig) -> None:
    session_id = _ended(rig)
    rig.hold = True
    _review(rig, session_id)

    running = rig.client.get(f"/sessions/{session_id}/review", headers=HTMX).text
    rig.model.queue(_reply())
    rig.run_held()
    done = rig.client.get(f"/sessions/{session_id}/review", headers=HTMX).text

    assert 'hx-trigger="every 2s"' in running
    assert "review is running" in running
    assert "hx-trigger" not in done
    assert "No mistakes were found" in done
    assert "<html" not in done


def test_show_review_unreviewed_session_points_to_transcript(rig: Rig) -> None:
    session_id = _ended(rig)

    page = rig.client.get(f"/sessions/{session_id}/review").text

    assert "has not been reviewed yet" in page
    assert f"/sessions/{session_id}" in page


def test_show_review_escapes_model_output(rig: Rig) -> None:
    session_id = _ended(rig, "Ich <b>habe</b> Hunger.")
    item = _item(
        original_span="<b>habe</b>",
        corrected_sentence="<script>alert(1)</script>",
        explanation_en="<img src=x onerror=alert(1)>",
    )
    _review(rig, session_id, _reply(item))

    page = rig.client.get(f"/sessions/{session_id}/review").text

    assert "<script>alert(1)" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<img" not in page
    assert "<b>habe</b>" not in page
    assert "&lt;b&gt;habe&lt;/b&gt;" in page


def test_show_review_span_not_in_text_still_shown(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    (mistake,) = rig.store.list_mistakes(session_id)
    turn = rig.store.get_turn(mistake.turn_id)
    assert turn.text_final == SENTENCE
    _sql(rig, "UPDATE mistake SET original_span = 'xyz' WHERE id = ?", mistake.id)  # cannot happen via the app

    page = rig.client.get(f"/sessions/{session_id}/review").text

    assert "The part to change: <mark>xyz</mark>" in page


def test_show_review_category_missing_from_language_data_uses_key(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    (mistake,) = rig.store.list_mistakes(session_id)
    _sql(rig, "UPDATE mistake SET category_key = 'retired_category' WHERE id = ?", mistake.id)

    page = rig.client.get(f"/sessions/{session_id}/review").text

    assert "retired_category" in page


# endregion

# region Review page: groups, tiles, finish and side panel

TWICE = "Ich ich habe ein Haus und ein Auto."
NAME = "Verbs of movement"
"""The start of DESCRIPTION, before the apostrophes that a page escapes."""


def _two(rig: Rig) -> int:
    """A reviewed session with two mistakes in its one turn."""
    session_id = _ended(rig)
    second = _item(
        original_span="Kaffee",
        corrected_span="Tee",
        corrected_sentence="Gestern ich habe Tee getrunken.",
        pattern_key="vocabulary-tee",
        pattern_description="Say Tee.",
    )
    _review(rig, session_id, _reply(_item(corrected_sentence="Gestern ich bin Kaffee getrunken."), second))
    return session_id


def _page(rig: Rig, session_id: int) -> str:
    return rig.client.get(f"/sessions/{session_id}/review").text


def _decide(rig: Rig, mistake_id: int, status: str) -> str:
    response = rig.client.patch(f"/mistakes/{mistake_id}", data={"status": status}, headers=HTMX)
    assert response.status_code == 200
    return str(response.text)


def _part(html: str, element_id: str) -> str:
    """The markup from the element with ``element_id`` to the next element that is swapped on its own."""
    start = html.index(f'id="{element_id}"')
    ends = [html.find(f'id="{other}"', start + 1) for other in _SWAPPED]
    return html[start : min([e for e in ends if e > 0], default=len(html))]


_SWAPPED = ("review-finish", "review-tiles", "next-conversation", "review-announce", "to-review-badge")


def test_show_review_two_mistakes_share_one_sentence_group(rig: Rig) -> None:
    session_id = _two(rig)

    page = _page(rig, session_id)

    assert page.count('class="review-group card"') == 1
    assert page.count("Gestern ich <mark>habe</mark> <mark>Kaffee</mark> getrunken.") == 1
    for mistake in rig.store.list_mistakes(session_id):
        assert f'id="mistake-{mistake.id}"' in page
        assert f'id="decide-{mistake.id}-accepted"' in page
        assert f'id="decide-{mistake.id}-rejected"' in page
    assert NAME in page
    assert "Say Tee." in page
    assert "hx-swap-oob" not in page


def test_show_review_repeated_span_marks_corrected_occurrence(rig: Rig) -> None:
    session_id = _ended(rig, TWICE)
    item = _item(original_span="ein", corrected_span="eine", corrected_sentence="Ich ich habe ein Haus und eine Auto.")
    _review(rig, session_id, _reply(item))

    page = _page(rig, session_id)

    assert "Ich ich habe ein Haus und <mark>ein</mark> Auto." in page
    assert 'Ich ich habe ein Haus und <mark class="fix">eine</mark> Auto.' in page


def test_show_review_span_missing_from_correction_is_not_marked(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item(corrected_sentence="Ganz anders.")))

    page = _page(rig, session_id)

    assert "Ganz anders." in page
    assert 'class="fix"' not in page


@pytest.mark.parametrize(("earlier", "recurring"), [("accepted", True), ("rejected", False)])
def test_show_review_recurring_needs_earlier_accepted_mistake(rig: Rig, earlier: str, recurring: bool) -> None:
    # Either way the pattern exists before the second review: only an accepted mistake makes it recurring.
    first = _ended(rig)
    _review(rig, first, _reply(_item()))
    _decide(rig, rig.store.list_mistakes(first)[0].id, earlier)
    second = _ended(rig)
    _review(rig, second, _reply(_item()))

    page = _page(rig, second)

    assert ("Recurring" in page) is recurring
    assert ("1 recurring" in page) is recurring


def test_show_review_recurring_ignores_the_session_itself(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    _decide(rig, rig.store.list_mistakes(session_id)[0].id, "accepted")

    assert "Recurring" not in _page(rig, session_id)


def test_show_review_finish_disabled_with_reason_while_proposed(rig: Rig) -> None:
    session_id = _two(rig)

    page = _page(rig, session_id)

    finish = _part(page, "review-finish")
    assert re.search(r"<button[^>]*disabled[^>]*>", finish)
    assert "Accept or reject 2 more mistakes to finish." in finish
    assert "Mistakes to decide" in page


def test_show_review_without_mistakes_can_be_finished(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply())

    finish = _part(_page(rig, session_id), "review-finish")

    assert re.search(r'<a [^>]*href="http://127.0.0.1:8765/"[^>]*>', finish)
    assert "disabled" not in finish


def test_decide_mistake_refreshes_tiles_finish_preview_and_badge(rig: Rig) -> None:
    session_id = _two(rig)
    first, second = rig.store.list_mistakes(session_id)

    one = _decide(rig, first.id, "accepted")

    assert one.lstrip().startswith(f'<li id="mistake-{first.id}"')
    assert f'id="mistake-{second.id}"' not in one
    for element_id in ("review-finish", "review-tiles", "next-conversation", "to-review-badge"):
        assert re.search(rf'id="{element_id}"[^>]*hx-swap-oob="true"', one)
    assert "Accept or reject 1 more mistake to finish." in _part(one, "review-finish")
    assert NAME in _part(one, "next-conversation")
    assert "Accepted: Verbs of movement form the Perfekt with &#39;sein&#39;. 1 mistake left to decide." in one

    last = _decide(rig, second.id, "rejected")

    assert "<button" not in _part(last, "review-finish")
    assert "Say Tee." not in _part(last, "next-conversation")
    assert re.search(r'id="to-review-badge"[^>]*></span>', last)


def test_decide_mistake_changed_decision_updates_preview(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    (mistake,) = rig.store.list_mistakes(session_id)

    accepted = _decide(rig, mistake.id, "accepted")
    rejected = _decide(rig, mistake.id, "rejected")

    assert NAME in _part(accepted, "next-conversation")
    assert NAME not in _part(rejected, "next-conversation")
    assert re.search(rf'id="decide-{mistake.id}-rejected"[^>]*aria-pressed="true"', rejected)


@pytest.mark.parametrize(
    ("keep", "note"), [(False, "recordings were deleted"), (True, "recordings are kept")], ids=["deleted", "kept"]
)
def test_show_review_says_what_happened_to_recordings(tmp_path: Path, keep: bool, note: str) -> None:
    rig, session_id, _, _ = _voice_session(tmp_path, keep=keep)
    _sql(rig, "UPDATE turn SET input_mode = 'voice' WHERE role = 'learner'")
    _review(rig, session_id, _reply())

    assert note in _page(rig, session_id)


def test_show_review_overlapping_spans_share_one_mark(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item(original_span="ich habe"), _item(pattern_key="other-pattern")))

    page = _page(rig, session_id)

    assert "Gestern <mark>ich habe</mark> Kaffee getrunken." in page


def test_show_review_empty_span_and_deletion_mark_nothing(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    (mistake,) = rig.store.list_mistakes(session_id)
    _sql(rig, "UPDATE mistake SET original_span = '', corrected_span = '' WHERE id = ?", mistake.id)

    page = _page(rig, session_id)

    assert "Gestern bin ich gegangen." in page
    assert 'class="fix"' not in page


def test_show_review_unreadable_scenarios_leave_out_title(rig: Rig, tmp_path: Path) -> None:
    session_id = _ended(rig)
    override = tmp_path / "config" / "languages" / "de"
    override.mkdir(parents=True)
    (override / "scenarios.toml").write_text("not toml [", encoding="utf-8")

    page = _page(rig, session_id)

    assert "Level A2" in page
    assert "Ordering at a café" not in page


def test_show_review_header_names_scenario_and_level(rig: Rig) -> None:
    session_id = _ended(rig)

    page = _page(rig, session_id)

    assert re.search(r"Session \d+ review", page)
    assert "Level A2" in page
    assert "Ordering at a café" in page


# endregion

# region PATCH /mistakes/{id}


def test_decide_mistake_invalid_status_is_422(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    (mistake,) = rig.store.list_mistakes(session_id)

    response = rig.client.patch(f"/mistakes/{mistake.id}", data={"status": "proposed"}, headers=HTMX)

    assert response.status_code == 422
    assert rig.store.get_mistake(mistake.id).status == "proposed"


def test_decide_mistake_before_review_done_is_409(rig: Rig) -> None:
    session_id = _ended(rig)
    _review(rig, session_id, _reply(_item()))
    (mistake,) = rig.store.list_mistakes(session_id)
    _sql(rig, "UPDATE session SET status = 'reviewing' WHERE id = ?", session_id)

    response = rig.client.patch(f"/mistakes/{mistake.id}", data={"status": "accepted"}, headers=HTMX)

    assert response.status_code == 409


def test_decide_mistake_unknown_is_404(rig: Rig) -> None:
    response = rig.client.patch("/mistakes/999", data={"status": "accepted"}, headers=HTMX)

    assert response.status_code == 404


# endregion

# region GET /patterns


def test_patterns_page_shows_category_totals_and_pattern_rows(rig: Rig) -> None:
    _seed_pattern(rig.store, "alpha", wrong=2)
    _seed_pattern(rig.store, "beta", wrong=1)

    page = rig.client.get("/patterns").text

    assert "<td>3</td>" in page  # the category total
    assert "Description of alpha." in page
    assert "Beispiel beta." in page
    assert page.index("alpha") < page.index("beta")  # most wrong first
    assert "Not yet" in page


def test_patterns_page_empty_says_so(rig: Rig) -> None:
    page = rig.client.get("/patterns").text

    assert "Nothing yet" in page


def test_patterns_page_shows_mastered(rig: Rig) -> None:
    _seed_pattern(rig.store, "alpha")
    for _ in range(3):
        session_id = _ended(rig)
        rig.store.set_session_focus(session_id, ["alpha"])
        _review(rig, session_id, _reply(correct_uses=("alpha",)))

    page = rig.client.get("/patterns").text

    assert "<td>Yes</td>" in page


# endregion

# region GET /


def test_start_page_links_waiting_and_reviewed_sessions(rig: Rig) -> None:
    ended = _ended(rig)
    failed = _ended(rig)
    _review(rig, failed, ModelError("down"), ModelError("down"))
    reviewed = _ended(rig)
    _review(rig, reviewed, _reply())

    page = rig.client.get("/").text

    assert f'/sessions/{ended}"' in page
    assert f'/sessions/{failed}/review"' in page
    assert f'/sessions/{reviewed}/review"' in page
    assert '/patterns"' in page


# endregion

# region thread_runner


def test_thread_runner_runs_job_on_another_thread() -> None:
    done = threading.Event()
    names: list[str] = []

    def job() -> None:
        names.append(threading.current_thread().name)
        done.set()

    thread_runner(job)

    assert done.wait(timeout=5)
    assert names == ["fehlerheft-review"]


# endregion


# region Audio lifetime


def _voice_session(tmp_path: Path, *, keep: bool) -> tuple[Rig, int, Path, Path]:
    """An ended session with one recording and one partner file; returns the rig, the id and the two folders."""
    rig = _rig(tmp_path)
    session_id = _ended(rig)
    rig.store.update_profile(keep_audio=keep)  # after the start form, which saves the setting itself
    work = tmp_path / "cache" / "audio" / f"session-{session_id}"
    work.mkdir(parents=True)
    (work / "rec-0123456789abcdef.wav").write_bytes(b"RIFF")
    (work / f"reply-{session_id}.wav").write_bytes(b"RIFF")
    with closing(sqlite3.connect(rig.store.path)) as conn, conn:
        conn.execute("UPDATE turn SET audio_path = 'rec-0123456789abcdef.wav' WHERE role = 'learner'")
        conn.execute("UPDATE turn SET audio_path = ? WHERE role = 'partner'", (f"reply-{session_id}.wav",))
    return rig, session_id, work, tmp_path / "data" / "audio" / f"session-{session_id}"


@pytest.mark.parametrize("keep", [True, False])
def test_start_review_partner_audio_deleted_whatever_keep(tmp_path: Path, keep: bool) -> None:
    # Partner audio is made by the real spoken-reply path and is deleted at review start whatever keep_audio says.
    rig = _rig(tmp_path, synthesizer=FakeSynthesizer())
    session_id = _ended(rig)
    rig.store.update_profile(keep_audio=keep)
    work = tmp_path / "cache" / "audio" / f"session-{session_id}"
    assert sorted(p.name for p in work.iterdir()) == [
        f"reply-{t.id}.wav" for t in rig.store.list_turns(session_id) if t.role == "partner"
    ]

    _review(rig, session_id, _reply())

    assert not work.exists()
    assert not (tmp_path / "data" / "audio" / f"session-{session_id}").exists()
    assert [t.audio_path for t in rig.store.list_turns(session_id) if t.role == "partner"] == [None, None]


def test_start_review_keep_off_deletes_recordings(tmp_path: Path) -> None:
    rig, session_id, work, kept = _voice_session(tmp_path, keep=False)

    _review(rig, session_id, _reply())

    assert not work.exists()
    assert not kept.exists()
    assert {t.audio_path for t in rig.store.list_turns(session_id)} == {None}


def test_start_review_keep_on_keeps_recordings(tmp_path: Path) -> None:
    rig, session_id, work, kept = _voice_session(tmp_path, keep=True)

    _review(rig, session_id, _reply())

    assert not work.exists()
    assert [p.name for p in kept.iterdir()] == ["rec-0123456789abcdef.wav"]
    turns = rig.store.list_turns(session_id)
    assert [t.audio_path for t in turns if t.role == "learner"] == ["rec-0123456789abcdef.wav"]
    assert [t.audio_path for t in turns if t.role == "partner"] == [None, None]
    assert rig.client.get(f"/turns/{turns[1].id}/audio").status_code == 200  # replayable from the kept folder


def test_start_review_audio_cleanup_crash_marks_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig, session_id, _, _ = _voice_session(tmp_path, keep=False)

    def boom(*args: object, **kwargs: object) -> None:
        msg = "boom"
        raise RuntimeError(msg)

    monkeypatch.setattr("fehlerheft.web.reviews.audio.finish_session", boom)
    _review(rig, session_id, _reply())

    session = rig.store.get_session(session_id)
    assert session.status == "review_failed"
    assert "boom" not in (session.review_error or "")


def test_end_session_keeps_audio(tmp_path: Path) -> None:
    rig, session_id, work, _ = _voice_session(tmp_path, keep=False)

    assert rig.store.get_session(session_id).status == "ended"
    assert len(list(work.iterdir())) == 2
    assert all(t.audio_path for t in rig.store.list_turns(session_id))


# endregion

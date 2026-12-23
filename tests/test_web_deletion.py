"""Tests for deleting a session: the confirmation page and the deletion.

Covers: FR4, FR4.1, NFR1, NFR8
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeChatModel, FakeSynthesizer
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from fehlerheft import config, web
from fehlerheft.audio import AudioDirs
from fehlerheft.store import NewPattern, ProposedMistake, ReviewResult, Store

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": LOCAL}
REC = "rec-0123456789abcdef.webm"


@dataclass
class Rig:
    app: FastAPI
    client: TestClient
    store: Store
    model: FakeChatModel
    dirs: AudioDirs

    def session(self, status: str = "ended", *, spoken: bool = False) -> int:
        """A session in ``status`` with one learner turn; a reviewed one has an accepted mistake."""
        session = self.store.start_session(level="A2", scenario_key="cafe", live_model="m")
        turn = self.store.add_turn(
            session.id, role="learner", text="Ich habe gegangen.", audio_path=REC if spoken else None
        )
        if status == "active":
            return session.id
        self.store.end_session(session.id)
        if status == "ended":
            return session.id
        self.store.set_session_status(session.id, "reviewing", expected="ended")
        if status == "reviewed":
            mistake = ProposedMistake(turn.id, "habe", "bin", "Ich bin gegangen.", "perfekt_auxiliary", "p", "why", 0.9)
            pattern = NewPattern("p", "perfekt_auxiliary", "Perfekt with sein", "Ich bin gegangen.")
            (stored,) = self.store.record_review(session.id, ReviewResult(mistakes=[mistake], new_patterns=[pattern]))
            self.store.set_mistake_status(stored.id, "accepted")
        return session.id

    def audio(self, session_id: int) -> list[Path]:
        """Put a recording in the session's working and kept folders."""
        files = [root / f"session-{session_id}" / REC for root in (self.dirs.work, self.dirs.kept)]
        for file in files:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"x")
        return files

    def delete(self, session_id: int, stamp: str | None = None, counts: str = "remove") -> Response:
        """Post the deletion as the confirmation page would, unless ``stamp`` is given."""
        if stamp is None:
            stamp = self.store.get_session(session_id).started_at
        return self.client.post(
            f"/sessions/{session_id}/delete",
            data={"stamp": stamp, "counts": counts},
            headers=ORIGIN,
            follow_redirects=False,
        )


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    settings = config.Settings(
        port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", mastery_threshold=4
    )
    store = Store(tmp_path / "data" / "test.db")
    model = FakeChatModel()
    dirs = AudioDirs(tmp_path / "work", tmp_path / "kept")
    app = web.create_app(settings, store, model, audio_dirs=dirs)
    return Rig(app, TestClient(app, base_url=LOCAL, raise_server_exceptions=False), store, model, dirs)


def _lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every recording impossible to delete, as Windows does while one is played."""
    real = os.unlink

    def unlink(path: str, *args: Any, **kwargs: Any) -> None:
        if os.path.basename(path) == REC:
            msg = "in use"
            raise PermissionError(msg)
        real(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", unlink)


# endregion

# region Public API

# region confirm_delete


def test_confirm_delete_shows_what_goes(rig: Rig) -> None:
    session_id = rig.session("reviewed", spoken=True)

    response = rig.client.get(f"/sessions/{session_id}/delete")

    assert response.status_code == 200
    page = response.text
    assert f"Delete session {session_id}?" in page
    assert "Ordering at a café &middot; 1 turn<" in page
    assert "It added 1 accepted mistake and 0 correct uses." in page
    assert '<input type="radio" name="counts" value="keep" required>' in page  # neither is chosen for the learner
    assert '<input type="radio" name="counts" value="remove" required>' in page
    assert "may be a corrected sentence of yours" in page  # what can stay either way
    assert "Your recordings of this session are deleted." in page
    assert "This cannot be undone." in page
    assert f'action="{LOCAL}/sessions/{session_id}/delete"' in page
    assert f'name="stamp" value="{rig.store.get_session(session_id).started_at}"' in page
    assert f'<a class="btn" href="{LOCAL}/">Cancel</a>' in page
    assert rig.store.get_session(session_id).status == "reviewed"  # looking deletes nothing


def test_confirm_delete_typed_session_has_no_recordings(rig: Rig) -> None:
    session_id = rig.session()

    page = rig.client.get(f"/sessions/{session_id}/delete").text

    assert 'name="counts"' not in page  # nothing to keep or remove
    assert "It has no recordings." in page


def test_confirm_delete_counts_all_turns_and_only_accepted_mistakes(rig: Rig) -> None:
    session = rig.store.start_session(level="A2", scenario_key="cafe", live_model="m")
    rig.store.add_turn(session.id, role="partner", text="Hallo!", audio_path="reply-1.wav")
    turn = rig.store.add_turn(session.id, role="learner", text="Ich habe gegangen.")
    rig.store.end_session(session.id)
    rig.store.set_session_status(session.id, "reviewing", expected="ended")
    mistake = ProposedMistake(turn.id, "habe", "bin", "Ich bin gegangen.", "perfekt_auxiliary", "p", "why", 0.9)
    pattern = NewPattern("p", "perfekt_auxiliary", "Perfekt with sein", "Ich bin gegangen.")
    rig.store.record_review(session.id, ReviewResult(mistakes=[mistake], new_patterns=[pattern]))

    page = rig.client.get(f"/sessions/{session.id}/delete").text

    assert "2 turns<" in page
    assert 'name="counts"' not in page  # nobody has decided on the mistake
    assert "It has no recordings." in page  # the partner's audio is not a recording


def test_confirm_delete_counts_recording_left_without_turn_path(rig: Rig) -> None:
    session_id = rig.session()
    rig.audio(session_id)

    page = rig.client.get(f"/sessions/{session_id}/delete").text

    assert "Your recordings of this session are deleted." in page


@pytest.mark.parametrize(("status", "reason"), [("active", "cannot be deleted"), ("reviewing", "A review is running")])
def test_confirm_delete_busy_session_is_409(rig: Rig, status: str, reason: str) -> None:
    session_id = rig.session(status)

    response = rig.client.get(f"/sessions/{session_id}/delete")

    assert response.status_code == 409
    assert reason in response.text


def test_confirm_delete_unknown_session_is_404(rig: Rig) -> None:
    assert rig.client.get("/sessions/9/delete").status_code == 404


# endregion

# region delete_session


@pytest.mark.parametrize("status", ["ended", "reviewed"])
def test_delete_session_removes_rows_and_audio(rig: Rig, status: str, caplog: pytest.LogCaptureFixture) -> None:
    other = rig.session()
    session_id = rig.session(status)
    files, others = rig.audio(session_id), rig.audio(other)

    with caplog.at_level(logging.INFO, logger="fehlerheft"):
        response = rig.delete(session_id)

    assert (response.status_code, response.headers["location"]) == (303, "/")
    assert [s.id for s in rig.store.list_sessions()] == [other]
    assert rig.store.list_patterns() == []
    assert [f.parent.exists() for f in files] == [False, False]
    assert all(f.exists() for f in others)
    assert f"Deleted session {session_id}" in caplog.text
    assert "gegangen" not in caplog.text


def test_delete_session_locked_file_keeps_session_for_retry(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = rig.session("reviewed")
    rig.audio(session_id)
    turns, mistakes = rig.store.list_turns(session_id), rig.store.list_mistakes(session_id)

    with monkeypatch.context() as patch:
        _lock(patch)
        refused = rig.delete(session_id)

    assert refused.status_code == 409
    assert "recording of this session is in use" in refused.text
    assert (rig.store.list_turns(session_id), rig.store.list_mistakes(session_id)) == (turns, mistakes)

    assert rig.delete(session_id).status_code == 303
    assert rig.store.list_sessions() == []


@pytest.mark.parametrize(
    ("status", "stamp", "code"),
    [("active", None, 409), ("reviewing", None, 409), ("ended", "2000-01-01T00:00:00+00:00", 409), ("ended", "", 422)],
    ids=["active", "reviewing", "stale stamp", "no stamp"],
)
def test_delete_session_refused_keeps_audio(rig: Rig, status: str, stamp: str | None, code: int) -> None:
    session_id = rig.session(status)
    files = rig.audio(session_id)

    response = rig.delete(session_id, stamp)

    assert response.status_code == code
    assert all(f.exists() for f in files)
    assert len(rig.store.list_turns(session_id)) == 1


def test_delete_session_during_another_review_is_409(rig: Rig) -> None:
    session_id = rig.session("reviewed")
    files = rig.audio(session_id)
    stamp = rig.store.get_session(session_id).started_at
    rig.session("reviewing")

    for response in (rig.client.get(f"/sessions/{session_id}/delete"), rig.delete(session_id, stamp)):
        assert response.status_code == 409
        assert "A review is running. Wait for it to finish before you delete a session." in response.text

    assert all(f.exists() for f in files)
    assert len(rig.store.list_turns(session_id)) == 1


def test_delete_session_unknown_session_is_404(rig: Rig) -> None:
    assert rig.delete(9, "2000-01-01T00:00:00+00:00").status_code == 404


def test_delete_session_with_request_in_flight_is_409(rig: Rig) -> None:
    session_id = rig.session()
    files = rig.audio(session_id)

    with rig.app.state.in_flight.working(session_id):
        response = rig.delete(session_id)

    assert response.status_code == 409
    assert "was not deleted" in response.text
    assert all(f.exists() for f in files)
    assert rig.delete(session_id).status_code == 303


@pytest.mark.parametrize(("counts", "times_wrong"), [("keep", [1]), ("remove", [])])
def test_delete_session_follows_choice_about_counts(rig: Rig, counts: str, times_wrong: list[int]) -> None:
    session_id = rig.session("reviewed")

    assert rig.delete(session_id, counts=counts).status_code == 303

    assert rig.store.list_sessions() == []
    assert [p.times_wrong for p in rig.store.list_patterns()] == times_wrong


@pytest.mark.parametrize("counts", ["", "both"])
def test_delete_session_without_choice_deletes_nothing(rig: Rig, counts: str) -> None:
    session_id = rig.session("reviewed", spoken=True)
    files = rig.audio(session_id)

    response = rig.delete(session_id, counts=counts)

    assert response.status_code == 422
    assert "Choose whether to keep or remove" in response.text
    assert rig.store.get_session(session_id).status == "reviewed"
    assert all(f.exists() for f in files)


def test_delete_session_without_counts_needs_no_choice(rig: Rig) -> None:
    assert rig.delete(rig.session(), counts="").status_code == 303


@pytest.mark.parametrize("stage", ["model", "synthesizer"])
def test_delete_session_during_opening_line_is_409(rig: Rig, stage: str) -> None:
    refused: list[Response] = []

    def end_and_delete(*_: Any) -> None:
        session = rig.store.active_session()
        assert session is not None
        rig.store.end_session(session.id)
        refused.append(rig.delete(session.id))

    synthesizer = FakeSynthesizer()
    rig.app.state.synthesizer = synthesizer
    if stage == "model":
        rig.model.before_reply = end_and_delete
    else:
        synthesizer.on_call = end_and_delete
    rig.model.queue("Hallo!")

    rig.client.post("/sessions", data={"level": "A2"}, headers=ORIGIN)

    assert [r.status_code for r in refused] == [409]
    (session,) = rig.store.list_sessions()
    assert rig.delete(session.id).status_code == 303  # allowed again once the opening line is done


def test_delete_session_review_started_meanwhile_keeps_audio(rig: Rig) -> None:
    session_id = rig.session()
    files = rig.audio(session_id)

    @contextlib.contextmanager
    def lock_after_review_start() -> Iterator[None]:
        rig.store.set_session_status(session_id, "reviewing", expected="ended")
        yield

    rig.app.state.review_lock = lock_after_review_start()

    assert rig.delete(session_id).status_code == 409
    assert all(f.exists() for f in files)


def test_delete_session_releases_id_before_new_session_can_start(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = rig.session()
    in_flight = rig.app.state.in_flight
    locked: list[bool] = []
    real = in_flight.deleting

    @contextlib.contextmanager
    def spy(held_id: int) -> Iterator[None]:
        with real(held_id):
            yield
        locked.append(rig.app.state.review_lock.locked())

    monkeypatch.setattr(in_flight, "deleting", spy)

    assert rig.delete(session_id).status_code == 303
    assert locked == [True]


def test_delete_session_holds_off_reviews(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = rig.session()
    held: list[bool] = []
    real = rig.store.delete_session

    def spy(*args: Any, **kwargs: Any) -> Any:
        held.append(rig.app.state.review_lock.locked())
        assert kwargs["mastery_threshold"] == 4  # the setting, not the store's default
        return real(*args, **kwargs)

    monkeypatch.setattr(rig.store, "delete_session", spy)

    assert rig.delete(session_id).status_code == 303
    assert held == [True]


def test_delete_session_reused_id_starts_empty(rig: Rig) -> None:
    session_id = rig.session("reviewed", spoken=True)
    rig.audio(session_id)
    assert rig.delete(session_id).status_code == 303
    rig.model.queue("Hallo!")

    response = rig.client.post("/sessions", data={"level": "A2"}, headers=ORIGIN, follow_redirects=False)

    assert response.headers["location"].endswith(f"/sessions/{session_id}")
    assert [t.text_final for t in rig.store.list_turns(session_id)] == ["Hallo!"]
    assert rig.store.list_mistakes(session_id) == []
    assert not list(rig.dirs.work.rglob("rec-*"))
    assert not list(rig.dirs.kept.rglob("rec-*"))


# endregion

# endregion

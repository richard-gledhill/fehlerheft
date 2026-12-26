"""Tests for the session routes: start, converse, edit, help, end.

Covers: FR1, FR1.1, FR1.5, FR1.2, FR1.3, FR1.4, FR2, FR2.1, FR2.2, FR3.3, FR3.4, FR7, FR7.1, FR9, NFR1, NFR3, NFR4
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import anyio
import pytest
from fakes import FakeChatModel, FakeSynthesizer, FakeTranscriber
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from starlette.requests import Request as StarletteRequest

from fehlerheft import audio, config, web
from fehlerheft.audio import AudioDirs, AudioError
from fehlerheft.models import ModelError, Transcription
from fehlerheft.store import NewPattern, ProposedMistake, ReviewResult, Store, Turn
from fehlerheft.web.sessions import MAX_TURN_CHARS

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": LOCAL}
HTMX = {**ORIGIN, "HX-Request": "true"}
OPENING = "Hallo! Was möchten Sie trinken?"
ANSWER = "Gern! Sonst noch etwas?"
WAV = b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 32
HEARD = "Ich mochte einen Kaffee"


def _speak(rig: Rig, session_id: int, data: bytes = WAV, **form: str) -> Response:
    files = {"audio": ("anything.bin", data, "application/octet-stream")}
    return rig.client.post(
        f"/sessions/{session_id}/turns", files=files, data=form, headers=HTMX, follow_redirects=False
    )


def _recordings(rig: Rig) -> list[Path]:
    return [p for p in rig.audio_dir.rglob("rec-*") if p.is_file()]


@dataclass
class _SignalingModel(FakeChatModel):
    """Sets ``load_done`` once ``load`` has recorded the call, so a test can wait for the warm-up without polling."""

    load_done: threading.Event = field(default_factory=threading.Event)

    def load(self, model: str, keep_alive: str | int) -> None:
        super().load(model, keep_alive)
        self.load_done.set()


@dataclass
class Rig:
    client: TestClient
    store: Store
    model: _SignalingModel
    transcriber: FakeTranscriber
    audio_dir: Path
    synthesizer: FakeSynthesizer


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    settings = config.Settings(port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data")
    store = Store(tmp_path / "data" / "test.db")
    model = _SignalingModel()
    transcriber = FakeTranscriber()
    dirs = AudioDirs(tmp_path / "work", tmp_path / "kept")
    synthesizer = FakeSynthesizer(elapsed_ms=42.4)
    app = web.create_app(settings, store, model, transcriber=transcriber, audio_dirs=dirs, synthesizer=synthesizer)
    client = TestClient(app, base_url=LOCAL, raise_server_exceptions=False)
    return Rig(client, store, model, transcriber, dirs.work, synthesizer)


def _start(rig: Rig, *, scenario: str = "cafe", level: str = "A2", recasts: bool = True) -> int:
    rig.model.queue(OPENING)
    data = {"level": level, "scenario": scenario}
    if recasts:
        data["recasts"] = "true"
    response = rig.client.post("/sessions", data=data, headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    return int(response.headers["location"].rsplit("/", 1)[1])


# endregion

# region GET /


def test_start_page_lists_profile_scenarios_and_waiting_sessions(rig: Rig) -> None:
    rig.store.update_profile(level="B1", recasts_enabled=False)
    waiting = rig.store.start_session(level="A1", scenario_key=None, live_model="m")
    rig.store.end_session(waiting.id)
    failed = rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    rig.store.end_session(failed.id)
    rig.store.set_session_status(failed.id, "reviewing", expected="ended")
    rig.store.set_session_status(failed.id, "review_failed", expected="reviewing", error="boom")

    page = rig.client.get("/").text

    assert 'name="level" value="B1" checked' in page
    assert "Free chat" in page
    assert 'value="cafe"' in page
    for switch in ("recasts", "keep_audio"):
        assert "checked" not in page.split(f'id="{switch}"')[1].split(">")[0]
    assert f"/sessions/{waiting.id}" in page
    assert "the review failed (boom)" in page


def test_start_page_shows_active_session_and_running_review(rig: Rig) -> None:
    active = rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    reviewing = rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    rig.store.set_session_status(reviewing.id, "ended", expected="active")
    rig.store.set_session_status(reviewing.id, "reviewing", expected="ended")

    page = rig.client.get("/").text

    assert f"/sessions/{active.id}" in page
    assert "A review is running" in page


# endregion

# region POST /sessions


def test_start_session_saves_keep_audio(rig: Rig) -> None:
    assert 'id="keep_audio"' in rig.client.get("/").text
    rig.model.queue(OPENING)
    rig.client.post("/sessions", data={"level": "A2", "scenario": "cafe", "keep_audio": "true"}, headers=ORIGIN)
    assert rig.store.get_profile().keep_audio is True
    assert " checked" in rig.client.get("/").text.split('id="keep_audio"')[1].split(">")[0]

    active = rig.store.active_session()
    assert active is not None
    rig.store.end_session(active.id)
    rig.model.queue(OPENING)
    rig.client.post("/sessions", data={"level": "A2", "scenario": "cafe"}, headers=ORIGIN)
    assert rig.store.get_profile().keep_audio is False


def test_start_session_stores_profile_focus_and_opening_line(rig: Rig) -> None:
    session_id = _start(rig, level="B1", recasts=False)

    session = rig.store.get_session(session_id)
    turns = rig.store.list_turns(session_id)
    profile = rig.store.get_profile()
    assert (session.level, session.scenario_key, session.status) == ("B1", "cafe", "active")
    assert (profile.level, profile.recasts_enabled) == ("B1", False)
    assert rig.store.session_focus(session_id) == []
    assert [(t.idx, t.role, t.text_final) for t in turns] == [(0, "partner", OPENING)]
    assert turns[0].llm_ms is not None


def test_start_session_free_chat_has_no_scenario_key(rig: Rig) -> None:
    session_id = _start(rig, scenario="")

    assert rig.store.get_session(session_id).scenario_key is None


def test_start_session_while_active_continues_it(rig: Rig) -> None:
    first = _start(rig)

    response = rig.client.post(
        "/sessions", data={"level": "A1", "scenario": ""}, headers=ORIGIN, follow_redirects=False
    )

    assert (response.status_code, response.headers["location"]) == (303, f"/sessions/{first}")
    assert len(rig.store.list_sessions()) == 1


def test_start_session_during_review_refused(rig: Rig) -> None:
    done = rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    rig.store.set_session_status(done.id, "ended", expected="active")
    rig.store.set_session_status(done.id, "reviewing", expected="ended")

    response = rig.client.post("/sessions", data={"level": "A2", "scenario": ""}, headers=ORIGIN)

    assert response.status_code == 409
    assert "review is still running" in response.text
    assert rig.store.active_session() is None


def test_start_session_checks_and_creates_under_review_lock(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []

    class _SpyLock:
        locked = False

        def __enter__(self) -> None:
            self.locked = True

        def __exit__(self, *args: object) -> None:
            self.locked = False

    lock = _SpyLock()
    cast("FastAPI", rig.client.app).state.review_lock = lock
    real_active_review = rig.store.active_review
    real_start = rig.store.start_session
    monkeypatch.setattr(rig.store, "active_review", lambda: seen.append(lock.locked) or real_active_review())
    monkeypatch.setattr(rig.store, "start_session", lambda **kw: seen.append(lock.locked) or real_start(**kw))

    _start(rig)

    assert seen == [True, True]
    assert not lock.locked


@pytest.mark.parametrize(
    ("level", "scenario", "text"), [("C2", "", "Choose a level"), ("A2", "nope", "listed scenarios")]
)
def test_start_session_invalid_choice_rejected(rig: Rig, level: str, scenario: str, text: str) -> None:
    response = rig.client.post("/sessions", data={"level": level, "scenario": scenario}, headers=ORIGIN)

    assert response.status_code == 422
    assert text in response.text
    assert rig.store.list_sessions() == []


def test_start_session_model_down_keeps_session_and_offers_retry(rig: Rig) -> None:
    rig.model.queue(ModelError("Ollama is not running"))
    response = rig.client.post(
        "/sessions", data={"level": "A2", "scenario": ""}, headers=ORIGIN, follow_redirects=False
    )
    session_id = int(response.headers["location"].rsplit("/", 1)[1])

    page = rig.client.get(f"/sessions/{session_id}").text
    assert rig.store.list_turns(session_id) == []
    assert "has not said anything yet" in page

    rig.model.queue(OPENING)
    retry = rig.client.post(f"/sessions/{session_id}/reply", headers=ORIGIN, follow_redirects=False)
    assert retry.status_code == 303
    assert [t.text_final for t in rig.store.list_turns(session_id)] == [OPENING]


def test_start_session_broken_scenario_file_shows_message(rig: Rig, tmp_path: Path) -> None:
    folder = tmp_path / "config" / "languages" / "de"
    folder.mkdir(parents=True)
    (folder / "scenarios.toml").write_text("not = [valid", encoding="utf-8")

    response = rig.client.get("/")

    assert response.status_code == 500
    assert "scenario list could not be read" in response.text


def test_start_session_warms_up_whisper_and_live_model(rig: Rig) -> None:
    _start(rig)

    assert rig.model.load_done.wait(5)
    assert rig.transcriber.loads == 1
    assert rig.model.loaded == [("gemma4:12b", "30m")]


def test_start_session_htmx_answers_with_session_page_that_autoplays_opening_after_delay(rig: Rig) -> None:
    rig.model.queue(OPENING)

    response = rig.client.post(
        "/sessions", data={"level": "A2", "scenario": "cafe"}, headers=HTMX, follow_redirects=False
    )

    assert response.status_code == 200  # no redirect: the page stays, so the click still counts as a user gesture
    active = rig.store.active_session()
    assert active is not None
    session_id = active.id
    assert response.headers["hx-push-url"] == f"/sessions/{session_id}"
    assert 'id="shell"' in response.text  # the whole page, from which the start form selects #shell
    assert response.text.count('data-autoplay="true"') == 1
    assert 'data-autoplay-delay="700"' in response.text
    assert OPENING in response.text


def test_start_session_htmx_continuing_active_session_does_not_autoplay(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    response = rig.client.post("/sessions", data={"level": "A2"}, headers=HTMX, follow_redirects=False)

    assert response.status_code == 200
    assert response.headers["hx-push-url"] == f"/sessions/{session_id}"
    assert 'data-autoplay="true"' not in response.text


def test_start_session_htmx_refusal_shows_message_in_flash(rig: Rig) -> None:
    response = rig.client.post("/sessions", data={"level": "C2"}, headers=HTMX, follow_redirects=False)

    assert response.status_code == 422
    assert response.headers["hx-retarget"] == "#flash"
    assert response.headers["hx-reselect"] == "unset"  # the form's hx-select="#shell" must not empty the fragment
    assert "Choose a level" in response.text


# endregion

# region GET /sessions/{id}


def test_show_session_renders_turns_with_editable_learner_text(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ich möchte Kaffee"}, headers=ORIGIN)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert OPENING in page
    assert ANSWER in page
    assert "/turns/" in page
    assert "hx-patch" in page
    assert "Ich möchte Kaffee" in page
    assert "Explain in English" in page


def test_session_page_active_renders_push_to_talk(rig: Rig) -> None:
    session_id = _start(rig)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert 'id="ptt-button"' in page
    assert 'aria-pressed="false"' in page
    assert f'data-ptt-url="{LOCAL}/sessions/{session_id}/turns"' in page
    assert 'data-ptt-max-seconds="60"' in page
    assert 'data-ptt-min-seconds="0.3"' in page
    assert f'<script src="{LOCAL}/static/ptt.js"' in page
    assert 'name="text"' in page  # the typed form is still there (FR2.1)
    assert "http://" not in page.replace(LOCAL, "").replace("http://www.w3.org", "")  # no remote URLs (NFR2)


def test_session_page_max_recording_seconds_from_settings(tmp_path: Path) -> None:
    settings = config.Settings(port=PORT, config_dir=tmp_path / "c", data_dir=tmp_path / "d", max_recording_seconds=20)
    store = Store(tmp_path / "d" / "t.db")
    model = FakeChatModel()
    client = TestClient(web.create_app(settings, store, model), base_url=LOCAL, raise_server_exceptions=False)
    model.queue(OPENING)
    response = client.post(
        "/sessions", data={"level": "A2", "scenario": "cafe"}, headers=ORIGIN, follow_redirects=False
    )

    page = client.get(response.headers["location"]).text

    assert 'data-ptt-max-seconds="20"' in page


def test_session_page_ended_has_no_push_to_talk(rig: Rig) -> None:
    session_id = _start(rig)
    rig.client.post(f"/sessions/{session_id}/end", headers=ORIGIN)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert "ptt-button" not in page
    assert "ptt.js" in page  # the script also applies the playback speed to replays; it records only on the button


def test_static_ptt_script_source_has_no_remote_urls_and_mime_order(rig: Rig) -> None:
    response = rig.client.get("/static/ptt.js")

    assert response.status_code == 200
    script = response.text
    assert "http://" not in script.replace("http://127.0.0.1", "")
    assert "https://" not in script
    for mime in ("audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"):
        assert mime in script
    assert script.index("audio/webm") < script.index("audio/ogg") < script.index("audio/mp4")


def test_show_session_unknown_id_is_404(rig: Rig) -> None:
    response = rig.client.get("/sessions/999")

    assert response.status_code == 404
    assert "does not exist" in response.text


def test_show_session_reviewed_is_read_only(rig: Rig) -> None:
    session_id = _start(rig)
    rig.store.add_turn(session_id, role="learner", text="Hallo")
    rig.store.end_session(session_id)
    rig.store.set_session_status(session_id, "reviewing", expected="ended")

    page = rig.client.get(f"/sessions/{session_id}").text

    assert "hx-patch" not in page
    assert "can no longer be edited" in page


# endregion

# region POST /sessions/{id}/turns


def test_add_turn_stores_learner_turn_and_reply(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)

    response = rig.client.post(
        f"/sessions/{session_id}/turns", data={"text": "  Ich möchte Kaffee  "}, headers=ORIGIN, follow_redirects=False
    )

    assert response.status_code == 303
    learner, partner = rig.store.list_turns(session_id)[1:]
    assert (learner.role, learner.input_mode, learner.text_heard, learner.text_final) == (
        "learner",
        "typed",
        "Ich möchte Kaffee",
        "Ich möchte Kaffee",
    )
    assert (partner.role, partner.text_final) == ("partner", ANSWER)
    assert partner.llm_ms is not None


def test_add_turn_htmx_returns_conversation_fragment(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Kaffee, bitte"}, headers=HTMX)

    assert response.status_code == 200
    assert response.text.lstrip().startswith('<div id="conversation">')
    assert ANSWER in response.text
    assert "<html" not in response.text


@pytest.mark.parametrize("text", ["", "   ", "x" * (MAX_TURN_CHARS + 1)])
def test_add_turn_empty_or_too_long_rejected_with_message(rig: Rig, text: str) -> None:
    session_id = _start(rig)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": text}, headers=HTMX)

    assert response.status_code == 422
    assert response.headers["x-fragment"] == "1"
    assert "Write something first" in response.text or "too long" in response.text
    assert len(rig.store.list_turns(session_id)) == 1
    assert len(rig.model.calls) == 1


def test_add_turn_model_down_keeps_turn_and_retry_replies(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ModelError("Ollama is not running"))

    failed = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Kaffee, bitte"}, headers=HTMX)

    assert failed.status_code == 502
    assert "could not answer: Ollama is not running" in failed.text
    assert "Try again" in failed.text
    assert [t.role for t in rig.store.list_turns(session_id)] == ["partner", "learner"]

    rig.model.queue(ANSWER)
    retried = rig.client.post(f"/sessions/{session_id}/reply", headers=HTMX)
    assert retried.status_code == 200
    assert [t.text_final for t in rig.store.list_turns(session_id)][-1] == ANSWER


def test_add_turn_model_down_without_htmx_shows_full_page(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ModelError("down"))

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=ORIGIN)

    assert response.status_code == 502
    assert "<html" in response.text
    assert "could not answer" in response.text


def test_add_turn_ended_session_refused(rig: Rig) -> None:
    session_id = _start(rig)
    rig.store.end_session(session_id)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=ORIGIN)

    assert response.status_code == 409
    assert len(rig.store.list_turns(session_id)) == 1


def test_add_turn_unknown_session_is_404(rig: Rig) -> None:
    assert rig.client.post("/sessions/99/turns", data={"text": "Hallo"}, headers=ORIGIN).status_code == 404


def test_add_turn_prompt_follows_recast_setting(rig: Rig) -> None:
    off = _start(rig, recasts=False)
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{off}/turns", data={"text": "Hallo"}, headers=ORIGIN)
    rig.client.post(f"/sessions/{off}/end", headers=ORIGIN)
    on = _start(rig, recasts=True)

    prompt_off = rig.model.calls[0].messages[0]["content"]
    prompt_on = rig.model.calls[2].messages[0]["content"]
    assert prompt_off == rig.model.calls[1].messages[0]["content"]
    assert prompt_on != prompt_off
    assert "use the correct form naturally" in prompt_on
    assert "use the correct form naturally" not in prompt_off
    assert "Do not correct the learner in any way" in prompt_off
    assert rig.model.calls[1].model == rig.store.get_session(on).live_model


def test_add_turn_session_ended_during_model_call_stores_no_reply(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    rig.model.before_reply = lambda: rig.store.end_session(session_id)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=HTMX)

    assert response.status_code == 502
    assert "takes no new turns" in response.text
    assert [t.role for t in rig.store.list_turns(session_id)] == ["partner", "learner"]


def test_retry_reply_concurrent_answer_stores_one_reply(rig: Rig) -> None:
    session_id = _start(rig)
    rig.store.add_turn(session_id, role="learner", text="Hallo")
    rig.model.queue(ANSWER)
    rig.model.before_reply = lambda: rig.store.add_turn(session_id, role="partner", text="Schon da")

    response = rig.client.post(f"/sessions/{session_id}/reply", headers=HTMX)

    assert "moved on" in response.text
    assert [t.role for t in rig.store.list_turns(session_id)] == ["partner", "learner", "partner"]


def test_add_turn_voice_stores_heard_text_stt_ms_audio(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(HEARD)
    rig.transcriber.elapsed_ms = 131.4
    rig.model.queue(ANSWER)

    response = _speak(rig, session_id)

    assert response.status_code == 200
    learner = rig.store.list_turns(session_id)[1]
    assert (learner.input_mode, learner.text_heard, learner.text_final, learner.stt_ms) == ("voice", HEARD, HEARD, 131)
    assert learner.audio_path is not None
    assert [p.name for p in _recordings(rig)] == [learner.audio_path]
    assert rig.transcriber.paths == [_recordings(rig)[0]]


def test_add_turn_voice_partner_replies_to_heard_text(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)

    _speak(rig, session_id)

    partner = rig.store.list_turns(session_id)[2]
    assert (partner.role, partner.text_final) == ("partner", ANSWER)
    assert rig.model.calls[-1].messages[-1]["content"] == HEARD


def test_add_turn_voice_and_text_together_rejected(rig: Rig) -> None:
    session_id = _start(rig)

    response = _speak(rig, session_id, text="Hallo")

    assert response.status_code == 422
    assert rig.transcriber.paths == []
    assert len(rig.store.list_turns(session_id)) == 1
    assert _recordings(rig) == []
    assert _recordings(rig) == []


def test_add_turn_voice_unknown_type_refused(rig: Rig) -> None:
    session_id = _start(rig)

    response = _speak(rig, session_id, b"MZ not audio at all")

    assert response.status_code == 415
    assert rig.transcriber.paths == []
    assert _recordings(rig) == []


@pytest.mark.parametrize("transcript", ["", "   "])
def test_add_turn_voice_empty_transcript_stores_nothing(rig: Rig, transcript: str) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(transcript)

    response = _speak(rig, session_id)

    assert response.status_code == 422
    assert "Nothing was heard, try again or type your turn" in response.text
    assert len(rig.store.list_turns(session_id)) == 1
    assert _recordings(rig) == []


def test_add_turn_voice_stt_error_deletes_file(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(ModelError("decoder broke"))

    response = _speak(rig, session_id)

    assert response.status_code == 502
    assert "Nothing was heard, try again or type your turn" in response.text
    assert len(rig.store.list_turns(session_id)) == 1
    assert _recordings(rig) == []


def test_add_turn_voice_without_transcriber_refused(tmp_path: Path) -> None:
    settings = config.Settings(port=PORT, config_dir=tmp_path / "c", data_dir=tmp_path / "d", cache_dir=tmp_path / "x")
    store = Store(tmp_path / "d" / "t.db")
    client = TestClient(web.create_app(settings, store, FakeChatModel()), base_url=LOCAL)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    files = {"audio": ("a.wav", WAV, "audio/wav")}

    assert client.post(f"/sessions/{session.id}/turns", files=files, headers=ORIGIN).status_code == 503


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "http://evil.example"}, {"Origin": "null"}, {"Origin": LOCAL, "Host": "evil.example:8765"}],
)
def test_add_turn_voice_foreign_origin_refused(rig: Rig, headers: dict[str, str]) -> None:
    session_id = _start(rig)
    files = {"audio": ("a.wav", WAV, "audio/wav")}

    response = rig.client.post(f"/sessions/{session_id}/turns", files=files, headers=headers)

    assert response.status_code in (400, 403)
    assert rig.transcriber.paths == []
    assert len(rig.store.list_turns(session_id)) == 1


def test_add_turn_voice_too_long_transcript_stores_nothing(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append("x" * (MAX_TURN_CHARS + 1))

    assert _speak(rig, session_id).status_code == 422
    assert _recordings(rig) == []


def test_add_turn_voice_upload_over_limit_refused_413(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _start(rig)

    def too_large(*args: object) -> str:
        msg = "too large"
        raise AudioError(msg)

    monkeypatch.setattr("fehlerheft.audio.save_upload", too_large)

    assert _speak(rig, session_id).status_code == 413
    assert rig.transcriber.paths == []


def test_add_turn_voice_session_ended_during_stt_deletes_file(tmp_path: Path) -> None:
    class EndingTranscriber(FakeTranscriber):
        def transcribe(self, audio_path: Path) -> Transcription:
            store.end_session(1)
            return super().transcribe(audio_path)

    store = Store(tmp_path / "data" / "t.db")
    settings = config.Settings(port=PORT, config_dir=tmp_path / "c", data_dir=tmp_path / "data")
    transcriber = EndingTranscriber(replies=[HEARD])
    dirs = AudioDirs(tmp_path / "work", tmp_path / "kept")
    app = web.create_app(settings, store, FakeChatModel(), transcriber=transcriber, audio_dirs=dirs)
    client = TestClient(app, base_url=LOCAL, raise_server_exceptions=False)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    files = {"audio": ("a.wav", WAV, "audio/wav")}

    response = client.post(f"/sessions/{session.id}/turns", files=files, headers=ORIGIN)

    assert response.status_code == 409
    assert not list((tmp_path / "work").rglob("rec-*"))
    assert store.list_turns(session.id) == []


def test_conversation_forms_guard_double_submit(rig: Rig) -> None:
    session_id = _start(rig)

    html = rig.client.get(f"/sessions/{session_id}").text

    assert html.count('hx-sync="this:drop"') == html.count("hx-post=")
    assert html.count("hx-disabled-elt") == html.count("hx-post=")


def test_retry_reply_when_partner_already_answered_is_409(rig: Rig) -> None:
    session_id = _start(rig)

    assert rig.client.post(f"/sessions/{session_id}/reply", headers=ORIGIN).status_code == 409


# endregion

# region PATCH /turns/{id}


def test_edit_voice_turn_shows_heard_and_final(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)
    _speak(rig, session_id)
    learner = rig.store.list_turns(session_id)[1]

    page = rig.client.get(f"/sessions/{session_id}").text
    assert "Heard:" not in page
    assert f"/turns/{learner.id}/audio" in page
    assert f'<audio id="audio-turn-{learner.id}" preload="none"' in page

    response = rig.client.patch(
        f"/turns/{learner.id}", data={"text": "Ich möchte einen Kaffee", "created": learner.stamp}, headers=HTMX
    )

    assert f"Heard: {HEARD}" in response.text
    assert "Ich möchte einen Kaffee" in response.text
    assert f"/turns/{learner.id}/audio" in response.text


def test_edit_turn_updates_final_never_replies(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ich habe gegangen"}, headers=ORIGIN)
    calls = len(rig.model.calls)
    learner = rig.store.list_turns(session_id)[1]

    response = rig.client.patch(
        f"/turns/{learner.id}", data={"text": "Ich bin gegangen", "created": learner.stamp}, headers=HTMX
    )

    assert response.status_code == 200
    assert "Saved." in response.text
    edited = rig.store.get_turn(learner.id)
    assert (edited.text_final, edited.text_heard) == ("Ich bin gegangen", "Ich habe gegangen")
    assert len(rig.model.calls) == calls
    assert len(rig.store.list_turns(session_id)) == 3


@pytest.mark.parametrize("text", ["", "x" * (MAX_TURN_CHARS + 1)])
def test_edit_turn_empty_or_too_long_rejected(rig: Rig, text: str) -> None:
    session_id = _start(rig)
    rig.store.add_turn(session_id, role="learner", text="Hallo")
    turn = rig.store.list_turns(session_id)[1]

    response = rig.client.patch(f"/turns/{turn.id}", data={"text": text, "created": turn.stamp}, headers=HTMX)

    assert response.status_code == 422
    assert response.headers["x-fragment"] == "1"
    assert rig.store.get_turn(turn.id).text_final == "Hallo"


@pytest.mark.parametrize("status", ["reviewing", "reviewed"])
def test_edit_turn_refused_during_and_after_review(rig: Rig, status: str) -> None:
    session_id = _start(rig)
    turn = rig.store.add_turn(session_id, role="learner", text="Hallo")
    rig.store.end_session(session_id)
    rig.store.set_session_status(session_id, "reviewing", expected="ended")
    if status == "reviewed":
        rig.store.set_session_status(session_id, "reviewed", expected="reviewing")

    response = rig.client.patch(f"/turns/{turn.id}", data={"text": "Neu", "created": turn.stamp}, headers=HTMX)

    assert response.status_code == 409
    assert response.headers["x-fragment"] == "1"
    assert rig.store.get_turn(turn.id).text_final == "Hallo"


def test_edit_turn_invalid_text_after_review_stays_read_only(rig: Rig) -> None:
    session_id = _start(rig)
    turn = rig.store.add_turn(session_id, role="learner", text="Hallo")
    rig.store.end_session(session_id)
    rig.store.set_session_status(session_id, "reviewing", expected="ended")

    response = rig.client.patch(f"/turns/{turn.id}", data={"text": "", "created": turn.stamp}, headers=HTMX)

    assert response.status_code == 422
    assert "<textarea" not in response.text


def test_edit_turn_partner_turn_refused(rig: Rig) -> None:
    session_id = _start(rig)
    partner = rig.store.list_turns(session_id)[0]

    assert (
        rig.client.patch(f"/turns/{partner.id}", data={"text": "x", "created": partner.stamp}, headers=HTMX).status_code
        == 409
    )


def test_edit_turn_allowed_after_end(rig: Rig) -> None:
    session_id = _start(rig)
    turn = rig.store.add_turn(session_id, role="learner", text="Hallo")
    rig.client.post(f"/sessions/{session_id}/end", headers=ORIGIN)

    assert (
        rig.client.patch(f"/turns/{turn.id}", data={"text": "Hallo!", "created": turn.stamp}, headers=HTMX).status_code
        == 200
    )


def test_edit_turn_unknown_is_404(rig: Rig) -> None:
    assert rig.client.patch("/turns/999", data={"text": "x"}, headers=HTMX).status_code == 404


# endregion

# region POST /sessions/{id}/help/{kind}


def test_help_explain_shows_answer_stores_no_turn(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("The partner asks what you want to drink.")

    response = rig.client.post(f"/sessions/{session_id}/help/explain", headers=HTMX)

    assert response.status_code == 200
    assert "The partner asks what you want to drink." in response.text
    assert len(rig.store.list_turns(session_id)) == 1
    assert OPENING in rig.model.calls[-1].messages[-1]["content"]


def test_help_explain_has_no_autoplay(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("The partner asks what you want to drink.")

    response = rig.client.post(f"/sessions/{session_id}/help/explain", headers=HTMX)

    assert 'data-autoplay="true"' not in response.text


def test_help_simpler_without_htmx_renders_page(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("Was trinken Sie?")

    response = rig.client.post(f"/sessions/{session_id}/help/simpler", headers=ORIGIN)

    assert "<html" in response.text
    assert "Was trinken Sie?" in response.text


def test_help_unknown_kind_is_404(rig: Rig) -> None:
    session_id = _start(rig)

    assert rig.client.post(f"/sessions/{session_id}/help/dance", headers=ORIGIN).status_code == 404


def test_help_without_partner_reply_is_409(rig: Rig) -> None:
    session = rig.store.start_session(level="A2", scenario_key=None, live_model="m")

    response = rig.client.post(f"/sessions/{session.id}/help/explain", headers=HTMX)

    assert response.status_code == 409
    assert "no reply to help with" in response.text


def test_help_model_down_shows_message(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ModelError("down"))

    response = rig.client.post(f"/sessions/{session_id}/help/explain", headers=HTMX)

    assert response.status_code == 502
    assert "help could not be written" in response.text


def test_help_ended_session_refused(rig: Rig) -> None:
    session_id = _start(rig)
    rig.store.end_session(session_id)

    assert rig.client.post(f"/sessions/{session_id}/help/explain", headers=ORIGIN).status_code == 409


# endregion

# region Spoken help


def test_help_slower_synthesizes_last_reply_slowly(rig: Rig) -> None:
    session_id = _start(rig)
    chat_calls = len(rig.model.calls)

    response = rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX)

    opening = rig.store.list_turns(session_id)[0]
    assert response.status_code == 200
    assert rig.synthesizer.calls[-1] == (OPENING, 1.5)
    assert len(rig.model.calls) == chat_calls  # no chat call
    assert (rig.audio_dir / f"session-{session_id}" / f"reply-{opening.id}-slow.wav").is_file()
    assert f"/turns/{opening.id}/audio?variant=slow" in response.text
    assert response.text.count('data-autoplay="true"') == 1  # the slow variant only, not the opening line again
    assert len(rig.store.list_turns(session_id)) == 1


def test_help_slower_cached_on_second_request(rig: Rig) -> None:
    session_id = _start(rig)

    rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX)
    second = rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX)

    assert [c for c in rig.synthesizer.calls if c[1] == 1.5] == [(OPENING, 1.5)]
    assert "variant=slow" in second.text


def test_help_slower_tts_down_shows_message(rig: Rig) -> None:
    session_id = _start(rig)
    rig.synthesizer.queue(ModelError("the voice server is down"))

    response = rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX)

    assert response.status_code == 502
    assert "The voice is not available: the voice server is down" in response.text
    assert "variant=slow" not in response.text


def test_help_slower_without_reply_refused(rig: Rig) -> None:
    session = rig.store.start_session(level="A2", scenario_key=None, live_model="m")

    response = rig.client.post(f"/sessions/{session.id}/help/slower", headers=HTMX)

    assert response.status_code == 409
    assert rig.synthesizer.calls == []


def test_help_simpler_answer_spoken(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("Was trinken Sie?")

    response = rig.client.post(f"/sessions/{session_id}/help/simpler", headers=HTMX)

    opening = rig.store.list_turns(session_id)[0]
    assert rig.synthesizer.calls[-1] == ("Was trinken Sie?", 1.0)
    assert (rig.audio_dir / f"session-{session_id}" / f"reply-{opening.id}-simpler.wav").is_file()
    assert f"/turns/{opening.id}/audio?variant=simpler" in response.text
    assert "Was trinken Sie?" in response.text


def test_help_simpler_made_again_each_request(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("Was trinken Sie?", "Was möchten Sie?")

    rig.client.post(f"/sessions/{session_id}/help/simpler", headers=HTMX)
    rig.client.post(f"/sessions/{session_id}/help/simpler", headers=HTMX)

    assert [c[0] for c in rig.synthesizer.calls[-2:]] == ["Was trinken Sie?", "Was möchten Sie?"]


def test_help_simpler_tts_down_keeps_text(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("Was trinken Sie?")
    rig.synthesizer.queue(ModelError("down"))

    response = rig.client.post(f"/sessions/{session_id}/help/simpler", headers=HTMX)

    assert response.status_code == 200
    assert "Was trinken Sie?" in response.text
    assert "The voice is not available: down" in response.text
    assert "variant=simpler" not in response.text


def test_help_explain_not_spoken(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("The partner asks what you want.")
    spoken = len(rig.synthesizer.calls)

    response = rig.client.post(f"/sessions/{session_id}/help/explain", headers=HTMX)

    assert len(rig.synthesizer.calls) == spoken
    assert "variant=" not in response.text


def test_help_without_synthesizer_slower_refused(tmp_path: Path) -> None:
    settings = config.Settings(port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data")
    store = Store(tmp_path / "data" / "test.db")
    model = FakeChatModel()
    client = TestClient(web.create_app(settings, store, model), base_url=LOCAL)
    model.queue(OPENING)
    client.post("/sessions", data={"level": "A2", "scenario": "cafe"}, headers=ORIGIN)

    response = client.post("/sessions/1/help/slower", headers=HTMX)

    assert response.status_code == 502
    assert "Voice replies are not available" in response.text


def test_session_page_hide_text_toggle_and_show_buttons(rig: Rig) -> None:
    session_id = _start(rig)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert 'id="toggle-partner-text"' in page
    assert "Show partner text" in page
    assert '<button type="button" class="show-text">Show text</button>' in page
    assert 'class="partner-text"' in page
    assert "Repeat more slowly" in page
    assert page.index("Repeat more slowly") < page.index("Say it more simply") < page.index("Explain in English")
    assert "hide-partner-text" in rig.client.get("/static/style.css").text
    assert "fehlerheft.hidePartnerText" in rig.client.get("/static/ptt.js").text


def test_synthesis_finishing_after_review_started_writes_no_file(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)

    def review_starts_meanwhile(text: str, length_scale: float) -> None:
        rig.store.end_session(session_id)
        rig.store.set_session_status(session_id, "reviewing", expected="ended")
        shutil.rmtree(rig.audio_dir / f"session-{session_id}")  # what starting the review does

    rig.synthesizer.on_call = review_starts_meanwhile
    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    assert response.status_code == 200
    partner = rig.store.list_turns(session_id)[-1]
    assert partner.audio_path is None
    assert list(rig.audio_dir.rglob("reply-*")) == []
    assert not (rig.audio_dir / f"session-{session_id}").exists()


def test_help_simpler_has_one_autoplay_element(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue("Was trinken Sie?")

    response = rig.client.post(f"/sessions/{session_id}/help/simpler", headers=HTMX)

    assert response.text.count('data-autoplay="true"') == 1
    assert "variant=simpler" in response.text


def test_add_turn_422_error_has_no_autoplay(rig: Rig) -> None:
    session_id = _start(rig)  # only the opening line, which a fragment must not play again

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": " "}, headers=HTMX)

    assert response.status_code == 422
    assert 'data-autoplay="true"' not in response.text


def test_add_turn_review_starts_during_save_leaves_no_file(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    original = audio.save_reply

    def save_then_review_starts(*args: Any, **kwargs: Any) -> str:
        name = original(*args, **kwargs)
        rig.store.end_session(session_id)
        rig.store.set_session_status(session_id, "reviewing", expected="ended")
        return name

    monkeypatch.setattr(audio, "save_reply", save_then_review_starts)
    folder = rig.audio_dir / f"session-{session_id}"
    for opening_audio in folder.glob("*"):  # so the discarded reply is the only file the folder ever holds
        opening_audio.unlink()
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    partner = rig.store.list_turns(session_id)[-1]
    assert partner.audio_path is None
    assert not folder.exists()


def test_add_turn_store_refuses_audio_file_deleted(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    monkeypatch.setattr(rig.store, "set_turn_audio", lambda *_args: False)  # the review began just before the update

    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    partner = rig.store.list_turns(session_id)[-1]
    assert not (rig.audio_dir / f"session-{session_id}" / f"reply-{partner.id}.wav").exists()


def test_help_audio_finishing_after_review_started_writes_no_file(rig: Rig) -> None:
    session_id = _start(rig)
    folder = rig.audio_dir / f"session-{session_id}"

    def review_starts_meanwhile(text: str, length_scale: float) -> None:
        rig.store.end_session(session_id)
        rig.store.set_session_status(session_id, "reviewing", expected="ended")

    rig.synthesizer.on_call = review_starts_meanwhile
    rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX)

    assert list(folder.glob("*-slow.wav")) == []


# endregion

# region HTMX error responses


def test_htmx_error_returns_flash_fragment_with_retarget(rig: Rig) -> None:
    session_id = _start(rig)
    rig.store.end_session(session_id)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=HTMX)

    assert response.status_code == 409
    assert response.headers["x-fragment"] == "1"
    assert response.headers["hx-retarget"] == "#flash"
    assert "<html" not in response.text
    assert "takes no new turns" in response.text


@pytest.mark.parametrize(("path", "status"), [("/sessions/99/end", 404), ("/nowhere", 404)])
def test_htmx_not_found_returns_fragment(rig: Rig, path: str, status: int) -> None:
    response = rig.client.post(path, headers=HTMX)

    assert response.status_code == status
    assert response.headers["x-fragment"] == "1"
    assert "<html" not in response.text


def test_plain_error_still_full_page(rig: Rig) -> None:
    response = rig.client.post("/sessions/99/end", headers=ORIGIN)

    assert "<html" in response.text
    assert "x-fragment" not in response.headers


# endregion

# region POST /sessions/{id}/end


def test_end_session_sets_ended_and_shows_editable_transcript(rig: Rig) -> None:
    session_id = _start(rig)
    rig.store.add_turn(session_id, role="learner", text="Hallo")

    response = rig.client.post(f"/sessions/{session_id}/end", headers=ORIGIN)

    assert response.status_code == 200
    assert rig.store.get_session(session_id).status == "ended"
    assert "hx-patch" in response.text
    assert "Start review" in response.text
    assert "disabled" in response.text
    assert rig.client.get("/").text.count(f"/sessions/{session_id}") >= 1


def test_end_session_twice_is_409(rig: Rig) -> None:
    session_id = _start(rig)
    rig.client.post(f"/sessions/{session_id}/end", headers=ORIGIN)

    assert rig.client.post(f"/sessions/{session_id}/end", headers=ORIGIN).status_code == 409


def test_end_session_unknown_is_404(rig: Rig) -> None:
    assert rig.client.post("/sessions/99/end", headers=ORIGIN).status_code == 404


# endregion

# region Origin guard


def test_state_changing_route_with_foreign_origin_refused(rig: Rig) -> None:
    session_id = _start(rig)

    response = rig.client.post(f"/sessions/{session_id}/end", headers={"Origin": "http://evil.example"})

    assert response.status_code == 403
    assert rig.store.get_session(session_id).status == "active"


# endregion


# region Conversation layout


def _status(rig: Rig, session_id: int, status: str) -> None:
    """Move an active session to ``status`` the way the app does."""
    if status == "active":
        return
    rig.store.end_session(session_id)
    if status == "ended":
        return
    rig.store.set_session_status(session_id, "reviewing", expected="ended")
    if status != "reviewing":
        error = "boom" if status == "review_failed" else None
        rig.store.set_session_status(session_id, status, expected="reviewing", error=error)


@pytest.mark.parametrize(
    ("status", "shown", "hidden"),
    [
        ("active", ("End &amp; review", "ptt-button", "Fix transcript", "recasts-switch"), ("Start review",)),
        ("ended", ("Start review", "saved text", "<textarea"), ("ptt-button", "Fix transcript", "recasts-switch")),
        ("review_failed", ("Try the review again", "(boom)", "<textarea"), ("ptt-button", "End &amp; review")),
        ("reviewing", ("can no longer be edited", "See the review"), ("<textarea", "Start review")),
        ("reviewed", ("can no longer be edited", "See the review"), ("<textarea", "Start review")),
    ],
)
def test_session_page_status_renders_matching_controls(
    rig: Rig, status: str, shown: tuple[str, ...], hidden: tuple[str, ...]
) -> None:
    session_id = _start(rig)
    rig.store.add_turn(session_id, role="learner", text="Hallo")
    _status(rig, session_id, status)

    page = rig.client.get(f"/sessions/{session_id}").text

    for wanted in shown:
        assert wanted in page, wanted
    for unwanted in hidden:
        assert unwanted not in page, unwanted
    assert "Steering toward" in page
    assert 'id="playback-speed"' in page


@pytest.mark.parametrize(
    ("status", "label"), [("active", "Leave to Home. The session stays open."), ("ended", "Leave to Home")]
)
def test_session_header_leave_link_label_says_what_happens(rig: Rig, status: str, label: str) -> None:
    session_id = _start(rig)
    _status(rig, session_id, status)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert f'href="{LOCAL}/" aria-label="{label}"' in page
    assert f"Session {session_id} &middot; Level A2" in page


def test_session_header_elapsed_time_counts_from_start(rig: Rig) -> None:
    session = rig.store.start_session(
        level="A2", scenario_key=None, live_model="m", now=datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    )
    cast("FastAPI", rig.client.app).state.clock = lambda: datetime(2026, 1, 1, 10, 4, 12, tzinfo=UTC)

    page = rig.client.get(f"/sessions/{session.id}").text

    assert 'data-started-ms="1767261600000">04:12</span>' in page
    assert "data-ended-ms" not in page


def test_session_header_elapsed_time_stops_at_end(rig: Rig) -> None:
    session = rig.store.start_session(
        level="A2", scenario_key=None, live_model="m", now=datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    )
    rig.store.end_session(session.id, now=datetime(2026, 1, 1, 11, 2, 3, tzinfo=UTC))

    page = rig.client.get(f"/sessions/{session.id}").text

    assert 'data-ended-ms="1767265323000">1:02:03</span>' in page


def test_side_panel_lists_session_focus_with_examples(rig: Rig) -> None:
    done = rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = rig.store.add_turn(done.id, role="learner", text="mit mein Freund")
    rig.store.end_session(done.id)
    rig.store.set_session_status(done.id, "reviewing", expected="ended")
    mistake = ProposedMistake(turn.id, "mit mein", "mit meinem", "x", "case", "case.dative", "why", 0.9)
    patterns = [
        NewPattern("case.dative", "case", "Dative after mit", "mit meinem Freund"),
        NewPattern("word_order.v2", "word_order", "Verb in second place", "Heute gehe ich."),
    ]
    (stored,) = rig.store.record_review(done.id, ReviewResult([mistake], patterns, [], "m"))
    rig.store.set_mistake_status(stored.id, "accepted")
    current = rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    rig.store.set_session_focus(current.id, ["case.dative", "word_order.v2"])

    page = rig.client.get(f"/sessions/{current.id}").text

    assert "Dative after mit" in page
    assert '<del class="example-original" lang="de">mit mein</del>' in page
    assert '<p class="muted" lang="de">Heute gehe ich.</p>' in page  # no accepted mistake: the pattern's example


def test_session_page_audio_buttons_name_their_audio(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)
    _speak(rig, session_id)

    page = rig.client.get(f"/sessions/{session_id}").text

    ids = re.findall(r'<audio id="([\w-]+)"', page)
    assert len(ids) == 3
    assert re.findall(r'class="replay" data-audio="([\w-]+)"', page) == ids
    assert "My recording" in page
    assert " controls" not in re.sub(r"<noscript>.*?</noscript>", "", page)  # the players ptt.js drives


def test_conversation_fragment_keeps_side_panel_out(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)

    fragment = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=HTMX).text

    assert 'id="playback-speed"' not in fragment
    assert "recasts-switch" not in fragment
    assert 'id="conversation-end"' in fragment


@pytest.mark.parametrize(("text", "shown"), [("Ich bin hier", "Saved."), ("", "Write something first.")])
def test_edit_turn_while_active_keeps_form_open(rig: Rig, text: str, shown: str) -> None:
    session_id = _start(rig)
    turn = rig.store.add_turn(session_id, role="learner", text="Hallo")

    response = rig.client.patch(f"/turns/{turn.id}", data={"text": text, "created": turn.stamp}, headers=HTMX)

    assert '<details class="fix" open>' in response.text
    assert shown in response.text


# endregion

# region Turn errors


@pytest.mark.parametrize("failure", ["too long", "not heard", "model", "help"])
def test_conversation_error_shows_once_outside_turns(rig: Rig, failure: str) -> None:
    session_id = _start(rig)
    for text in ("Hallo", "Ein Kaffee"):
        rig.model.queue(ANSWER)
        rig.client.post(f"/sessions/{session_id}/turns", data={"text": text}, headers=HTMX)
    url = f"/sessions/{session_id}"
    if failure == "too long":
        response = rig.client.post(f"{url}/turns", data={"text": "x" * (MAX_TURN_CHARS + 1)}, headers=HTMX)
        message = "That is too long"
    elif failure == "not heard":
        rig.transcriber.replies.append("")
        response = _speak(rig, session_id)
        message = "Nothing was heard"
    elif failure == "model":
        rig.model.queue(ModelError("down"))
        response = rig.client.post(f"{url}/turns", data={"text": "Noch einer"}, headers=HTMX)
        message = "The partner could not answer"
    else:
        rig.model.queue(ModelError("down"))
        response = rig.client.post(f"{url}/help/explain", headers=HTMX)
        message = "The help could not be written"

    assert response.text.count(message) == 1
    assert response.text.count('role="alert"') == 1
    assert '<details class="fix">' in response.text
    assert '<details class="fix" open>' not in response.text


def test_edit_turn_error_stays_in_its_own_turn(rig: Rig) -> None:
    session_id = _start(rig)
    turn = rig.store.add_turn(session_id, role="learner", text="Hallo")

    response = rig.client.patch(f"/turns/{turn.id}", data={"text": "", "created": turn.stamp}, headers=HTMX)

    assert response.text.lstrip().startswith(f'<li id="turn-{turn.id}"')
    assert response.text.count("Write something first.") == 1


# endregion

# region Page hooks


def test_session_page_audio_carries_script_hooks(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)
    page = _speak(rig, session_id).text
    opening, learner, reply = rig.store.list_turns(session_id)

    assert f'<li id="turn-{reply.id}" class="turn partner' in page
    assert f'data-audio="audio-turn-{learner.id}" data-label="My recording"' in page
    assert page.count('data-label="Replay"') == 2
    assert page.count('<span class="replay-label">') == 3
    for partner in (opening, reply):
        assert f'data-progress="audio-turn-{partner.id}"' in page
        assert f'<audio id="audio-turn-{partner.id}" class="reply"' in page
    assert f'data-progress="audio-turn-{learner.id}"' not in page
    for hook in ('class="progress-now"', "<progress", 'class="progress-total"'):
        assert page.count(hook) == 2, hook
    assert f'data-autoplay="true" data-timing-url="{LOCAL}/turns/{reply.id}/timing"' in page
    assert page.count("data-timing-url") == 1


def test_help_audio_carries_script_hooks(rig: Rig) -> None:
    session_id = _start(rig)

    page = rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX).text

    assert '<audio id="audio-help" class="reply"' in page
    assert 'data-progress="audio-help"' in page
    assert 'data-audio="audio-help" data-label="Replay"' in page


def test_session_page_carries_composer_and_panel_hooks(rig: Rig) -> None:
    session_id = _start(rig)

    page = rig.client.get(f"/sessions/{session_id}").text

    for hook in ("ptt-indicator", "ptt-sending", "playback-speed-value", "conversation-end"):
        assert f'id="{hook}"' in page, hook
    assert '<div id="conversation-end" data-scroll-on-load>' in page
    assert "document.fonts.ready.then(scrollOnLoad)" in rig.client.get("/static/ptt.js").text
    assert f'data-url="{LOCAL}/profile/playback-speed"' in page
    assert f'data-url="{LOCAL}/profile/recasts"' in page


def _recasts_tag(page: str) -> str:
    return page.split('id="recasts-switch"')[1].split(">")[0]


def test_recasts_switch_shows_saved_setting(rig: Rig) -> None:
    session_id = _start(rig)
    assert " checked" in _recasts_tag(rig.client.get(f"/sessions/{session_id}").text)

    rig.client.post("/profile/recasts", data={"recasts": "false"}, headers=ORIGIN)

    assert " checked" not in _recasts_tag(rig.client.get(f"/sessions/{session_id}").text)


@pytest.mark.parametrize("status", ["active", "ended", "review_failed", "reviewing", "reviewed"])
def test_session_page_status_links_matching_actions(rig: Rig, status: str) -> None:
    session_id = _start(rig)
    _status(rig, session_id, status)
    url = f"{LOCAL}/sessions/{session_id}"

    page = rig.client.get(f"/sessions/{session_id}").text

    assert (f'action="{url}/end"' in page) is (status == "active")
    assert (f'action="{url}/review"' in page) is (status in ("ended", "review_failed"))
    assert (f'hx-post="{url}/review"' in page) is (status in ("ended", "review_failed"))
    assert (f'href="{url}/review">See the review' in page) is (status in ("reviewing", "reviewed"))


@pytest.mark.parametrize("status", ["active", "ended"])
def test_session_page_edit_form_holds_text_and_target(rig: Rig, status: str) -> None:
    session_id = _start(rig)
    turn = rig.store.add_turn(session_id, role="learner", text="Ich bin da")
    _status(rig, session_id, status)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert f'hx-target="#turn-{turn.id}"' in page
    assert re.search(rf'<textarea id="edit-{turn.id}"[^>]*>Ich bin da</textarea>', page)
    assert ('<span lang="de">Ich bin da</span>' in page) is (status == "active")


def test_add_turn_rejected_draft_returns_in_field(rig: Rig) -> None:
    session_id = _start(rig)
    draft = "y" * (MAX_TURN_CHARS + 1)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": draft}, headers=HTMX)

    assert f'name="text" value="{draft}"' in response.text


def test_ended_conversation_shows_error_and_notice(rig: Rig) -> None:
    session_id = _start(rig)
    rig.synthesizer.queue(ModelError("voice down"))
    rig.synthesizer.on_call = lambda _text, _scale: rig.store.end_session(session_id)
    rig.model.queue(ANSWER)

    notice = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=HTMX)

    assert "Start review" in notice.text
    assert "The voice is not available: voice down" in notice.text

    rig.synthesizer.on_call = None
    other = _start(rig)
    rig.model.queue(ANSWER)
    rig.model.before_reply = lambda: rig.store.end_session(other)

    error = rig.client.post(f"/sessions/{other}/turns", data={"text": "Hallo"}, headers=HTMX)

    assert "Start review" in error.text
    assert "takes no new turns" in error.text


@pytest.mark.parametrize(
    ("keep", "sentence"),
    [(True, "Your recordings are kept on it."), (False, "Your recordings are deleted when the review starts.")],
)
def test_side_panel_privacy_note_follows_keep_setting(rig: Rig, keep: bool, sentence: str) -> None:
    session_id = _start(rig)
    rig.store.update_profile(keep_audio=keep)

    assert sentence in rig.client.get(f"/sessions/{session_id}").text


# endregion

# region Without JavaScript


def test_session_page_without_script_can_play_audio(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)
    fragment = _speak(rig, session_id).text
    turns = rig.store.list_turns(session_id)

    page = rig.client.get(f"/sessions/{session_id}").text

    for turn in turns:
        source = f"{LOCAL}/turns/{turn.id}/audio?v={turn.stamp}"
        assert f'<noscript><audio controls preload="none" src="{source}"></audio></noscript>' in page
    assert "<noscript" not in fragment  # HTMX parses a fragment as if scripts were off, which would add players


def test_help_audio_without_script_can_play(rig: Rig) -> None:
    session_id = _start(rig)

    page = rig.client.post(f"/sessions/{session_id}/help/slower", headers=ORIGIN).text

    assert re.search(
        r'<noscript><audio controls preload="none" src="[^"]+variant=slow&amp;v=\d+"></audio></noscript>', page
    )


# endregion

# region POST /profile/recasts


def test_set_recasts_changes_next_prompt(rig: Rig) -> None:
    session_id = _start(rig, recasts=True)

    response = rig.client.post("/profile/recasts", data={"recasts": "false"}, headers=ORIGIN)
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=HTMX)

    assert response.status_code == 204
    assert rig.store.get_profile().recasts_enabled is False
    before, after = (call.messages[0]["content"] for call in rig.model.calls[-2:])
    assert "use the correct form naturally" in before
    assert "Do not correct the learner in any way" in after

    rig.client.post("/profile/recasts", data={"recasts": "true"}, headers=ORIGIN)
    assert rig.store.get_profile().recasts_enabled is True


@pytest.mark.parametrize("data", [{}, {"recasts": "maybe"}])
def test_set_recasts_without_value_rejected(rig: Rig, data: dict[str, str]) -> None:
    assert rig.client.post("/profile/recasts", data=data, headers=ORIGIN).status_code == 422
    assert rig.store.get_profile().recasts_enabled is True


def test_set_recasts_foreign_origin_refused(rig: Rig) -> None:
    response = rig.client.post("/profile/recasts", data={"recasts": "false"}, headers={"Origin": "http://evil.example"})

    assert response.status_code == 403
    assert rig.store.get_profile().recasts_enabled is True


# endregion


# region Spoken replies


def test_add_turn_reply_synthesized_with_tts_ms_audio(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    assert response.status_code == 200
    partner = rig.store.list_turns(session_id)[-1]
    assert partner.text_final == ANSWER
    assert partner.audio_path == f"reply-{partner.id}.wav"
    assert partner.tts_ms == 42
    assert (rig.audio_dir / f"session-{session_id}" / partner.audio_path).read_bytes().startswith(b"RIFF")
    assert rig.synthesizer.calls[-1] == (ANSWER, 1.0)
    assert f"/turns/{partner.id}/audio" in response.text
    assert 'data-autoplay="true"' in response.text
    assert "Replay" in response.text


def test_start_session_opening_line_spoken(rig: Rig) -> None:
    session_id = _start(rig)

    opening = rig.store.list_turns(session_id)[0]

    assert rig.synthesizer.calls == [(OPENING, 1.0)]
    assert opening.audio_path == f"reply-{opening.id}.wav"
    page = rig.client.get(f"/sessions/{session_id}")
    assert 'data-autoplay="true"' in page.text  # a fresh page plays the opening line


def test_learner_recording_has_replay_button_after_its_audio(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)
    _speak(rig, session_id)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert 'class="replay"' in page


def test_static_ptt_script_default_speed_matches_server_default(rig: Rig) -> None:
    script = rig.client.get("/static/ptt.js").text

    match = re.search(r"DEFAULT_SPEED = ([0-9.]+)", script)

    assert match is not None
    assert float(match.group(1)) == rig.store.get_profile().playback_speed


def test_start_page_form_posts_with_htmx_and_loads_playback_script(rig: Rig) -> None:
    page = rig.client.get("/").text

    assert f'hx-post="{LOCAL}/sessions"' in page
    assert 'hx-target="#shell" hx-select="#shell"' in page
    assert "/static/ptt.js" in page  # the script is already loaded when the session page is swapped in


def test_reply_audio_after_turn_has_no_autoplay_delay(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    assert response.text.count('data-autoplay="true"') == 1
    assert "data-autoplay-delay" not in response.text


def test_add_turn_tts_error_keeps_text_reply_and_message(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    rig.synthesizer.queue(ModelError("the voice server is down"))

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    assert response.status_code == 200  # the conversation never blocks on TTS
    assert "The voice is not available: the voice server is down" in response.text
    assert ANSWER in response.text
    partner = rig.store.list_turns(session_id)[-1]
    assert (partner.text_final, partner.audio_path, partner.tts_ms) == (ANSWER, None, None)


def test_add_turn_typed_reply_also_spoken(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)

    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=ORIGIN)

    assert [call[0] for call in rig.synthesizer.calls] == [OPENING, ANSWER]


def test_add_turn_without_synthesizer_stays_text_only(tmp_path: Path) -> None:
    settings = config.Settings(port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data")
    store = Store(tmp_path / "data" / "test.db")
    model = FakeChatModel()
    client = TestClient(web.create_app(settings, store, model), base_url=LOCAL)
    model.queue(OPENING)

    response = client.post("/sessions", data={"level": "A2", "scenario": "cafe"}, headers=ORIGIN)

    assert response.status_code == 200
    assert store.list_turns(1)[0].audio_path is None
    assert "voice is not available" not in response.text


# endregion


# region Partner voice

KERSTIN = "de_DE-kerstin-medium"
THORSTEN = "de_DE-thorsten-high"


def _install(rig: Rig, name: str) -> None:
    folder = rig.audio_dir.parent / "data" / "voices"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.onnx").write_bytes(b"x")
    (folder / f"{name}.onnx.json").write_bytes(b"x")


def _post_start(rig: Rig, **form: str) -> Response:
    rig.model.queue(OPENING)
    data = {"level": "A2", "scenario": "cafe", **form}
    return rig.client.post("/sessions", data=data, headers=ORIGIN, follow_redirects=False)


def _speak_every_way(rig: Rig, session_id: int) -> None:
    """A reply, a retried reply, "more slowly" and "more simply": every synthesis after the opening line."""
    rig.model.queue(ANSWER)
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)
    rig.model.queue(ModelError("down"), ANSWER)
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Mit Milch"}, headers=HTMX)
    rig.client.post(f"/sessions/{session_id}/reply", headers=HTMX)
    _help(rig, session_id, "slower")
    _help(rig, session_id, "simpler")


@pytest.mark.parametrize(("choice", "sent"), [(KERSTIN, KERSTIN), (THORSTEN, None)])
def test_voice_choice_is_used_for_every_synthesis(rig: Rig, choice: str, sent: str | None) -> None:
    _install(rig, THORSTEN)
    _install(rig, KERSTIN)

    assert _post_start(rig, voice=choice).status_code == 303
    session_id = rig.store.list_sessions()[0].id
    _speak_every_way(rig, session_id)

    assert [scale for _text, scale in rig.synthesizer.calls] == [1.0, 1.0, 1.0, 1.5, 1.0]
    assert rig.synthesizer.voices == [sent] * 5


@pytest.mark.parametrize("installed", [True, False])
def test_voice_english_part_uses_english_voice_if_installed(rig: Rig, installed: bool) -> None:
    english = "en_GB-cori-high"
    if installed:
        _install(rig, english)
    session_id = _start(rig)
    rig.synthesizer.voices.clear()
    rig.model.queue("Das heißt [en]the bill[/en].", ANSWER)

    page = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Auf Englisch?"}, headers=HTMX).text
    _help(rig, session_id, "slower")
    rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Danke"}, headers=HTMX)

    assert "Das heißt the bill." in page
    assert "[en]" not in page
    assert rig.synthesizer.voices == ([None, english, None, english, None] if installed else [None] * 3)
    assert {"role": "assistant", "content": "Das heißt [en]the bill[/en]."} in rig.model.calls[-1].messages


def test_voice_choosing_tts_voice_stores_null_after_another(rig: Rig) -> None:
    _install(rig, KERSTIN)
    rig.store.set_voice(KERSTIN)

    assert _post_start(rig, voice=THORSTEN).status_code == 303

    assert rig.store.get_profile().voice is None


def test_voice_choice_stored_at_session_start(rig: Rig) -> None:
    _install(rig, KERSTIN)

    _post_start(rig, voice=KERSTIN)

    assert rig.store.get_profile().voice == KERSTIN


def test_voice_not_posted_keeps_stored_voice(rig: Rig) -> None:
    _install(rig, KERSTIN)
    rig.store.set_voice(KERSTIN)

    assert _post_start(rig).status_code == 303

    assert rig.store.get_profile().voice == KERSTIN
    assert rig.synthesizer.voices == [KERSTIN]


def test_voice_no_longer_installed_falls_back_to_tts_voice(rig: Rig) -> None:
    rig.store.set_voice(KERSTIN)

    _post_start(rig)
    _speak_every_way(rig, rig.store.list_sessions()[0].id)

    assert rig.synthesizer.voices == [None] * 5
    assert rig.store.get_profile().voice == KERSTIN  # it returns when the files do


@pytest.mark.parametrize("voice", [KERSTIN, "de_DE-unknown-low", "../outside", "C:/outside"])
def test_voice_not_offered_or_installed_is_422_without_session(rig: Rig, voice: str) -> None:
    # Files that a path would reach, and an installed voice that is not offered, do not make a voice acceptable.
    for name in ("../outside", "de_DE-unknown-low"):
        _install(rig, name)

    response = _post_start(rig, voice=voice)

    assert response.status_code == 422
    assert "Choose one of the listed voices." in response.text
    assert rig.store.list_sessions() == []
    assert (rig.store.get_profile().voice, rig.synthesizer.calls) == (None, [])


def test_voice_change_between_sessions_reaches_next_session_help(rig: Rig) -> None:
    _install(rig, KERSTIN)
    first = _start(rig)
    _help(rig, first, "slower")
    rig.client.post(f"/sessions/{first}/end", headers=ORIGIN)
    rig.synthesizer.voices.clear()

    _post_start(rig, voice=KERSTIN)
    _help(rig, rig.store.list_sessions()[0].id, "slower")

    assert rig.synthesizer.voices == [KERSTIN, KERSTIN]  # opening line and its slow version, not the first one's


def test_voice_file_broken_mid_session_speaks_in_tts_voice_and_blocks_start(rig: Rig) -> None:
    _install(rig, KERSTIN)
    _post_start(rig, voice=KERSTIN)
    session_id = rig.store.list_sessions()[0].id
    folder = rig.audio_dir.parent / "config" / "languages" / "de"
    folder.mkdir(parents=True)
    (folder / "voices.toml").write_text("nonsense", encoding="utf-8")
    rig.model.queue(ANSWER)

    reply = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Ein Kaffee"}, headers=HTMX)

    assert reply.status_code == 200
    assert rig.synthesizer.voices == [KERSTIN, None]
    assert rig.store.list_turns(session_id)[-1].audio_path is not None
    rig.client.post(f"/sessions/{session_id}/end", headers=ORIGIN)
    page = rig.client.get("/")
    assert page.status_code == 500
    assert "The voice list could not be read" in page.text


def test_voice_post_while_session_active_changes_nothing(rig: Rig) -> None:
    _install(rig, KERSTIN)
    _start(rig)

    assert _post_start(rig, voice=KERSTIN).status_code == 303

    assert rig.store.get_profile().voice is None


# endregion

# region POST /sessions/{id}/redo


def _say(rig: Rig, session_id: int, text: str, reply: str = ANSWER) -> None:
    rig.model.queue(reply)
    assert rig.client.post(f"/sessions/{session_id}/turns", data={"text": text}, headers=HTMX).status_code == 200


def _redo(rig: Rig, session_id: int, **form: str) -> Response:
    """Post a Redo as the page would, with the stamp of the last learner turn unless ``turn`` is given."""
    learner = [t for t in rig.store.list_turns(session_id) if t.role == "learner"]
    form.setdefault("turn", learner[-1].stamp if learner else "1")
    return rig.client.post(f"/sessions/{session_id}/redo", data=form, headers=HTMX)


def _rows(rig: Rig, session_id: int) -> list[tuple[int, str, str]]:
    return [(t.id, t.role, t.text_final) for t in rig.store.list_turns(session_id)]


def _files(rig: Rig) -> set[str]:
    return {p.name for p in rig.audio_dir.rglob("*") if p.is_file()}


def _help(rig: Rig, session_id: int, kind: str) -> Response:
    if kind != "slower":
        rig.model.queue("Einfach gesagt.")
    return rig.client.post(f"/sessions/{session_id}/help/{kind}", headers=HTMX)


def _audio_urls(page: str) -> list[str]:
    return re.findall(r'<audio [^>]*src="([^"]+)"', page)


@contextmanager
def _held(
    monkeypatch: pytest.MonkeyPatch, target: object, name: str, request: Callable[[], Response]
) -> Iterator[Future[Response]]:
    """Send ``request`` from a thread and hold it inside ``target.name`` for as long as the block runs."""
    entered, release = threading.Event(), threading.Event()
    real = getattr(target, name)

    def waiting(*args: Any, **kwargs: Any) -> Any:
        monkeypatch.setattr(target, name, real)  # only the first call waits
        entered.set()
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, waiting)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(request)
        try:
            assert entered.wait(10), "the request never reached the held call"
            yield future
        finally:
            release.set()


def test_redo_removes_last_exchange_and_only_its_files(rig: Rig) -> None:
    session_id = _start(rig)
    rig.transcriber.replies += [HEARD, HEARD]
    rig.model.queue(ANSWER, "Zweite Antwort.")
    _speak(rig, session_id)
    _help(rig, session_id, "slower")
    _help(rig, session_id, "simpler")
    kept_rows, kept_files = _rows(rig, session_id), _files(rig)
    _speak(rig, session_id)
    _help(rig, session_id, "slower")
    _help(rig, session_id, "simpler")
    learner, reply = rig.store.list_turns(session_id)[-2:]
    removed_files = _files(rig) - kept_files
    assert removed_files == {
        learner.audio_path,
        f"reply-{reply.id}.wav",
        f"reply-{reply.id}-slow.wav",
        f"reply-{reply.id}-simpler.wav",
    }

    response = _redo(rig, session_id, turn=learner.stamp)

    assert response.status_code == 200
    assert _rows(rig, session_id) == kept_rows
    assert _files(rig) == kept_files
    assert response.text.lstrip().startswith('<div id="conversation">')
    assert "data-autoplay" not in response.text  # no earlier reply plays again, and the help card is gone
    assert "help-card" not in response.text
    assert 'name="text" value=""' in response.text  # a spoken turn leaves no draft


def test_redo_typed_turn_text_returns_as_draft(rig: Rig) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Ich habe gehen")
    learner = rig.store.list_turns(session_id)[1]
    edited = {"text": 'Ich "bin" <da>', "created": learner.stamp}
    rig.client.patch(f"/turns/{learner.id}", data=edited, headers=HTMX)

    response = _redo(rig, session_id)

    assert 'name="text" value="Ich &#34;bin&#34; &lt;da&gt;"' in response.text
    assert [t.text_final for t in rig.store.list_turns(session_id)] == [OPENING]


def test_redo_unanswered_turn_removes_only_it(rig: Rig) -> None:
    session_id = _start(rig)
    opening = _rows(rig, session_id)
    rig.model.queue(ModelError("down"))
    failed = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Hallo"}, headers=HTMX)
    assert 'class="retry"' in failed.text
    assert "Remove your last turn? " in failed.text

    response = _redo(rig, session_id)

    assert _rows(rig, session_id) == opening
    assert 'class="retry"' not in response.text


@pytest.mark.parametrize("opened", [True, False])
def test_redo_without_learner_turn_is_409(rig: Rig, opened: bool) -> None:
    # a session whose opening line never came has no turn at all
    session_id = _start(rig) if opened else rig.store.start_session(level="A2", scenario_key=None, live_model="m").id
    rows, files = _rows(rig, session_id), _files(rig)

    response = _redo(rig, session_id)

    assert response.status_code == 409
    assert response.headers["HX-Retarget"] == "#flash"
    assert (_rows(rig, session_id), _files(rig)) == (rows, files)
    assert "redo-button" not in rig.client.get(f"/sessions/{session_id}").text


def test_redo_ended_session_is_409(rig: Rig) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")
    rig.store.end_session(session_id)
    rows, files = _rows(rig, session_id), _files(rig)

    assert _redo(rig, session_id).status_code == 409
    assert (_rows(rig, session_id), _files(rig)) == (rows, files)
    assert "redo-button" not in rig.client.get(f"/sessions/{session_id}").text


def test_redo_from_stale_page_removes_nothing(rig: Rig) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Eins")
    stale = rig.store.list_turns(session_id)[1].stamp
    _say(rig, session_id, "Zwei")
    rows = _rows(rig, session_id)

    assert _redo(rig, session_id, turn=stale).status_code == 409
    assert _rows(rig, session_id) == rows


def test_redo_button_carries_script_hooks(rig: Rig) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")
    learner = rig.store.list_turns(session_id)[1]

    page = rig.client.get(f"/sessions/{session_id}").text

    conversation = page.split('<div id="conversation">')[1].split("<aside")[0]
    form = conversation.split('class="redo-form"')[1].split("</form>")[0]
    for hook in (
        f'hx-post="{LOCAL}/sessions/{session_id}/redo"',
        'hx-target="#conversation"',
        'hx-swap="outerHTML"',
        'hx-confirm="Remove your last turn and the reply to it? This cannot be undone."',
        'hx-disabled-elt="find button"',
        f'name="turn" value="{learner.stamp}"',
        'class="chip chip-filter redo-button" hidden>',
    ):
        assert hook in form, hook
    script = rig.client.get("/static/ptt.js").text
    composer = script.split("function showComposerState")[1].split("function setBusy")[0]
    assert 'querySelector(".redo-button")' in composer
    assert "redo.hidden = false" in composer
    assert "redo.disabled = recording || uploading" in composer
    lines = [line.strip() for line in script.splitlines()]  # whole lines, so a commented-out one does not count
    for line in (
        'document.addEventListener("htmx:beforeRequest", function (event) {',
        'document.addEventListener("htmx:afterSwap", showComposerState);',
        'document.addEventListener("DOMContentLoaded", showComposerState);',
        'if (document.readyState !== "loading") { showComposerState(); }',
    ):
        assert lines.count(line) == 1, line
    stopping = script.split('form.classList.contains("redo-form"))')[1].split("}")[0]
    assert "clearMessage();" in stopping
    assert "pauseOthers(null);" in stopping
    assert '".redo-button, .theme-button, .fix summary"' in script
    assert 'querySelector(".send-review")' in composer  # shown only with the script, like Redo
    assert "sendReview.hidden = false" in composer


def test_redo_reused_turn_ids_get_new_audio_urls(rig: Rig) -> None:
    session_id = _start(rig)
    for index in range(2):
        rig.transcriber.replies.append(HEARD)
        rig.model.queue(ANSWER)
        _speak(rig, session_id)
        _help(rig, session_id, "slower")
        simpler = _help(rig, session_id, "simpler").text
        slower = _help(rig, session_id, "slower").text
        page = rig.client.get(f"/sessions/{session_id}").text
        ids = [t.id for t in rig.store.list_turns(session_id)]
        opening = _audio_urls(page)[:2]  # its turn is never removed, so its URLs stay
        urls = _audio_urls(page)[2:] + _audio_urls(simpler)[-1:] + _audio_urls(slower)[-1:]
        assert len(opening) == 2
        if index == 0:
            first_ids, first_urls = ids, urls
            _redo(rig, session_id)

    assert ids == first_ids  # SQLite gave the same ids again
    assert len(urls) == len(first_urls) == 6  # recording and reply, each with its noscript player, two help variants
    assert not set(urls) & set(first_urls)
    stamps = {t.stamp for t in rig.store.list_turns(session_id)}
    assert all(re.search(r"[?&;]v=(\d+)", url).group(1) in stamps for url in urls)  # type: ignore[union-attr]


def test_redo_locked_file_is_left_and_never_reused(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")
    _help(rig, session_id, "slower")
    reply = rig.store.list_turns(session_id)[-1]
    locked = f"reply-{reply.id}-slow.wav"
    real = Path.unlink

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path.name == locked:
            msg = "in use"
            raise PermissionError(msg)
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)

    response = _redo(rig, session_id)

    assert response.status_code == 200
    assert [t.role for t in rig.store.list_turns(session_id)] == ["partner"]
    assert locked in _files(rig)
    assert f"reply-{reply.id}.wav" not in _files(rig)  # the others still went
    assert f"Could not delete {locked}" in caplog.text

    os.utime(rig.audio_dir / f"session-{session_id}" / locked, (0, 0))  # written well before the new turn
    _say(rig, session_id, "Nochmal", "Neue Antwort.")
    assert rig.store.list_turns(session_id)[-1].id == reply.id
    _help(rig, session_id, "slower")
    assert rig.synthesizer.calls[-1] == ("Neue Antwort.", 1.5)


def test_redo_updates_timing_to_remaining_turns(rig: Rig) -> None:
    session_id = _start(rig)
    for _ in range(2):
        rig.transcriber.replies.append(HEARD)
        rig.model.queue(ANSWER)
        _speak(rig, session_id)

    assert "2 spoken turns." in rig.client.get(f"/sessions/{session_id}").text
    assert "1 spoken turn." in _redo(rig, session_id).text
    assert 'class="timing"' not in _redo(rig, session_id).text


@pytest.mark.parametrize(
    ("work", "held"),
    [
        ("typed", ("model", "chat")),
        ("voice", ("transcriber", "transcribe")),
        ("voice", ("synthesizer", "synthesize")),
        ("retry", ("model", "chat")),
        ("explain", ("model", "chat")),
        ("simpler", ("model", "chat")),
        ("slower", ("synthesizer", "synthesize")),
    ],
)
def test_redo_while_request_in_flight_is_409(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, work: str, held: tuple[str, str]
) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")
    if work == "retry":
        rig.store.add_turn(session_id, role="learner", text="Noch eins")
    requests: dict[str, Callable[[], Response]] = {
        "typed": lambda: rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Und"}, headers=HTMX),
        "voice": lambda: _speak(rig, session_id),
        "retry": lambda: rig.client.post(f"/sessions/{session_id}/reply", headers=HTMX),
    }
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)
    request = requests.get(work, lambda: rig.client.post(f"/sessions/{session_id}/help/{work}", headers=HTMX))

    with _held(monkeypatch, getattr(rig, held[0]), held[1], request) as future:
        rows, files = _rows(rig, session_id), _files(rig)
        refused = _redo(rig, session_id)
        assert refused.status_code == 409
        assert "still working" in refused.text
        assert (_rows(rig, session_id), _files(rig)) == (rows, files)

    assert future.result().status_code == 200
    assert _redo(rig, session_id).status_code == 200


def test_redo_waits_for_every_overlapping_request(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")

    def slower() -> Response:
        return rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX)

    with _held(monkeypatch, rig.synthesizer, "synthesize", slower) as future:
        rig.model.queue("Weil.")
        assert rig.client.post(f"/sessions/{session_id}/help/explain", headers=HTMX).status_code == 200
        assert _redo(rig, session_id).status_code == 409  # one of the two has finished, the other has not

    assert future.result().status_code == 200
    assert _redo(rig, session_id).status_code == 200


@pytest.mark.parametrize("error", [ModelError("down"), RuntimeError("boom")])
def test_redo_after_failed_request_is_allowed(rig: Rig, error: Exception) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")
    rig.model.queue(error)
    failed = rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Und"}, headers=HTMX)
    assert failed.status_code >= 500

    assert _redo(rig, session_id).status_code == 200


def test_redo_holds_off_turns_retry_help_and_second_redo(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")
    calls = len(rig.model.calls)

    with _held(monkeypatch, audio, "delete_turn_audio", lambda: _redo(rig, session_id)) as future:
        rows = _rows(rig, session_id)
        rig.transcriber.replies.append(HEARD)
        refused = [
            rig.client.post(f"/sessions/{session_id}/turns", data={"text": "Und"}, headers=HTMX),
            _speak(rig, session_id),
            rig.client.post(f"/sessions/{session_id}/reply", headers=HTMX),
            rig.client.post(f"/sessions/{session_id}/help/explain", headers=HTMX),
            rig.client.post(f"/sessions/{session_id}/help/slower", headers=HTMX),
            _redo(rig, session_id),
        ]
        assert [r.status_code for r in refused] == [409] * 6
        assert _rows(rig, session_id) == rows
        assert (len(rig.model.calls), rig.transcriber.paths, _recordings(rig)) == (calls, [], [])

    assert future.result().status_code == 200
    _say(rig, session_id, "Wieder da")  # released


@pytest.mark.parametrize("failure", ["refused", "crashed"])
def test_redo_failure_releases_session(rig: Rig, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    session_id = _start(rig)
    if failure == "crashed":
        _say(rig, session_id, "Hallo")

        def crash(*args: object) -> None:
            msg = "boom"
            raise RuntimeError(msg)

        monkeypatch.setattr(audio, "delete_turn_audio", crash)

    assert _redo(rig, session_id).status_code == (409 if failure == "refused" else 500)

    _say(rig, session_id, "Weiter")
    # the turns were committed before the files were touched, so no turn is left without its audio
    assert [t.text_final for t in rig.store.list_turns(session_id)] == [OPENING, "Weiter", ANSWER]


@pytest.mark.parametrize("form", [{}, {"turn": ""}], ids=["missing", "empty"])
def test_redo_without_stamp_is_422(rig: Rig, form: dict[str, str]) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Eins")
    _say(rig, session_id, "Zwei")
    rows, files = _rows(rig, session_id), _files(rig)

    for _ in range(2):
        response = rig.client.post(f"/sessions/{session_id}/redo", data=form, headers=HTMX)
        assert response.status_code == 422

    assert (_rows(rig, session_id), _files(rig)) == (rows, files)


def test_redo_sent_twice_removes_one_exchange(rig: Rig) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Eins")
    _say(rig, session_id, "Zwei")
    stamp = rig.store.list_turns(session_id)[-2].stamp

    assert _redo(rig, session_id, turn=stamp).status_code == 200
    assert _redo(rig, session_id, turn=stamp).status_code == 409
    assert [t.text_final for t in rig.store.list_turns(session_id)] == [OPENING, "Eins", ANSWER]


@pytest.mark.parametrize("raw", ["{}.0", "%20{}", "+{}"])
@pytest.mark.parametrize("path", ["turns", "reply", "help/explain"])
def test_in_flight_route_session_id_not_digits_is_404(rig: Rig, raw: str, path: str) -> None:
    # FastAPI reads each of these as the session's number, so none may reach the route uncounted
    session_id = _start(rig)
    rig.store.add_turn(session_id, role="learner", text="Hallo")
    rows, calls = _rows(rig, session_id), len(rig.model.calls)
    rig.model.queue(ANSWER)

    response = rig.client.post(f"/sessions/{raw.format(session_id)}/{path}", data={"text": "Und"}, headers=HTMX)

    assert response.status_code == 404
    assert (_rows(rig, session_id), len(rig.model.calls)) == (rows, calls)


def test_redo_while_upload_is_being_read_is_409(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Hallo")
    rows = _rows(rig, session_id)
    entered, release = threading.Event(), threading.Event()
    real = StarletteRequest._get_form

    async def waiting(request: StarletteRequest, *args: Any, **kwargs: Any) -> Any:
        monkeypatch.setattr(StarletteRequest, "_get_form", real)  # only the first form, the upload's, waits
        entered.set()
        assert await anyio.to_thread.run_sync(release.wait, 10)
        return await real(request, *args, **kwargs)

    monkeypatch.setattr(StarletteRequest, "_get_form", waiting)
    rig.transcriber.replies.append(HEARD)
    rig.model.queue(ANSWER)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_speak, rig, session_id)
        try:
            assert entered.wait(10), "the upload was never read"
            refused = _redo(rig, session_id)
            assert refused.status_code == 409
            assert (_rows(rig, session_id), rig.transcriber.paths) == (rows, [])
        finally:
            release.set()

    assert future.result().status_code == 200
    assert _redo(rig, session_id).status_code == 200


@pytest.mark.parametrize("data", [{"text": "Falsch"}, {"text": "Falsch", "created": ""}], ids=["missing", "empty"])
def test_edit_turn_without_stamp_is_422(rig: Rig, data: dict[str, str]) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Richtig")
    turn = rig.store.list_turns(session_id)[1]

    response = rig.client.patch(f"/turns/{turn.id}", data=data, headers=HTMX)

    assert response.status_code == 422
    assert rig.store.get_turn(turn.id).text_final == "Richtig"


def test_edit_turn_redone_between_check_and_update_is_409(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Alt")
    old = rig.store.list_turns(session_id)[1]
    real = rig.store.edit_turn_text

    def redone_first(turn_id: int, text: str, **kwargs: Any) -> Turn:
        rig.store.delete_last_exchange(session_id)
        rig.store.add_turn(session_id, role="learner", text="Neu")
        return real(turn_id, text, **kwargs)

    monkeypatch.setattr(rig.store, "edit_turn_text", redone_first)

    response = rig.client.patch(f"/turns/{old.id}", data={"text": "Falsch", "created": old.stamp}, headers=HTMX)

    assert response.status_code == 409
    new = rig.store.list_turns(session_id)[1]
    assert (new.id, new.text_final) == (old.id, "Neu")


def test_edit_turn_from_page_before_redo_is_409(rig: Rig) -> None:
    session_id = _start(rig)
    _say(rig, session_id, "Alt")
    old = rig.store.list_turns(session_id)[1]
    assert f'name="created" value="{old.stamp}"' in rig.client.get(f"/sessions/{session_id}").text
    _redo(rig, session_id)
    _say(rig, session_id, "Neu")
    assert rig.store.list_turns(session_id)[1].id == old.id

    response = rig.client.patch(f"/turns/{old.id}", data={"text": "Falsch", "created": old.stamp}, headers=HTMX)

    assert response.status_code == 409
    assert response.headers["HX-Retarget"] == "#flash"
    new = rig.store.list_turns(session_id)[1]
    assert new.text_final == "Neu"
    saved = rig.client.patch(f"/turns/{new.id}", data={"text": "Besser", "created": new.stamp}, headers=HTMX)
    assert saved.status_code == 200
    assert rig.store.get_turn(new.id).text_final == "Besser"


# endregion

# region Review a turn during the session

_SAID = "Gestern ich habe Kaffee getrunken."
_KEY = "perfekt-sein-movement"


def _verdict(*mistakes: str) -> str:
    """The review model's reply, with one mistake per given ``original_span`` of ``_SAID``."""
    return json.dumps({
        "mistakes": [
            {
                "original_span": span,
                "corrected_span": "x",
                "corrected_sentence": "Gestern habe ich Kaffee getrunken.",
                "category_key": "word_order",
                "pattern_key": _KEY,
                "pattern_description": "The verb comes second.",
                "example_correct": "Heute gehe ich.",
                "explanation_en": "Verb second.",
                "confidence": 0.9,
            }
            for span in mistakes
        ],
        "correct_uses": [],
    })


def _said(rig: Rig) -> tuple[int, Turn]:
    """A new session with one typed learner turn, answered."""
    session_id = _start(rig)
    _say(rig, session_id, _SAID)
    return session_id, rig.store.list_turns(session_id)[1]


def _ask_review(rig: Rig, turn: Turn, *, headers: dict[str, str] = HTMX, **form: str) -> Response:
    data = {"created": turn.stamp, **form}
    url = f"/sessions/{turn.session_id}/turns/{turn.id}/review"
    return rig.client.post(url, data=data, headers=headers, follow_redirects=False)


def _two_models(rig: Rig) -> None:
    app = cast(FastAPI, rig.client.app)
    app.state.settings = app.state.settings.model_copy(update={"review_model": "another"})


def test_review_turn_offered_on_active_session_with_one_model(rig: Rig) -> None:
    session_id, turn = _said(rig)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert page.count("Review this turn") == 1  # the learner's turn, not the partner's
    assert f'hx-post="{LOCAL}/sessions/{session_id}/turns/{turn.id}/review"' in page
    assert 'name="review" value="1" hidden>Send and review' in page
    assert page.index('aria-label="Send"') < page.index("Send and review")  # Enter means Send
    assert 'hx-disabled-elt="find button, find .send-review"' in page
    assert "unless you ask for a turn to be reviewed" in page
    assert "load, submit" not in page


def test_review_turn_not_offered_with_two_models(rig: Rig) -> None:
    session_id, turn = _said(rig)
    _two_models(rig)
    calls = len(rig.model.calls)

    page = rig.client.get(f"/sessions/{session_id}").text
    response = _ask_review(rig, turn)

    assert "Review this turn" not in page
    assert "Send and review" not in page
    assert "Nothing is marked as wrong while you talk. " in page
    assert response.status_code == 409
    assert "one model does both" in response.text
    assert len(rig.model.calls) == calls


def test_review_turn_htmx_shows_mistakes_under_turn(rig: Rig) -> None:
    _session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))

    response = _ask_review(rig, turn)

    assert response.status_code == 200
    assert response.text.lstrip().startswith(f'<li id="turn-{turn.id}"')
    assert f'aria-labelledby="turn-review-title-{turn.id}"' in response.text
    assert "<mark>ich habe</mark>" in response.text
    assert 'aria-pressed="false"' in response.text
    assert f'hx-sync="#turn-review-{turn.id}:queue all"' in response.text
    assert "Review this turn" not in response.text
    call = rig.model.calls[-1]
    assert call.keep_alive == cast(FastAPI, rig.client.app).state.settings.live_keep_alive
    assert rig.store.get_turn(turn.id).reviewed_at is not None


def test_review_turn_plain_post_redirects_and_reviewed_turn_needs_no_model(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict())

    first = _ask_review(rig, turn, headers=ORIGIN)
    calls = len(rig.model.calls)
    again = _ask_review(rig, turn)

    assert (first.status_code, first.headers["location"]) == (303, f"/sessions/{session_id}")
    assert again.status_code == 200
    assert "No mistakes found in this turn." in again.text
    assert len(rig.model.calls) == calls


@pytest.mark.parametrize(
    ("case", "status", "message"),
    [
        ("other_session", 404, "not part of this session"),
        ("unknown", 404, ""),
        ("no_stamp", 422, "did not say which turn"),
        ("stale", 409, "removed with Redo"),
        ("partner", 409, "your own turns"),
        ("ended", 409, "has ended"),
    ],
)
def test_review_turn_refused_without_model_call(rig: Rig, case: str, status: int, message: str) -> None:
    session_id, turn = _said(rig)
    url, form = f"/sessions/{session_id}/turns/{turn.id}/review", {"created": turn.stamp}
    if case == "other_session":
        url = f"/sessions/{session_id + 1}/turns/{turn.id}/review"
        rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    elif case == "unknown":
        url = f"/sessions/{session_id}/turns/999/review"
    elif case == "no_stamp":
        form = {}
    elif case == "stale":
        form = {"created": "1"}
    elif case == "partner":
        partner = rig.store.list_turns(session_id)[0]
        url, form = f"/sessions/{session_id}/turns/{partner.id}/review", {"created": partner.stamp}
    else:
        rig.store.end_session(session_id)
    calls = len(rig.model.calls)

    response = rig.client.post(url, data=form, headers=HTMX)

    assert response.status_code == status
    assert message in response.text
    assert len(rig.model.calls) == calls


def test_review_turn_model_failure_shows_message_and_keeps_button(rig: Rig) -> None:
    _session_id, turn = _said(rig)
    rig.model.queue(ModelError("Ollama is not running"))

    response = _ask_review(rig, turn)

    assert response.status_code == 502
    assert response.headers["X-Fragment"] == "1"
    assert "The turn could not be reviewed: Ollama is not running" in response.text
    assert "Review this turn" in response.text
    assert rig.store.get_turn(turn.id).reviewed_at is None

    rig.model.queue("not json")
    plain = _ask_review(rig, turn, headers=ORIGIN)
    assert plain.status_code == 502
    assert "<html" in plain.text
    assert "The turn could not be reviewed" in plain.text


def test_review_turn_text_edited_during_call_saves_nothing(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))
    rig.model.before_reply = lambda: rig.store.edit_turn_text(turn.id, "Neu")

    response = _ask_review(rig, turn)

    assert response.status_code == 502
    assert "has changed" in response.text
    assert rig.store.list_mistakes(session_id) == []


def test_review_turn_reviewed_meanwhile_shows_that_review(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))
    rig.model.before_reply = lambda: rig.store.record_turn_review(
        turn.id, ReviewResult(), stamp=turn.stamp, text=turn.text_final
    )

    response = _ask_review(rig, turn)

    assert response.status_code == 200
    assert "No mistakes found in this turn." in response.text
    assert rig.store.list_mistakes(session_id) == []


def test_review_turn_in_flight_holds_off_redo(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict())
    refused: list[Response] = []
    rig.model.before_reply = lambda: refused.append(_redo(rig, session_id, turn=turn.stamp))

    _ask_review(rig, turn)

    assert refused[0].status_code == 409
    assert len(rig.store.list_turns(session_id)) == 3


def test_add_turn_send_and_review_asks_for_review_after_reply(rig: Rig) -> None:
    session_id = _start(rig)
    rig.model.queue(ANSWER)
    calls = len(rig.model.calls)

    response = rig.client.post(f"/sessions/{session_id}/turns", data={"text": _SAID, "review": "1"}, headers=HTMX)

    assert len(rig.model.calls) == calls + 1  # the reply only: the review is a second request
    assert ANSWER in response.text
    assert response.text.count('hx-trigger="load, submit"') == 1
    assert "load, submit" not in rig.client.get(f"/sessions/{session_id}").text


@pytest.mark.parametrize("case", ["send", "model_error", "two_models"])
def test_add_turn_does_not_ask_for_review(rig: Rig, case: str) -> None:
    session_id = _start(rig)
    rig.model.queue(ModelError("down") if case == "model_error" else ANSWER)
    if case == "two_models":
        _two_models(rig)
    data = {"text": _SAID} if case == "send" else {"text": _SAID, "review": "1"}

    response = rig.client.post(f"/sessions/{session_id}/turns", data=data, headers=HTMX)

    assert "load, submit" not in response.text


def test_decide_turn_mistake_returns_turn_review_and_updates_counts(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))
    _ask_review(rig, turn)
    (mistake,) = rig.store.list_mistakes(session_id)

    response = rig.client.patch(f"/mistakes/{mistake.id}", data={"status": "accepted"}, headers=HTMX)

    assert response.status_code == 200
    assert f'id="turn-review-{turn.id}"' in response.text
    assert f'id="decide-{mistake.id}-accepted"' in response.text
    assert 'aria-pressed="true"' in response.text
    assert f'hx-swap-oob="innerHTML:#turn-announce-{turn.id}">Accepted: ' in response.text
    assert "review-finish" not in response.text
    pattern = rig.store.get_pattern(_KEY)
    assert pattern is not None
    assert pattern.times_wrong == 1


def test_turn_review_ended_session_shows_decisions_without_button(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))
    _ask_review(rig, turn)
    (mistake,) = rig.store.list_mistakes(session_id)
    rig.store.set_mistake_status(mistake.id, "rejected")
    _say(rig, session_id, "Noch eins.")
    rig.store.end_session(session_id)

    page = rig.client.get(f"/sessions/{session_id}").text

    assert f'id="turn-review-{turn.id}"' in page
    assert ">Rejected</span>" in page
    assert "Review this turn" not in page
    assert "Send and review" not in page


def test_turn_review_then_session_review_keeps_it_and_review_page_lists_it(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))
    _ask_review(rig, turn)
    (mistake,) = rig.store.list_mistakes(session_id)
    rig.store.end_session(session_id)
    rig.store.set_session_status(session_id, "reviewing", expected="ended")
    rig.store.record_review(session_id, ReviewResult())

    transcript = rig.client.get(f"/sessions/{session_id}").text
    review_page = rig.client.get(f"/sessions/{session_id}/review").text

    assert "turn-review" not in transcript
    assert f'id="mistake-{mistake.id}"' in review_page
    assert 'hx-sync="#review:queue all"' in review_page


@pytest.mark.parametrize(("text", "kept"), [(_SAID, True), ("Gestern habe ich Tee getrunken.", False)])
def test_edit_turn_reviewed_turn_keeps_review_only_for_same_text(rig: Rig, text: str, kept: bool) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))
    _ask_review(rig, turn)

    response = rig.client.patch(f"/turns/{turn.id}", data={"text": text, "created": turn.stamp}, headers=HTMX)

    assert (f'id="turn-review-{turn.id}"' in response.text) is kept
    assert ("Review this turn" in response.text) is not kept
    assert len(rig.store.list_mistakes(session_id)) == int(kept)


def test_redo_reviewed_turn_removes_its_mistakes_and_counts(rig: Rig) -> None:
    session_id, turn = _said(rig)
    rig.model.queue(_verdict("ich habe"))
    _ask_review(rig, turn)
    (mistake,) = rig.store.list_mistakes(session_id)
    rig.store.set_mistake_status(mistake.id, "accepted")

    response = _redo(rig, session_id)

    assert response.status_code == 200
    assert rig.store.list_mistakes(session_id) == []
    assert rig.store.get_pattern(_KEY) is None


# endregion
